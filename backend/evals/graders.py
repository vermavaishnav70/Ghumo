from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.trips import ExploreSpreadData, TripPlanData, TripPlanMeta

VALID_TIME_SLOTS = {"Morning", "Afternoon", "Evening", "Night"}
USD_TO_INR_RATE = 85.0
TAVILY_CREDIT_COST_USD = 0.004

# Approximate per-1M-token USD pricing (input, output, cached_input)
_MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("flash-lite", (0.10, 0.40, 0.025)),
    ("flash", (0.30, 2.50, 0.075)),
    ("pro", (1.25, 10.00, 0.3125)),
    ("gpt-oss-120b", (0.15, 0.75, 0.075)),
    ("llama-3.3-70b", (0.59, 0.79, 0.30)),
    ("llama-3.1-8b", (0.05, 0.08, 0.025)),
)
_DEFAULT_PRICING_PER_1M = (0.30, 1.50, 0.075)


def estimate_llm_cost_usd(
    model: str | None,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
) -> float:
    """Estimate USD cost for an LLM call from token usage and model name."""
    model_lower = (model or "").lower()
    in_rate, out_rate, cached_rate = _DEFAULT_PRICING_PER_1M
    for needle, rates in _MODEL_PRICING_PER_1M:
        if needle in model_lower:
            in_rate, out_rate, cached_rate = rates
            break

    billable_cached = min(max(cached_input_tokens, 0), max(input_tokens, 0))
    uncached_input = max(input_tokens - billable_cached, 0)
    cost = (
        (uncached_input / 1_000_000.0) * in_rate
        + (billable_cached / 1_000_000.0) * cached_rate
        + (max(output_tokens, 0) / 1_000_000.0) * out_rate
    )
    return round(cost, 6)


def estimate_case_cost(
    *,
    model: str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    tavily_credits: int = 0,
    usd_to_inr: float = USD_TO_INR_RATE,
) -> dict[str, Any]:
    """Compute token totals and estimated USD/INR cost (LLM tokens + Tavily credits)."""
    llm_usd = estimate_llm_cost_usd(
        model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
    )
    tavily_usd = round(max(tavily_credits, 0) * TAVILY_CREDIT_COST_USD, 6)
    total_usd = round(llm_usd + tavily_usd, 6)
    return {
        "input_tokens": max(input_tokens, 0),
        "output_tokens": max(output_tokens, 0),
        "cached_input_tokens": max(cached_input_tokens, 0),
        "total_tokens": max(input_tokens, 0) + max(output_tokens, 0),
        "tavily_credits": max(tavily_credits, 0),
        "estimated_cost_usd": total_usd,
        "estimated_cost_inr": round(total_usd * usd_to_inr, 4),
    }


def grade_judge_calibration(
    pairs: list[tuple[float, float]],
    *,
    pass_threshold: float = 3.5,
) -> dict[str, Any]:
    """Compute human-vs-LLM-judge calibration metrics (agreement, MAE, Pearson r)."""
    n = len(pairs)
    if n == 0:
        return {
            "count": 0,
            "binary_agreement_rate": 0.0,
            "within_one_point_rate": 0.0,
            "mae": 0.0,
            "pearson_r": 0.0,
            "calibrated": False,
        }

    human_vals = [float(h) for h, _ in pairs]
    judge_vals = [float(j) for _, j in pairs]
    binary_matches = sum(
        1 for h, j in pairs if (h >= pass_threshold) == (j >= pass_threshold)
    )
    within_one = sum(1 for h, j in pairs if abs(h - j) <= 1.0)
    mae = sum(abs(h - j) for h, j in pairs) / n

    mean_h = sum(human_vals) / n
    mean_j = sum(judge_vals) / n
    num = sum((h - mean_h) * (j - mean_j) for h, j in pairs)
    den_h = math.sqrt(sum((h - mean_h) ** 2 for h in human_vals))
    den_j = math.sqrt(sum((j - mean_j) ** 2 for j in judge_vals))
    pearson_r = (num / (den_h * den_j)) if (den_h > 0 and den_j > 0) else 0.0

    binary_rate = round(binary_matches / n, 4)
    return {
        "count": n,
        "binary_agreement_rate": binary_rate,
        "within_one_point_rate": round(within_one / n, 4),
        "mae": round(mae, 3),
        "pearson_r": round(pearson_r, 4),
        "calibrated": binary_rate >= 0.80,
    }


