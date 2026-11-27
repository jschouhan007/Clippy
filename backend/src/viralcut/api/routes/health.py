"""Health and basic status check endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from viralcut import __version__

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, str]:
    """Return service health and current package version."""
    return {
        "status": "ok",
        "service": "viralcut-api",
        "version": __version__,
    }
