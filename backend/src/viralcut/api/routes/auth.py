"""Authentication endpoints: local email/password + Google OAuth2 (PKCE)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    _extract_raw_session_token,
    get_current_settings,
    get_current_user,
    get_db,
    get_optional_user,
    resolve_user_entitlement,
)
from viralcut.core.config import Settings
from viralcut.core.logging import get_logger
from viralcut.core.security import (
    OAUTH_STATE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    auth_rate_limiter,
    hash_password,
    hash_token,
    safe_relative_redirect,
    sign_payload,
    verify_password,
    verify_signed_payload,
)
from viralcut.projects import db as db_ops

_logger = get_logger("api.auth")

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(default="", max_length=120)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


def _trusted_proxies_set(settings: Settings | None) -> set[str]:
    raw = getattr(settings, "trusted_proxies", None) if settings is not None else None
    if not raw:
        return set()
    if isinstance(raw, str):
        return {p.strip() for p in raw.split(",") if p.strip()}
    return {str(p).strip() for p in raw if str(p).strip()}


def _is_trusted_proxy(peer: str, trusted: set[str]) -> bool:
    return "*" in trusted or peer in trusted


def _client_ip(request: Request, settings: Settings | None = None) -> str:
    peer = request.client.host if request.client else "unknown"
    trusted = _trusted_proxies_set(settings)
    if _is_trusted_proxy(peer, trusted):
        forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return peer


def _is_secure_request(request: Request, settings: Settings) -> bool:
    if settings.cookie_secure:
        return True
    if request.url.scheme == "https":
        return True
    peer = request.client.host if request.client else ""
    if _is_trusted_proxy(peer, _trusted_proxies_set(settings)):
        proto = request.headers.get("X-Forwarded-Proto", "").lower()
        return proto == "https"
    return False


def _is_cross_origin_request(request: Request) -> bool:
    origin = (request.headers.get("Origin") or "").strip()
    if not origin:
        return False
    origin_netloc = urlsplit(origin).netloc.lower()
    req_host = (request.headers.get("Host") or request.url.netloc or "").strip().lower()
    return bool(origin_netloc and req_host and origin_netloc != req_host)


def _should_return_session_token(request: Request, settings: Settings) -> bool:
    return settings.cookie_samesite == "none" or _is_cross_origin_request(request)


def _set_session_cookie(
    response: Response,
    raw_token: str,
    request: Request,
    settings: Settings,
) -> None:
    samesite = settings.cookie_samesite
    secure = _is_secure_request(request, settings)
    origin = (request.headers.get("Origin") or "").strip().lower()
    host = (request.url.hostname or "").strip().lower()
    if origin.startswith("https://") and host in {"127.0.0.1", "localhost", "::1"}:
        # Chromium treats loopback as a trustworthy origin, allowing SameSite=None; Secure cookies
        # so Admin <video>/<img> tags work directly against Local PC from HTTPS Vercel.
        samesite = "none"
        secure = True
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        samesite=samesite,
        secure=secure,
        max_age=max(3600, settings.session_ttl_hours * 3600),
        path="/",
    )


def _serialize_user(db: Session, user: db_ops.User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "auth_provider": user.auth_provider,
        "avatar_url": user.avatar_url,
        "is_admin": bool(user.is_admin),
        "is_active": bool(user.is_active),
        "entitlement": resolve_user_entitlement(db, user),
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _issue_session(
    db: Session,
    user: db_ops.User,
    request: Request,
    response: Response,
    settings: Settings,
) -> str:
    raw_token = secrets.token_urlsafe(32)
    db_ops.create_user_session(
        db,
        user_id=user.id,
        token_hash=hash_token(raw_token),
        ttl_hours=settings.session_ttl_hours,
        ip_address=_client_ip(request, settings),
        user_agent=request.headers.get("User-Agent"),
    )
    user.last_login_at = db_ops._utcnow()
    db.commit()
    _set_session_cookie(response, raw_token, request, settings)
    return raw_token


def _google_enabled(settings: Settings) -> bool:
    return bool(
        (settings.google_client_id or "").strip()
        and (settings.google_client_secret or "").strip()
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_account(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Create a standard subscriber account and issue an HttpOnly session cookie."""
    ip = _client_ip(request, settings)
    allowed, retry_after = auth_rate_limiter.check(f"reg:{ip}", limit=10, window_seconds=300)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many signup attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    site_cfg = db_ops.get_site_settings(db)
    if not site_cfg.get("allow_signups", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="New registrations are currently disabled by the administrator.",
        )

    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@", 1)[-1]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enter a valid email address.")

    if db_ops.is_email_admin_allowlisted(db, email, settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This email is reserved for verified Google Admin sign-in.",
        )

    existing = db_ops.get_user_by_email(db, email)
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists. Please sign in.",
        )

    user = db_ops.create_user(
        db,
        email=email,
        full_name=payload.full_name.strip() or email.split("@", 1)[0],
        password_hash=hash_password(payload.password),
        auth_provider="local",
        is_admin=False,
        is_active=True,
    )
    raw_token = _issue_session(db, user, request, response, settings)
    out: dict[str, Any] = {"authenticated": True, "user": _serialize_user(db, user)}
    if _should_return_session_token(request, settings):
        out["session_token"] = raw_token
    return out


