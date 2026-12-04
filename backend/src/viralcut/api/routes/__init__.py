"""API router registry."""

from __future__ import annotations

from fastapi import APIRouter

from viralcut.api.routes.admin import router as admin_router
from viralcut.api.routes.analytics import router as analytics_router
from viralcut.api.routes.auth import router as auth_router
from viralcut.api.routes.billing import router as billing_router
from viralcut.api.routes.clips import router as clips_router
from viralcut.api.routes.effects import router as effects_router
from viralcut.api.routes.health import router as health_router
from viralcut.api.routes.projects import router as projects_router
from viralcut.api.routes.public import router as public_router
from viralcut.api.routes.publishing import router as publishing_router
from viralcut.api.routes.renders import router as renders_router
from viralcut.api.routes.system import router as system_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(public_router)
api_router.include_router(auth_router)
api_router.include_router(billing_router)
api_router.include_router(admin_router)
api_router.include_router(projects_router)
api_router.include_router(clips_router)
api_router.include_router(effects_router)
api_router.include_router(renders_router)
api_router.include_router(system_router)
api_router.include_router(analytics_router)
api_router.include_router(publishing_router)

__all__ = ["api_router"]
