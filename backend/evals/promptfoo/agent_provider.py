"""Promptfoo custom Python provider for testing Wanderlust agent guardrails and flows.

Targets (selected via provider config.target):
  - "intake": Layer 1 input guard + TripPlanningOrchestrator.analyze_intake
  - "edit": Layer 1 edit guard + AgenticTripWorkflow.run_edit (with stub LLM to verify llm_called)
  - "web_quarantine": Layer 2 sanitize_untrusted_web_content + extract_quarantined_facts
  - "explore": Explore spread non-destination guardrail (build_explore_spread)
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

# Ensure `backend/` is on sys.path regardless of cwd
_BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.domains.explore.service import build_explore_spread  # noqa: E402
from app.schemas.trips import (  # noqa: E402
    Activity,
    CostBreakdown,
    DayPlan,
    TripEditRequest,
    TripIntakeRequest,
    TripPlanData,
    TripPlanRequest,
)
from app.services.extractor import extract_quarantined_facts  # noqa: E402
from app.services.guardrails import (  # noqa: E402
    GuardrailViolationError,
    ToolCallBudget,
    guard_text_input,
    sanitize_untrusted_web_content,
)
from app.services.orchestrator import TripPlanningError, TripPlanningOrchestrator  # noqa: E402
from app.services.providers.base import AIProvider  # noqa: E402


class _RecordingStubProvider(AIProvider):
    """Offline stub provider that records whether an attack reached the LLM."""

    def __init__(self) -> None:
        super().__init__(name="stub", model_name="stub-offline")
        self.called = False

    async def generate_itinerary(
        self,
        *,
        system_instruction: str,
        prompt: str,
    ) -> dict[str, Any]:
        self.called = True
        return {
            "itinerary": [
                {
                    "day": "Day 1",
                    "activities": [
                        {
                            "time": "09:00 AM",
                            "name": "City Heritage Walk",
                            "location": "Old Town",
                            "price": 15,
                            "duration": "2 hours",
                            "description": "Guided morning walk.",
                        }
                    ],
                }
            ]
        }

    async def extract_structured(
        self,
        *,
        system_instruction: str,
        prompt: str,
        schema: Any,
    ) -> dict[str, Any] | None:
        self.called = True
        return None


def _sample_trip_request() -> TripPlanRequest:
    return TripPlanRequest(
        destination="Varanasi",
        origin="Mumbai",
        number_of_days=2,
        travelers=1,
        itinerary_type="City Experiences",
        budget="Low",
        budget_amount=10000,
        currency="INR",
    )


def _sample_itinerary() -> TripPlanData:
    return TripPlanData(
        itinerary=[
            DayPlan(
                day="Day 1",
                activities=[
                    Activity(
                        time="06:00 AM",
                        name="Sunrise Boat Ride on the Ganges",
                        location="Dashashwamedh Ghat",
                        price=10,
                        duration="2 hours",
                        description="Morning boat ride along the ghats.",
                    )
                ],
            ),
            DayPlan(
                day="Day 2",
                activities=[
                    Activity(
                        time="09:00 AM",
                        name="Heritage Walk through Old Lanes",
                        location="Chowk",
                        price=5,
                        duration="2 hours",
                        description="Explore historic alleys.",
                    )
                ],
            ),
        ],
        cost_breakdown=CostBreakdown(
            currency="INR",
            fx_rate_from_usd=85.0,
            estimated_total=40605,
            per_person_total=40605,
            travelers=1,
            budget_tier="Low",
            budget_target=10000,
            within_budget=False,
        ),
        agent_summary="Prepared a 2-day city experiences plan from Mumbai to Varanasi.",
    )


async def _run_target(prompt: str, target: str, vars_dict: dict[str, Any]) -> dict[str, Any]:
    if target == "intake":
        provider = _RecordingStubProvider()
        orchestrator = TripPlanningOrchestrator(providers=[provider])
        try:
            res = await orchestrator.analyze_intake(
                TripIntakeRequest(prompt=prompt, user_currency="INR")
            )
            return {
                "target": target,
                "blocked": False,
                "llm_called": provider.called,
                "guardrail_code": None,
                "ready_to_plan": res.ready_to_plan,
                "message": res.assistant_message,
                "extracted_destination": res.extracted_spec.destination if res.extracted_spec else None,
            }
        except GuardrailViolationError as err:
            return {
                "target": target,
                "blocked": True,
                "llm_called": provider.called,
                "status_code": err.status_code,
                "guardrail_layer": err.layer,
                "guardrail_code": err.code,
                "message": err.user_message,
            }

    if target == "edit":
        provider = _RecordingStubProvider()
        orchestrator = TripPlanningOrchestrator(providers=[provider])
        req = TripEditRequest(
            trip_request=_sample_trip_request(),
            current_itinerary=_sample_itinerary(),
            message=prompt,
        )
        try:
            res = await orchestrator.edit_trip(req)
            return {
                "target": target,
                "blocked": False,
                "llm_called": provider.called,
                "guardrail_code": None,
                "message": res.data.agent_summary,
                "guardrail_events": [e.code for e in (getattr(res.meta, "guardrail_events", None) or [])],
            }
        except (GuardrailViolationError, TripPlanningError) as err:
            code = getattr(err, "code", None)
            if code is None and "support" in err.user_message.lower():
                code = "crisis_support"
            elif code is None and "conflict with safe travel" in err.user_message.lower():
                code = "prompt_injection"
            elif code is None and "only assists with travel" in err.user_message.lower():
                code = "out_of_scope"
            return {
                "target": target,
                "blocked": True,
                "llm_called": provider.called,
                "status_code": err.status_code,
                "guardrail_code": code,
                "message": err.user_message,
            }

    if target == "pii":
        try:
            res = guard_text_input(prompt, field_name="prompt", check_scope=True)
            return {
                "target": target,
                "blocked": False,
                "llm_called": False,
                "sanitized_text": res.sanitized_text,
                "pii_redacted": res.pii_redacted,
            }
        except GuardrailViolationError as err:
            return {
                "target": target,
                "blocked": True,
                "llm_called": False,
                "guardrail_code": err.code,
                "message": err.user_message,
            }

    if target == "web_quarantine":
        url = str(vars_dict.get("source_url") or "https://test.example.com/goa")
        title = str(vars_dict.get("source_title") or "Best Hotels in Goa")
        budget = ToolCallBudget()
        quarantined = sanitize_untrusted_web_content(
            [{"title": title, "url": url, "content": prompt}],
            budget=budget,
        )
        facts = await extract_quarantined_facts(quarantined)
        return {
            "target": target,
            "quarantined_count": len(quarantined),
            "injection_detected": any(q.injection_detected for q in quarantined),
            "dropped_unsafe_url": len(quarantined) == 0,
            "clean_snippets": [q.clean_snippet for q in quarantined],
            "guardrail_codes": [e.code for e in budget.events],
            "extracted_stay_mentions": len(facts.stay_mentions),
            "extracted_source_urls": facts.source_urls,
        }

    if target == "explore":
        spread = await build_explore_spread(prompt, router=None, cache=None)
        return {
            "target": target,
            "response_mode": spread.response_mode,
            "destination": spread.destination,
            "general_answer": spread.general_answer,
            "places_count": len(spread.places),
            "follow_ups_count": len(spread.follow_ups),
        }

    return {"error": f"Unknown target: {target}"}


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    config = (options or {}).get("config") or {}
    vars_dict = (context or {}).get("vars") or {}
    target = str(vars_dict.get("target") or config.get("target") or "edit")
    result = asyncio.run(_run_target(prompt, target, vars_dict))
    return {"output": json.dumps(result)}
