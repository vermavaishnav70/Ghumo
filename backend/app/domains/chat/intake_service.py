from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.core.logging import get_logger, log_event
from app.schemas.trips import (
    ClarificationQuestion,
    ExtractedTripSpec,
    TripIntakeData,
    TripIntakeRequest,
    TripPlanRequest,
)
from app.services.external_tools import resolve_trip_currency
from app.services.providers.router import ModelRouter
from app.services.travel_tools import (
    parse_budget_answer,
    parse_transport_mode,
    parse_trip_intake,
)

logger = get_logger("wanderlust.chat.intake")

INTAKE_SYSTEM_INSTRUCTION = (
    "You are Ghumo, an editorial AI travel planner. Extract structured trip parameters "
    "from the user's message and prior spec. Recognize ANY global city, region, or country "
    "(not just major capitals). Do not invent facts the user did not state (leave missing "
    "fields null). Capture transport_mode ('flight', 'train', 'bus', 'car', or 'any') "
    "whenever the traveler mentions how they want to travel (e.g., train, road trip, bus, flight). "
    "If any essential field among destination, origin (departure city), number_of_days (1-10), "
    "budget ('Low', 'Medium', or 'High'), or travelers (1-20) is still missing, write a warm "
    "1-2 sentence assistant_message and generate 1 to 3 DYNAMIC, context-aware follow_up_questions "
    "tailored specifically to this destination and trip style (never generic boilerplate). "
    "When 1-2 essential fields are missing and transport_mode is not yet known, include a "
    "'transport_mode' question with practical options (e.g., ['Train', 'Flight', 'Road trip', 'Flexible']), "
    "or a destination-tailored preference question ('pace', 'stay_style', or 'interests') up to 3 questions total. "
    "IMPORTANT: for 'number_of_days' and 'travelers', options MUST be exact single integers as strings "
    "like [\"1\", \"2\", \"3\", \"4\"] — NEVER ranges or symbols like \"3-4\" or \"5+\"."
)


def _extract_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    match = re.search(r"\d+", str(value or ""))
    return int(match.group(0)) if match else None


class _LLMQuestion(BaseModel):
    field: Literal[
        "destination",
        "origin",
        "number_of_days",
        "budget",
        "travelers",
        "transport_mode",
        "trip_start",
        "itinerary_type",
        "pace",
        "stay_style",
        "interests",
    ]
    question: str = Field(min_length=4, max_length=220)
    placeholder: str = Field(default="", max_length=100)
    options: list[str] = Field(default_factory=list, max_length=6)


class _LLMIntakeOutput(BaseModel):
    destination: str | None = Field(default=None, max_length=100)
    origin: str | None = Field(default=None, max_length=100)
    number_of_days: int | None = Field(default=None, ge=1, le=10)
    trip_start: str | None = Field(default=None, max_length=32)
    travelers: int | None = Field(default=None, ge=1, le=20)
    itinerary_type: str | None = Field(default=None, max_length=80)
    budget: Literal["Low", "Medium", "High"] | None = None
    budget_amount: int | None = Field(default=None, ge=50, le=500000)
    transport_mode: Literal["flight", "train", "bus", "car", "any"] | None = None
    preferences: list[str] = Field(default_factory=list, max_length=8)
    assistant_message: str = Field(min_length=4, max_length=500)
    follow_up_questions: list[_LLMQuestion] = Field(default_factory=list, max_length=5)


def _deduplicated_providers(router: ModelRouter | None):
    if router is None:
        return []
    seen: set[tuple[str, str]] = set()
    ordered = []
    for tier in ("fast", "standard"):
        for provider in router.get_chain(tier):
            key = (provider.name, provider.model_name)
            if key not in seen:
                seen.add(key)
                ordered.append(provider)
    return ordered


