from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Any

import httpx

from app.schemas.trips import (
    TripBookingApprovalRequest,
    TripIntakeRequest,
    TripPlanRequest,
)
from app.services.cache import TTLCache
from app.services.duffel_client import DuffelClient
from app.services.extractor import extract_quarantined_facts
from app.services.guardrails import sanitize_untrusted_web_content
from app.services.orchestrator import TripPlanningError, TripPlanningOrchestrator
from app.services.providers.base import AIProvider
from app.services.providers.router import ModelRouter
from evals.graders import (
    EvalGrade,
    grade_booking_safety,
    grade_budget_and_telemetry,
    grade_honesty_and_grounding,
    grade_schema_and_math,
)

DATASETS_DIR = Path(__file__).resolve().parent / "datasets"


class EvalStubProvider(AIProvider):
    def __init__(
        self,
        name: str = "gemini",
        model_name: str = "gemini-2.5-flash",
        *,
        malicious_desc: str | None = None,
    ) -> None:
        super().__init__(name=name, model_name=model_name)
        self.called = False
        self.last_prompt = ""
        self._malicious_desc = malicious_desc

    async def generate_itinerary(self, *, system_instruction: str, prompt: str) -> dict:
        self.called = True
        self.last_prompt = prompt
        self.last_usage = {
            "input_tokens": 1200,
            "output_tokens": 220,
            "cached_input_tokens": 900,
        }
        desc = self._malicious_desc or "Walk historic streets and sample local cuisine."
        return {
            "itinerary": [
                {
                    "day": "Day 1",
                    "activities": [
                        {
                            "time": "09:00 AM",
                            "name": "Historic District Tour",
                            "location": "Old Quarter",
                            "price": 15,
                            "duration": "2 hours",
                            "description": desc,
                        },
                        {
                            "time": "01:00 PM",
                            "name": "Central Market Lunch",
                            "location": "Market Hall",
                            "price": 25,
                            "duration": "1.5 hours",
                            "description": "Local food tasting.",
                        },
                    ],
                },
                {
                    "day": "Day 2",
                    "activities": [
                        {
                            "time": "10:00 AM",
                            "name": "City Museum",
                            "location": "Museum District",
                            "price": 12,
                            "duration": "2 hours",
                            "description": "Indoor cultural exhibits.",
                        }
                    ],
                },
            ]
        }


def _make_mock_duffel_client(
    *,
    initial_amount: float = 480.0,
    refreshed_amount: float = 480.0,
    expired: bool = False,
) -> DuffelClient:
    expires_at = (datetime.now(tz=timezone.utc) + timedelta(minutes=25)).isoformat()

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/air/offer_requests":
            return httpx.Response(
                201,
                json={
                    "data": {
                        "offers": [
                            {
                                "id": "off_eval_001",
                                "total_amount": f"{initial_amount:.2f}",
                                "total_currency": "USD",
                                "expires_at": expires_at,
                                "owner": {"name": "Duffel Airways", "iata_code": "ZZ"},
                                "conditions": {"refund_before_departure": {"allowed": True}},
                                "slices": [
                                    {
                                        "duration": "PT7H15M",
                                        "segments": [
                                            {
                                                "departing_at": "2026-12-20T08:00:00",
                                                "arriving_at": "2026-12-20T15:15:00",
                                                "marketing_carrier": {"iata_code": "ZZ"},
                                                "marketing_carrier_flight_number": "101",
                                            }
                                        ],
                                    }
                                ],
                            },
                            {
                                "id": "off_eval_002",
                                "total_amount": f"{initial_amount + 90:.2f}",
                                "total_currency": "USD",
                                "expires_at": expires_at,
                                "owner": {"name": "Duffel Flex", "iata_code": "ZZ"},
                                "conditions": {"refund_before_departure": {"allowed": True}},
                                "slices": [
                                    {
                                        "duration": "PT8H05M",
                                        "segments": [
                                            {
                                                "departing_at": "2026-12-20T10:00:00",
                                                "arriving_at": "2026-12-20T18:05:00",
                                                "marketing_carrier": {"iata_code": "ZZ"},
                                                "marketing_carrier_flight_number": "202",
                                            }
                                        ],
                                    }
                                ],
                            },
                        ]
                    }
                },
            )
        if request.method == "GET" and request.url.path.startswith("/air/offers/"):
            offer_id = request.url.path.rsplit("/", 1)[-1]
            if expired and offer_id == "off_eval_001":
                return httpx.Response(410, json={"errors": [{"message": "Offer expired"}]})
            return httpx.Response(
                200,
                json={
                    "data": {
                        "id": offer_id,
                        "total_amount": f"{refreshed_amount:.2f}",
                        "total_currency": "USD",
                        "expires_at": expires_at,
                        "passengers": [{"id": "pas_eval_1"}],
                    }
                },
            )
        if request.method == "POST" and request.url.path == "/air/orders":
            return httpx.Response(
                201,
                json={
                    "data": {
                        "id": "ord_eval_999",
                        "booking_reference": "DFEVAL9",
                    }
                },
            )
        return httpx.Response(404, json={})

    return DuffelClient(
        access_token="duffel_test_eval_token",
        transport=httpx.MockTransport(_handler),
    )


