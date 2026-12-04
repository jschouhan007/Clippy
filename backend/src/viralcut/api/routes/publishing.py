"""Direct social upload and credential storage endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    get_current_user,
    get_db,
    require_owned_project,
    require_subscribed_user,
)
from viralcut.projects import db as db_ops
from viralcut.publishing.social import SOCIAL_PLATFORMS, upload_to_social_platform

router = APIRouter(prefix="/publishing", tags=["publishing"])


def _accounts_key(user_id: str) -> str:
    return f"social_publish_accounts:{user_id}"


class SocialAccountSaveRequest(BaseModel):
    """Optional BYO OAuth credential payload (stored locally in SQLite)."""

    platform: str
    account_label: str = ""
    access_token: str = Field(..., min_length=4)
    ig_user_id: str | None = None


class SocialUploadRequest(BaseModel):
    """Request to directly publish a rendered clip to a connected social platform."""

    project_id: str
    job_id: str
    clip_index: int = Field(default=0, ge=0)
    clip_id: str | None = None
    platform: str = "youtube_shorts"
    title: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    privacy_status: str = "private"
    public_video_url: str | None = None


def _format_publish(rec: db_ops.PublishRecord) -> dict[str, Any]:
    return {
        "id": rec.id,
        "project_id": rec.project_id,
        "clip_id": rec.clip_id,
        "platform": rec.platform,
        "title": rec.title,
        "status": rec.status,
        "remote_id": rec.remote_id,
        "remote_url": rec.remote_url,
        "error": rec.error,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    }


@router.get("/platforms")
def list_supported_platforms(user: db_ops.User = Depends(require_subscribed_user)) -> dict[str, Any]:
    """Return supported social upload platforms and API credential hints."""
    return SOCIAL_PLATFORMS


@router.get("/accounts")
def list_connected_accounts(
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return masked connection status for user's own OAuth social credentials."""
    saved = db_ops.get_user_preference(db, _accounts_key(user.id)) or {}
    masked: dict[str, Any] = {}
    for plat in SOCIAL_PLATFORMS:
        creds = saved.get(plat) or {}
        tok = creds.get("access_token") or ""
        masked[plat] = {
            "connected": bool(tok),
            "account_label": creds.get("account_label") or "",
            "token_preview": f"...{tok[-6:]}" if len(tok) > 6 else ("set" if tok else ""),
            "ig_user_id": creds.get("ig_user_id") or "",
        }
    return masked


@router.post("/accounts")
def save_connected_account(
    payload: SocialAccountSaveRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Save optional OAuth credentials locally scoped to current user."""
    plat = payload.platform.lower()
    if plat not in SOCIAL_PLATFORMS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported platform '{payload.platform}'.",
        )
    key = _accounts_key(user.id)
    saved = db_ops.get_user_preference(db, key) or {}
    saved[plat] = {
        "account_label": payload.account_label.strip(),
        "access_token": payload.access_token.strip(),
        "ig_user_id": (payload.ig_user_id or "").strip(),
    }
    db_ops.save_user_preference(db, key, saved)
    db.commit()
    return {"platform": plat, "connected": True, "account_label": payload.account_label.strip()}


@router.delete("/accounts/{platform}", status_code=status.HTTP_204_NO_CONTENT)
def disconnect_account(
    platform: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> None:
    """Remove saved credentials for a platform."""
    key = _accounts_key(user.id)
    saved = db_ops.get_user_preference(db, key) or {}
    saved.pop(platform.lower(), None)
    db_ops.save_user_preference(db, key, saved)
    db.commit()


@router.get("/history")
def get_publish_history(
    project_id: str | None = None,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List direct social upload attempts newest first scoped to owner."""
    if project_id:
        require_owned_project(db, project_id, user)
    return [
        _format_publish(r)
        for r in db_ops.list_publish_records(
            db, project_id=project_id, user_id=None if user.is_admin else user.id
        )
    ]


@router.post("/upload")
def publish_rendered_clip(
    payload: SocialUploadRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Directly publish a rendered clip MP4 to YouTube Shorts, TikTok, or Instagram Reels."""
    require_owned_project(db, payload.project_id, user)
    job = db_ops.get_render_job(db, payload.job_id)
    if not job or job.status != "done" or job.project_id != payload.project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Completed render job not found.",
        )
    outputs = job.output_paths_json or []
    if payload.clip_index >= len(outputs):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Clip index {payload.clip_index} out of range.",
        )
    video_path = Path(outputs[payload.clip_index])
    saved = db_ops.get_user_preference(db, _accounts_key(user.id)) or {}
    plat = payload.platform.lower()
    creds = saved.get(plat) or {}

    outcome = upload_to_social_platform(
        platform=plat,
        video_path=video_path,
        title=payload.title,
        description=payload.description,
        tags=payload.tags,
        privacy_status=payload.privacy_status,
        credentials=creds,
        public_video_url=payload.public_video_url,
    )

    rec = db_ops.create_publish_record(
        db,
        project_id=payload.project_id,
        clip_id=payload.clip_id,
        platform=plat,
        title=payload.title,
        status=outcome.status,
        remote_id=outcome.remote_id,
        remote_url=outcome.remote_url,
        error=outcome.error,
        metadata={"tags": payload.tags, "privacy_status": payload.privacy_status},
    )
    db.commit()
    db.refresh(rec)
    return _format_publish(rec)
