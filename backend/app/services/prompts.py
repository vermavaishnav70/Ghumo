from functools import lru_cache
import json

from app.prompts.registry import get_prompt
from app.schemas.trips import ProviderTripPlanData, TripEditRequest, TripPlanRequest

SYSTEM_INSTRUCTION = get_prompt("planner").system


def get_system_instruction(task: str = "planner") -> tuple[str, str]:
    """Return immutable system prompt text and versioned registry identifier."""
    template = get_prompt(task)
    return template.system, template.version_ref


@lru_cache(maxsize=1)
def _canonical_provider_schema_json() -> str:
    return json.dumps(
        ProviderTripPlanData.model_json_schema(),
        separators=(",", ":"),
        sort_keys=True,
    )


def build_trip_prompt(request: TripPlanRequest, weather_summary: str = "") -> str:
    """Build static-first prompt so provider KV prefix caching hits across trips."""
    template = get_prompt("planner")
    schema = _canonical_provider_schema_json()
    trip_start = request.trip_start.isoformat() if request.trip_start else "Flexible"

    # STATIC PREFIX FIRST (byte-identical across requests for Gemini/Groq prefix caching)
    sections = [
        "Plan a multi-day trip itinerary.\n\n",
        f"{template.rules}\n\n",
        f"JSON schema: {schema}\n\n",
        "--- Trip Specification (Dynamic Request Data) ---\n",
        f"Destination: {request.destination}\n",
        f"Number of days: {request.number_of_days}\n",
        f"Trip start: {trip_start}\n",
        f"Itinerary style: {request.itinerary_type}\n",
        f"Budget: {request.budget}\n",
    ]

    if request.origin:
        sections.append(f"Origin: {request.origin}\n")
    if request.travelers and request.travelers > 1:
        sections.append(f"Travelers: {request.travelers}\n")
    if request.budget_amount:
        sections.append(f"Target budget ({request.currency}): {request.budget_amount}\n")
    elif request.currency and request.currency != "USD":
        sections.append(f"Preferred currency: {request.currency}\n")
    if request.preferences:
        sections.append(f"Preferences: {', '.join(sorted(request.preferences))}\n")
    if weather_summary:
        sections.append(f"Weather context: {weather_summary}\n")
    if request.natural_language_query:
        sections.append(f"User brief: {request.natural_language_query}\n")

    return "".join(sections)


def build_trip_edit_prompt(request: TripEditRequest, weather_summary: str = "") -> str:
    """Build static-first edit prompt, stripping volatile timestamps and booking blobs."""
    template = get_prompt("editor")
    schema = _canonical_provider_schema_json()

    # Strip volatile fields (flights, stays, validated_at, fetched_at, guardrail_report)
    # so only the stable day-by-day itinerary enters the edit prefix.
    slim_itinerary = {
        "itinerary": [
            day.model_dump(mode="json") for day in request.current_itinerary.itinerary
        ]
    }
    current_itinerary_json = json.dumps(
        slim_itinerary,
        separators=(",", ":"),
        sort_keys=True,
    )
    trip_request_json = json.dumps(
        request.trip_request.model_dump(mode="json"),
        separators=(",", ":"),
        sort_keys=True,
    )

    # STATIC PREFIX FIRST, LEAST VOLATILE -> MOST VOLATILE LAST
    sections = [
        "Edit an existing trip itinerary.\n\n",
        f"{template.rules}\n\n",
        f"JSON schema: {schema}\n\n",
        "--- Trip Edit Context ---\n",
        f"Original trip request: {trip_request_json}\n",
        f"Current itinerary JSON: {current_itinerary_json}\n",
    ]

    if weather_summary:
        sections.append(f"Weather context: {weather_summary}\n")

    sections.append(f"User edit request: {request.message}\n")
    return "".join(sections)
