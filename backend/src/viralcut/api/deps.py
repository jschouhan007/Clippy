"""FastAPI dependency injection, authentication, and authorization guards."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from viralcut.core.config import Settings, get_settings
from viralcut.core.security import SESSION_COOKIE_NAME, hash_token
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory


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


def _extract_raw_session_token(request: Request) -> str | None:
    """Read session token strictly from HttpOnly cookie (or Bearer header for API clients)."""
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token and cookie_token.strip():
        return cookie_token.strip()
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        tok = auth_header[7:].strip()
        if tok:
            return tok
    return None


def get_optional_user(
    request: Request,
    db: Session = Depends(get_db),
) -> db_ops.User | None:
    """Resolve authenticated user from DB-backed session token, or ``None``."""
    raw_token = _extract_raw_session_token(request)
    if not raw_token:
        return None
    session_row = db_ops.get_active_session(db, hash_token(raw_token))
    if session_row is None:
        return None
    user = db_ops.get_user(db, session_row.user_id)
    if user is None or not user.is_active:
        return None
    return user


def get_current_user(
    user: db_ops.User | None = Depends(get_optional_user),
) -> db_ops.User:
    """Require an active authenticated user session (HTTP 401 if absent)."""
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please sign in.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is suspended. Contact support.",
        )
    return user


def require_admin(
    user: db_ops.User = Depends(get_current_user),
) -> db_ops.User:
    """Restrict endpoint strictly to verified admin accounts."""
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required.",
        )
    return user


def resolve_user_entitlement(db: Session, user: db_ops.User) -> dict[str, Any]:
    """Compute canonical entitlement/subscription state for ``user``."""
    if user.is_admin:
        return {
            "has_access": True,
            "is_unlimited": True,
            "status": "admin_unlimited",
            "plan_id": "admin_unlimited",
            "plan_name": "Admin Unlimited",
            "clips_used": 0,
            "clips_limit": -1,
            "projects_limit": -1,
            "current_period_end": None,
        }
    sub = db_ops.get_active_subscription(db, user.id)
    if sub is None:
        latest = db_ops.get_latest_subscription(db, user.id)
        return {
            "has_access": False,
            "is_unlimited": False,
            "status": latest.status if latest else "none",
            "plan_id": latest.plan_id if latest else None,
            "plan_name": None,
            "clips_used": int(latest.clips_used_this_period or 0) if latest else 0,
            "clips_limit": 0,
            "projects_limit": 0,
            "current_period_end": (
                latest.current_period_end.isoformat()
                if latest and latest.current_period_end
                else None
            ),
        }
    plan = db.get(db_ops.SubscriptionPlan, sub.plan_id)
    clips_limit = int(plan.max_clips_per_month) if plan else 0
    clips_used = int(sub.clips_used_this_period or 0)
    within_quota = clips_limit < 0 or clips_used < clips_limit
    return {
        "has_access": within_quota,
        "is_unlimited": clips_limit < 0,
        "status": "active" if within_quota else "quota_exceeded",
        "plan_id": sub.plan_id,
        "plan_name": plan.name if plan else sub.plan_id,
        "clips_used": clips_used,
        "clips_limit": clips_limit,
        "projects_limit": int(plan.max_projects) if plan else 0,
        "current_period_end": (
            sub.current_period_end.isoformat() if sub.current_period_end else None
        ),
    }


def require_subscribed_user(
    user: db_ops.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> db_ops.User:
    """Require an active subscription within quota, or Admin privileges."""
    if user.is_admin:
        return user
    ent = resolve_user_entitlement(db, user)
    if ent["has_access"]:
        return user
    if ent["status"] == "quota_exceeded":
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "QUOTA_EXCEEDED",
                "message": "Monthly clip quota reached. Upgrade your subscription plan to continue.",
                "redirect": "/plans",
            },
        )
    raise HTTPException(
        status_code=status.HTTP_402_PAYMENT_REQUIRED,
        detail={
            "code": "SUBSCRIPTION_REQUIRED",
            "message": "An active subscription plan is required to clip videos. Choose a plan to continue.",
            "redirect": "/plans",
        },
    )


def require_owned_project(
    db: Session, project_id: str, user: db_ops.User
) -> db_ops.Project:
    """Fetch ``project_id`` and enforce strict ownership (IDOR protection)."""
    project = db_ops.get_project(db, project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )
    if not user.is_admin and project.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this project.",
        )
    return project
