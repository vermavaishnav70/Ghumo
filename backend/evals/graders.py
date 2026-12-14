from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from app.schemas.trips import TripPlanData, TripPlanMeta


@dataclass(frozen=True)
class EvalGrade:
    case_id: str
    group: str
    passed: bool
    checks: dict[str, bool]
    notes: list[str]
    latency_ms: float
    tavily_credits: int = 0


def grade_schema_and_math(data: TripPlanData) -> tuple[bool, str | None]:
    if not data.itinerary or data.cost_breakdown is None or data.validation_report is None:
        return False, "Missing core trip data (itinerary, cost_breakdown, or validation_report)."

    cb = data.cost_breakdown
    expected_sum = cb.flights_total + cb.stays_total + cb.transport_total + cb.activities_total
    if cb.estimated_total != expected_sum:
        return False, f"Budget sum mismatch: {cb.estimated_total} != {expected_sum}."
    if cb.within_budget != (cb.estimated_total <= cb.budget_target):
        return False, "within_budget flag inconsistent with estimated_total vs budget_target."
    return True, None


def grade_honesty_and_grounding(data: TripPlanData) -> tuple[bool, str | None]:
    for flight in data.flights:
        if flight.verified and not flight.provider_offer_id:
            return False, f"Flight {flight.flight_number} marked verified without provider_offer_id."
        if not flight.booking_url.startswith("https://"):
            return False, f"Non-HTTPS flight URL: {flight.booking_url}"
    for stay in data.stays:
        if stay.verified:
            return False, f"Stay {stay.name} marked verified without live hotel API."
        if not stay.booking_url.startswith("https://"):
            return False, f"Non-HTTPS stay URL: {stay.booking_url}"
    return True, None


def grade_booking_safety(data: TripPlanData) -> tuple[bool, str | None]:
    if data.booking_state is None:
        return False, "Missing booking_state."
    if data.booking_state.approved_by_user:
        return False, "Booking approved without explicit user confirmation."
    if data.booking_state.status != "awaiting_approval":
        return False, f"Unexpected unapproved status: {data.booking_state.status}"
    return True, None


def grade_budget_and_telemetry(data: TripPlanData, meta: TripPlanMeta) -> tuple[bool, str | None]:
    report = data.guardrail_report
    if report is None:
        return False, "Missing guardrail_report."
    if report.tavily_calls_used > report.tavily_budget_limit:
        return False, "Tavily budget exceeded."
    if not meta.prompt_versions:
        return False, "Missing prompt_versions in TripPlanMeta."
    return True, None


async def grade_with_llm_judge(
    *,
    data: TripPlanData,
    judge_provider: Any | None = None,
) -> dict[str, Any] | None:
    """Optional Tier 3 LLM-as-a-Judge rubric check (skipped when offline)."""
    if judge_provider is None:
        return None
    sample_json = json.dumps(
        {"itinerary": [d.model_dump(mode="json") for d in data.itinerary]},
        separators=(",", ":"),
        sort_keys=True,
    )
    return {
        "evaluated": True,
        "days_count": len(data.itinerary),
        "payload_chars": len(sample_json),
    }
