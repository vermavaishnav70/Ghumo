from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core.logging import get_logger, log_event
from app.dependencies import get_current_user, get_orchestrator, get_weather_service
from app.domains.explore.service import build_explore_spread, get_ambient_weather_line
from app.schemas.auth import AuthenticatedUser
from app.schemas.trips import ExploreRequest, ExploreResponseEnvelope, TripPlanMeta
from app.services.geocode_service import geocode_places
from app.services.guardrails import GuardrailViolationError
from app.services.orchestrator import TripPlanningOrchestrator
from app.services.photo_service import resolve_photo
from app.services.weather import WeatherService

trips_router = APIRouter(prefix="/api/trips", tags=["explore"])
planner_media_router = APIRouter(prefix="/api/planner", tags=["planner-media"])
logger = get_logger("wanderlust.explore")


class GeocodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    names: list[str] = Field(default_factory=list, max_length=20)
    near: str | None = Field(default=None, max_length=120)


@trips_router.get("/ambient-weather", status_code=status.HTTP_200_OK)
async def get_ambient_weather(
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    city: str | None = Query(default=None, max_length=120),
    weather_service: WeatherService = Depends(get_weather_service),
) -> dict:
    cache = getattr(weather_service, "_cache", None)
    data = await get_ambient_weather_line(lat=lat, lon=lon, city=city, cache=cache)
    return {"success": True, "data": data}


@trips_router.post("/explore", response_model=ExploreResponseEnvelope)
async def explore_destination(
    payload: ExploreRequest,
    _current_user: AuthenticatedUser = Depends(get_current_user),
    orchestrator: TripPlanningOrchestrator = Depends(get_orchestrator),
    weather_service: WeatherService = Depends(get_weather_service),
) -> ExploreResponseEnvelope | JSONResponse:
    cache = getattr(weather_service, "_cache", None)
    router_obj = getattr(orchestrator, "router", None)
    try:
        spread = await build_explore_spread(
            payload.query,
            cache=cache,
            router=router_obj,
            user_currency=payload.user_currency,
            chat_context=payload.chat_context,
            dates=payload.dates,
        )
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


@planner_media_router.get("/photo", status_code=status.HTTP_200_OK)
async def get_planner_photo(
    q: str = Query(..., min_length=1, max_length=200),
    kind: Literal["named", "scene"] = Query(default="named"),
) -> dict:
    photo = await resolve_photo(q, kind=kind)
    return {"success": True, "data": photo}


@planner_media_router.post("/geocode", status_code=status.HTTP_200_OK)
async def geocode_planner_places(payload: GeocodeRequest) -> dict:
    points = await geocode_places(payload.names, near=payload.near)
    return {"success": True, "data": {"points": points}}


router = APIRouter()
router.include_router(trips_router)
router.include_router(planner_media_router)
