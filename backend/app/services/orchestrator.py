from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from app.core.config import get_settings
from app.prompts.registry import get_prompt
from app.schemas.trips import (
    PlannedTripResult,
    TripBookingApprovalRequest,
    TripEditRequest,
    TripIntakeData,
    TripIntakeRequest,
    TripOptionSelectionRequest,
    TripPlanData,
    TripPlanMeta,
    TripPlanRequest,
)
from app.domains.chat.intake_service import analyze_trip_intake_with_llm
from app.services.agent_graph import TripAgentWorkflow
from app.services.cache import TTL_PLAN_RESPONSE, TTLCache, make_cache_key
from app.services.duffel_client import DuffelClient
from app.services.guardrails import (
    GuardrailViolationError,
    guard_intake_request,
    guard_trip_plan_request,
)
from app.services.providers.base import AIProvider
from app.services.weather import WeatherService


@dataclass(frozen=True)
class TripPlanningError(Exception):
    user_message: str
    status_code: int
    meta: TripPlanMeta


class TripPlanningOrchestrator:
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
        self._weather_service = weather_service
        self._cache = cache
        self._workflow = TripAgentWorkflow(
            providers=providers,
            weather_service=weather_service,
            tier_providers=tier_providers,
            cache=cache,
            duffel_client=duffel_client,
            checkpoint_db_path=checkpoint_db_path,
        )

    @property
    def provider_names(self) -> list[str]:
        return self._workflow.provider_names

    @property
    def router(self):
        return self._workflow._router  # noqa: SLF001

    @staticmethod
    def _plan_cache_key(clean_request: TripPlanRequest) -> str:
        return make_cache_key(
            "trip_plan",
            {
                "destination": clean_request.destination.lower(),
                "origin": (clean_request.origin or "").lower(),
                "days": clean_request.number_of_days,
                "start": clean_request.trip_start.isoformat()
                if clean_request.trip_start
                else None,
                "travelers": clean_request.travelers,
                "style": clean_request.itinerary_type.lower(),
                "budget": clean_request.budget,
                "budget_amount": clean_request.budget_amount,
                "currency": clean_request.currency,
                "prefs": sorted(p.lower() for p in (clean_request.preferences or [])),
                "nl": (clean_request.natural_language_query or "").lower(),
                "prompt_version": get_prompt("planner").version_ref,
            },
        )

    async def analyze_intake(self, payload: TripIntakeRequest) -> TripIntakeData:
        sanitized_payload, _, _ = guard_intake_request(payload)
        return await analyze_trip_intake_with_llm(
            sanitized_payload,
            router=self._workflow._router,  # noqa: SLF001
        )

    async def plan_trip(self, request: TripPlanRequest) -> PlannedTripResult:
        settings = get_settings()
        if self._cache is not None and settings.enable_plan_cache:
            try:
                clean_request, _, _ = guard_trip_plan_request(request)
                cache_key = self._plan_cache_key(clean_request)
                cached = self._cache.get(cache_key)
                if isinstance(cached, dict) and "data" in cached and "meta" in cached:
                    fresh_thread_id = f"trip-{uuid4().hex[:16]}"
                    cached_data = TripPlanData.model_validate(cached["data"])
                    if cached_data.booking_state is not None:
                        cached_data = cached_data.model_copy(
                            update={
                                "booking_state": cached_data.booking_state.model_copy(
                                    update={"thread_id": fresh_thread_id}
                                )
                            }
                        )
                    cached_meta = TripPlanMeta.model_validate(cached["meta"]).model_copy(
                        update={
                            "request_id": str(uuid4()),
                            "thread_id": fresh_thread_id,
                            "cache_hit": True,
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "cached_input_tokens": 0,
                        }
                    )
                    return PlannedTripResult(data=cached_data, meta=cached_meta)
            except GuardrailViolationError as error:
                raise TripPlanningError(
                    user_message=error.user_message,
                    status_code=error.status_code,
                    meta=TripPlanMeta(),
                ) from error

        data, meta, error_message, error_status = await self._workflow.run_plan(request)
        if error_message or data is None:
            raise TripPlanningError(
                user_message=error_message
                or "We couldn't generate an itinerary right now. Please try again.",
                status_code=error_status or 502,
                meta=meta,
            )

        if self._cache is not None and settings.enable_plan_cache:
            clean_request, _, _ = guard_trip_plan_request(request)
            cache_key = self._plan_cache_key(clean_request)
            self._cache.set(
                cache_key,
                {
                    "data": data.model_dump(mode="json"),
                    "meta": meta.model_dump(mode="json"),
                },
                TTL_PLAN_RESPONSE,
            )

        return PlannedTripResult(data=data, meta=meta)

    async def stream_plan_trip(
        self,
        request: TripPlanRequest,
    ) -> AsyncIterator[dict[str, Any]]:
        settings = get_settings()
        if self._cache is not None and settings.enable_plan_cache:
            try:
                clean_request, _, _ = guard_trip_plan_request(request)
                cache_key = self._plan_cache_key(clean_request)
                cached = self._cache.get(cache_key)
                if isinstance(cached, dict) and "data" in cached and "meta" in cached:
                    fresh_thread_id = f"trip-{uuid4().hex[:16]}"
                    cached_data = TripPlanData.model_validate(cached["data"])
                    if cached_data.booking_state is not None:
                        cached_data = cached_data.model_copy(
                            update={
                                "booking_state": cached_data.booking_state.model_copy(
                                    update={"thread_id": fresh_thread_id}
                                )
                            }
                        )
                    cached_meta = TripPlanMeta.model_validate(cached["meta"]).model_copy(
                        update={
                            "request_id": str(uuid4()),
                            "thread_id": fresh_thread_id,
                            "cache_hit": True,
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "cached_input_tokens": 0,
                        }
                    )
                    yield {
                        "event": "checkpoint",
                        "node": "cache",
                        "label": "Semantic / Plan Cache Hit",
                        "status": "completed",
                        "summary": "Served verified plan skeleton from TTL cache (0 LLM tokens used).",
                    }
                    yield {
                        "event": "complete",
                        "data": cached_data.model_dump(mode="json"),
                        "meta": cached_meta.model_dump(mode="json"),
                    }
                    return
            except GuardrailViolationError as error:
                yield {
                    "event": "error",
                    "error": error.user_message,
                    "status_code": error.status_code,
                    "meta": TripPlanMeta().model_dump(mode="json"),
                }
                return

        async for event in self._workflow.stream_plan(request):
            if (
                event.get("event") == "complete"
                and self._cache is not None
                and settings.enable_plan_cache
            ):
                clean_request, _, _ = guard_trip_plan_request(request)
                cache_key = self._plan_cache_key(clean_request)
                self._cache.set(
                    cache_key,
                    {
                        "data": event["data"],
                        "meta": event["meta"],
                    },
                    TTL_PLAN_RESPONSE,
                )
            yield event

    async def edit_trip(self, request: TripEditRequest) -> PlannedTripResult:
        data, meta, error_message, error_status = await self._workflow.run_edit(request)
        if error_message or data is None:
            raise TripPlanningError(
                user_message=error_message
                or "We couldn't update the itinerary right now. Please try again.",
                status_code=error_status or 502,
                meta=meta,
            )
        return PlannedTripResult(data=data, meta=meta)

    async def select_options(self, payload: TripOptionSelectionRequest) -> PlannedTripResult:
        return await self._workflow.select_options(payload)

    async def approve_booking(self, payload: TripBookingApprovalRequest) -> PlannedTripResult:
        return await self._workflow.approve_booking(payload)
