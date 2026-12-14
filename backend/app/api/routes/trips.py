import json

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse, StreamingResponse

from app.core.logging import get_logger, log_event
from app.dependencies import (
    get_current_user,
    get_feedback_store,
    get_orchestrator,
    get_weather_service,
)
from app.schemas.auth import AuthenticatedUser
from app.schemas.trips import (
    ExploreRequest,
    ExploreResponseEnvelope,
    TripBookingApprovalRequest,
    TripEditRequest,
    TripFeedbackRequest,
    TripFeedbackResponseEnvelope,
    TripIntakeRequest,
    TripIntakeResponseEnvelope,
    TripOptionSelectionRequest,
    TripPlanMeta,
    TripPlanRequest,
    TripPlanResponseEnvelope,
)
from app.schemas.weather import WeatherResponseEnvelope
from app.services.explore_service import build_explore_spread, get_ambient_weather_line
from app.services.feedback_store import FeedbackStore
from app.services.guardrails import GuardrailViolationError, guard_text_input
from app.services.orchestrator import TripPlanningError, TripPlanningOrchestrator
from app.services.weather import WeatherService, WeatherServiceError

router = APIRouter(prefix="/api/trips", tags=["trips"])
logger = get_logger("wanderlust.trips")


def _format_sse(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, default=str)}\n\n"