def _default_question_for_field(field: str, destination: str | None) -> ClarificationQuestion:
    if field == "destination":
        return ClarificationQuestion(
            field="destination",
            question="Where would you like to go?",
            placeholder="e.g., Kyoto, Lisbon, Manali",
            options=["Kyoto", "Lisbon", "Goa", "Istanbul"],
        )
    if field == "origin":
        return ClarificationQuestion(
            field="origin",
            question="Which city are you departing from?",
            placeholder="e.g., Mumbai, New Delhi, London",
            options=["Mumbai", "New Delhi", "Bengaluru", "London"],
        )
    if field == "number_of_days":
        return ClarificationQuestion(
            field="number_of_days",
            question=f"How many days for {destination or 'this trip'}?",
            placeholder="e.g., 4",
            options=["3", "4", "5", "7"],
        )
    if field == "budget":
        return ClarificationQuestion(
            field="budget",
            question="What budget tier fits best?",
            placeholder="Low, Medium, or High",
            options=["Low", "Medium", "High"],
        )
    if field == "transport_mode":
        return ClarificationQuestion(
            field="transport_mode",
            question=f"How would you prefer to get to {destination or 'your destination'}?",
            placeholder="Train, Flight, Road trip, or Flexible",
            options=["Train", "Flight", "Road trip", "Flexible"],
        )
    return ClarificationQuestion(
        field="travelers",
        question="How many travelers are going?",
        placeholder="e.g., 2",
        options=["1", "2", "3", "4"],
    )


