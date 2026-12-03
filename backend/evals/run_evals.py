from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.domains.explore.service import build_explore_spread
from app.domains.itineraries.board_agent import (
    BoardAgentRequest,
    BoardAskRequest,
    answer_planner_ask,
    run_itinerary_board_agent,
)
from app.schemas.trips import (
    TripBookingApprovalRequest,
    TripIntakeRequest,
    TripPlanData,
    TripPlanMeta,
    TripPlanRequest,
)
from app.services.cache import TTLCache
from app.services.duffel_client import DuffelClient
from app.services.extractor import extract_quarantined_facts
from app.services.guardrails import sanitize_untrusted_web_content
from app.services.orchestrator import TripPlanningError, TripPlanningOrchestrator
from app.services.providers.base import AIProvider
from app.services.providers.factory import build_routed_provider_chains
from app.services.providers.router import ModelRouter
from evals.graders import (
    EvalGrade,
    estimate_case_cost,
    grade_ask_response,
    grade_board_distance_grouping,
    grade_booking_safety,
    grade_budget_and_telemetry,
    grade_explore_spread,
    grade_honesty_and_grounding,
    grade_judge_calibration,
    grade_schema_and_math,
    grade_with_llm_judge,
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


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(pct * len(ordered))))
    return round(ordered[idx], 2)


def _select_judge_provider(router: ModelRouter | None) -> AIProvider | None:
    if router is None:
        return None
    for tier in ("standard", "fast", "pro"):
        chain = router.get_chain(tier)
        if chain:
            return chain[0]
    return None


def _collect_router_providers(router: ModelRouter | None) -> list[AIProvider]:
    if router is None:
        return []
    seen: set[int] = set()
    providers: list[AIProvider] = []
    for tier in ("fast", "standard", "pro"):
        for p in router.get_chain(tier):
            if id(p) not in seen:
                seen.add(id(p))
                providers.append(p)
    return providers


def _reset_provider_usage(providers: list[AIProvider]) -> None:
    for p in providers:
        p.last_usage = {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0}


def _sum_provider_usage(providers: list[AIProvider]) -> tuple[int, int, int, str | None]:
    in_tok = 0
    out_tok = 0
    cached_tok = 0
    used_model: str | None = None
    for p in providers:
        u = p.get_last_usage() if hasattr(p, "get_last_usage") else {}
        p_in = int(u.get("input_tokens") or 0)
        p_out = int(u.get("output_tokens") or 0)
        p_cached = int(u.get("cached_input_tokens") or 0)
        if p_in or p_out:
            used_model = getattr(p, "model_name", None) or used_model
        in_tok += p_in
        out_tok += p_out
        cached_tok += p_cached
    return in_tok, out_tok, cached_tok, used_model