@router.post("/intake", response_model=TripIntakeResponseEnvelope)
async def analyze_trip_intake(
    payload: TripIntakeRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> TripIntakeResponseEnvelope | JSONResponse:
    try:
        data = await orchestrator.analyze_intake(payload)
        return TripIntakeResponseEnvelope(
            success=True,
            data=data,
            error=None,
            meta=TripPlanMeta(),
        )
    except GuardrailViolationError as error:
        log_event(
            logger,
            "warning",
            "intake_guardrail_blocked",
            layer=error.layer,
            code=error.code,
            status_code=error.status_code,
        )
        return JSONResponse(
            status_code=error.status_code,
            content=TripIntakeResponseEnvelope(
                success=False,
                data=None,
                error=error.user_message,
                meta=TripPlanMeta(),
            ).model_dump(mode="json"),
        )


@router.post("/plan", response_model=TripPlanResponseEnvelope)
async def plan_trip(
    payload: TripPlanRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> TripPlanResponseEnvelope | JSONResponse:
    try:
        result = await orchestrator.plan_trip(payload)
        return TripPlanResponseEnvelope(
            success=True,
            data=result.data,
            error=None,
            meta=result.meta,
        )
    except TripPlanningError as error:
        log_event(
            logger,
            "error",
            "plan_trip_failed",
            status_code=error.status_code,
            detail=error.user_message,
            attempted_providers=error.meta.attempted_providers,
            request_id=error.meta.request_id,
        )
        error_payload = TripPlanResponseEnvelope(
            success=False,
            data=None,
            error=error.user_message,
            meta=error.meta,
        )
        return JSONResponse(
            status_code=error.status_code,
            content=error_payload.model_dump(mode="json"),
        )


@router.post("/plan/stream")
async def stream_plan_trip(
    payload: TripPlanRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> StreamingResponse:
    async def event_generator():
        async for event in orchestrator.stream_plan_trip(payload):
            event_name = str(event.get("event") or "checkpoint")
            yield _format_sse(event_name, event)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/edit", response_model=TripPlanResponseEnvelope)
async def edit_trip(
    payload: TripEditRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> TripPlanResponseEnvelope | JSONResponse:
    try:
        result = await orchestrator.edit_trip(payload)
        return TripPlanResponseEnvelope(
            success=True,
            data=result.data,
            error=None,
            meta=result.meta,
        )
    except TripPlanningError as error:
        log_event(
            logger,
            "error",
            "edit_trip_failed",
            status_code=error.status_code,
            detail=error.user_message,
            attempted_providers=error.meta.attempted_providers,
            request_id=error.meta.request_id,
        )
        error_payload = TripPlanResponseEnvelope(
            success=False,
            data=None,
            error=error.user_message,
            meta=error.meta,
        )
        return JSONResponse(
            status_code=error.status_code,
            content=error_payload.model_dump(mode="json"),
        )


@router.post("/select-options", response_model=TripPlanResponseEnvelope)
async def select_trip_options(
    payload: TripOptionSelectionRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> TripPlanResponseEnvelope | JSONResponse:
    try:
        result = await orchestrator.select_options(payload)
        return TripPlanResponseEnvelope(
            success=True,
            data=result.data,
            error=None,
            meta=result.meta,
        )
    except GuardrailViolationError as error:
        log_event(
            logger,
            "warning",
            "select_options_guardrail_blocked",
            layer=error.layer,
            code=error.code,
            status_code=error.status_code,
        )
        return JSONResponse(
            status_code=error.status_code,
            content=TripPlanResponseEnvelope(
                success=False,
                data=None,
                error=error.user_message,
                meta=TripPlanMeta(),
            ).model_dump(mode="json"),
        )


@router.post("/approve-booking", response_model=TripPlanResponseEnvelope)
async def approve_trip_booking(
    payload: TripBookingApprovalRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> TripPlanResponseEnvelope | JSONResponse:
    try:
        result = await orchestrator.approve_booking(payload)
        return TripPlanResponseEnvelope(
            success=True,
            data=result.data,
            error=None,
            meta=result.meta,
        )
    except GuardrailViolationError as error:
        log_event(
            logger,
            "warning",
            "approve_booking_guardrail_blocked",
            layer=error.layer,
            code=error.code,
            status_code=error.status_code,
        )
        return JSONResponse(
            status_code=error.status_code,
            content=TripPlanResponseEnvelope(
                success=False,
                data=None,
                error=error.user_message,
                meta=TripPlanMeta(),
            ).model_dump(mode="json"),
        )


@router.post("/feedback", response_model=TripFeedbackResponseEnvelope)
async def submit_trip_feedback(
    payload: TripFeedbackRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    feedback_store: FeedbackStore = Depends(get_feedback_store),
) -> TripFeedbackResponseEnvelope | JSONResponse:
    try:
        clean_comment = payload.comment
        if clean_comment:
            comment_guard = guard_text_input(
                clean_comment,
                field_name="comment",
                check_scope=False,
            )
            clean_comment = comment_guard.sanitized_text
        sanitized = payload.model_copy(update={"comment": clean_comment})
        recorded = await feedback_store.record(sanitized)
        return TripFeedbackResponseEnvelope(
            success=True,
            data=recorded,
            error=None,
            meta=TripPlanMeta(thread_id=payload.thread_id),
        )
    except GuardrailViolationError as error:
        return JSONResponse(
            status_code=error.status_code,
            content=TripFeedbackResponseEnvelope(
                success=False,
                data=None,
                error=error.user_message,
                meta=TripPlanMeta(),
            ).model_dump(mode="json"),
        )


@router.get("/feedback/summary", status_code=status.HTTP_200_OK)
async def get_feedback_summary(
    feedback_store: FeedbackStore = Depends(get_feedback_store),
) -> dict:
    return {"success": True, "data": feedback_store.summary_metrics()}


@router.get("/providers", status_code=status.HTTP_200_OK)
async def list_configured_providers(
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
) -> dict[str, list[str]]:
    return {"providers": orchestrator.provider_names}


@router.get("/ambient-weather", status_code=status.HTTP_200_OK)
async def get_ambient_weather(
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    city: str | None = Query(default=None, max_length=120),
    weather_service: WeatherService = Depends(get_weather_service),
) -> dict:
    cache = getattr(weather_service, "_cache", None)
    data = await get_ambient_weather_line(lat=lat, lon=lon, city=city, cache=cache)
    return {"success": True, "data": data}


@router.post("/explore", response_model=ExploreResponseEnvelope)
async def explore_destination(
    payload: ExploreRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    weather_service: WeatherService = Depends(get_weather_service),
) -> ExploreResponseEnvelope | JSONResponse:
    cache = getattr(weather_service, "_cache", None)
    try:
        spread = await build_explore_spread(payload.query, cache=cache)
        return ExploreResponseEnvelope(
            success=True,
            data=spread,
            error=None,
            meta=TripPlanMeta(),
        )
    except GuardrailViolationError as error:
        log_event(
            logger,
            "warning",
            "explore_guardrail_blocked",
            layer=error.layer,
            code=error.code,
            status_code=error.status_code,
        )
        return JSONResponse(
            status_code=error.status_code,
            content=ExploreResponseEnvelope(
                success=False,
                data=None,
                error=error.user_message,
                meta=TripPlanMeta(),
            ).model_dump(mode="json"),
        )


@router.get("/weather", response_model=WeatherResponseEnvelope)
async def get_trip_weather(
    destination: str = Query(min_length=2, max_length=120),
    number_of_days: int = Query(ge=1, le=10),
    trip_start: str | None = Query(default=None),
    weather_service: WeatherService = Depends(get_weather_service),
) -> WeatherResponseEnvelope | JSONResponse:
    try:
        payload = TripPlanRequest(
            destination=destination,
            number_of_days=number_of_days,
            trip_start=trip_start,
            itinerary_type="Weather Preview",
            budget="Medium",
        )
        result = await weather_service.get_weather_for_trip(payload)
        return WeatherResponseEnvelope(
            success=True,
            data=result,
            error=None,
            meta=None,
        )
    except WeatherServiceError as error:
        return JSONResponse(
            status_code=502,
            content=WeatherResponseEnvelope(
                success=False,
                data=None,
                error=str(error),
                meta=None,
            ).model_dump(mode="json"),
        )