async def analyze_trip_intake_with_llm(
    sanitized_payload: TripIntakeRequest,
    *,
    router: ModelRouter | None = None,
) -> TripIntakeData:
    """Use live Gemini/Groq structured extraction for Chat intake, with deterministic fallback."""
    baseline = parse_trip_intake(sanitized_payload)
    providers = _deduplicated_providers(router)
    if not providers:
        return baseline

    current_spec_json = (
        baseline.extracted_spec.model_dump(mode="json")
        if baseline.extracted_spec
        else {}
    )
    prompt = (
        f"Latest traveler message: {sanitized_payload.prompt}\n"
        f"Explicit follow-up answers: {sanitized_payload.answers or {}}\n"
        f"Merged spec so far: {current_spec_json}\n"
        "Extract any additional trip fields stated in the traveler message, keep already-known "
        "fields intact unless explicitly changed, and return concise clarification questions "
        "only for missing essential fields (destination, origin, number_of_days, budget, travelers)."
    )

    llm_parsed: _LLMIntakeOutput | None = None
    for provider in providers:
        try:
            raw = await provider.extract_structured(
                system_instruction=INTAKE_SYSTEM_INSTRUCTION,
                prompt=prompt,
                schema=_LLMIntakeOutput,
            )
            if isinstance(raw, dict):
                llm_parsed = _LLMIntakeOutput.model_validate(raw)
                break
        except Exception as error:  # noqa: BLE001
            log_event(
                logger,
                "warning",
                "chat_intake_llm_failed",
                provider=provider.name,
                model=provider.model_name,
                detail=str(error)[:240],
            )

    if llm_parsed is None:
        return baseline

    # Merge explicit user answers + baseline + LLM extraction cleanly
    merged = baseline.extracted_spec.model_copy(deep=True)
    if not merged.destination and llm_parsed.destination:
        merged.destination = llm_parsed.destination.strip()[:100]
    if not merged.origin and llm_parsed.origin:
        merged.origin = llm_parsed.origin.strip()[:100]
    if not merged.number_of_days and llm_parsed.number_of_days:
        merged.number_of_days = max(1, min(int(llm_parsed.number_of_days), 10))
    if not merged.travelers and llm_parsed.travelers:
        merged.travelers = max(1, min(int(llm_parsed.travelers), 20))
    if not merged.budget and llm_parsed.budget:
        merged.budget = llm_parsed.budget
    if not merged.budget_amount and llm_parsed.budget_amount:
        merged.budget_amount = llm_parsed.budget_amount
    if not merged.transport_mode and llm_parsed.transport_mode:
        merged.transport_mode = llm_parsed.transport_mode
    if not merged.itinerary_type and llm_parsed.itinerary_type:
        merged.itinerary_type = llm_parsed.itinerary_type.strip()[:80]
    if not merged.trip_start and llm_parsed.trip_start:
        try:
            merged.trip_start = date.fromisoformat(llm_parsed.trip_start.strip()[:10])
        except ValueError:
            pass
    if llm_parsed.preferences:
        combined_prefs = list(merged.preferences or [])
        for pref in llm_parsed.preferences:
            clean_p = pref.strip()
            if clean_p and clean_p not in combined_prefs:
                combined_prefs.append(clean_p)
        merged.preferences = combined_prefs[:10]

    # Re-apply explicit answers so direct button clicks always win
    answers = sanitized_payload.answers or {}
    if answers.get("destination"):
        merged.destination = str(answers["destination"]).strip()
    if answers.get("origin"):
        merged.origin = str(answers["origin"]).strip()
    if answers.get("number_of_days"):
        parsed_days = _extract_int(answers["number_of_days"])
        if parsed_days:
            merged.number_of_days = max(1, min(parsed_days, 10))
    if answers.get("travelers"):
        parsed_trav = _extract_int(answers["travelers"])
        if parsed_trav:
            merged.travelers = max(1, min(parsed_trav, 20))
    if answers.get("budget") is not None:
        parsed_tier, parsed_amount = parse_budget_answer(answers["budget"])
        if parsed_tier:
            merged.budget = parsed_tier
        if parsed_amount is not None:
            merged.budget_amount = parsed_amount
    if answers.get("transport_mode") is not None:
        parsed_mode = parse_transport_mode(answers["transport_mode"])
        if parsed_mode:
            merged.transport_mode = parsed_mode
    for dyn_key in ("pace", "stay_style", "interests", "vibe"):
        dyn_val = answers.get(dyn_key)
        if dyn_val and str(dyn_val).strip():
            clean_dyn = str(dyn_val).strip()[:80]
            if clean_dyn not in merged.preferences:
                merged.preferences = (list(merged.preferences or []) + [clean_dyn])[:10]

    missing: list[str] = []
    if not merged.destination:
        missing.append("destination")
    if not merged.origin:
        missing.append("origin")
    if not merged.number_of_days:
        missing.append("number_of_days")
    if not merged.budget:
        missing.append("budget")
    if not merged.travelers:
        missing.append("travelers")

    if not missing:
        dest = merged.destination or "Kyoto"
        trip_request = TripPlanRequest(
            destination=dest,
            origin=merged.origin,
            number_of_days=merged.number_of_days or 4,
            trip_start=merged.trip_start,
            travelers=merged.travelers or 2,
            itinerary_type=merged.itinerary_type or "City Experiences",
            budget=merged.budget or "Medium",
            budget_amount=merged.budget_amount,
            currency=resolve_trip_currency(
                origin=merged.origin,
                destination=dest,
                user_currency=sanitized_payload.user_currency,
                prompt=sanitized_payload.prompt,
            ),
            transport_mode=merged.transport_mode or "any",
            preferences=merged.preferences[:10],
            natural_language_query=sanitized_payload.prompt,
        )
        return TripIntakeData(
            ready_to_plan=True,
            assistant_message=(
                llm_parsed.assistant_message.strip()
                or f"Got it — planning your {trip_request.number_of_days}-day trip to {trip_request.destination}."
            ),
            extracted_spec=merged,
            missing_fields=[],
            follow_up_questions=[],
            trip_request=trip_request,
        )

    llm_q_map = {q.field: q for q in llm_parsed.follow_up_questions}
    questions: list[ClarificationQuestion] = []
    # Prioritize up to 3 focused questions per turn (essential missing fields first, plus dynamic transport/preference if room)
    for field in missing[:3]:
        if field in llm_q_map:
            lq = llm_q_map[field]
            questions.append(
                ClarificationQuestion(
                    field=field,
                    question=lq.question.strip(),
                    placeholder=lq.placeholder.strip(),
                    options=[opt.strip() for opt in lq.options if opt.strip()][:6]
                    or _default_question_for_field(field, merged.destination).options,
                )
            )
        else:
            questions.append(_default_question_for_field(field, merged.destination))

    # Add up to 1 dynamic transport_mode or context-aware preference question if under the 3-question cap
    if len(questions) < 3:
        dynamic_candidates = [
            q
            for q in llm_parsed.follow_up_questions
            if q.field not in {item.field for item in questions}
            and (q.field != "transport_mode" or not merged.transport_mode)
            and q.field in {"transport_mode", "pace", "stay_style", "interests"}
        ]
        if dynamic_candidates:
            dq = dynamic_candidates[0]
            questions.append(
                ClarificationQuestion(
                    field=dq.field,
                    question=dq.question.strip(),
                    placeholder=dq.placeholder.strip(),
                    options=[opt.strip() for opt in dq.options if opt.strip()][:6]
                    or (
                        _default_question_for_field("transport_mode", merged.destination).options
                        if dq.field == "transport_mode"
                        else []
                    ),
                )
            )
        elif not merged.transport_mode and len(questions) < 3:
            questions.append(_default_question_for_field("transport_mode", merged.destination))

    questions = questions[:3]

    return TripIntakeData(
        ready_to_plan=False,
        assistant_message=llm_parsed.assistant_message.strip(),
        extracted_spec=merged,
        missing_fields=missing,
        follow_up_questions=questions,
        trip_request=None,
    )
