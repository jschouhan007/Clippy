"""Clip analytics CRUD and aggregated performance insights endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import get_db, require_owned_project, require_subscribed_user
from viralcut.projects import db as db_ops

router = APIRouter(tags=["analytics"])


class AnalyticsCreateRequest(BaseModel):
    """Payload to record performance stats for a clip."""

    project_id: str
    clip_id: str
    platform: str = "tiktok"
    style_preset: str | None = None
    caption_style: str | None = None
    visual_effect: str | None = None
    duration: float | None = None
    views: int = Field(default=0, ge=0)
    likes: int = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    shares: int = Field(default=0, ge=0)
    watch_time_avg: float | None = Field(default=None, ge=0.0)
    completion_rate: float | None = Field(default=None, ge=0.0, le=2.0)
    is_winner: bool = False
    notes: str | None = None


def _format_analytics(row: db_ops.ClipAnalytics) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "clip_id": row.clip_id,
        "platform": row.platform,
        "style_preset": row.style_preset,
        "caption_style": row.caption_style,
        "visual_effect": row.visual_effect,
        "duration": row.duration,
        "views": row.views,
        "likes": row.likes,
        "comments": row.comments,
        "shares": row.shares,
        "watch_time_avg": row.watch_time_avg,
        "completion_rate": row.completion_rate,
        "is_winner": row.is_winner,
        "notes": row.notes,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


@router.get("/analytics/summary")
def analytics_summary(
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return aggregated analytics & ranking feedback signals scoped to owner (or all for admin)."""
    return db_ops.get_analytics_summary(db, user_id=None if user.is_admin else user.id)


@router.get("/analytics")
def list_all_analytics(
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List clip analytics entries newest first scoped to owner."""
    return [_format_analytics(r) for r in db_ops.list_clip_analytics(db, user_id=None if user.is_admin else user.id)]


@router.get("/projects/{project_id}/analytics")
def list_project_analytics(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List analytics entries for a single project."""
    require_owned_project(db, project_id, user)
    return [_format_analytics(r) for r in db_ops.list_clip_analytics(db, project_id=project_id)]


@router.post("/analytics", status_code=status.HTTP_201_CREATED)
def log_clip_analytics(
    payload: AnalyticsCreateRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Record clip views/engagement to feed back into ranking & style recommendations."""
    require_owned_project(db, payload.project_id, user)
    row = db_ops.record_clip_analytics(
        db,
        project_id=payload.project_id,
        clip_id=payload.clip_id,
        platform=payload.platform,
        style_preset=payload.style_preset,
        caption_style=payload.caption_style,
        visual_effect=payload.visual_effect,
        duration=payload.duration,
        views=payload.views,
        likes=payload.likes,
        comments=payload.comments,
        shares=payload.shares,
        watch_time_avg=payload.watch_time_avg,
        completion_rate=payload.completion_rate,
        is_winner=payload.is_winner,
        notes=payload.notes,
    )
    db.commit()
    db.refresh(row)
    return _format_analytics(row)


@router.delete("/analytics/{record_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_analytics_record(
    record_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> None:
    """Remove an analytics entry (ownership checked)."""
    row = db.get(db_ops.ClipAnalytics, record_id)
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analytics entry not found.")
    require_owned_project(db, row.project_id, user)
    db.delete(row)
    db.commit()
