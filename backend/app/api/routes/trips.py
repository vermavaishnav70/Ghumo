"""Compatibility shim aggregating domain trip routers."""

from fastapi import APIRouter

from app.domains.booking.routes import router as booking_router
from app.domains.chat.routes import router as chat_router
from app.domains.explore.routes import router as explore_router

router = APIRouter()
router.include_router(explore_router)
router.include_router(chat_router)
router.include_router(booking_router)