@router.post("/login")
def login_account(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Verify email/password credentials (user or admin) and set HttpOnly session cookie."""
    email = payload.email.strip().lower()
    ip = _client_ip(request, settings)
    allowed, retry_after = auth_rate_limiter.check(
        f"login:{ip}:{email}", limit=12, window_seconds=300
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please wait a few minutes.",
            headers={"Retry-After": str(retry_after)},
        )

    user = db_ops.get_user_by_email(db, email)
    if user is None or not verify_password(payload.password, user.password_hash):
        reason = (
            "user_not_found"
            if user is None
            else ("no_password_hash" if not user.password_hash else "password_mismatch")
        )
        _logger.warning("Failed login attempt for email=%s reason=%s", email, reason)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been suspended by an administrator.",
        )

    raw_token = _issue_session(db, user, request, response, settings)
    out: dict[str, Any] = {"authenticated": True, "user": _serialize_user(db, user)}
    if _should_return_session_token(request, settings):
        out["session_token"] = raw_token
    return out


@router.post("/logout")
def logout_account(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Revoke server session in SQLite and clear the session cookie."""
    raw_token = _extract_raw_session_token(request)
    if raw_token:
        db_ops.revoke_session(db, hash_token(raw_token))
        db.commit()
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    user: db_ops.User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, bool]:
    """Update authenticated user's password and rotate active sessions."""
    if user.password_hash and not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )
    user.password_hash = hash_password(payload.new_password)
    if user.auth_provider == "google":
        user.auth_provider = "both"
    db_ops.revoke_all_user_sessions(db, user.id)
    raw_token = _issue_session(db, user, request, response, settings)
    out: dict[str, Any] = {"ok": True}
    if _should_return_session_token(request, settings):
        out["session_token"] = raw_token
    return out


