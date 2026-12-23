import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, ValidationError
import re
from typing import Literal

from app.core.config import get_settings
from app.core.logging import get_logger, log_event
from app.prompts.registry import list_active_prompt_versions
from app.schemas.trips import (
    BookingAssistanceState,
    CostBreakdown,
    DayPlan,
    FlightOption,
    GuardrailEvent,
    GuardrailReport,
    PlannedTripResult,
    StayOption,
    TransportOption,
    TripBookingApprovalRequest,
    TripEditRequest,
    TripOptionSelectionRequest,
    TripPlanData,
    TripPlanMeta,
    TripPlanRequest,
    ValidationReport,
    WorkflowCheckpoint,
    normalize_provider_trip_plan,
)
from app.services.cache import TTLCache
from app.services.checkpointer import SqliteCheckpointSaver
from app.services.duffel_client import DuffelClient
from app.services.external_tools import get_fx_rate
from app.services.extractor import ExtractedWebFacts, extract_quarantined_facts
from app.services.guardrails import (
    BookingIdempotencyGuard,
    GuardrailViolationError,
    QuarantinedSource,
    ToolCallBudget,
    guard_booking_approval_request,
    guard_trip_edit_request,
    guard_trip_plan_request,
    run_output_guard,
)
from app.services.prompts import (
    build_trip_edit_prompt,
    build_trip_prompt,
    get_system_instruction,
)
from app.services.providers.base import AIProvider, ProviderError
from app.services.providers.router import ModelRouter
from app.services.travel_tools import (
    build_booking_state,
    compute_cost_breakdown,
    discover_flights,
    discover_stays,
    discover_transport,
    discover_web_context,
    evaluate_and_rank_options,
    parse_transport_mode,
    validate_trip_options,
)
from app.services.weather import WeatherService, WeatherServiceError

logger = get_logger("wanderlust.agent_graph")


class _ResearchRouteDecision(BaseModel):
    run_flights: bool = True
    run_transport: bool = False
    run_stays: bool = True
    run_web_context: bool = True
    preferred_mode: Literal["flight", "train", "bus", "car", "any"] = "any"
    reason: str = Field(default="Standard flight + stay research.", max_length=220)


_RESEARCH_ROUTER_SYSTEM_INSTRUCTION = (
    "You are the research orchestrator for a travel planning agent. "
    "Decide which discovery tools should run for this trip request: "
    "run_flights (bool), run_transport (bool, for train/bus/car/road trip), "
    "run_stays (bool), run_web_context (bool), preferred_mode ('flight'|'train'|'bus'|'car'|'any'), "
    "and a brief 1-sentence reason. "
    "Skip flights and enable run_transport when the traveler prefers train, bus, car/road trip, "
    "or says no flights. Skip stays if they already have accommodation or are doing a day trip."
)

_SKIP_FLIGHTS_RE = re.compile(
    r"\b(?:no\s+flights?|skip\s+flights?|without\s+flights?|already\s+booked\s+(?:my\s+|the\s+)?flights?|"
    r"own\s+flights?|staycation|don'?t\s+(?:need|want)\s+flights?)\b",
    flags=re.IGNORECASE,
)
_SKIP_STAYS_RE = re.compile(
    r"\b(?:already\s+(?:have|booked)\s+(?:a\s+|my\s+|the\s+)?(?:hotel|stay|accommodation|airbnb)|"
    r"staying\s+with\s+(?:friends?|family|relatives?)|no\s+hotels?|no\s+stays?|day\s+trip)\b",
    flags=re.IGNORECASE,
)


class TripAgentState(TypedDict, total=False):
    mode: str
    thread_id: str
    request: TripPlanRequest
    edit_request: TripEditRequest | None
    research_plan: dict[str, Any] | None
    weather_summary: str
    weather_available: bool
    itinerary_days: list[DayPlan]
    raw_web_sources: list[dict[str, Any]]
    extracted_facts: dict[str, Any] | None
    flights: list[FlightOption]
    stays: list[StayOption]
    transport_options: list[TransportOption]
    selected_flight_id: str | None
    selected_stay_id: str | None
    selected_transport_id: str | None
    fx_rate: float
    fx_fetched_at_iso: str | None
    cost_breakdown: CostBreakdown | None
    validation_report: ValidationReport | None
    validation_loop_count: int
    price_drift_detected: bool
    drift_flags: list[str]
    booking_state: BookingAssistanceState | None
    checkpoints: list[WorkflowCheckpoint]
    agent_summary: str
    guardrail_report: GuardrailReport | None
    guardrail_events: list[GuardrailEvent]
    pii_redacted: list[str]
    tool_calls_used: int
    tavily_calls_used: int
    fetched_urls: list[str]
    meta: TripPlanMeta
    error_message: str | None
    error_status: int | None


_NODE_STREAM_LABELS: dict[str, tuple[str, str]] = {
    "input_guard": ("Safety & Input Guard", "Sanitizing inputs & checking safety rules"),
    "planning": ("Planning & Itinerary", "Generating weather-aware day-by-day itinerary"),
    "research_router": ("Orchestrator Routing", "Choosing flight, train, stay, and web tools"),
    "research": ("Multi-Source Research", "Searching selected transport, stays, and context"),
    "quarantine_extract": ("Web Quarantine Extractor", "Extracting structured facts safely"),
    "evaluation": ("Option Evaluation", "Ranking options & computing cost breakdown"),
    "validation": ("Live Price & Policy Validation", "Refreshing fares and checking policies"),
    "review": ("Review Preparation", "Preparing cost ledger & approval summary"),
    "output_guard": ("Output Truthfulness Guard", "Enforcing URL grounding & trust labels"),
    "booking_gate": ("Approval Gate", "Ready for traveler review and explicit approval"),
    "booking_assist": ("Booking Assist", "Executing confirmed test order or handoff"),
}


