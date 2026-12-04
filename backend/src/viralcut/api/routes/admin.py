"""Strict administrator command center endpoints (users, subscriptions, landing showcase, site settings)."""

from __future__ import annotations

import re
import secrets
import shutil
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from viralcut.api.deps import get_current_settings, get_db, require_admin
from viralcut.api.routes.public import _safe_showcase_file
from viralcut.core.config import Settings
from viralcut.core.doctor import detect_all
from viralcut.core.ffmpeg import detect_hw_encoder
from viralcut.core.security import hash_password, hash_token, mask_code_hint
from viralcut.ingest.probe import probe_media
from viralcut.projects import db as db_ops

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


class AdminUserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, max_length=120)
    is_active: bool | None = None
    is_admin: bool | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=128)


class AdminGoogleAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=5, max_length=255)
    notes: str = Field(default="", max_length=200)


class AdminSubscriptionGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(default="activate", pattern="^(activate|revoke)$")
    plan_id: str = Field(default="pro", min_length=1, max_length=64)
    duration_days: int = Field(default=30, ge=1, le=3650)
    notes: str = Field(default="", max_length=255)


class AdminPlanUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    tagline: str | None = Field(default=None, max_length=255)
    price_monthly_cents: int | None = Field(default=None, ge=0, le=1_000_000)
    max_clips_per_month: int | None = Field(default=None, ge=-1, le=100_000)
    max_projects: int | None = Field(default=None, ge=-1, le=100_000)
    max_video_minutes: int | None = Field(default=None, ge=1, le=10_000)
    features: list[str] | None = None
    is_active: bool | None = None


class AdminPromoCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str = Field(default="pro", min_length=1, max_length=64)
    duration_days: int = Field(default=30, ge=1, le=3650)
    max_uses: int = Field(default=1, ge=1, le=1000)
    expires_days: int | None = Field(default=90, ge=1, le=3650)
    custom_code: str | None = Field(default=None, min_length=4, max_length=40)


class AdminSiteSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hero_badge: str | None = Field(default=None, max_length=120)
    hero_title: str | None = Field(default=None, max_length=200)
    hero_subtitle: str | None = Field(default=None, max_length=600)
    cta_primary_text: str | None = Field(default=None, max_length=80)
    payment_instructions: str | None = Field(default=None, max_length=500)
    support_email: str | None = Field(default=None, max_length=160)
    allow_signups: bool | None = None
    maintenance_mode: bool | None = None


class ShowcaseFromRenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(..., min_length=1, max_length=64)
    clip_index: int = Field(default=0, ge=0, le=50)
    title: str = Field(..., min_length=1, max_length=160)
    description: str = Field(default="", max_length=500)
    category: str = Field(default="Viral Shorts", max_length=64)
    views_label: str = Field(default="Cut with ClipCat AI", max_length=64)
    aspect_ratio: str = Field(default="9:16", max_length=16)
    is_featured: bool = True
    is_published: bool = True
    sort_order: int = Field(default=0, ge=0, le=9999)


class ShowcaseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=500)
    category: str | None = Field(default=None, max_length=64)
    views_label: str | None = Field(default=None, max_length=64)
    aspect_ratio: str | None = Field(default=None, max_length=16)
    is_featured: bool | None = None
    is_published: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=9999)