@router.get("/me")
def get_me(
    user: db_ops.User | None = Depends(get_optional_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return authenticated user profile & server-verified subscription status."""
    google_ready = _google_enabled(settings)
    if user is None:
        return {
            "authenticated": False,
            "user": None,
            "google_oauth_enabled": google_ready,
        }
    return {
        "authenticated": True,
        "user": _serialize_user(db, user),
        "google_oauth_enabled": google_ready,
    }


def _resolve_google_redirect_uri(request: Request, settings: Settings) -> str:
    if settings.google_redirect_uri and settings.google_redirect_uri.strip():
        return settings.google_redirect_uri.strip()
    base = settings.public_app_url.rstrip("/")
    return f"{base}/api/v1/auth/google/callback"


@router.get("/google/start")
def google_oauth_start(
    request: Request,
    next: str | None = Query(default=None),
    settings: Settings = Depends(get_current_settings),
) -> RedirectResponse:
    """Start Google OAuth 2.0 Authorization Code + PKCE flow."""
    if not _google_enabled(settings):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Sign-In is not configured yet (set VIRALCUT_GOOGLE_CLIENT_ID and VIRALCUT_GOOGLE_CLIENT_SECRET).",
        )

    state = secrets.token_urlsafe(24)
    code_verifier = secrets.token_urlsafe(48)
    challenge_digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(challenge_digest).decode("ascii").rstrip("=")
    redirect_uri = _resolve_google_redirect_uri(request, settings)
    safe_next = safe_relative_redirect(next, fallback="/studio")

    cookie_payload = json.dumps({
        "state": state,
        "verifier": code_verifier,
        "next": safe_next,
        "ts": int(time.time()),
    })
    signed = sign_payload(cookie_payload, settings.resolved_session_secret())

    query = urlencode({
        "client_id": settings.google_client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    resp = RedirectResponse(
        url=f"https://accounts.google.com/o/oauth2/v2/auth?{query}",
        status_code=status.HTTP_302_FOUND,
    )
    resp.set_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        value=signed,
        httponly=True,
        samesite="lax",
        secure=_is_secure_request(request, settings),
        max_age=600,
        path="/",
    )
    return resp


@router.get("/google/callback")
def google_oauth_callback(
    request: Request,
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> RedirectResponse:
    """Verify Google OAuth state + PKCE, validate Google profile server-side, and log user in."""
    app_base = settings.public_app_url.rstrip("/")

    def _fail_redirect(reason: str) -> RedirectResponse:
        r = RedirectResponse(
            url=f"{app_base}/login?error={urlencode({'m': reason})[2:]}",
            status_code=status.HTTP_302_FOUND,
        )
        r.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        return r

    if error:
        return _fail_redirect("Google sign-in was cancelled or denied.")
    if not _google_enabled(settings) or not code or not state:
        return _fail_redirect("Invalid Google sign-in callback.")

    raw_cookie = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
    verified_json = verify_signed_payload(raw_cookie, settings.resolved_session_secret())
    if not verified_json:
        return _fail_redirect("Sign-in session expired. Please try again.")

    try:
        state_data = json.loads(verified_json)
        expected_state = str(state_data["state"])
        code_verifier = str(state_data["verifier"])
        issued_ts = int(state_data["ts"])
        next_path = safe_relative_redirect(state_data.get("next"), fallback="/studio")
    except Exception:
        return _fail_redirect("Corrupted OAuth state.")

    if not hmac.compare_digest(state, expected_state) or (time.time() - issued_ts) > 600:
        return _fail_redirect("OAuth CSRF state validation failed.")

    import httpx

    redirect_uri = _resolve_google_redirect_uri(request, settings)
    try:
        with httpx.Client(timeout=15.0) as client:
            tok_resp = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "code": code,
                    "code_verifier": code_verifier,
                    "grant_type": "authorization_code",
                    "redirect_uri": redirect_uri,
                },
            )
            if tok_resp.status_code != 200:
                _logger.warning("Google token exchange failed: %s", tok_resp.text[:200])
                return _fail_redirect("Failed to verify Google authorization code.")
            access_token = tok_resp.json().get("access_token")
            if not access_token:
                return _fail_redirect("Missing access token from Google.")

            info_resp = client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if info_resp.status_code != 200:
                return _fail_redirect("Failed to fetch verified Google profile.")
            profile = info_resp.json()
    except Exception as exc:
        _logger.error("Google OAuth network error: %s", exc)
        return _fail_redirect("Network error contacting Google authentication service.")

    if not profile.get("email_verified"):
        return _fail_redirect("Google account email is not verified.")

    sub = str(profile.get("sub") or "").strip()
    email = str(profile.get("email") or "").strip().lower()
    full_name = str(profile.get("name") or email.split("@", 1)[0]).strip()
    avatar_url = str(profile.get("picture") or "").strip() or None
    if not sub or not email:
        return _fail_redirect("Google profile missing required identity fields.")

    is_allowlisted_admin = db_ops.is_email_admin_allowlisted(db, email, settings)
    user = db_ops.get_user_by_google_sub(db, sub) or db_ops.get_user_by_email(db, email)
    if user is None:
        site_cfg = db_ops.get_site_settings(db)
        if not site_cfg.get("allow_signups", True) and not is_allowlisted_admin:
            return _fail_redirect("New signups are currently closed.")
        user = db_ops.create_user(
            db,
            email=email,
            full_name=full_name,
            password_hash=None,
            auth_provider="google",
            google_sub=sub,
            avatar_url=avatar_url,
            is_admin=is_allowlisted_admin,
            is_active=True,
        )
    else:
        if user.google_sub and user.google_sub != sub:
            return _fail_redirect("Google account identity mismatch.")
        if is_allowlisted_admin:
            user.is_admin = True
            user.is_active = True
        elif not user.is_active:
            return _fail_redirect("Account is suspended. Contact support.")
        user.google_sub = user.google_sub or sub
        if avatar_url:
            user.avatar_url = avatar_url
        if user.auth_provider == "local":
            user.auth_provider = "both" if user.password_hash else "google"

    if user.is_admin:
        dest_path = "/admin"
    else:
        ent = resolve_user_entitlement(db, user)
        dest_path = next_path if ent["has_access"] else "/plans"

    raw_session_token = secrets.token_urlsafe(32)
    db_ops.create_user_session(
        db,
        user_id=user.id,
        token_hash=hash_token(raw_session_token),
        ttl_hours=settings.session_ttl_hours,
        ip_address=_client_ip(request, settings),
        user_agent=request.headers.get("User-Agent"),
    )
    user.last_login_at = db_ops._utcnow()
    db.commit()

    resp = RedirectResponse(url=f"{app_base}{dest_path}", status_code=status.HTTP_302_FOUND)
    _set_session_cookie(resp, raw_session_token, request, settings)
    resp.delete_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
    return resp