class TripAgentWorkflow:
    def __init__(
        self,
        providers: list[AIProvider] | None = None,
        weather_service: WeatherService | None = None,
        *,
        tier_providers: dict[str, list[AIProvider]] | None = None,
        cache: TTLCache | None = None,
        duffel_client: DuffelClient | None = None,
        checkpoint_db_path: str | None = None,
    ):
        self._router = ModelRouter(providers=providers, tier_providers=tier_providers)
        self._weather_service = weather_service
        self._cache = cache
        self._duffel_client = duffel_client
        self._idempotency_guard = BookingIdempotencyGuard()
        self._checkpointer = SqliteCheckpointSaver(db_path=checkpoint_db_path or ":memory:")
        self._run_budgets: dict[str, ToolCallBudget] = {}
        self._compiled_graph = self._build_graph()

    @property
    def provider_names(self) -> list[str]:
        return self._router.all_provider_names

    @property
    def cache(self) -> TTLCache | None:
        return self._cache

    def _get_or_create_budget(self, state: TripAgentState) -> ToolCallBudget:
        request_id = state["meta"].request_id
        budget = self._run_budgets.get(request_id)
        if budget is None:
            settings = get_settings()
            budget = ToolCallBudget(
                max_tavily_calls=settings.max_tavily_calls_per_trip,
                max_tool_calls=settings.max_tool_calls_per_trip,
                tavily_calls_used=int(state.get("tavily_calls_used") or 0),
                total_tool_calls=int(state.get("tool_calls_used") or 0),
                fetched_urls=set(state.get("fetched_urls") or []),
            )
            self._run_budgets[request_id] = budget
        return budget

    def _build_graph(self):
        workflow = StateGraph(TripAgentState)
        workflow.add_node("input_guard", self._input_guard_node)
        workflow.add_node("planning", self._planning_node)
        workflow.add_node("research_router", self._research_router_node)
        workflow.add_node("research", self._research_node)
        workflow.add_node("quarantine_extract", self._quarantine_extract_node)
        workflow.add_node("evaluation", self._evaluation_node)
        workflow.add_node("validation", self._validation_node)
        workflow.add_node("review", self._review_node)
        workflow.add_node("output_guard", self._output_guard_node)
        workflow.add_node("booking_gate", self._booking_gate_node)
        workflow.add_node("booking_assist", self._booking_assist_node)

        workflow.add_edge(START, "input_guard")
        workflow.add_conditional_edges(
            "input_guard",
            self._should_continue_after_input_guard,
            {"planning": "planning", "abort": END},
        )
        workflow.add_conditional_edges(
            "planning",
            self._should_continue_after_planning,
            {"research_router": "research_router", "abort": END},
        )
        workflow.add_edge("research_router", "research")
        workflow.add_edge("research", "quarantine_extract")
        workflow.add_edge("quarantine_extract", "evaluation")
        workflow.add_edge("evaluation", "validation")
        workflow.add_conditional_edges(
            "validation",
            self._route_after_validation,
            {"re_evaluate": "evaluation", "review": "review"},
        )
        workflow.add_edge("review", "output_guard")
        workflow.add_edge("output_guard", "booking_gate")
        workflow.add_edge("booking_gate", "booking_assist")
        workflow.add_edge("booking_assist", END)
        return workflow.compile(checkpointer=self._checkpointer)

    @staticmethod
    def _should_continue_after_input_guard(state: TripAgentState) -> str:
        return "abort" if state.get("error_message") else "planning"

    @staticmethod
    def _should_continue_after_planning(state: TripAgentState) -> str:
        return "abort" if state.get("error_message") else "research_router"

    @staticmethod
    def _route_after_validation(state: TripAgentState) -> str:
        settings = get_settings()
        if state.get("price_drift_detected") and int(state.get("validation_loop_count") or 0) <= settings.max_validation_loops:
            return "re_evaluate"
        return "review"

    async def _input_guard_node(self, state: TripAgentState) -> dict:
        settings = get_settings()
        request_id = state["meta"].request_id
        self._run_budgets[request_id] = ToolCallBudget(
            max_tavily_calls=settings.max_tavily_calls_per_trip,
            max_tool_calls=settings.max_tool_calls_per_trip,
        )
        mode = state.get("mode", "plan")
        edit_req = state.get("edit_request")

        try:
            if mode == "edit" and edit_req is not None:
                clean_edit, pii_redacted, events = guard_trip_edit_request(edit_req)
                return {
                    "request": clean_edit.trip_request,
                    "edit_request": clean_edit,
                    "pii_redacted": pii_redacted,
                    "guardrail_events": events,
                    "tool_calls_used": 0,
                    "tavily_calls_used": 0,
                    "fetched_urls": [],
                }

            clean_req, pii_redacted, events = guard_trip_plan_request(state["request"])
            return {
                "request": clean_req,
                "pii_redacted": pii_redacted,
                "guardrail_events": events,
                "tool_calls_used": 0,
                "tavily_calls_used": 0,
                "fetched_urls": [],
            }
        except GuardrailViolationError as error:
            log_event(
                logger,
                "warning",
                "input_guard_blocked",
                layer=error.layer,
                code=error.code,
                request_id=request_id,
            )
            return {
                "error_message": error.user_message,
                "error_status": error.status_code,
            }

    async def _planning_node(self, state: TripAgentState) -> dict:
        request = state["request"]
        mode = state.get("mode", "plan")
        edit_req = state.get("edit_request")
        request_id = state["meta"].request_id
        thread_id = state.get("thread_id")

        tier = self._router.select_tier(
            request,
            task="edit" if mode == "edit" else "plan",
        )
        chain = self._router.get_chain(tier)
        if not chain:
            return {
                "error_message": "No AI providers are configured on the backend.",
                "error_status": 503,
                "meta": TripPlanMeta(
                    request_id=request_id,
                    thread_id=thread_id,
                    model_tier=tier,
                    attempted_providers=[],
                    prompt_versions=list_active_prompt_versions(),
                ),
            }

        weather_summary = ""
        weather_available = False
        if self._weather_service:
            try:
                weather_summary = await self._weather_service.summarize_weather_for_trip(
                    request
                )
                weather_available = bool(weather_summary)
            except WeatherServiceError as error:
                log_event(
                    logger,
                    "warning",
                    "weather_context_unavailable",
                    destination=request.destination,
                    detail=str(error),
                )

        task_key = "editor" if (mode == "edit" and edit_req is not None) else "planner"
        system_instruction, prompt_ref = get_system_instruction(task_key)
        prompt = (
            build_trip_edit_prompt(edit_req, weather_summary)
            if mode == "edit" and edit_req is not None
            else build_trip_prompt(request, weather_summary)
        )

        prompt_versions = list_active_prompt_versions()
        prompt_versions[task_key] = prompt_ref

        attempted_providers: list[str] = []
        for provider in chain:
            attempted_providers.append(provider.name)
            try:
                provider_response = await provider.generate_itinerary(
                    system_instruction=system_instruction,
                    prompt=prompt,
                )
                normalized = normalize_provider_trip_plan(provider_response)
                usage = provider.get_last_usage()
                meta = TripPlanMeta(
                    request_id=request_id,
                    thread_id=thread_id,
                    provider=provider.name,
                    model=provider.model_name,
                    model_tier=tier,
                    attempted_providers=attempted_providers,
                    prompt_versions=prompt_versions,
                    input_tokens=int(usage.get("input_tokens") or 0),
                    output_tokens=int(usage.get("output_tokens") or 0),
                    cached_input_tokens=int(usage.get("cached_input_tokens") or 0),
                    cache_hit=False,
                )
                checkpoints = list(state.get("checkpoints") or [])
                checkpoints.append(
                    WorkflowCheckpoint(
                        step="planning",
                        label="1. Planning & Spec",
                        status="completed",
                        summary=(
                            f"Structured {request.number_of_days}-day {request.itinerary_type} "
                            f"itinerary for {request.destination} ({request.travelers} traveler(s), {request.budget} budget)."
                        ),
                    )
                )
                return {
                    "weather_summary": weather_summary,
                    "weather_available": weather_available,
                    "itinerary_days": normalized.itinerary,
                    "meta": meta,
                    "checkpoints": checkpoints,
                }
            except (ProviderError, ValidationError, ValueError) as error:
                log_event(
                    logger,
                    "error",
                    "trip_edit_provider_failed" if mode == "edit" else "trip_provider_failed",
                    provider=provider.name,
                    detail=str(error),
                )

        default_msg = (
            "We couldn't update the itinerary right now. Please try again."
            if mode == "edit"
            else "We couldn't generate an itinerary right now. Please try again."
        )
        return {
            "error_message": default_msg,
            "error_status": 502,
            "meta": TripPlanMeta(
                request_id=request_id,
                thread_id=thread_id,
                model_tier=tier,
                attempted_providers=attempted_providers,
                prompt_versions=prompt_versions,
            ),
        }

    async def _research_router_node(self, state: TripAgentState) -> dict:
        request = state["request"]
        edit_req = state.get("edit_request")
        edit_message = edit_req.message if edit_req is not None else ""
        combined_text = " ".join(
            [
                edit_message,
                request.natural_language_query or "",
                *(request.preferences or []),
            ]
        ).strip()

        # Deterministic layer: explicit traveler choices always take precedence
        req_mode = (request.transport_mode or "any").strip().lower()
        detected_mode = (
            parse_transport_mode(edit_message)
            if edit_message
            else None
        ) or (req_mode if req_mode != "any" else parse_transport_mode(combined_text))

        same_city = bool(
            request.origin
            and request.destination
            and request.origin.strip().lower() == request.destination.strip().lower()
        )
        is_staycation = "staycation" in combined_text.lower() or same_city
        skip_flights = bool(_SKIP_FLIGHTS_RE.search(combined_text)) or is_staycation
        skip_stays = bool(_SKIP_STAYS_RE.search(combined_text))

        decision: _ResearchRouteDecision | None = None
        if detected_mode in {"train", "bus", "car"}:
            decision = _ResearchRouteDecision(
                run_flights=False,
                run_transport=True,
                run_stays=not skip_stays,
                run_web_context=True,
                preferred_mode=detected_mode,  # type: ignore[arg-type]
                reason=f"Skipped flights because traveler prefers {detected_mode}; searching {detected_mode} options & stays."
                if not skip_stays
                else f"Skipped flights & stays; searching {detected_mode} options only.",
            )
        elif skip_flights:
            decision = _ResearchRouteDecision(
                run_flights=False,
                run_transport=not is_staycation,
                run_stays=not skip_stays,
                run_web_context=True,
                preferred_mode="any",
                reason="Skipped flights per traveler request.",
            )
        elif detected_mode == "flight":
            decision = _ResearchRouteDecision(
                run_flights=True,
                run_transport=False,
                run_stays=not skip_stays,
                run_web_context=True,
                preferred_mode="flight",
                reason="Traveler prefers flights; running flight & stay research."
                if not skip_stays
                else "Traveler prefers flights; skipping stay research.",
            )
        elif skip_stays:
            decision = _ResearchRouteDecision(
                run_flights=True,
                run_transport=False,
                run_stays=False,
                run_web_context=True,
                preferred_mode="any",
                reason="Skipped stay search per traveler request; running flight research.",
            )

        # Hybrid LLM layer when no explicit deterministic override matched and context text is present
        if decision is None and combined_text:
            fast_chain = self._router.get_chain("fast")
            router_prompt = (
                f"Origin: {request.origin or 'unspecified'}\n"
                f"Destination: {request.destination}\n"
                f"Days: {request.number_of_days}, Travelers: {request.travelers}, Budget: {request.budget}\n"
                f"Explicit transport_mode: {request.transport_mode}\n"
                f"Preferences: {request.preferences}\n"
                f"Traveler message: {combined_text[:800]}"
            )
            for provider in fast_chain:
                try:
                    raw = await provider.extract_structured(
                        system_instruction=_RESEARCH_ROUTER_SYSTEM_INSTRUCTION,
                        prompt=router_prompt,
                        schema=_ResearchRouteDecision,
                    )
                    if isinstance(raw, dict):
                        decision = _ResearchRouteDecision.model_validate(raw)
                        break
                except Exception as error:  # noqa: BLE001
                    log_event(
                        logger,
                        "warning",
                        "research_router_llm_failed",
                        provider=provider.name,
                        detail=str(error)[:200],
                    )

        if decision is None:
            decision = _ResearchRouteDecision(
                run_flights=True,
                run_transport=False,
                run_stays=True,
                run_web_context=True,
                preferred_mode="any",
                reason="Standard flight + stay research.",
            )

        checkpoints = list(state.get("checkpoints") or [])
        checkpoints.append(
            WorkflowCheckpoint(
                step="routing",
                label="2. Research Router",
                status="completed",
                summary=decision.reason,
            )
        )
        return {
            "research_plan": decision.model_dump(mode="json"),
            "checkpoints": checkpoints,
        }

    async def _research_node(self, state: TripAgentState) -> dict:
        request = state["request"]
        edit_req = state.get("edit_request")
        budget = self._get_or_create_budget(state)
        settings = get_settings()
        use_osm = bool(settings.duffel_access_token or settings.tavily_api_key)

        plan = state.get("research_plan") or {
            "run_flights": True,
            "run_transport": False,
            "run_stays": True,
            "run_web_context": True,
            "preferred_mode": "any",
        }
        run_flights = bool(plan.get("run_flights", True))
        run_transport = bool(plan.get("run_transport", False))
        run_stays = bool(plan.get("run_stays", True))
        run_web_context = bool(plan.get("run_web_context", True))
        preferred_mode = str(plan.get("preferred_mode") or "any")

        existing_itinerary = edit_req.current_itinerary if edit_req is not None else None
        existing_has_transport = bool(existing_itinerary and existing_itinerary.transport_options)
        existing_has_flights = bool(existing_itinerary and existing_itinerary.flights)
        mode_switched_in_edit = bool(
            existing_itinerary is not None
            and (
                (run_transport and not run_flights and not existing_has_transport)
                or (run_flights and not run_transport and not existing_has_flights)
            )
        )

        if (
            edit_req is not None
            and existing_itinerary is not None
            and not mode_switched_in_edit
            and (existing_itinerary.flights or existing_itinerary.transport_options)
            and existing_itinerary.stays
        ):
            flights = list(existing_itinerary.flights) if run_flights else []
            stays = list(existing_itinerary.stays) if run_stays else []
            transport_options = list(existing_itinerary.transport_options) if run_transport else []
            web_sources: list[QuarantinedSource] = []
            fx_rate, fx_dt, _ = await get_fx_rate("USD", request.currency, cache=self._cache)
        else:
            async def _no_flights() -> list[FlightOption]:
                return []

            async def _no_transport() -> list[TransportOption]:
                return []

            async def _no_web() -> list[QuarantinedSource]:
                return []

            flights, transport_options, web_sources, fx_tuple = await asyncio.gather(
                discover_flights(
                    request,
                    budget=budget,
                    duffel_client=self._duffel_client,
                    cache=self._cache,
                )
                if run_flights
                else _no_flights(),
                discover_transport(
                    request,
                    budget=budget,
                    preferred_mode=preferred_mode,
                )
                if run_transport
                else _no_transport(),
                discover_web_context(request, budget=budget, cache=self._cache)
                if run_web_context
                else _no_web(),
                get_fx_rate("USD", request.currency, cache=self._cache),
            )
            fx_rate, fx_dt, _ = fx_tuple
            if run_stays:
                stays = await discover_stays(
                    request,
                    budget=budget,
                    cache=self._cache,
                    duffel_client=self._duffel_client,
                    use_osm=use_osm,
                    use_trivago=True,
                )
            else:
                stays = []

        serialized_sources = [
            {
                "url": src.url,
                "domain": src.domain,
                "title": src.title,
                "clean_snippet": src.clean_snippet,
                "fetched_at_iso": src.fetched_at.isoformat(),
                "injection_detected": src.injection_detected,
            }
            for src in web_sources
        ]

        summary_parts: list[str] = []
        if run_flights:
            summary_parts.append(f"{len(flights)} flight route(s)")
        elif preferred_mode in {"train", "bus", "car"}:
            summary_parts.append(f"skipped flights ({preferred_mode} preferred)")
        else:
            summary_parts.append("skipped flights")
        if run_transport:
            summary_parts.append(f"{len(transport_options)} {preferred_mode if preferred_mode != 'any' else 'ground'} option(s)")
        if run_stays:
            summary_parts.append(f"{len(stays)} stay(s)")
        else:
            summary_parts.append("skipped stays")

        checkpoints = list(state.get("checkpoints") or [])
        checkpoints.append(
            WorkflowCheckpoint(
                step="research",
                label="3. Multi-Source Research",
                status="completed",
                summary=f"Research complete: {', '.join(summary_parts)}.",
            )
        )
        return {
            "flights": flights,
            "stays": stays,
            "transport_options": transport_options,
            "raw_web_sources": serialized_sources,
            "fx_rate": fx_rate,
            "fx_fetched_at_iso": fx_dt.isoformat() if fx_dt else None,
            "tool_calls_used": budget.total_tool_calls,
            "tavily_calls_used": budget.tavily_calls_used,
            "fetched_urls": sorted(budget.fetched_urls),
            "checkpoints": checkpoints,
        }

    async def _quarantine_extract_node(self, state: TripAgentState) -> dict:
        raw_sources = state.get("raw_web_sources") or []
        if not raw_sources:
            return {"extracted_facts": None}

        budget = self._get_or_create_budget(state)
        budget.assert_tool_allowed("research", "quarantine_extractor")
        budget.consume_tool_call("quarantine_extractor")

        sources = [
            QuarantinedSource(
                url=item["url"],
                domain=item["domain"],
                title=item["title"],
                clean_snippet=item["clean_snippet"],
                fetched_at=datetime.fromisoformat(item["fetched_at_iso"]),
                injection_detected=bool(item.get("injection_detected")),
            )
            for item in raw_sources
        ]
        fast_chain = self._router.get_chain("fast")
        extracted = await extract_quarantined_facts(sources, providers=fast_chain)

        stays = list(state.get("stays") or [])
        has_verified_stays = any(s.verified for s in stays)
        if stays and not has_verified_stays and (extracted.price_range_usd or extracted.source_urls):
            use_osm = bool(settings.duffel_access_token or settings.tavily_api_key)
            stays = await discover_stays(
                state["request"],
                budget=None,
                cache=self._cache,
                extracted_facts=extracted,
                duffel_client=self._duffel_client,
                use_osm=use_osm,
            )

        return {
            "stays": stays,
            "extracted_facts": extracted.model_dump(mode="json"),
            "tool_calls_used": budget.total_tool_calls,
        }

    async def _evaluation_node(self, state: TripAgentState) -> dict:
        request = state["request"]
        flights, stays, transport_options, flight_id, stay_id, transport_id = (
            evaluate_and_rank_options(
                request=request,
                flights=state.get("flights") or [],
                stays=state.get("stays") or [],
                transport_options=state.get("transport_options") or [],
                selected_flight_id=state.get("selected_flight_id"),
                selected_stay_id=state.get("selected_stay_id"),
                selected_transport_id=state.get("selected_transport_id"),
            )
        )
        fx_iso = state.get("fx_fetched_at_iso")
        fx_dt = datetime.fromisoformat(fx_iso) if fx_iso else None
        cost_breakdown = compute_cost_breakdown(
            request=request,
            itinerary_days=state.get("itinerary_days") or [],
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            selected_flight_id=flight_id,
            selected_stay_id=stay_id,
            selected_transport_id=transport_id,
            fx_rate=float(state.get("fx_rate") or 1.0),
            fx_fetched_at=fx_dt,
            target_currency=request.currency,
        )

        checkpoints = [
            cp for cp in (state.get("checkpoints") or []) if cp.step != "evaluation"
        ]
        checkpoints.append(
            WorkflowCheckpoint(
                step="evaluation",
                label="3. Option Comparison",
                status="completed",
                summary=(
                    f"Ranked candidates by fit score, cancellation terms, and total cost "
                    f"({cost_breakdown.currency} {cost_breakdown.estimated_total:,} total / "
                    f"{cost_breakdown.currency} {cost_breakdown.per_person_total:,} per person)."
                ),
            )
        )
        return {
            "flights": flights,
            "stays": stays,
            "transport_options": transport_options,
            "selected_flight_id": flight_id,
            "selected_stay_id": stay_id,
            "selected_transport_id": transport_id,
            "cost_breakdown": cost_breakdown,
            "price_drift_detected": False,
            "checkpoints": checkpoints,
        }

    async def _validation_node(self, state: TripAgentState) -> dict:
        request = state["request"]
        flights = list(state.get("flights") or [])
        stays = list(state.get("stays") or [])
        transport_options = list(state.get("transport_options") or [])
        cost_breakdown = state["cost_breakdown"]
        assert cost_breakdown is not None

        budget = self._get_or_create_budget(state)
        loop_count = int(state.get("validation_loop_count") or 0)
        drift_flags: list[str] = list(state.get("drift_flags") or [])
        price_drift_detected = False
        selected_flight_id = state.get("selected_flight_id")

        selected_flight = next(
            (f for f in flights if f.id == selected_flight_id),
            flights[0] if flights else None,
        )

        settings = get_settings()
        if (
            selected_flight is not None
            and selected_flight.provider_offer_id
            and self._duffel_client is not None
            and self._duffel_client.is_configured
            and loop_count < settings.max_validation_loops
        ):
            budget.assert_tool_allowed("validation", "duffel_refresh_offer")
            budget.consume_tool_call("duffel_refresh_offer")
            refreshed = await self._duffel_client.refresh_offer(
                selected_flight.provider_offer_id
            )
            if refreshed is not None:
                if refreshed.get("expired"):
                    price_drift_detected = True
                    drift_flags.append(
                        f"Selected flight offer ({selected_flight.flight_number}) expired on refresh; re-ranking remaining offers."
                    )
                    flights = [f for f in flights if f.id != selected_flight.id]
                    selected_flight_id = flights[0].id if flights else None
                else:
                    new_total = int(round(float(refreshed.get("total_amount") or 0)))
                    old_total = max(selected_flight.total_price, 1)
                    if new_total > 0 and abs(new_total - old_total) / old_total > 0.05:
                        price_drift_detected = True
                        drift_flags.append(
                            f"Live Duffel offer refresh detected fare change from ${old_total:,} to ${new_total:,}; re-evaluating budget and fit."
                        )
                        travelers = max(request.travelers, 1)
                        flights = [
                            (
                                f.model_copy(
                                    update={
                                        "total_price": new_total,
                                        "price_per_person": max(int(round(new_total / travelers)), 0),
                                        "offer_expires_at": refreshed.get("expires_at")
                                        or f.offer_expires_at,
                                        "fetched_at": datetime.now(tz=timezone.utc),
                                    }
                                )
                                if f.id == selected_flight.id
                                else f
                            )
                            for f in flights
                        ]

        validation_report = validate_trip_options(
            request=request,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            cost_breakdown=cost_breakdown,
            weather_available=bool(state.get("weather_available")),
            extra_flags=drift_flags,
        )

        checkpoints = [
            cp for cp in (state.get("checkpoints") or []) if cp.step != "validation"
        ]
        checkpoints.append(
            WorkflowCheckpoint(
                step="validation",
                label="4. Price & Policy Validation",
                status="completed" if validation_report.unverified_count == 0 else "warning",
                summary=(
                    f"{validation_report.verified_count} item(s) verified, "
                    f"{validation_report.unverified_count} market estimate(s) flagged for checkout confirmation."
                ),
            )
        )
        return {
            "flights": flights,
            "selected_flight_id": selected_flight_id,
            "validation_report": validation_report,
            "validation_loop_count": loop_count + (1 if price_drift_detected else 0),
            "price_drift_detected": price_drift_detected,
            "drift_flags": drift_flags,
            "tool_calls_used": budget.total_tool_calls,
            "checkpoints": checkpoints,
        }

    async def _review_node(self, state: TripAgentState) -> dict:
        request = state["request"]
        flights = state.get("flights") or []
        stays = state.get("stays") or []
        transport_options = state.get("transport_options") or []
        cost_breakdown = state["cost_breakdown"]
        assert cost_breakdown is not None

        booking_state = build_booking_state(
            request=request,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            selected_flight_id=state.get("selected_flight_id"),
            selected_stay_id=state.get("selected_stay_id"),
            selected_transport_id=state.get("selected_transport_id"),
            approved=False,
            thread_id=state.get("thread_id"),
        )

        checkpoints = [
            cp
            for cp in (state.get("checkpoints") or [])
            if cp.step not in {"review", "booking"}
        ]
        checkpoints.append(
            WorkflowCheckpoint(
                step="review",
                label="5. Review & Approval Gate",
                status="active",
                summary="Awaiting explicit user approval of selected options, exclusions, and cancellation terms.",
            )
        )
        checkpoints.append(
            WorkflowCheckpoint(
                step="booking",
                label="6. Guided Booking Handoff",
                status="pending",
                summary="Locked until explicit approval is granted.",
            )
        )

        origin_label = request.origin or "your departure hub"
        agent_summary = (
            f"Prepared a {request.number_of_days}-day {request.itinerary_type.lower()} plan "
            f"from {origin_label} to {request.destination} for {request.travelers} traveler(s). "
            f"Estimated total is {cost_breakdown.currency} {cost_breakdown.estimated_total:,} "
            f"({cost_breakdown.currency} {cost_breakdown.per_person_total:,}/person) "
            f"against a {cost_breakdown.currency} {cost_breakdown.budget_target:,} target budget. "
            f"Review the compared flights, stays, and validation flags before approving for booking."
        )

        return {
            "booking_state": booking_state,
            "checkpoints": checkpoints,
            "agent_summary": agent_summary,
        }

    async def _output_guard_node(self, state: TripAgentState) -> dict:
        budget = self._get_or_create_budget(state)
        (
            clean_days,
            clean_flights,
            clean_stays,
            clean_transport,
            clean_cost,
            clean_booking,
            clean_summary,
            report,
        ) = run_output_guard(
            itinerary_days=state.get("itinerary_days") or [],
            flights=state.get("flights") or [],
            stays=state.get("stays") or [],
            transport_options=state.get("transport_options") or [],
            cost_breakdown=state.get("cost_breakdown"),
            booking_state=state.get("booking_state"),
            agent_summary=state.get("agent_summary"),
            budget=budget,
            prior_events=state.get("guardrail_events") or [],
            pii_redacted=state.get("pii_redacted") or [],
        )

        validation_report = state.get("validation_report")
        if report.downgraded_claims > 0 and clean_cost is not None:
            validation_report = validate_trip_options(
                request=state["request"],
                flights=clean_flights,
                stays=clean_stays,
                transport_options=clean_transport,
                cost_breakdown=clean_cost,
                weather_available=bool(state.get("weather_available")),
                extra_flags=state.get("drift_flags") or [],
            )

        return {
            "itinerary_days": clean_days,
            "flights": clean_flights,
            "stays": clean_stays,
            "transport_options": clean_transport,
            "cost_breakdown": clean_cost,
            "validation_report": validation_report,
            "booking_state": clean_booking,
            "agent_summary": clean_summary or "",
            "guardrail_report": report,
        }

    async def _booking_gate_node(self, state: TripAgentState) -> dict:
        """Real LangGraph HITL interrupt checkpoint: pauses until user approves."""
        booking_state = state.get("booking_state")
        cost_breakdown = state.get("cost_breakdown")
        flights = state.get("flights") or []
        selected_flight = next(
            (f for f in flights if f.id == (booking_state.selected_flight_id if booking_state else None)),
            flights[0] if flights else None,
        )

        decision = interrupt(
            {
                "thread_id": state.get("thread_id"),
                "selected_flight_id": booking_state.selected_flight_id if booking_state else None,
                "selected_stay_id": booking_state.selected_stay_id if booking_state else None,
                "selected_transport_id": booking_state.selected_transport_id if booking_state else None,
                "estimated_total": cost_breakdown.estimated_total if cost_breakdown else 0,
                "currency": cost_breakdown.currency if cost_breakdown else "USD",
                "offer_expires_at": (
                    selected_flight.offer_expires_at.isoformat()
                    if selected_flight and selected_flight.offer_expires_at
                    else None
                ),
            }
        )

        if not isinstance(decision, dict) or not decision.get("approved"):
            return {}

        updates: dict[str, Any] = {
            "guardrail_events": list(state.get("guardrail_events") or []),
        }
        if decision.get("selected_flight_id"):
            updates["selected_flight_id"] = decision["selected_flight_id"]
        if decision.get("selected_stay_id"):
            updates["selected_stay_id"] = decision["selected_stay_id"]
        if decision.get("selected_transport_id"):
            updates["selected_transport_id"] = decision["selected_transport_id"]
        if decision.get("flights"):
            updates["flights"] = [
                FlightOption.model_validate(item) for item in decision["flights"]
            ]
        if decision.get("stays"):
            updates["stays"] = [
                StayOption.model_validate(item) for item in decision["stays"]
            ]
        if decision.get("transport_options"):
            updates["transport_options"] = [
                TransportOption.model_validate(item)
                for item in decision["transport_options"]
            ]
        if decision.get("cost_breakdown"):
            updates["cost_breakdown"] = CostBreakdown.model_validate(decision["cost_breakdown"])
        if decision.get("validation_report"):
            updates["validation_report"] = ValidationReport.model_validate(decision["validation_report"])
        if decision.get("booking_state_override"):
            updates["booking_state"] = BookingAssistanceState.model_validate(
                decision["booking_state_override"]
            )
            updates["agent_summary"] = state.get("agent_summary") or ""
        else:
            # Store pending approval metadata on booking_state so _booking_assist_node can finalize it.
            cur_booking = booking_state
            if cur_booking is not None:
                updates["booking_state"] = cur_booking.model_copy(
                    update={
                        "approved_by_user": True,
                        "approval_notes": decision.get("approval_notes"),
                        "idempotency_key": decision.get("idempotency_key"),
                    }
                )
        return updates

    async def _booking_assist_node(self, state: TripAgentState) -> dict:
        """Executes Duffel test order (when applicable) or unlocks guided handoff links post-approval."""
        booking_state = state.get("booking_state")
        if booking_state is None or not booking_state.approved_by_user:
            return {}

        request = state["request"]
        flights = state.get("flights") or []
        stays = state.get("stays") or []
        transport_options = state.get("transport_options") or []
        cost_breakdown = state.get("cost_breakdown")
        validation_report = state.get("validation_report")
        budget = self._get_or_create_budget(state)
        guard_events = list(state.get("guardrail_events") or [])

        flight_id = state.get("selected_flight_id") or booking_state.selected_flight_id
        stay_id = state.get("selected_stay_id") or booking_state.selected_stay_id
        transport_id = state.get("selected_transport_id") or booking_state.selected_transport_id

        budget.assert_tool_allowed("booking", "build_handoff_links", approved_by_user=True)

        selected_flight = next((f for f in flights if f.id == flight_id), None)
        provider_order_id: str | None = None
        booking_reference: str | None = None
        is_test_order = False

        if (
            selected_flight is not None
            and selected_flight.provider_offer_id
            and self._duffel_client is not None
            and self._duffel_client.is_configured
            and self._duffel_client.is_test_mode
        ):
            budget.assert_tool_allowed("booking", "duffel_test_order", approved_by_user=True)
            budget.consume_tool_call("duffel_test_order")
            try:
                order_res = await self._duffel_client.create_test_order(
                    offer_id=selected_flight.provider_offer_id,
                    amount=selected_flight.total_price,
                    currency=selected_flight.currency,
                    travelers=request.travelers,
                )
                provider_order_id = order_res["provider_order_id"]
                booking_reference = order_res["booking_reference"]
                is_test_order = True
            except Exception as exc:  # noqa: BLE001
                guard_events.append(
                    GuardrailEvent(
                        layer="action",
                        code="duffel_test_order_fallback",
                        severity="warning",
                        message=f"Duffel sandbox order failed ({exc}); fell back to guided provider handoff links.",
                    )
                )

        final_booking = build_booking_state(
            request=request,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            selected_flight_id=flight_id,
            selected_stay_id=stay_id,
            selected_transport_id=transport_id,
            approved=True,
            approval_notes=booking_state.approval_notes,
            idempotency_key=booking_state.idempotency_key,
            thread_id=state.get("thread_id"),
            provider_order_id=provider_order_id,
            booking_reference=booking_reference,
            is_test_order=is_test_order,
        )

        checkpoints = [
            WorkflowCheckpoint(
                step="planning",
                label="1. Planning & Spec",
                status="completed",
                summary=f"{request.number_of_days}-day itinerary finalized.",
            ),
            WorkflowCheckpoint(
                step="research",
                label="2. Multi-Source Research",
                status="completed",
                summary="Flights, stays, and local transit options sourced.",
            ),
            WorkflowCheckpoint(
                step="evaluation",
                label="3. Option Comparison",
                status="completed",
                summary=(
                    f"Final estimated total: {cost_breakdown.currency} {cost_breakdown.estimated_total:,}."
                    if cost_breakdown
                    else "Options compared."
                ),
            ),
            WorkflowCheckpoint(
                step="validation",
                label="4. Price & Policy Validation",
                status=(
                    "completed"
                    if validation_report and validation_report.unverified_count == 0
                    else "warning"
                ),
                summary="Exclusions and cancellation terms reviewed.",
            ),
            WorkflowCheckpoint(
                step="review",
                label="5. Review & Approval Gate",
                status="completed",
                summary="Explicit user approval recorded.",
            ),
            WorkflowCheckpoint(
                step="booking",
                label="6. Guided Booking Handoff",
                status="completed" if is_test_order else "active",
                summary=(
                    f"Duffel Sandbox Test Order confirmed ({booking_reference}). Complete stays/transit on provider pages."
                    if is_test_order
                    else "Guided provider checkout links unlocked. Complete payment on each provider site."
                ),
            ),
        ]

        return {
            "booking_state": final_booking,
            "checkpoints": checkpoints,
            "guardrail_events": guard_events,
        }

    def _assemble_trip_data(self, values: dict[str, Any]) -> TripPlanData:
        return TripPlanData(
            itinerary=values["itinerary_days"],
            flights=values.get("flights") or [],
            stays=values.get("stays") or [],
            transport_options=values.get("transport_options") or [],
            cost_breakdown=values.get("cost_breakdown"),
            validation_report=values.get("validation_report"),
            booking_state=values.get("booking_state"),
            checkpoints=values.get("checkpoints") or [],
            agent_summary=values.get("agent_summary"),
            guardrail_report=values.get("guardrail_report"),
        )

    async def _invoke_until_gate(
        self,
        initial_state: TripAgentState,
        *,
        thread_id: str,
    ) -> tuple[TripPlanData | None, TripPlanMeta, str | None, int | None]:
        request_id = initial_state["meta"].request_id
        config = {"configurable": {"thread_id": thread_id}}
        try:
            result_state = await self._compiled_graph.ainvoke(initial_state, config=config)
            if result_state.get("error_message"):
                return (
                    None,
                    result_state["meta"],
                    result_state["error_message"],
                    result_state.get("error_status") or 502,
                )

            snapshot = await self._compiled_graph.aget_state(config)
            values = snapshot.values if snapshot and snapshot.values else result_state
            data = self._assemble_trip_data(values)
            meta = values.get("meta") or initial_state["meta"]
            return data, meta, None, None
        finally:
            self._run_budgets.pop(request_id, None)

    async def run_plan(
        self,
        request: TripPlanRequest,
        *,
        thread_id: str | None = None,
    ) -> tuple[TripPlanData | None, TripPlanMeta, str | None, int | None]:
        resolved_thread_id = thread_id or f"trip-{uuid4().hex[:16]}"
        initial_state: TripAgentState = {
            "mode": "plan",
            "thread_id": resolved_thread_id,
            "request": request,
            "edit_request": None,
            "checkpoints": [],
            "meta": TripPlanMeta(thread_id=resolved_thread_id),
            "error_message": None,
            "error_status": None,
        }
        return await self._invoke_until_gate(initial_state, thread_id=resolved_thread_id)

    async def stream_plan(
        self,
        request: TripPlanRequest,
        *,
        thread_id: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        resolved_thread_id = thread_id or f"trip-{uuid4().hex[:16]}"
        meta = TripPlanMeta(thread_id=resolved_thread_id)
        request_id = meta.request_id
        config = {"configurable": {"thread_id": resolved_thread_id}}
        initial_state: TripAgentState = {
            "mode": "plan",
            "thread_id": resolved_thread_id,
            "request": request,
            "edit_request": None,
            "checkpoints": [],
            "meta": meta,
            "error_message": None,
            "error_status": None,
        }
        try:
            async for chunk in self._compiled_graph.astream(
                initial_state,
                config=config,
                stream_mode="updates",
            ):
                if not isinstance(chunk, dict):
                    continue
                for node_name, update in chunk.items():
                    if node_name == "__interrupt__":
                        continue
                    label, default_summary = _NODE_STREAM_LABELS.get(
                        node_name, (node_name.replace("_", " ").title(), "Running step")
                    )
                    if isinstance(update, dict) and update.get("error_message"):
                        yield {
                            "event": "error",
                            "error": update["error_message"],
                            "status_code": update.get("error_status") or 400,
                            "meta": (update.get("meta") or meta).model_dump(mode="json"),
                        }
                        return
                    live_summary = default_summary
                    if isinstance(update, dict):
                        cp_list = update.get("checkpoints")
                        if isinstance(cp_list, list) and cp_list:
                            last_cp = cp_list[-1]
                            if hasattr(last_cp, "summary") and last_cp.summary:
                                live_summary = str(last_cp.summary)
                    yield {
                        "event": "checkpoint",
                        "node": node_name,
                        "label": label,
                        "status": "completed",
                        "summary": live_summary,
                    }

            snapshot = await self._compiled_graph.aget_state(config)
            values = snapshot.values if snapshot else {}
            if values.get("error_message"):
                yield {
                    "event": "error",
                    "error": values["error_message"],
                    "status_code": values.get("error_status") or 400,
                    "meta": (values.get("meta") or meta).model_dump(mode="json"),
                }
                return

            data = self._assemble_trip_data(values)
            final_meta = values.get("meta") or meta
            yield {
                "event": "complete",
                "data": data.model_dump(mode="json"),
                "meta": final_meta.model_dump(mode="json"),
            }
        finally:
            self._run_budgets.pop(request_id, None)

    async def run_edit(
        self,
        edit_request: TripEditRequest,
        *,
        thread_id: str | None = None,
    ) -> tuple[TripPlanData | None, TripPlanMeta, str | None, int | None]:
        existing_booking = edit_request.current_itinerary.booking_state
        resolved_thread_id = (
            thread_id
            or (existing_booking.thread_id if existing_booking and existing_booking.thread_id else None)
            or f"trip-{uuid4().hex[:16]}"
        )
        initial_state: TripAgentState = {
            "mode": "edit",
            "thread_id": resolved_thread_id,
            "request": edit_request.trip_request,
            "edit_request": edit_request,
            "selected_flight_id": existing_booking.selected_flight_id if existing_booking else None,
            "selected_stay_id": existing_booking.selected_stay_id if existing_booking else None,
            "selected_transport_id": existing_booking.selected_transport_id if existing_booking else None,
            "checkpoints": [],
            "meta": TripPlanMeta(thread_id=resolved_thread_id),
            "error_message": None,
            "error_status": None,
        }
        return await self._invoke_until_gate(initial_state, thread_id=resolved_thread_id)

    async def select_options(self, payload: TripOptionSelectionRequest) -> PlannedTripResult:
        request, pii_redacted, guard_events = guard_trip_plan_request(payload.trip_request)
        current = payload.current_itinerary
        settings = get_settings()
        budget = ToolCallBudget(
            max_tavily_calls=settings.max_tavily_calls_per_trip,
            max_tool_calls=settings.max_tool_calls_per_trip,
        )

        flights = current.flights
        stays = current.stays or await discover_stays(request, budget=budget, cache=self._cache)
        transport_options = current.transport_options
        if not flights and not transport_options and request.transport_mode in {"train", "bus", "car"}:
            transport_options = await discover_transport(
                request, budget=budget, preferred_mode=request.transport_mode
            )
        elif not flights and not transport_options and request.transport_mode == "flight":
            flights = await discover_flights(
                request, budget=budget, duffel_client=self._duffel_client, cache=self._cache
            )

        existing_booking = current.booking_state
        thread_id = existing_booking.thread_id if existing_booking else None
        flight_id = payload.selected_flight_id or (
            existing_booking.selected_flight_id if existing_booking else None
        )
        stay_id = payload.selected_stay_id or (
            existing_booking.selected_stay_id if existing_booking else None
        )
        transport_id = payload.selected_transport_id or (
            existing_booking.selected_transport_id if existing_booking else None
        )

        flights, stays, transport_options, flight_id, stay_id, transport_id = (
            evaluate_and_rank_options(
                request=request,
                flights=flights,
                stays=stays,
                transport_options=transport_options,
                selected_flight_id=flight_id,
                selected_stay_id=stay_id,
                selected_transport_id=transport_id,
            )
        )

        fx_rate, fx_dt, _ = await get_fx_rate("USD", request.currency, cache=self._cache)
        cost_breakdown = compute_cost_breakdown(
            request=request,
            itinerary_days=current.itinerary,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            selected_flight_id=flight_id,
            selected_stay_id=stay_id,
            selected_transport_id=transport_id,
            fx_rate=fx_rate,
            fx_fetched_at=fx_dt,
            target_currency=request.currency,
        )

        booking_state = build_booking_state(
            request=request,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            selected_flight_id=flight_id,
            selected_stay_id=stay_id,
            selected_transport_id=transport_id,
            approved=False,
            thread_id=thread_id,
        )

        (
            clean_days,
            flights,
            stays,
            transport_options,
            cost_breakdown,
            booking_state,
            clean_summary,
            guardrail_report,
        ) = run_output_guard(
            itinerary_days=current.itinerary,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            cost_breakdown=cost_breakdown,
            booking_state=booking_state,
            agent_summary=current.agent_summary,
            budget=budget,
            prior_events=guard_events,
            pii_redacted=pii_redacted,
        )
        assert cost_breakdown is not None

        validation_report = validate_trip_options(
            request=request,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            cost_breakdown=cost_breakdown,
            weather_available=request.trip_start is not None,
        )

        checkpoints = [
            WorkflowCheckpoint(
                step="planning",
                label="1. Planning & Spec",
                status="completed",
                summary=f"{request.number_of_days}-day itinerary active.",
            ),
            WorkflowCheckpoint(
                step="research",
                label="2. Multi-Source Research",
                status="completed",
                summary=f"Compared {len(flights)} flights, {len(stays)} stays, {len(transport_options)} transit options.",
            ),
            WorkflowCheckpoint(
                step="evaluation",
                label="3. Option Comparison",
                status="completed",
                summary=(
                    f"Updated selection: {cost_breakdown.currency} {cost_breakdown.estimated_total:,} total "
                    f"({cost_breakdown.currency} {cost_breakdown.per_person_total:,}/person)."
                ),
            ),
            WorkflowCheckpoint(
                step="validation",
                label="4. Price & Policy Validation",
                status="completed" if validation_report.unverified_count == 0 else "warning",
                summary=f"Re-validated selected options ({validation_report.verified_count} verified, {validation_report.unverified_count} estimated).",
            ),
            WorkflowCheckpoint(
                step="review",
                label="5. Review & Approval Gate",
                status="active",
                summary="Selection changed — review updated cost & policies and approve to unlock booking links.",
            ),
            WorkflowCheckpoint(
                step="booking",
                label="6. Guided Booking Handoff",
                status="pending",
                summary="Awaiting explicit approval of updated selections.",
            ),
        ]

        updated = current.model_copy(
            update={
                "itinerary": clean_days,
                "flights": flights,
                "stays": stays,
                "transport_options": transport_options,
                "cost_breakdown": cost_breakdown,
                "validation_report": validation_report,
                "booking_state": booking_state,
                "checkpoints": checkpoints,
                "agent_summary": clean_summary,
                "guardrail_report": guardrail_report,
            }
        )
        return PlannedTripResult(data=updated, meta=TripPlanMeta(thread_id=thread_id))

    async def approve_booking(self, payload: TripBookingApprovalRequest) -> PlannedTripResult:
        current = payload.current_itinerary
        settings = get_settings()
        budget = ToolCallBudget(
            max_tavily_calls=settings.max_tavily_calls_per_trip,
            max_tool_calls=settings.max_tool_calls_per_trip,
        )

        flights = current.flights
        if not flights and not current.transport_options and payload.trip_request.transport_mode not in {"train", "bus", "car"}:
            flights = await discover_flights(
                payload.trip_request,
                budget=budget,
                duffel_client=self._duffel_client,
                cache=self._cache,
            )
        stays = current.stays or await discover_stays(
            payload.trip_request, budget=budget, cache=self._cache
        )
        transport_options = current.transport_options
        if not flights and not transport_options and payload.trip_request.transport_mode in {"train", "bus", "car"}:
            transport_options = await discover_transport(
                payload.trip_request, budget=budget, preferred_mode=payload.trip_request.transport_mode
            )

        sanitized_payload, pii_redacted, guard_events = guard_booking_approval_request(
            payload,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
        )
        request = sanitized_payload.trip_request
        existing_booking = current.booking_state
        thread_id = sanitized_payload.thread_id or (
            existing_booking.thread_id if existing_booking else None
        )

        flight_id = (
            existing_booking.selected_flight_id
            if existing_booking and existing_booking.selected_flight_id
            else (flights[0].id if flights else None)
        )
        stay_id = (
            existing_booking.selected_stay_id
            if existing_booking and existing_booking.selected_stay_id
            else (stays[0].id if stays else None)
        )
        transport_id = (
            existing_booking.selected_transport_id
            if existing_booking and existing_booking.selected_transport_id
            else (transport_options[0].id if transport_options else None)
        )

        # Staleness check: if selected Duffel offer is expired or drifted at resume time, refresh it first.
        selected_flight = next((f for f in flights if f.id == flight_id), None)
        extra_flags: list[str] = []
        if (
            sanitized_payload.approved
            and selected_flight is not None
            and selected_flight.provider_offer_id
            and self._duffel_client is not None
            and self._duffel_client.is_configured
        ):
            is_stale_locally = bool(
                selected_flight.offer_expires_at
                and selected_flight.offer_expires_at <= datetime.now(tz=timezone.utc)
            )
            if is_stale_locally:
                refreshed = await self._duffel_client.refresh_offer(
                    selected_flight.provider_offer_id
                )
                if refreshed and refreshed.get("expired"):
                    raise GuardrailViolationError(
                        "The selected Duffel flight offer expired before confirmation. Please re-run planning or select another flight.",
                        layer="action",
                        code="offer_expired_before_approval",
                        status_code=409,
                    )

        cost_breakdown = current.cost_breakdown or compute_cost_breakdown(
            request=request,
            itinerary_days=current.itinerary,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            selected_flight_id=flight_id,
            selected_stay_id=stay_id,
            selected_transport_id=transport_id,
        )
        validation_report = current.validation_report or validate_trip_options(
            request=request,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            cost_breakdown=cost_breakdown,
            weather_available=request.trip_start is not None,
            extra_flags=extra_flags,
        )

        idem_key = self._idempotency_guard.compute_key(
            destination=request.destination,
            flight_id=flight_id,
            stay_id=stay_id,
            transport_id=transport_id,
            approved=sanitized_payload.approved,
            client_key=sanitized_payload.idempotency_key,
        )

        cached_booking = (
            self._idempotency_guard.get(idem_key) if sanitized_payload.approved else None
        )
        if cached_booking is not None:
            booking_state = cached_booking
            guard_events.append(
                GuardrailEvent(
                    layer="action",
                    code="idempotent_approval_reused",
                    severity="info",
                    message="Duplicate approval submission prevented; returned existing idempotent approval state.",
                )
            )
            checkpoints = current.checkpoints
        else:
            # Attempt real LangGraph Command(resume=...) when thread has an active interrupt checkpoint.
            resumed_via_graph = False
            if thread_id and sanitized_payload.approved:
                config = {"configurable": {"thread_id": thread_id}}
                try:
                    snapshot = await self._compiled_graph.aget_state(config)
                    if snapshot and snapshot.next and "booking_gate" in snapshot.next:
                        resumed = await self._compiled_graph.ainvoke(
                            Command(
                                resume={
                                    "approved": True,
                                    "approval_notes": sanitized_payload.approval_notes,
                                    "idempotency_key": idem_key,
                                    "selected_flight_id": flight_id,
                                    "selected_stay_id": stay_id,
                                    "selected_transport_id": transport_id,
                                    "flights": [f.model_dump(mode="json") for f in flights],
                                    "stays": [s.model_dump(mode="json") for s in stays],
                                    "transport_options": [
                                        t.model_dump(mode="json") for t in transport_options
                                    ],
                                    "cost_breakdown": cost_breakdown.model_dump(mode="json"),
                                    "validation_report": validation_report.model_dump(mode="json"),
                                }
                            ),
                            config=config,
                        )
                        booking_state = resumed["booking_state"]
                        checkpoints = resumed.get("checkpoints") or current.checkpoints
                        guard_events.extend(resumed.get("guardrail_events") or [])
                        resumed_via_graph = True
                except GuardrailViolationError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log_event(
                        logger,
                        "warning",
                        "booking_graph_resume_failed",
                        thread_id=thread_id,
                        detail=str(exc)[:240],
                    )

            if not resumed_via_graph:
                provider_order_id = None
                booking_reference = None
                is_test_order = False
                if sanitized_payload.approved:
                    budget.assert_tool_allowed("booking", "build_handoff_links", approved_by_user=True)
                    if (
                        selected_flight is not None
                        and selected_flight.provider_offer_id
                        and self._duffel_client is not None
                        and self._duffel_client.is_configured
                        and self._duffel_client.is_test_mode
                    ):
                        budget.assert_tool_allowed("booking", "duffel_test_order", approved_by_user=True)
                        budget.consume_tool_call("duffel_test_order")
                        try:
                            order_res = await self._duffel_client.create_test_order(
                                offer_id=selected_flight.provider_offer_id,
                                amount=selected_flight.total_price,
                                currency=selected_flight.currency,
                                travelers=request.travelers,
                            )
                            provider_order_id = order_res["provider_order_id"]
                            booking_reference = order_res["booking_reference"]
                            is_test_order = True
                        except Exception as exc:  # noqa: BLE001
                            log_event(
                                logger,
                                "warning",
                                "duffel_test_order_fallback",
                                offer_id=selected_flight.provider_offer_id,
                                detail=str(exc)[:240],
                            )
                            guard_events.append(
                                GuardrailEvent(
                                    layer="action",
                                    code="duffel_test_order_fallback",
                                    severity="warning",
                                    message="Duffel sandbox test order could not be created; unlocked guided provider handoff links instead.",
                                )
                            )

                booking_state = build_booking_state(
                    request=request,
                    flights=flights,
                    stays=stays,
                    transport_options=transport_options,
                    selected_flight_id=flight_id,
                    selected_stay_id=stay_id,
                    selected_transport_id=transport_id,
                    approved=sanitized_payload.approved,
                    approval_notes=sanitized_payload.approval_notes,
                    idempotency_key=idem_key,
                    thread_id=thread_id,
                    provider_order_id=provider_order_id,
                    booking_reference=booking_reference,
                    is_test_order=is_test_order,
                )
                checkpoints = [
                    WorkflowCheckpoint(
                        step="planning",
                        label="1. Planning & Spec",
                        status="completed",
                        summary=f"{request.number_of_days}-day itinerary finalized.",
                    ),
                    WorkflowCheckpoint(
                        step="research",
                        label="2. Multi-Source Research",
                        status="completed",
                        summary="Flights, stays, and local transit options sourced.",
                    ),
                    WorkflowCheckpoint(
                        step="evaluation",
                        label="3. Option Comparison",
                        status="completed",
                        summary=f"Final estimated total: {cost_breakdown.currency} {cost_breakdown.estimated_total:,}.",
                    ),
                    WorkflowCheckpoint(
                        step="validation",
                        label="4. Price & Policy Validation",
                        status="completed" if validation_report.unverified_count == 0 else "warning",
                        summary="Exclusions and cancellation terms reviewed.",
                    ),
                    WorkflowCheckpoint(
                        step="review",
                        label="5. Review & Approval Gate",
                        status="completed" if sanitized_payload.approved else "active",
                        summary=(
                            "Explicit user approval recorded."
                            if sanitized_payload.approved
                            else "Approval revoked or pending; booking links locked."
                        ),
                    ),
                    WorkflowCheckpoint(
                        step="booking",
                        label="6. Guided Booking Handoff",
                        status=(
                            "completed"
                            if is_test_order
                            else ("active" if sanitized_payload.approved else "pending")
                        ),
                        summary=(
                            f"Duffel Sandbox Test Order confirmed ({booking_reference}). Complete stays/transit on provider pages."
                            if is_test_order
                            else (
                                "Guided provider checkout links unlocked. Complete payment on each provider site."
                                if sanitized_payload.approved
                                else "Locked until explicit approval is granted."
                            )
                        ),
                    ),
                ]

            if sanitized_payload.approved:
                self._idempotency_guard.record(idem_key, booking_state)

        (
            clean_days,
            flights,
            stays,
            transport_options,
            cost_breakdown,
            booking_state,
            clean_summary,
            guardrail_report,
        ) = run_output_guard(
            itinerary_days=current.itinerary,
            flights=flights,
            stays=stays,
            transport_options=transport_options,
            cost_breakdown=cost_breakdown,
            booking_state=booking_state,
            agent_summary=current.agent_summary,
            budget=budget,
            prior_events=guard_events,
            pii_redacted=pii_redacted,
        )
        assert cost_breakdown is not None

        updated = current.model_copy(
            update={
                "itinerary": clean_days,
                "flights": flights,
                "stays": stays,
                "transport_options": transport_options,
                "cost_breakdown": cost_breakdown,
                "validation_report": validation_report,
                "booking_state": booking_state,
                "checkpoints": checkpoints,
                "agent_summary": clean_summary,
                "guardrail_report": guardrail_report,
            }
        )
        return PlannedTripResult(data=updated, meta=TripPlanMeta(thread_id=thread_id))