def _format_admin_showcase(c: db_ops.LandingClip) -> dict[str, Any]:
    return {
        "id": c.id,
        "title": c.title,
        "description": c.description,
        "category": c.category,
        "source_project_id": c.source_project_id,
        "aspect_ratio": c.aspect_ratio,
        "duration_seconds": c.duration_seconds,
        "views_label": c.views_label,
        "is_featured": bool(c.is_featured),
        "is_published": bool(c.is_published),
        "sort_order": c.sort_order,
        "video_url": f"/api/v1/public/showcase/{c.id}/video",
        "thumbnail_url": (
            f"/api/v1/public/showcase/{c.id}/thumbnail" if c.thumbnail_path else None
        ),
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def _format_admin_user(
    db: Session, u: db_ops.User, settings: Settings | None = None
) -> dict[str, Any]:
    active_sub = db_ops.get_active_subscription(db, u.id)
    latest_sub = active_sub or db_ops.get_latest_subscription(db, u.id)
    plan = db.get(db_ops.SubscriptionPlan, latest_sub.plan_id) if latest_sub else None
    project_count = (
        db.scalar(select(func.count(db_ops.Project.id)).where(db_ops.Project.user_id == u.id))
        or 0
    )
    return {
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "auth_provider": u.auth_provider,
        "is_admin": bool(u.is_admin),
        "is_protected_admin": db_ops.is_protected_admin_email(u.email, settings),
        "is_active": bool(u.is_active),
        "project_count": int(project_count),
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        "created_at": u.created_at.isoformat() if u.created_at else None,
        "subscription": (
            {
                "id": latest_sub.id,
                "plan_id": latest_sub.plan_id,
                "plan_name": plan.name if plan else latest_sub.plan_id,
                "status": latest_sub.status,
                "clips_used": int(latest_sub.clips_used_this_period or 0),
                "clips_limit": int(plan.max_clips_per_month) if plan else 0,
                "payment_provider": latest_sub.payment_provider,
                "current_period_end": (
                    latest_sub.current_period_end.isoformat()
                    if latest_sub.current_period_end
                    else None
                ),
                "notes": latest_sub.notes,
            }
            if latest_sub
            else None
        ),
    }


@router.get("/overview")
def admin_overview(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return high-level admin telemetry and active capability summary."""
    total_users = db.scalar(select(func.count(db_ops.User.id))) or 0
    active_users = db.scalar(select(func.count(db_ops.User.id)).where(db_ops.User.is_active.is_(True))) or 0
    active_subs = db.scalar(select(func.count(db_ops.UserSubscription.id)).where(db_ops.UserSubscription.status == "active")) or 0
    pending_subs = db.scalar(select(func.count(db_ops.UserSubscription.id)).where(db_ops.UserSubscription.status == "pending_payment")) or 0
    total_projects = db.scalar(select(func.count(db_ops.Project.id))) or 0
    done_jobs = db.scalar(select(func.count(db_ops.RenderJob.id)).where(db_ops.RenderJob.status == "done")) or 0
    showcase_count = db.scalar(select(func.count(db_ops.LandingClip.id))) or 0

    hw = "libx264"
    try:
        hw = detect_hw_encoder()
    except Exception:
        pass

    return {
        "total_users": int(total_users),
        "active_users": int(active_users),
        "active_subscriptions": int(active_subs),
        "pending_subscriptions": int(pending_subs),
        "total_projects": int(total_projects),
        "completed_render_jobs": int(done_jobs),
        "showcase_clips": int(showcase_count),
        "hw_encoder": hw,
        "google_oauth_enabled": bool(
            (settings.google_client_id or "").strip()
            and (settings.google_client_secret or "").strip()
        ),
        "stripe_enabled": bool((settings.stripe_secret_key or "").strip()),
        "tools": [t.as_dict() for t in detect_all()],
    }


@router.get("/users")
def admin_list_users(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> list[dict[str, Any]]:
    users = db.scalars(select(db_ops.User).order_by(db_ops.User.created_at.desc())).all()
    return [_format_admin_user(db, u, settings) for u in users]


@router.patch("/users/{user_id}")
def admin_update_user(
    user_id: str,
    payload: AdminUserUpdateRequest,
    admin_user: db_ops.User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    target = db_ops.get_user(db, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    is_protected = db_ops.is_protected_admin_email(target.email, settings)

    if payload.is_active is False and (target.id == admin_user.id or is_protected):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Protected owner and active administrator accounts cannot be suspended.",
        )

    if payload.is_admin is False and (target.id == admin_user.id or is_protected):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Protected owner and active administrator privileges cannot be removed.",
        )

    if payload.full_name is not None:
        target.full_name = payload.full_name.strip()
    if payload.is_admin is not None:
        target.is_admin = bool(payload.is_admin)
        if not target.is_admin:
            db_ops.remove_admin_allowlist_email(db, target.email, settings)
            db_ops.revoke_all_user_sessions(db, target.id)
    if payload.is_active is not None:
        target.is_active = bool(payload.is_active)
        if not target.is_active:
            db_ops.revoke_all_user_sessions(db, target.id)
    if payload.new_password is not None:
        target.password_hash = hash_password(payload.new_password)
        db_ops.revoke_all_user_sessions(db, target.id)

    db.commit()
    db.refresh(target)
    return _format_admin_user(db, target, settings)


_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def _format_admin_allowlist_entry(
    db: Session,
    entry: db_ops.AdminAllowlistEmail,
    settings: Settings,
) -> dict[str, Any]:
    user = db_ops.get_user_by_email(db, entry.email)
    return {
        "email": entry.email,
        "is_protected": bool(
            entry.is_protected or db_ops.is_protected_admin_email(entry.email, settings)
        ),
        "notes": entry.notes or "",
        "added_by": entry.added_by or "system",
        "has_signed_in": bool(user and user.google_sub),
        "auth_provider": user.auth_provider if user else "google",
        "full_name": user.full_name if user else "",
        "avatar_url": user.avatar_url if user else None,
        "last_login_at": user.last_login_at.isoformat() if user and user.last_login_at else None,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
    }


@router.get("/admin-accounts")
def admin_list_google_admins(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> list[dict[str, Any]]:
    """List all persistent Google / Core Admin accounts."""
    entries = db_ops.list_admin_allowlist_emails(db)
    return [_format_admin_allowlist_entry(db, e, settings) for e in entries]


@router.post("/admin-accounts", status_code=status.HTTP_201_CREATED)
def admin_add_google_admin(
    payload: AdminGoogleAccountRequest,
    admin_user: db_ops.User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Persistently grant Google Sign-In Admin privileges to an email address."""
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid email address.",
        )

    is_prot = db_ops.is_protected_admin_email(email, settings)
    entry = db_ops.add_admin_allowlist_email(
        db,
        email,
        added_by=admin_user.email,
        notes=payload.notes.strip() or "Added Google Admin",
        is_protected=is_prot,
    )

    user = db_ops.get_user_by_email(db, email)
    if user is None:
        user = db_ops.create_user(
            db,
            email=email,
            full_name=payload.notes.strip() or email.split("@", 1)[0],
            password_hash=None,
            auth_provider="google",
            is_admin=True,
            is_active=True,
        )
    else:
        user.is_admin = True
        user.is_active = True
        # Clear untrusted local-only password credentials if converting to verified Google Admin
        if user.auth_provider == "local" and not is_prot:
            user.password_hash = None
            user.auth_provider = "google"
            db_ops.revoke_all_user_sessions(db, user.id)

    db.commit()
    db.refresh(entry)
    return _format_admin_allowlist_entry(db, entry, settings)


@router.delete("/admin-accounts/{email}", status_code=status.HTTP_204_NO_CONTENT)
def admin_remove_google_admin(
    email: str,
    admin_user: db_ops.User = Depends(require_admin),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> None:
    """Remove a non-protected extra admin account while keeping core owners immutable."""
    norm = email.strip().lower()
    if norm == admin_user.email.lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot remove your own currently signed-in admin account.",
        )
    try:
        removed = db_ops.remove_admin_allowlist_email(db, norm, settings)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Admin email not found in allowlist.",
        )

    user = db_ops.get_user_by_email(db, norm)
    if user is not None:
        user.is_admin = False
        db_ops.revoke_all_user_sessions(db, user.id)
    db.commit()


