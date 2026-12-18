"""API router registry (100% offline local studio)."""

from __future__ import annotations

from fastapi import APIRouter

from viralcut.api.routes.analytics import router as analytics_router
from viralcut.api.routes.clips import router as clips_router
from viralcut.api.routes.effects import router as effects_router
from viralcut.api.routes.face_trainer import router as face_trainer_router
from viralcut.api.routes.health import router as health_router
from viralcut.api.routes.projects import router as projects_router
from viralcut.api.routes.renders import router as renders_router
from viralcut.api.routes.studio2 import router as studio2_router
from viralcut.api.routes.studio3 import router as studio3_router
from viralcut.api.routes.system import router as system_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health_router)
api_router.include_router(projects_router)
api_router.include_router(clips_router)
api_router.include_router(effects_router)
api_router.include_router(face_trainer_router)
api_router.include_router(renders_router)
api_router.include_router(studio2_router)
api_router.include_router(studio3_router)
api_router.include_router(system_router)
api_router.include_router(analytics_router)

__all__ = ["api_router"]
