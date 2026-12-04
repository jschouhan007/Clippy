"""Public unauthenticated endpoints for the ClipCat AI landing page and showcase clips."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from viralcut.api.deps import get_current_settings, get_db
from viralcut.core.config import Settings
from viralcut.projects import db as db_ops

router = APIRouter(prefix="/public", tags=["public"])


def _safe_showcase_file(raw_path: str | None, exports_dir: Path) -> Path | None:
    if not raw_path:
        return None
    try:
        resolved = Path(raw_path).resolve()
        base = exports_dir.resolve()
        resolved.relative_to(base)
        return resolved if resolved.is_file() else None
    except Exception:
        return None


def _format_public_clip(clip: db_ops.LandingClip) -> dict[str, Any]:
    return {
        "id": clip.id,
        "title": clip.title,
        "description": clip.description,
        "category": clip.category,
        "aspect_ratio": clip.aspect_ratio,
        "duration_seconds": clip.duration_seconds,
        "views_label": clip.views_label,
        "is_featured": bool(clip.is_featured),
        "sort_order": clip.sort_order,
        "video_url": f"/api/v1/public/showcase/{clip.id}/video",
        "thumbnail_url": (
            f"/api/v1/public/showcase/{clip.id}/thumbnail" if clip.thumbnail_path else None
        ),
        "created_at": clip.created_at.isoformat() if clip.created_at else None,
    }


@router.get("/landing")
def get_public_landing(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return safe public landing copy, active subscription plans, and showcase clips."""
    site = db_ops.get_site_settings(db)
    plans = [
        {
            "id": p.id,
            "name": p.name,
            "tagline": p.tagline,
            "price_monthly_cents": p.price_monthly_cents,
            "currency": p.currency,
            "max_clips_per_month": p.max_clips_per_month,
            "max_projects": p.max_projects,
            "max_video_minutes": p.max_video_minutes,
            "features": p.features_json or [],
        }
        for p in db_ops.list_subscription_plans(db, active_only=True)
    ]
    clips = [
        _format_public_clip(c)
        for c in db_ops.list_landing_clips(db, published_only=True)
    ]
    return {
        "site": site,
        "plans": plans,
        "showcase_clips": clips,
        "google_oauth_enabled": bool(
            (settings.google_client_id or "").strip()
            and (settings.google_client_secret or "").strip()
        ),
    }


@router.get("/showcase/{clip_id}/video")
def stream_showcase_video(
    clip_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Stream a published landing page showcase clip (scoped strictly inside exports_dir)."""
    clip = db.get(db_ops.LandingClip, clip_id)
    if clip is None or not clip.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Showcase clip not found.")
    path = _safe_showcase_file(clip.video_path, settings.resolved_exports_dir())
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Showcase video file missing.")
    media_type = "video/webm" if path.suffix.lower() == ".webm" else "video/mp4"
    return FileResponse(str(path), media_type=media_type)


@router.get("/showcase/{clip_id}/thumbnail")
def get_showcase_thumbnail(
    clip_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve the thumbnail image for a published landing showcase clip."""
    clip = db.get(db_ops.LandingClip, clip_id)
    if clip is None or not clip.is_published:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Showcase clip not found.")
    path = _safe_showcase_file(clip.thumbnail_path, settings.resolved_exports_dir())
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Showcase thumbnail missing.")
    return FileResponse(str(path), media_type="image/jpeg")