@router.post("/users/{user_id}/subscription")
def admin_manage_subscription(
    user_id: str,
    payload: AdminSubscriptionGrantRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = db_ops.get_user(db, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if payload.action == "revoke":
        rows = db.scalars(
            select(db_ops.UserSubscription).where(
                db_ops.UserSubscription.user_id == target.id,
                db_ops.UserSubscription.status.in_(["active", "pending_payment"]),
            )
        ).all()
        for r in rows:
            r.status = "cancelled"
        db.commit()
        return _format_admin_user(db, target)

    plan = db.get(db_ops.SubscriptionPlan, payload.plan_id)
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    db_ops.activate_user_subscription(
        db,
        user_id=target.id,
        plan_id=plan.id,
        duration_days=payload.duration_days,
        payment_provider="admin_grant",
        notes=payload.notes.strip() or f"Activated by admin for {payload.duration_days}d",
    )
    db.commit()
    return _format_admin_user(db, target)


@router.get("/plans")
def admin_list_plans(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [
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
            "is_active": p.is_active,
            "sort_order": p.sort_order,
        }
        for p in db_ops.list_subscription_plans(db, active_only=False)
    ]


@router.put("/plans/{plan_id}")
def admin_update_plan(
    plan_id: str,
    payload: AdminPlanUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    plan = db.get(db_ops.SubscriptionPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    if payload.name is not None:
        plan.name = payload.name.strip()
    if payload.tagline is not None:
        plan.tagline = payload.tagline.strip()
    if payload.price_monthly_cents is not None:
        plan.price_monthly_cents = payload.price_monthly_cents
    if payload.max_clips_per_month is not None:
        plan.max_clips_per_month = payload.max_clips_per_month
    if payload.max_projects is not None:
        plan.max_projects = payload.max_projects
    if payload.max_video_minutes is not None:
        plan.max_video_minutes = payload.max_video_minutes
    if payload.features is not None:
        plan.features_json = payload.features
    if payload.is_active is not None:
        plan.is_active = payload.is_active

    db.commit()
    db.refresh(plan)
    return {
        "id": plan.id,
        "name": plan.name,
        "tagline": plan.tagline,
        "price_monthly_cents": plan.price_monthly_cents,
        "currency": plan.currency,
        "max_clips_per_month": plan.max_clips_per_month,
        "max_projects": plan.max_projects,
        "max_video_minutes": plan.max_video_minutes,
        "features": plan.features_json or [],
        "is_active": plan.is_active,
    }


@router.get("/promo-codes")
def admin_list_promo_codes(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.scalars(select(db_ops.PromoCode).order_by(db_ops.PromoCode.created_at.desc())).all()
    return [
        {
            "id": r.id,
            "code_hint": r.code_hint,
            "plan_id": r.plan_id,
            "duration_days": r.duration_days,
            "max_uses": r.max_uses,
            "uses_count": r.uses_count,
            "is_active": r.is_active,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.post("/promo-codes", status_code=status.HTTP_201_CREATED)
def admin_create_promo_code(
    payload: AdminPromoCreateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    plan = db.get(db_ops.SubscriptionPlan, payload.plan_id)
    if plan is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Plan not found.")

    raw_code = (
        payload.custom_code.strip().upper()
        if payload.custom_code
        else f"CAT-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
    )
    code_hash = hash_token(raw_code)
    existing = db.scalars(select(db_ops.PromoCode).where(db_ops.PromoCode.code_hash == code_hash)).first()
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Promo code already exists.")

    exp = (
        db_ops._utcnow() + timedelta(days=payload.expires_days)
        if payload.expires_days
        else None
    )
    row = db_ops.PromoCode(
        code_hash=code_hash,
        code_hint=mask_code_hint(raw_code),
        plan_id=plan.id,
        duration_days=payload.duration_days,
        max_uses=payload.max_uses,
        uses_count=0,
        is_active=True,
        expires_at=exp,
    )
    db.add(row)
    db.commit()
    return {
        "id": row.id,
        "code": raw_code,
        "code_hint": row.code_hint,
        "plan_id": row.plan_id,
        "duration_days": row.duration_days,
        "max_uses": row.max_uses,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
    }


@router.delete("/promo-codes/{code_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_promo_code(code_id: str, db: Session = Depends(get_db)) -> None:
    row = db.get(db_ops.PromoCode, code_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promo code not found.")
    db.delete(row)
    db.commit()


@router.get("/site-settings")
def admin_get_site_settings(db: Session = Depends(get_db)) -> dict[str, Any]:
    return db_ops.get_site_settings(db)


@router.put("/site-settings")
def admin_update_site_settings(
    payload: AdminSiteSettingsRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    updated = db_ops.save_site_settings(db, payload.model_dump(exclude_none=True))
    db.commit()
    return updated


@router.get("/renders")
def admin_list_recent_renders(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List completed rendered clips so Admin can add any clip cut by the tool onto the Landing Page."""
    jobs = db.scalars(
        select(db_ops.RenderJob)
        .where(db_ops.RenderJob.status == "done")
        .order_by(db_ops.RenderJob.created_at.desc())
        .limit(40)
    ).all()
    items: list[dict[str, Any]] = []
    for job in jobs:
        outputs = list(job.output_paths_json or [])
        if not outputs:
            continue
        proj = db_ops.get_project(db, job.project_id)
        for idx, out_str in enumerate(outputs):
            p = Path(out_str)
            if p.is_file():
                items.append(
                    {
                        "job_id": job.id,
                        "project_id": job.project_id,
                        "project_name": proj.name if proj else job.project_id[:8],
                        "clip_index": idx,
                        "filename": p.name,
                        "created_at": job.created_at.isoformat() if job.created_at else None,
                    }
                )
    return items


@router.get("/showcase")
def admin_list_showcase(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [
        _format_admin_showcase(c)
        for c in db_ops.list_landing_clips(db, published_only=False)
    ]


@router.post("/showcase/from-render", status_code=status.HTTP_201_CREATED)
def admin_add_showcase_from_render(
    payload: ShowcaseFromRenderRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Promote any clip rendered by ClipCat AI directly onto the public landing showcase."""
    job = db_ops.get_render_job(db, payload.job_id)
    if job is None or job.status != "done":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Completed render job not found.")
    outputs = list(job.output_paths_json or [])
    if payload.clip_index >= len(outputs):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip index out of range.")

    src_video = Path(outputs[payload.clip_index])
    if not src_video.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rendered video missing on disk.")

    clip_id = uuid.uuid4().hex
    showcase_dir = settings.resolved_exports_dir() / "showcase"
    showcase_dir.mkdir(parents=True, exist_ok=True)
    dest_video = showcase_dir / f"{clip_id}{src_video.suffix.lower() or '.mp4'}"
    shutil.copy2(src_video, dest_video)

    dest_thumb: Path | None = None
    candidate_thumb = src_video.with_suffix(".jpg")
    if candidate_thumb.is_file():
        dest_thumb = showcase_dir / f"{clip_id}.jpg"
        shutil.copy2(candidate_thumb, dest_thumb)

    dur_sec: float | None = None
    try:
        info = probe_media(dest_video)
        dur_sec = round(float(info.duration), 2)
    except Exception:
        pass

    row = db_ops.LandingClip(
        id=clip_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        category=payload.category.strip() or "Viral Shorts",
        source_project_id=job.project_id,
        video_path=str(dest_video.resolve()),
        thumbnail_path=str(dest_thumb.resolve()) if dest_thumb else None,
        aspect_ratio=payload.aspect_ratio.strip() or "9:16",
        duration_seconds=dur_sec,
        views_label=payload.views_label.strip() or "Cut with ClipCat AI",
        is_featured=payload.is_featured,
        is_published=payload.is_published,
        sort_order=payload.sort_order,
    )
    db.add(row)
    db.commit()
    return _format_admin_showcase(row)


@router.post("/showcase/upload", status_code=status.HTTP_201_CREATED)
async def admin_upload_showcase_clip(
    file: UploadFile = File(...),
    title: str = Form(...),
    description: str = Form(default=""),
    category: str = Form(default="Viral Shorts"),
    views_label: str = Form(default="Featured Clip"),
    aspect_ratio: str = Form(default="9:16"),
    is_featured: bool = Form(default=True),
    is_published: bool = Form(default=True),
    sort_order: int = Form(default=0),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a showcase video clip directly onto the public landing page."""
    ext = Path(file.filename or "clip.mp4").suffix.lower()
    if ext not in {".mp4", ".webm", ".mov"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported showcase format. Allowed: .mp4, .webm, .mov",
        )

    clip_id = uuid.uuid4().hex
    showcase_dir = settings.resolved_exports_dir() / "showcase"
    showcase_dir.mkdir(parents=True, exist_ok=True)
    dest_video = showcase_dir / f"{clip_id}{ext}"

    try:
        with open(dest_video, "wb") as buf:
            while True:
                chunk = await file.read(2 * 1024 * 1024)
                if not chunk:
                    break
                buf.write(chunk)
    finally:
        await file.close()

    dur_sec: float | None = None
    try:
        info = probe_media(dest_video)
        dur_sec = round(float(info.duration), 2)
    except Exception:
        dest_video.unlink(missing_ok=True)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid video file.")

    row = db_ops.LandingClip(
        id=clip_id,
        title=title.strip()[:160],
        description=description.strip()[:500],
        category=category.strip() or "Viral Shorts",
        source_project_id=None,
        video_path=str(dest_video.resolve()),
        thumbnail_path=None,
        aspect_ratio=aspect_ratio.strip() or "9:16",
        duration_seconds=dur_sec,
        views_label=views_label.strip() or "Featured Clip",
        is_featured=is_featured,
        is_published=is_published,
        sort_order=sort_order,
    )
    db.add(row)
    db.commit()
    return _format_admin_showcase(row)


@router.put("/showcase/{clip_id}")
def admin_update_showcase_clip(
    clip_id: str,
    payload: ShowcaseUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(db_ops.LandingClip, clip_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Showcase clip not found.")
    for field, val in payload.model_dump(exclude_none=True).items():
        setattr(row, field, val.strip() if isinstance(val, str) else val)
    db.commit()
    db.refresh(row)
    return _format_admin_showcase(row)


@router.delete("/showcase/{clip_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_showcase_clip(
    clip_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> None:
    row = db.get(db_ops.LandingClip, clip_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Showcase clip not found.")
    exports_dir = settings.resolved_exports_dir()
    vid = _safe_showcase_file(row.video_path, exports_dir)
    thumb = _safe_showcase_file(row.thumbnail_path, exports_dir)
    db.delete(row)
    db.commit()
    if vid is not None:
        vid.unlink(missing_ok=True)
    if thumb is not None:
        thumb.unlink(missing_ok=True)
