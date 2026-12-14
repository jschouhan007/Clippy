"""FastAPI dependency injection for 100% offline local studio mode (zero auth/subscription gates)."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from viralcut.core.config import Settings, get_settings
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory


@dataclass
class LocalStudioUser:
    """Default local desktop user (no login or subscription required)."""

    id: str = "local-studio-user"
    email: str = "local@clipcat.local"
    full_name: str = "Local Studio"
    is_admin: bool = True
    is_active: bool = True


_LOCAL_USER = LocalStudioUser()


def get_db() -> Generator[Session, None, None]:
    """Yield a database session and ensure it is closed."""
    settings = get_settings()
    session_factory = get_session_factory(settings.resolved_database_url())
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def get_current_settings() -> Settings:
    """Return the application settings."""
    return get_settings()


def get_optional_user(request: Request) -> LocalStudioUser:
    """Always return the local studio user (auth gates removed)."""
    return _LOCAL_USER


def get_current_user() -> LocalStudioUser:
    """Always return the local studio user (auth gates removed)."""
    return _LOCAL_USER


def require_admin() -> LocalStudioUser:
    """Local desktop user always has full access."""
    return _LOCAL_USER


def resolve_user_entitlement(db: Session, user: Any) -> dict[str, Any]:
    """Return unlimited local entitlement."""
    return {
        "has_access": True,
        "is_unlimited": True,
        "status": "local_unlimited",
        "plan_id": "local_unlimited",
        "plan_name": "Offline Studio",
        "clips_used": 0,
        "clips_limit": -1,
        "projects_limit": -1,
        "current_period_end": None,
    }


def require_subscribed_user() -> LocalStudioUser:
    """Offline desktop mode never blocks clipping behind a paywall."""
    return _LOCAL_USER


def require_owned_project(
    db: Session, project_id: str, user: Any = None
) -> db_ops.Project:
    """Fetch ``project_id`` cleanly (404 if missing)."""
    project = db_ops.get_project(db, project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )
    return project