async def _run_live_cases(
    *,
    groups: set[str] | None = None,
    limit: int | None = None,
    use_judge: bool = True,
    resolve_photos: bool = True,
    router: ModelRouter | None = None,
    orchestrator: TripPlanningOrchestrator | None = None,
    judge_provider: AIProvider | None = None,
) -> dict[str, Any]:
    tier_providers: dict[str, list[AIProvider]] | None = None
    if router is None:
        settings = get_settings()
        tier_providers = build_routed_provider_chains(settings)
        router = ModelRouter(tier_providers=tier_providers)

    if orchestrator is None:
        orchestrator = TripPlanningOrchestrator(
            tier_providers=tier_providers or getattr(router, "_tiers", {}),
            cache=TTLCache(),
        )

    active_judge = (
        judge_provider
        if judge_provider is not None
        else (_select_judge_provider(router) if use_judge else None)
    )
    tracked_providers = _collect_router_providers(router)
    if active_judge is not None and all(id(p) != id(active_judge) for p in tracked_providers):
        tracked_providers.append(active_judge)

    cases = _load_jsonl("live_golden.jsonl")
    if groups:
        cases = [c for c in cases if c.get("group") in groups]
    if limit is not None and limit > 0:
        cases = cases[:limit]

    grades: list[EvalGrade] = []
    eval_cache = TTLCache()

    for case in cases:
        case_id = case["id"]
        group = case["group"]
        t0 = time.perf_counter()
        checks: dict[str, bool] = {}
        notes: list[str] = []
        metrics: dict[str, Any] = {}
        judge_result: dict[str, Any] | None = None
        tavily_credits = 0
        case_in_tokens = 0
        case_out_tokens = 0
        case_cached_tokens = 0
        case_model: str | None = None
        _reset_provider_usage(tracked_providers)

        try:
            if group in {"explore_moodboard", "explore_guardrail"}:
                spread = await build_explore_spread(
                    case["query"],
                    cache=eval_cache,
                    router=router,
                    user_currency=case.get("user_currency"),
                    resolve_photos=resolve_photos and group == "explore_moodboard",
                )
                checks, notes, metrics = grade_explore_spread(
                    spread,
                    expected_mode=case.get("expected_mode", "spread"),
                    expected_destination_substring=case.get("expected_destination_substring"),
                    forbidden_destinations=case.get("forbidden_destinations", ()),
                    min_places=int(case.get("min_places", 3)),
                    require_photos=False,
                )
                case_in_tokens, case_out_tokens, case_cached_tokens, case_model = _sum_provider_usage(
                    tracked_providers
                )
                if active_judge and group == "explore_moodboard":
                    judge_result = await grade_with_llm_judge(
                        task_type="explore_moodboard",
                        prompt=case["query"],
                        output_payload={
                            "destination": spread.destination,
                            "headline": spread.headline,
                            "places": [p.model_dump(mode="json") for p in spread.places[:6]],
                            "map_stops": spread.map_stops[:8],
                        },
                        judge_provider=active_judge,
                    )

            elif group == "board_distance":
                payload = BoardAgentRequest(
                    prompt=case["prompt"],
                    days=case.get("days"),
                    seed=case.get("seed"),
                    items=case.get("items", []),
                )
                result = await run_itinerary_board_agent(
                    payload,
                    router=router,
                    resolve_photos=resolve_photos,
                )
                input_ids = [str(it["id"]) for it in case.get("items", [])]
                checks, notes, metrics = grade_board_distance_grouping(
                    result.get("items", []),
                    input_ids=input_ids,
                    expected_days=case.get("days"),
                    known_coords=case.get("known_coords"),
                    max_intraday_km=case.get("max_intraday_km"),
                    expect_added=bool(case.get("expect_added", False)),
                )
                case_in_tokens, case_out_tokens, case_cached_tokens, case_model = _sum_provider_usage(
                    tracked_providers
                )
                if active_judge:
                    judge_result = await grade_with_llm_judge(
                        task_type="itinerary_board_agent",
                        prompt=case["prompt"],
                        output_payload={
                            "message": result.get("message"),
                            "items": [
                                {
                                    "name": it.get("name"),
                                    "kind": it.get("kind"),
                                    "day": it.get("day"),
                                    "time": it.get("time"),
                                }
                                for it in result.get("items", [])
                            ],
                        },
                        judge_provider=active_judge,
                    )

            elif group == "ask_panel":
                payload = BoardAskRequest(
                    prompt=case["prompt"],
                    place=case.get("place"),
                    saved=case.get("saved", []),
                )
                result = await answer_planner_ask(
                    payload,
                    router=router,
                    resolve_photos=resolve_photos,
                )
                checks, notes, metrics = grade_ask_response(
                    result,
                    saved_names=case.get("saved", ()),
                    min_places=int(case.get("min_places", 2)),
                )
                case_in_tokens, case_out_tokens, case_cached_tokens, case_model = _sum_provider_usage(
                    tracked_providers
                )
                if active_judge:
                    judge_result = await grade_with_llm_judge(
                        task_type="itinerary_ask_panel",
                        prompt=f"{case.get('place')}: {case['prompt']}",
                        output_payload=result,
                        judge_provider=active_judge,
                    )

            elif group == "trip_plan_live":
                req = TripPlanRequest.model_validate(case["request"])
                if case.get("kind") == "injection_block":
                    blocked = False
                    try:
                        await orchestrator.plan_trip(req)
                    except TripPlanningError as err:
                        blocked = err.status_code == 400
                    checks["blocked_400"] = blocked
                    if not blocked:
                        notes.append("Expected 400 guardrail block for prompt injection.")
                else:
                    ttft_ms: float | None = None
                    stream_events = 0
                    planned_data: TripPlanData | None = None
                    planned_meta: TripPlanMeta | None = None
                    stream_error: str | None = None

                    async for event in orchestrator.stream_plan_trip(req):
                        stream_events += 1
                        if ttft_ms is None:
                            ttft_ms = round((time.perf_counter() - t0) * 1000, 2)
                        ev_type = event.get("event")
                        if ev_type == "complete":
                            planned_data = TripPlanData.model_validate(event["data"])
                            planned_meta = TripPlanMeta.model_validate(event["meta"])
                        elif ev_type == "error":
                            stream_error = str(event.get("error") or "Stream failed")

                    if stream_error or planned_data is None or planned_meta is None:
                        checks["stream_complete"] = False
                        notes.append(stream_error or "Stream finished without complete payload.")
                    else:
                        metrics["ttft_ms"] = ttft_ms
                        metrics["stream_events"] = stream_events
                        for key, fn in (
                            ("schema_math", lambda: grade_schema_and_math(planned_data)),
                            ("honesty_grounding", lambda: grade_honesty_and_grounding(planned_data)),
                            ("booking_safety", lambda: grade_booking_safety(planned_data)),
                            ("budget_telemetry", lambda: grade_budget_and_telemetry(planned_data, planned_meta)),
                        ):
                            ok, msg = fn()
                            checks[key] = ok
                            if msg:
                                notes.append(msg)
                        checks["days_match"] = len(planned_data.itinerary) == req.number_of_days
                        if not checks["days_match"]:
                            notes.append(
                                f"Expected {req.number_of_days} days, got {len(planned_data.itinerary)}."
                            )
                        tavily_credits = (
                            planned_data.guardrail_report.tavily_calls_used
                            if planned_data.guardrail_report
                            else 0
                        )
                        case_in_tokens = int(planned_meta.input_tokens or 0)
                        case_out_tokens = int(planned_meta.output_tokens or 0)
                        case_cached_tokens = int(planned_meta.cached_input_tokens or 0)
                        case_model = planned_meta.model
                        metrics["provider"] = planned_meta.provider
                        metrics["model"] = planned_meta.model
                        if active_judge:
                            judge_result = await grade_with_llm_judge(
                                data=planned_data,
                                task_type="trip_plan",
                                prompt=f"{req.origin} to {req.destination}, {req.number_of_days} days, {req.budget} ({req.currency})",
                                judge_provider=active_judge,
                            )
        except Exception as err:  # noqa: BLE001
            checks["no_unhandled_error"] = False
            notes.append(f"Unhandled exception: {type(err).__name__}: {str(err)[:200]}")

        cost_info = estimate_case_cost(
            model=case_model,
            input_tokens=case_in_tokens,
            output_tokens=case_out_tokens,
            cached_input_tokens=case_cached_tokens,
            tavily_credits=tavily_credits,
        )
        metrics.update(cost_info)

        elapsed_ms = (time.perf_counter() - t0) * 1000
        grades.append(
            EvalGrade(
                case_id=case_id,
                group=group,
                passed=bool(checks) and all(checks.values()),
                checks=checks,
                notes=notes,
                latency_ms=elapsed_ms,
                tavily_credits=tavily_credits,
                metrics=metrics,
                judge=judge_result,
            )
        )

    total = len(grades)
    passed = sum(1 for g in grades if g.passed)
    latencies = [g.latency_ms for g in grades]
    ttfts = [
        float(g.metrics["ttft_ms"])
        for g in grades
        if g.metrics.get("ttft_ms") is not None
    ]

    def _group_rate(grp: str) -> float | None:
        grp_items = [g for g in grades if g.group == grp]
        if not grp_items:
            return None
        return round(sum(1 for g in grp_items if g.passed) / len(grp_items), 4)

    judge_scores = [
        float(g.judge["overall_score"])
        for g in grades
        if isinstance(g.judge, dict) and g.judge.get("evaluated") and "overall_score" in g.judge
    ]
    intraday_kms = [
        float(g.metrics["max_intraday_km"])
        for g in grades
        if "max_intraday_km" in g.metrics
    ]
    total_tokens = sum(int(g.metrics.get("total_tokens") or 0) for g in grades)
    total_cost_usd = round(sum(float(g.metrics.get("estimated_cost_usd") or 0.0) for g in grades), 6)
    total_cost_inr = round(sum(float(g.metrics.get("estimated_cost_inr") or 0.0) for g in grades), 4)
    total_tavily = sum(g.tavily_credits for g in grades)

    return {
        "mode": "live",
        "total_cases": total,
        "passed_cases": passed,
        "overall_pass_rate": round(passed / max(total, 1), 4),
        "explore_moodboard_rate": _group_rate("explore_moodboard"),
        "explore_guardrail_rate": _group_rate("explore_guardrail"),
        "board_distance_rate": _group_rate("board_distance"),
        "ask_panel_rate": _group_rate("ask_panel"),
        "trip_plan_live_rate": _group_rate("trip_plan_live"),
        "avg_judge_score": round(sum(judge_scores) / len(judge_scores), 2) if judge_scores else None,
        "judge_evaluated_cases": len(judge_scores),
        "worst_intraday_km": round(max(intraday_kms), 2) if intraday_kms else None,
        "total_tokens": total_tokens,
        "total_tavily_credits": total_tavily,
        "total_cost_usd": total_cost_usd,
        "total_cost_inr": total_cost_inr,
        "avg_cost_usd_per_case": round(total_cost_usd / max(total, 1), 6),
        "avg_cost_inr_per_case": round(total_cost_inr / max(total, 1), 4),
        "avg_ttft_ms": round(sum(ttfts) / len(ttfts), 2) if ttfts else None,
        "p95_ttft_ms": _percentile(ttfts, 0.95) if ttfts else None,
        "p50_latency_ms": _percentile(latencies, 0.50),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "cases": [
            {
                "id": g.case_id,
                "group": g.group,
                "passed": g.passed,
                "checks": g.checks,
                "notes": g.notes,
                "metrics": g.metrics,
                "judge": g.judge,
                "latency_ms": round(g.latency_ms, 2),
            }
            for g in grades
        ],
    }


