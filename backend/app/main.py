from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.domains.booking.routes import router as booking_router
from app.domains.chat.routes import router as chat_router
from app.domains.explore.routes import router as explore_router
from app.domains.itineraries.routes import router as itineraries_router
from app.domains.journals.routes import router as journals_router
from app.core.logging import configure_logging, get_logger, log_event
from app.dependencies import get_cache, get_settings
from app.services.cache import TTLCache


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(
        log_level=settings.log_level,
        log_file_path=settings.log_file_path,
    )
    logger = get_logger("wanderlust.api")

    application = FastAPI(
        title=settings.api_title,
        version=settings.api_version,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(explore_router)
    application.include_router(chat_router)
    application.include_router(booking_router)
    application.include_router(journals_router)
    application.include_router(itineraries_router)

    @application.exception_handler(HTTPException)
    async def http_exception_handler(
        request: Request,
        error: HTTPException,
    ) -> JSONResponse:
        if request.url.path.startswith("/api/"):
            log_event(
                logger,
                "warning",
                "http_exception",
                path=request.url.path,
                method=request.method,
                status_code=error.status_code,
                detail=error.detail,
            )
            return JSONResponse(
                status_code=error.status_code,
                content={
                    "success": False,
                    "data": None,
                    "error": error.detail,
                    "meta": None,
                },
            )
        raise error

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request,
        error: Exception,
    ) -> JSONResponse:
        log_event(
            logger,
            "error",
            "unhandled_exception",
            path=request.url.path,
            method=request.method,
            error_type=type(error).__name__,
            detail=str(error)[:300],
        )
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "data": None,
                "error": "Internal server error. Please try again.",
                "meta": None,
            },
        )

    @application.get("/health", tags=["health"])
    async def healthcheck(cache: TTLCache = Depends(get_cache)) -> dict[str, Any]:
        return {
            "status": "ok",
            "cache": cache.stats(),
        }

    return application


app = create_app()
