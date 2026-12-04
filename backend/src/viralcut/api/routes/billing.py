"""Subscription plans, checkout, promo redemption, and verified billing webhook endpoints."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    get_current_settings,
    get_current_user,
    get_db,
    resolve_user_entitlement,
)
from viralcut.core.config import Settings
from viralcut.core.security import auth_rate_limiter, hash_token
from viralcut.projects import db as db_ops

router = APIRouter(prefix="/billing", tags=["billing"])


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_id: str = Field(..., min_length=1, max_length=64)
    notes: str = Field(default="", max_length=255)


class RedeemPromoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=4, max_length=64)


def _format_plan(plan: db_ops.SubscriptionPlan) -> dict[str, Any]:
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
        "sort_order": plan.sort_order,
    }


@router.get("/plans")
def list_plans(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List active subscription tiers."""
    return [_format_plan(p) for p in db_ops.list_subscription_plans(db, active_only=True)]


@router.get("/my-subscription")
def my_subscription(
    user: db_ops.User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return server-verified entitlement state + billing mode."""
    entitlement = resolve_user_entitlement(db, user)
    site_cfg = db_ops.get_site_settings(db)
    return {
        "entitlement": entitlement,
        "stripe_enabled": bool((settings.stripe_secret_key or "").strip()),
        "payment_instructions": site_cfg.get("payment_instructions", ""),
    }


@router.post("/checkout")
def start_plan_checkout(
    payload: CheckoutRequest,
    user: db_ops.User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Start server-side subscription checkout or submit a pending plan request for admin approval.

    Client requests can NEVER directly activate a paid subscription.
    """
    if user.is_admin:
        return {
            "status": "admin_unlimited",
            "message": "Admin accounts already have unlimited access.",
            "checkout_url": None,
        }

    plan = db.get(db_ops.SubscriptionPlan, payload.plan_id.strip())
    if plan is None or not plan.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Subscription plan '{payload.plan_id}' is unavailable.",
        )

    stripe_key = (settings.stripe_secret_key or "").strip()
    if stripe_key:
        import httpx

        app_base = settings.public_app_url.rstrip("/")
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://api.stripe.com/v1/checkout/sessions",
                headers={"Authorization": f"Bearer {stripe_key}"},
                data={
                    "mode": "subscription",
                    "customer_email": user.email,
                    "client_reference_id": user.id,
                    "success_url": f"{app_base}/studio?checkout=success",
                    "cancel_url": f"{app_base}/plans?checkout=cancelled",
                    "line_items[0][quantity]": "1",
                    "line_items[0][price_data][currency]": plan.currency.lower(),
                    "line_items[0][price_data][unit_amount]": str(plan.price_monthly_cents),
                    "line_items[0][price_data][recurring][interval]": "month",
                    "line_items[0][price_data][product_data][name]": f"ClipCat AI — {plan.name}",
                    "metadata[user_id]": user.id,
                    "metadata[plan_id]": plan.id,
                },
            )
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Payment processor checkout creation failed.",
                )
            session_obj = resp.json()
            return {
                "status": "redirect",
                "checkout_url": session_obj.get("url"),
                "message": "Redirecting to secure checkout...",
            }

    # Self-hosted / manual approval mode: record a pending_payment subscription for Admin verification
    existing_pending = db.scalars(
        select(db_ops.UserSubscription).where(
            db_ops.UserSubscription.user_id == user.id,
            db_ops.UserSubscription.status == "pending_payment",
        )
    ).all()
    for row in existing_pending:
        row.status = "cancelled"

    pending = db_ops.UserSubscription(
        user_id=user.id,
        plan_id=plan.id,
        status="pending_payment",
        payment_provider="manual",
        notes=payload.notes.strip() or f"User requested {plan.name} plan",
    )
    db.add(pending)
    db.commit()
    return {
        "status": "pending_payment",
        "subscription_id": pending.id,
        "plan_id": plan.id,
        "checkout_url": None,
        "message": (
            f"Subscription request for '{plan.name}' submitted! An administrator will activate your "
            "account shortly, or redeem an activation code below for instant access."
        ),
    }


@router.post("/redeem-code")
def redeem_promo_code(
    payload: RedeemPromoRequest,
    request: Request,
    user: db_ops.User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Redeem an admin-issued single/limited-use activation code."""
    ip = request.client.host if request.client else "unknown"
    allowed, retry_after = auth_rate_limiter.check(
        f"promo:{ip}:{user.id}", limit=8, window_seconds=300
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many code attempts. Please wait a few minutes.",
            headers={"Retry-After": str(retry_after)},
        )

    code_hash = hash_token(payload.code.strip().upper())
    promo = db.scalars(
        select(db_ops.PromoCode).where(db_ops.PromoCode.code_hash == code_hash)
    ).first()
    if promo is None or not promo.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or inactive activation code.",
        )
    exp = db_ops.ensure_utc(promo.expires_at)
    if exp is not None and exp <= db_ops._utcnow():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This activation code has expired.",
        )
    if promo.uses_count >= promo.max_uses:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This activation code has already been used.",
        )

    promo.uses_count += 1
    if promo.uses_count >= promo.max_uses:
        promo.is_active = False

    sub = db_ops.activate_user_subscription(
        db,
        user_id=user.id,
        plan_id=promo.plan_id,
        duration_days=promo.duration_days,
        payment_provider="promo_code",
        external_ref=promo.id,
        notes=f"Redeemed code {promo.code_hint}",
    )
    db.commit()
    return {
        "status": "active",
        "subscription_id": sub.id,
        "entitlement": resolve_user_entitlement(db, user),
        "message": "Activation code redeemed! Full access unlocked.",
    }


@router.post("/webhook/stripe")
async def stripe_webhook(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, bool]:
    """HMAC-verified Stripe webhook to activate paid subscriptions cleanly."""
    wh_secret = (settings.stripe_webhook_secret or "").strip()
    if not wh_secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Webhook unconfigured.")

    sig_header = request.headers.get("Stripe-Signature", "")
    raw_body = await request.body()
    parts = dict(item.split("=", 1) for item in sig_header.split(",") if "=" in item)
    ts_str = parts.get("t", "")
    v1_sig = parts.get("v1", "")
    if not ts_str or not v1_sig:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Stripe signature.")

    try:
        ts_int = int(ts_str)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid timestamp.") from exc
    if abs(time.time() - ts_int) > 300:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Stale webhook timestamp.")

    signed_payload = f"{ts_str}.".encode("utf-8") + raw_body
    expected_sig = hmac.new(wh_secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, v1_sig):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Signature mismatch.")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed Stripe webhook JSON payload.",
        ) from exc
    if not isinstance(event, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Stripe webhook payload must be a JSON object.",
        )
    if event.get("type") == "checkout.session.completed":
        obj = (event.get("data") or {}).get("object") or {}
        meta = obj.get("metadata") or {}
        uid = meta.get("user_id") or obj.get("client_reference_id")
        plan_id = meta.get("plan_id")
        event_id = str(event.get("id") or obj.get("id") or "").strip() or None
        if uid and plan_id and db_ops.get_user(db, uid):
            if event_id:
                existing = db.scalar(
                    select(db_ops.UserSubscription.id)
                    .where(db_ops.UserSubscription.external_ref == event_id)
                    .limit(1)
                )
                if existing is not None:
                    return {"received": True}
            db_ops.activate_user_subscription(
                db,
                user_id=uid,
                plan_id=plan_id,
                duration_days=31,
                payment_provider="stripe",
                external_ref=event_id,
                notes="Activated via verified Stripe Checkout",
            )
            db.commit()
    return {"received": True}