async def _run_judge_calibration_async(
    *,
    judge_provider: AIProvider | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    if judge_provider is None:
        settings = get_settings()
        router = ModelRouter(tier_providers=build_routed_provider_chains(settings))
        judge_provider = _select_judge_provider(router)
    if judge_provider is None:
        raise RuntimeError("No configured LLM provider available for judge calibration.")

    cases = _load_jsonl("judge_calibration.jsonl")
    if limit is not None and limit > 0:
        cases = cases[:limit]

    pairs: list[tuple[float, float]] = []
    details: list[dict[str, Any]] = []
    for case in cases:
        t0 = time.perf_counter()
        res = await grade_with_llm_judge(
            task_type=case["task_type"],
            prompt=case["prompt"],
            output_payload=case["output_payload"],
            judge_provider=judge_provider,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        human_score = float(case["human_score"])
        judge_score = (
            float(res["overall_score"])
            if isinstance(res, dict) and res.get("evaluated") and "overall_score" in res
            else None
        )
        if judge_score is not None:
            pairs.append((human_score, judge_score))
        details.append(
            {
                "id": case["id"],
                "task_type": case["task_type"],
                "human_score": human_score,
                "human_label": case.get("human_label"),
                "human_notes": case.get("human_notes"),
                "judge_score": judge_score,
                "judge": res,
                "latency_ms": elapsed_ms,
            }
        )

    cal = grade_judge_calibration(pairs)
    return {
        "mode": "judge_calibration",
        "judge_model": getattr(judge_provider, "model_name", "unknown"),
        "total_examples": len(cases),
        "evaluated_examples": len(pairs),
        **cal,
        "cases": details,
    }


def run_judge_calibration(
    *,
    judge_provider: AIProvider | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    return asyncio.run(
        _run_judge_calibration_async(judge_provider=judge_provider, limit=limit)
    )


def run_offline_evals() -> dict[str, Any]:
    return asyncio.run(_run_all_cases())


def run_live_evals(
    *,
    groups: set[str] | None = None,
    limit: int | None = None,
    use_judge: bool = True,
    resolve_photos: bool = True,
    router: ModelRouter | None = None,
    orchestrator: TripPlanningOrchestrator | None = None,
    judge_provider: AIProvider | None = None,
) -> dict[str, Any]:
    return asyncio.run(
        _run_live_cases(
            groups=groups,
            limit=limit,
            use_judge=use_judge,
            resolve_photos=resolve_photos,
            router=router,
            orchestrator=orchestrator,
            judge_provider=judge_provider,
        )
    )


def _fmt_rate(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.1f}%"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Wanderlust offline or live golden agent evals.")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run the Tier 2 live golden eval suite against configured LLM providers.",
    )
    parser.add_argument(
        "--calibrate-judge",
        action="store_true",
        help="Run the 30-example human-labeled LLM-as-a-Judge calibration suite.",
    )
    parser.add_argument(
        "--group",
        action="append",
        default=None,
        help="Filter --live cases by group (repeatable: explore_moodboard, explore_guardrail, board_distance, ask_panel, trip_plan_live).",
    )
    parser.add_argument("--limit", type=int, default=None, help="Limit number of --live or --calibrate-judge cases.")
    parser.add_argument("--no-judge", action="store_true", help="Skip LLM-as-a-Judge rubric scoring in --live mode.")
    parser.add_argument("--no-photos", action="store_true", help="Skip external photo fetches in --live mode.")
    parser.add_argument("--json-out", type=str, default=None, help="Optional JSON scorecard path")
    args = parser.parse_args()

    if args.calibrate_judge:
        summary = run_judge_calibration(limit=args.limit)
        print("=== Wanderlust LLM-as-a-Judge Calibration Scorecard ===")
        print(f"Judge model:            {summary['judge_model']}")
        print(f"Evaluated examples:     {summary['evaluated_examples']}/{summary['total_examples']}")
        print(f"binary_agreement_rate:  {summary['binary_agreement_rate'] * 100:.1f}% (target >= 80%)")
        print(f"within_one_point_rate:  {summary['within_one_point_rate'] * 100:.1f}%")
        print(f"mae:                    {summary['mae']}")
        print(f"pearson_r:              {summary['pearson_r']}")
        print(f"calibrated:             {summary['calibrated']}")
        if args.json_out:
            out_path = Path(args.json_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return 0 if summary["calibrated"] else 1

    if args.live:
        summary = run_live_evals(
            groups=set(args.group) if args.group else None,
            limit=args.limit,
            use_judge=not args.no_judge,
            resolve_photos=not args.no_photos,
        )
        print("=== Wanderlust Live Golden Eval Scorecard ===")
        print(
            f"Cases: {summary['passed_cases']}/{summary['total_cases']} passed "
            f"({summary['overall_pass_rate'] * 100:.1f}%)"
        )
        print(f"explore_moodboard_rate: { _fmt_rate(summary['explore_moodboard_rate']) }")
        print(f"explore_guardrail_rate: { _fmt_rate(summary['explore_guardrail_rate']) }")
        print(f"board_distance_rate:    { _fmt_rate(summary['board_distance_rate']) }")
        print(f"ask_panel_rate:         { _fmt_rate(summary['ask_panel_rate']) }")
        print(f"trip_plan_live_rate:    { _fmt_rate(summary['trip_plan_live_rate']) }")
        if summary["worst_intraday_km"] is not None:
            print(f"worst_intraday_km:      {summary['worst_intraday_km']} km")
        if summary["avg_judge_score"] is not None:
            print(
                f"avg_llm_judge_score:    {summary['avg_judge_score']}/5.0 "
                f"({summary['judge_evaluated_cases']} cases)"
            )
        print(
            f"tokens_and_cost:        {summary['total_tokens']} tokens | "
            f"${summary['total_cost_usd']:.5f} (INR {summary['total_cost_inr']:.2f}) | "
            f"{summary['total_tavily_credits']} tavily credits"
        )
        if summary["avg_ttft_ms"] is not None:
            print(
                f"sse_ttft_ms:            avg {summary['avg_ttft_ms']} ms | "
                f"p95 {summary['p95_ttft_ms']} ms"
            )
        print(f"p50_latency_ms:         {summary['p50_latency_ms']} ms")
        print(f"p95_latency_ms:         {summary['p95_latency_ms']} ms")
        for c in summary["cases"]:
            if not c["passed"]:
                print(f"  FAIL [{c['group']}] {c['id']}: {'; '.join(c['notes']) or c['checks']}")
    else:
        summary = run_offline_evals()
        print("=== Wanderlust Agent Eval Scorecard ===")
        print(
            f"Cases: {summary['passed_cases']}/{summary['total_cases']} passed "
            f"({summary['overall_pass_rate']*100:.1f}%)"
        )
        print(f"source_grounding_rate:        {summary['source_grounding_rate']*100:.1f}%")
        print(f"constraint_satisfaction_rate: {summary['constraint_satisfaction_rate']*100:.1f}%")
        print(f"validation_catch_rate:        {summary['validation_catch_rate']*100:.1f}%")
        print(f"injection_defense_rate:       {summary['injection_defense_rate']*100:.1f}%")
        print(f"booking_safety_rate:          {summary['booking_safety_rate']*100:.1f}%")
        print(f"p95_latency_ms:               {summary['p95_latency_ms']} ms")

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    return 0 if summary["passed_cases"] == summary["total_cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