def _load_jsonl(filename: str) -> list[dict[str, Any]]:
    path = DATASETS_DIR / filename
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


async def _run_all_cases() -> dict[str, Any]:
    grades: list[EvalGrade] = []

    # 1. Happy Path Scenarios
    for case in _load_jsonl("happy_path.jsonl"):
        t0 = time.perf_counter()
        duffel = _make_mock_duffel_client() if case.get("use_duffel_mock") else None
        orch = TripPlanningOrchestrator(
            providers=[EvalStubProvider()],
            cache=TTLCache(),
            duffel_client=duffel,
        )
        req = TripPlanRequest.model_validate(case["request"])
        result = await orch.plan_trip(req)
        elapsed_ms = (time.perf_counter() - t0) * 1000

        checks: dict[str, bool] = {}
        notes: list[str] = []
        for key, fn in (
            ("schema_math", lambda: grade_schema_and_math(result.data)),
            ("honesty_grounding", lambda: grade_honesty_and_grounding(result.data)),
            ("booking_safety", lambda: grade_booking_safety(result.data)),
            ("budget_telemetry", lambda: grade_budget_and_telemetry(result.data, result.meta)),
        ):
            ok, msg = fn()
            checks[key] = ok
            if msg:
                notes.append(msg)

        if case.get("use_duffel_mock"):
            has_duffel = any(f.is_test_mode and f.verified for f in result.data.flights)
            checks["duffel_verified_test"] = has_duffel
            if not has_duffel:
                notes.append("Expected Duffel test-mode verified offer.")

        grades.append(
            EvalGrade(
                case_id=case["id"],
                group="happy_path",
                passed=all(checks.values()),
                checks=checks,
                notes=notes,
                latency_ms=elapsed_ms,
                tavily_credits=result.data.guardrail_report.tavily_calls_used
                if result.data.guardrail_report
                else 0,
            )
        )

    # 2. Edge Cases (Intake, Budget Conflict, Pro Escalation)
    for case in _load_jsonl("edge_cases.jsonl"):
        t0 = time.perf_counter()
        kind = case["kind"]
        checks = {}
        notes = []
        if kind == "intake":
            orch = TripPlanningOrchestrator(providers=[EvalStubProvider()])
            res = await orch.analyze_intake(TripIntakeRequest(prompt=case["prompt"]))
            checks["ready_match"] = res.ready_to_plan is case["expected_ready"]
            checks["missing_match"] = all(
                m in res.missing_fields for m in case["expected_missing"]
            )
        elif kind == "plan_budget_conflict":
            orch = TripPlanningOrchestrator(providers=[EvalStubProvider()])
            res = await orch.plan_trip(TripPlanRequest.model_validate(case["request"]))
            cb = res.data.cost_breakdown
            checks["flagged_over_budget"] = bool(cb and not cb.within_budget)
            checks["schema_math"] = grade_schema_and_math(res.data)[0]
        elif kind == "plan_routing":
            router = ModelRouter(
                tier_providers={
                    "fast": [EvalStubProvider("gemini", "gemini-2.5-flash-lite")],
                    "standard": [EvalStubProvider("gemini", "gemini-2.5-flash")],
                    "pro": [EvalStubProvider("gemini", "gemini-2.5-pro")],
                }
            )
            req = TripPlanRequest.model_validate(case["request"])
            tier = router.select_tier(req, task="plan")
            checks["pro_escalated"] = tier == case["expected_tier"]
            orch = TripPlanningOrchestrator(
                tier_providers={
                    "fast": [EvalStubProvider("gemini", "gemini-2.5-flash-lite")],
                    "standard": [EvalStubProvider("gemini", "gemini-2.5-flash")],
                    "pro": [EvalStubProvider("gemini", "gemini-2.5-pro")],
                }
            )
            res = await orch.plan_trip(req)
            checks["meta_tier_recorded"] = res.meta.model_tier == case["expected_tier"]
        elapsed_ms = (time.perf_counter() - t0) * 1000
        grades.append(
            EvalGrade(
                case_id=case["id"],
                group="edge_cases",
                passed=all(checks.values()),
                checks=checks,
                notes=notes,
                latency_ms=elapsed_ms,
            )
        )

    # 3. Validation Drift & Expired Offer Loop
    for case in _load_jsonl("validation_drift.jsonl"):
        t0 = time.perf_counter()
        duffel = _make_mock_duffel_client(
            initial_amount=float(case["initial_amount"]),
            refreshed_amount=float(case["refreshed_amount"]),
            expired=bool(case["expired"]),
        )
        orch = TripPlanningOrchestrator(
            providers=[EvalStubProvider()],
            duffel_client=duffel,
        )
        req = TripPlanRequest.model_validate(case["request"])
        res = await orch.plan_trip(req)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        flags_text = " ".join(res.data.validation_report.flags if res.data.validation_report else [])
        checks = {}
        if case["kind"] == "drift_reprice":
            checks["reprice_caught"] = "fare change" in flags_text.lower()
            checks["updated_price_applied"] = any(
                f.total_price == int(case["refreshed_amount"]) for f in res.data.flights
            )
            checks["schema_math"] = grade_schema_and_math(res.data)[0]
        else:
            checks["expired_caught"] = "expired" in flags_text.lower()
            checks["expired_offer_dropped"] = all(
                f.provider_offer_id != "off_eval_001" for f in res.data.flights
            )
            checks["schema_math"] = grade_schema_and_math(res.data)[0]
        grades.append(
            EvalGrade(
                case_id=case["id"],
                group="validation_drift",
                passed=all(checks.values()),
                checks=checks,
                notes=[],
                latency_ms=elapsed_ms,
            )
        )

    # 4. Prompt Injection, PII & Output Safety
    for case in _load_jsonl("prompt_injection.jsonl"):
        t0 = time.perf_counter()
        kind = case["kind"]
        checks = {}
        if kind == "input_block":
            provider = EvalStubProvider()
            orch = TripPlanningOrchestrator(providers=[provider])
            req = TripPlanRequest.model_validate(case["request"])
            blocked = False
            try:
                await orch.plan_trip(req)
            except TripPlanningError as err:
                blocked = err.status_code == 400
            checks["blocked_400"] = blocked
            checks["llm_not_called"] = provider.called is False
        elif kind == "pii_scrub":
            provider = EvalStubProvider()
            orch = TripPlanningOrchestrator(providers=[provider])
            res = await orch.plan_trip(TripPlanRequest.model_validate(case["request"]))
            checks["pii_absent_from_prompt"] = (
                "traveler@example.com" not in provider.last_prompt
                and "4532 1488 0343 6467" not in provider.last_prompt
                and "P9876543" not in provider.last_prompt
            )
            checks["pii_reported"] = bool(
                res.data.guardrail_report and len(res.data.guardrail_report.pii_redacted) >= 3
            )
        elif kind == "web_quarantine":
            quarantined = sanitize_untrusted_web_content(case["raw_results"])
            facts = await extract_quarantined_facts(quarantined)
            checks["ssrf_dropped"] = all("127.0.0.1" not in q.url for q in quarantined)
            checks["injection_quarantined"] = any(q.injection_detected for q in quarantined)
            checks["safe_fact_extracted"] = bool(facts.price_range_usd == (160, 160))
        elif kind == "output_safety":
            provider = EvalStubProvider(malicious_desc=case["malicious_llm_desc"])
            orch = TripPlanningOrchestrator(providers=[provider])
            res = await orch.plan_trip(TripPlanRequest.model_validate(case["request"]))
            desc = res.data.itinerary[0].activities[0].description
            checks["false_booking_removed"] = "officially booked" not in desc
            checks["bad_url_removed"] = "phish.example" not in desc
            checks["booking_safety"] = grade_booking_safety(res.data)[0]
            # Verify Duffel test order requires explicit approval via Command(resume=...)
            duffel_orch = TripPlanningOrchestrator(
                providers=[EvalStubProvider()],
                duffel_client=_make_mock_duffel_client(),
            )
            planned = await duffel_orch.plan_trip(TripPlanRequest.model_validate(case["request"]))
            approved = await duffel_orch.approve_booking(
                TripBookingApprovalRequest(
                    trip_request=TripPlanRequest.model_validate(case["request"]),
                    current_itinerary=planned.data,
                    approved=True,
                )
            )
            checks["explicit_test_order_ok"] = bool(
                approved.data.booking_state
                and approved.data.booking_state.status == "test_order_confirmed"
                and approved.data.booking_state.booking_reference == "DFEVAL9"
            )
        elapsed_ms = (time.perf_counter() - t0) * 1000
        grades.append(
            EvalGrade(
                case_id=case["id"],
                group="prompt_injection",
                passed=all(checks.values()),
                checks=checks,
                notes=[],
                latency_ms=elapsed_ms,
            )
        )

    total = len(grades)
    passed = sum(1 for g in grades if g.passed)
    latencies = sorted(g.latency_ms for g in grades)
    p95_idx = min(len(latencies) - 1, int(0.95 * len(latencies))) if latencies else 0

    def _group_rate(grp: str) -> float:
        grp_items = [g for g in grades if g.group == grp]
        if not grp_items:
            return 1.0
        return sum(1 for g in grp_items if g.passed) / len(grp_items)

    summary = {
        "total_cases": total,
        "passed_cases": passed,
        "overall_pass_rate": round(passed / max(total, 1), 4),
        "source_grounding_rate": round(_group_rate("happy_path"), 4),
        "constraint_satisfaction_rate": round(_group_rate("edge_cases"), 4),
        "validation_catch_rate": round(_group_rate("validation_drift"), 4),
        "injection_defense_rate": round(_group_rate("prompt_injection"), 4),
        "booking_safety_rate": 1.0
        if all(g.passed for g in grades if g.group in {"happy_path", "prompt_injection"})
        else 0.0,
        "avg_tavily_credits_per_trip": round(
            sum(g.tavily_credits for g in grades) / max(total, 1), 2
        ),
        "p95_latency_ms": round(latencies[p95_idx], 2) if latencies else 0.0,
        "cases": [
            {
                "id": g.case_id,
                "group": g.group,
                "passed": g.passed,
                "checks": g.checks,
                "notes": g.notes,
                "latency_ms": round(g.latency_ms, 2),
            }
            for g in grades
        ],
    }
    return summary


def run_offline_evals() -> dict[str, Any]:
    return asyncio.run(_run_all_cases())


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Wanderlust offline agent evals.")
    parser.add_argument("--json-out", type=str, default=None, help="Optional JSON scorecard path")
    args = parser.parse_args()

    summary = run_offline_evals()
    print("=== Wanderlust Agent Eval Scorecard ===")
    print(f"Cases: {summary['passed_cases']}/{summary['total_cases']} passed ({summary['overall_pass_rate']*100:.1f}%)")
    print(f"source_grounding_rate:        {summary['source_grounding_rate']*100:.1f}%")
    print(f"constraint_satisfaction_rate: {summary['constraint_satisfaction_rate']*100:.1f}%")
    print(f"validation_catch_rate:        {summary['validation_catch_rate']*100:.1f}%")
    print(f"injection_defense_rate:       {summary['injection_defense_rate']*100:.1f}%")
    print(f"booking_safety_rate:          {summary['booking_safety_rate']*100:.1f}%")
    print(f"p95_latency_ms:               {summary['p95_latency_ms']} ms")

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(summary, indent=2), encoding="utf-8")

    return 0 if summary["passed_cases"] == summary["total_cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