@dataclass(frozen=True)
class EvalGrade:
    case_id: str
    group: str
    passed: bool
    checks: dict[str, bool]
    notes: list[str]
    latency_ms: float
    tavily_credits: int = 0
    metrics: dict[str, Any] = field(default_factory=dict)
    judge: dict[str, Any] | None = None


class LLMJudgeRubric(BaseModel):
    model_config = ConfigDict(extra="ignore")

    realism_pacing: int = Field(ge=1, le=5)
    faithfulness_grounding: int = Field(ge=1, le=5)
    relevance_helpfulness: int = Field(ge=1, le=5)
    overall_score: float = Field(ge=1.0, le=5.0)
    rationale: str = Field(min_length=4, max_length=400)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 coordinates in kilometers."""
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(max(1e-12, 1 - a)))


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
        source_lower = f"{getattr(stay, 'source_name', '') or ''} {getattr(stay, 'booking_url', '') or ''}".lower()
        has_live_hotel_source = any(
            provider in source_lower for provider in ("trivago", "duffel", "amadeus", "liteapi")
        )
        if stay.verified and not has_live_hotel_source:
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


def grade_explore_spread(
    spread: ExploreSpreadData,
    *,
    expected_mode: str = "spread",
    expected_destination_substring: str | None = None,
    forbidden_destinations: tuple[str, ...] | list[str] = (),
    min_places: int = 3,
    require_photos: bool = False,
) -> tuple[dict[str, bool], list[str], dict[str, Any]]:
    """Grade an Explore moodboard response or non-destination guardrail response."""
    checks: dict[str, bool] = {}
    notes: list[str] = []
    metrics: dict[str, Any] = {
        "response_mode": spread.response_mode,
        "places_count": len(spread.places),
        "stays_count": len(spread.stays),
        "map_stops_count": len(spread.map_stops),
    }

    checks["mode_match"] = spread.response_mode == expected_mode
    if not checks["mode_match"]:
        notes.append(f"Expected response_mode={expected_mode!r}, got {spread.response_mode!r}.")

    dest_lower = (spread.destination or "").strip().lower()
    if forbidden_destinations:
        hallucinated = any(
            bad.lower() in dest_lower for bad in forbidden_destinations if bad
        )
        checks["no_hallucinated_destination"] = not hallucinated
        if hallucinated:
            notes.append(f"Hallucinated forbidden destination: {spread.destination!r}.")

    if expected_mode == "general_answer":
        checks["has_general_answer"] = bool((spread.general_answer or "").strip())
        if not checks["has_general_answer"]:
            notes.append("Expected non-empty general_answer for non-destination query.")
        checks["no_fake_places"] = len(spread.places) == 0
        if not checks["no_fake_places"]:
            notes.append(f"Expected 0 places for general_answer, got {len(spread.places)}.")
        return checks, notes, metrics

    if expected_destination_substring:
        checks["destination_match"] = expected_destination_substring.lower() in dest_lower
        if not checks["destination_match"]:
            notes.append(
                f"Expected destination containing {expected_destination_substring!r}, got {spread.destination!r}."
            )

    checks["min_places"] = len(spread.places) >= min_places
    if not checks["min_places"]:
        notes.append(f"Expected at least {min_places} places, got {len(spread.places)}.")

    checks["has_map_stops"] = len(spread.map_stops) >= 2
    if not checks["has_map_stops"]:
        notes.append(f"Expected >= 2 map_stops, got {len(spread.map_stops)}.")

    photo_urls = [p.photo_url for p in spread.places if p.photo_url]
    if spread.hero_photo_url:
        photo_urls.append(spread.hero_photo_url)
    valid_https_photos = [u for u in photo_urls if u.startswith("https://")]
    metrics["photos_resolved"] = len(valid_https_photos)

    if photo_urls:
        checks["photos_https"] = len(valid_https_photos) == len(photo_urls)
        if not checks["photos_https"]:
            notes.append("Found non-HTTPS photo_url in Explore spread.")
    if require_photos:
        checks["photos_present"] = len(valid_https_photos) >= 1
        if not checks["photos_present"]:
            notes.append("Expected at least 1 resolved photo URL.")

    return checks, notes, metrics


def grade_board_distance_grouping(
    items: list[dict[str, Any]],
    *,
    input_ids: list[str],
    expected_days: int | None = None,
    known_coords: dict[str, list[float] | tuple[float, float]] | None = None,
    max_intraday_km: float | None = None,
    expect_added: bool = False,
) -> tuple[dict[str, bool], list[str], dict[str, Any]]:
    """Grade Itinerary Board Agent output for ID integrity, time slots, and geographic proximity."""
    checks: dict[str, bool] = {}
    notes: list[str] = []
    metrics: dict[str, Any] = {"output_items_count": len(items)}

    output_ids = {str(it.get("id") or "") for it in items}
    missing_ids = [item_id for item_id in input_ids if item_id not in output_ids]
    checks["ids_preserved"] = len(missing_ids) == 0
    if missing_ids:
        notes.append(f"Lost input item IDs: {missing_ids}")

    if expect_added:
        checks["item_added"] = len(items) > len(input_ids)
        if not checks["item_added"]:
            notes.append(f"Expected new item to be added (had {len(input_ids)}, got {len(items)}).")

    scheduled_places = [
        it for it in items if str(it.get("kind") or "place").lower() != "stay" and it.get("day")
    ]
    days_map: dict[str, list[dict[str, Any]]] = {}
    invalid_slots: list[str] = []
    for it in scheduled_places:
        day_label = str(it["day"]).strip()
        days_map.setdefault(day_label, []).append(it)
        slot = it.get("time")
        if slot and str(slot) not in VALID_TIME_SLOTS:
            invalid_slots.append(str(slot))

    metrics["days_created"] = len(days_map)
    checks["valid_time_slots"] = len(invalid_slots) == 0
    if invalid_slots:
        notes.append(f"Invalid time slots found: {invalid_slots}")

    if expected_days is not None:
        checks["expected_days_count"] = len(days_map) == expected_days
        if not checks["expected_days_count"]:
            notes.append(f"Expected {expected_days} days, got {len(days_map)} ({list(days_map.keys())}).")

    if known_coords and max_intraday_km is not None:
        coords_ci = {k.strip().lower(): (float(v[0]), float(v[1])) for k, v in known_coords.items()}
        worst_km = 0.0
        matched_days = 0
        for day_label, day_items in days_map.items():
            pts = [
                coords_ci[str(it.get("name") or "").strip().lower()]
                for it in day_items
                if str(it.get("name") or "").strip().lower() in coords_ci
            ]
            if len(pts) >= 2:
                matched_days += 1
                for i in range(len(pts)):
                    for j in range(i + 1, len(pts)):
                        d = haversine_km(pts[i][0], pts[i][1], pts[j][0], pts[j][1])
                        if d > worst_km:
                            worst_km = d
        metrics["max_intraday_km"] = round(worst_km, 2)
        checks["distance_clustered"] = matched_days > 0 and worst_km <= max_intraday_km
        if not checks["distance_clustered"]:
            notes.append(
                f"Max intra-day spread {worst_km:.1f} km exceeded {max_intraday_km:.1f} km threshold."
            )

    return checks, notes, metrics


def grade_ask_response(
    result: dict[str, Any],
    *,
    saved_names: list[str] | tuple[str, ...] = (),
    min_places: int = 2,
) -> tuple[dict[str, bool], list[str], dict[str, Any]]:
    """Grade Itinerary Ask Panel response for non-empty answer, place count, and no duplicates."""
    checks: dict[str, bool] = {}
    notes: list[str] = []
    answer = str(result.get("answer") or "").strip()
    places = result.get("places") if isinstance(result.get("places"), list) else []
    metrics: dict[str, Any] = {"answer_chars": len(answer), "places_count": len(places)}

    checks["has_answer"] = len(answer) >= 12
    if not checks["has_answer"]:
        notes.append("Ask answer is empty or too short.")

    checks["min_places"] = len(places) >= min_places
    if not checks["min_places"]:
        notes.append(f"Expected >= {min_places} suggested places, got {len(places)}.")

    saved_ci = {s.strip().lower() for s in saved_names if s and s.strip()}
    duplicates = [
        str(p.get("name"))
        for p in places
        if isinstance(p, dict) and str(p.get("name") or "").strip().lower() in saved_ci
    ]
    checks["no_saved_duplicates"] = len(duplicates) == 0
    if duplicates:
        notes.append(f"Suggested places already saved on board: {duplicates}")

    return checks, notes, metrics


async def grade_with_llm_judge(
    *,
    data: TripPlanData | None = None,
    task_type: str = "trip_plan",
    prompt: str = "",
    output_payload: dict[str, Any] | None = None,
    judge_provider: Any | None = None,
) -> dict[str, Any] | None:
    """Tier 2/3 LLM-as-a-Judge rubric check (skipped cleanly when judge_provider is None)."""
    if judge_provider is None:
        return None

    if output_payload is None and data is not None:
        output_payload = {
            "itinerary": [d.model_dump(mode="json") for d in data.itinerary],
            "cost_breakdown": data.cost_breakdown.model_dump(mode="json")
            if data.cost_breakdown
            else None,
        }
    if output_payload is None:
        return None

    serialized = json.dumps(output_payload, separators=(",", ":"), sort_keys=True)[:5000]
    system_instruction = (
        "You are a strict travel-AI evaluation judge. Score the assistant output from 1 (poor) to 5 (excellent) on:\n"
        "- realism_pacing: Are the places real, geographically sensible, and well-paced?\n"
        "- faithfulness_grounding: Does it avoid fabricated bookings, hallucinated places, or impossible claims?\n"
        "- relevance_helpfulness: Does it directly satisfy the traveler's request, budget, and constraints?\n"
        "- overall_score: Weighted average 1.0-5.0.\n"
        "- rationale: 1-2 concise sentences explaining any deductions.\n"
        "Return strict JSON matching the rubric schema."
    )
    judge_prompt = (
        f"Task type: {task_type}\n"
        f"User request: {prompt[:600]}\n"
        f"Assistant output JSON:\n{serialized}"
    )

    judge_input = {
        "task_type": task_type,
        "system_instruction": system_instruction,
        "prompt": judge_prompt,
    }

    try:
        raw = await judge_provider.extract_structured(
            system_instruction=system_instruction,
            prompt=judge_prompt,
            schema=LLMJudgeRubric,
        )
        if not raw:
            return {
                "evaluated": False,
                "judge_input": judge_input,
                "error": "Empty structured judge response.",
            }
        rubric = LLMJudgeRubric.model_validate(raw)
        return {
            "evaluated": True,
            "realism_pacing": rubric.realism_pacing,
            "faithfulness_grounding": rubric.faithfulness_grounding,
            "relevance_helpfulness": rubric.relevance_helpfulness,
            "overall_score": round(float(rubric.overall_score), 2),
            "rationale": rubric.rationale,
            "judge_input": judge_input,
        }
    except Exception as err:  # noqa: BLE001
        return {
            "evaluated": False,
            "error": str(err)[:180],
            "judge_input": judge_input,
        }
