from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.core.logging import get_logger, log_event
from app.dependencies import get_current_user, get_orchestrator
from app.schemas.auth import AuthenticatedUser
from app.schemas.trips import (
    TripBookingApprovalRequest,
    TripOptionSelectionRequest,
    TripPlanMeta,
    TripPlanResponseEnvelope,
)
from app.services.guardrails import GuardrailViolationError
from app.services.orchestrator import TripPlanningOrchestrator

router = APIRouter(prefix="/api/trips", tags=["booking"])
logger = get_logger("wanderlust.booking")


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
    except Exception as error:  # noqa: BLE001
        log_event(
            logger,
            "error",
            "approve_booking_failed",
            error_type=type(error).__name__,
            detail=str(error)[:300],
        )
        return JSONResponse(
            status_code=500,
            content=TripPlanResponseEnvelope(
                success=False,
                data=None,
                error="Could not complete booking approval right now. Please try again.",
                meta=TripPlanMeta(),
            ).model_dump(mode="json"),
        )
