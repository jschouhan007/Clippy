"""Security, authorization, IDOR, subscription gating, and admin command center tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.core.security import auth_rate_limiter
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db


def _setup_app(tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, TestClient, TestClient]:
    """Return (anon_client, admin_client, user_a_client) backed by an isolated SQLite DB."""
    app_dir = tmp_path / "app"
    proj_dir = tmp_path / "projects"
    cache_dir = tmp_path / "cache"
    exports_dir = tmp_path / "exports"

    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(app_dir))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(proj_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(exports_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "boss@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "SuperAdminPass99!")
    monkeypatch.setenv("VIRALCUT_SESSION_SECRET", "test-session-secret-very-long-random-value-001")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(tmp_db_url)

    app = create_app()
    anon = TestClient(app)
    admin = TestClient(app)
    user_a = TestClient(app)

    r_admin = admin.post(
        "/api/v1/auth/login",
        json={"email": "boss@clipcat.ai", "password": "SuperAdminPass99!"},
    )
    assert r_admin.status_code == 200
    assert r_admin.json()["user"]["is_admin"] is True

    r_reg = user_a.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.com", "password": "AlicePassword123", "full_name": "Alice"},
    )
    assert r_reg.status_code == 201
    assert r_reg.json()["user"]["is_admin"] is False

    return anon, admin, user_a


def test_unauthenticated_access_blocked_everywhere(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    anon, _, _ = _setup_app(tmp_path, tmp_db_url, monkeypatch)

    # Public routes work
    assert anon.get("/api/v1/health").status_code == 200
    assert anon.get("/api/v1/public/landing").status_code == 200
    assert anon.get("/api/v1/auth/me").json()["authenticated"] is False

    # Private / Admin / Tool routes fail closed with 401
    assert anon.get("/api/v1/projects").status_code == 401
    assert anon.post("/api/v1/projects", json={"name": "Hack"}).status_code == 401
    assert anon.get("/api/v1/diagnostics").status_code == 401
    assert anon.get("/api/v1/admin/overview").status_code == 401
    assert anon.get("/api/v1/analytics/summary").status_code == 401
    assert anon.get("/api/v1/publishing/accounts").status_code == 401


def test_privilege_escalation_and_subscription_gate_cannot_be_bypassed(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    anon, admin, user_a = _setup_app(tmp_path, tmp_db_url, monkeypatch)

    # 1. Extra is_admin field during registration is strictly rejected (422)
    esc = anon.post(
        "/api/v1/auth/register",
        json={
            "email": "evil@example.com",
            "password": "EvilPassword123",
            "is_admin": True,
        },
    )
    assert esc.status_code == 422

    # 2. Unsubscribed regular user is blocked (403 on admin/diagnostics, 402 on clipping tools)
    assert user_a.get("/api/v1/admin/overview").status_code == 403
    assert user_a.get("/api/v1/diagnostics").status_code == 403
    create_res = user_a.post("/api/v1/projects", json={"name": "Blocked Project"})
    assert create_res.status_code == 402
    assert create_res.json()["detail"]["code"] == "SUBSCRIPTION_REQUIRED"

    # 3. Client calling checkout in non-Stripe mode stays pending_payment (never self-activates)
    chk = user_a.post("/api/v1/billing/checkout", json={"plan_id": "pro"})
    assert chk.status_code == 200
    assert chk.json()["status"] == "pending_payment"
    assert user_a.post("/api/v1/projects", json={"name": "Still Blocked"}).status_code == 402

    # 4. Admin creates a single-use promo code; user_a redeems it and unlocks access cleanly
    promo = admin.post(
        "/api/v1/admin/promo-codes",
        json={"plan_id": "pro", "duration_days": 30, "max_uses": 1},
    )
    assert promo.status_code == 201
    raw_code = promo.json()["code"]
    redeem = user_a.post("/api/v1/billing/redeem-code", json={"code": raw_code})
    assert redeem.status_code == 200
    assert redeem.json()["status"] == "active"

    # Reuse of single-use promo code is blocked
    assert user_a.post("/api/v1/billing/redeem-code", json={"code": raw_code}).status_code == 400

    # Now user_a CAN create project
    ok_proj = user_a.post("/api/v1/projects", json={"name": "Unlocked Project"})
    assert ok_proj.status_code == 201
    proj_id = ok_proj.json()["id"]

    # 5. Another subscribed user cannot access user_a's project (IDOR check -> 403)
    user_b = TestClient(admin.app)
    r_b = user_b.post(
        "/api/v1/auth/register",
        json={"email": "bob@example.com", "password": "BobPassword123", "full_name": "Bob"},
    )
    assert r_b.status_code == 201
    bob_id = r_b.json()["user"]["id"]
    admin.post(
        f"/api/v1/admin/users/{bob_id}/subscription",
        json={"action": "activate", "plan_id": "starter", "duration_days": 30},
    )
    assert user_b.get(f"/api/v1/projects/{proj_id}").status_code == 403
    assert user_b.delete(f"/api/v1/projects/{proj_id}").status_code == 403

    # 6. Suspending user_a immediately revokes their active session cookie
    alice_id = user_a.get("/api/v1/auth/me").json()["user"]["id"]
    susp = admin.patch(f"/api/v1/admin/users/{alice_id}", json={"is_active": False})
    assert susp.status_code == 200
    assert susp.json()["is_active"] is False
    assert user_a.get("/api/v1/projects").status_code == 401


def test_admin_showcase_landing_and_oauth_csrf_protection(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    anon, admin, _ = _setup_app(tmp_path, tmp_db_url, monkeypatch)

    # Admin updates landing page settings
    upd = admin.put(
        "/api/v1/admin/site-settings",
        json={"hero_title": "Custom ClipCat Headline", "allow_signups": False},
    )
    assert upd.status_code == 200
    landing = anon.get("/api/v1/public/landing").json()
    assert landing["site"]["hero_title"] == "Custom ClipCat Headline"

    # Closed signups block new registrations
    blocked_reg = anon.post(
        "/api/v1/auth/register",
        json={"email": "newbie@example.com", "password": "Password1234"},
    )
    assert blocked_reg.status_code == 403

    # Admin promotes a real rendered clip onto the public landing showcase
    src_mp4 = tmp_path / "cut_clip.mp4"
    import cv2
    import numpy as np

    w = cv2.VideoWriter(str(src_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (180, 320))
    for _ in range(10):
        w.write(np.zeros((320, 180, 3), dtype=np.uint8))
    w.release()

    with get_session_factory(tmp_db_url)() as s:
        admin_user = db_ops.get_user_by_email(s, "boss@clipcat.ai")
        assert admin_user is not None
        p = db_ops.create_project(s, user_id=admin_user.id, name="Demo Show", source_path=str(src_mp4))
        j = db_ops.create_render_job(s, p.id)
        db_ops.update_render_job(s, j.id, status="done", progress=1.0, output_paths=[str(src_mp4)])
        s.commit()
        jid = j.id

    pub_res = admin.post(
        "/api/v1/admin/showcase/from-render",
        json={"job_id": jid, "clip_index": 0, "title": "Viral Hook Demo", "category": "Podcast"},
    )
    assert pub_res.status_code == 201
    clip_id = pub_res.json()["id"]

    # Public can view showcase item and stream video cleanly
    landing_after = anon.get("/api/v1/public/landing").json()
    assert any(c["id"] == clip_id and c["title"] == "Viral Hook Demo" for c in landing_after["showcase_clips"])
    assert anon.get(f"/api/v1/public/showcase/{clip_id}/video").status_code == 200

    # Admin deletes showcase item -> public stream returns 404
    assert admin.delete(f"/api/v1/admin/showcase/{clip_id}").status_code == 204
    assert anon.get(f"/api/v1/public/showcase/{clip_id}/video").status_code == 404

    # Forged Google OAuth callback state is rejected
    monkeypatch.setenv("VIRALCUT_GOOGLE_CLIENT_ID", "fake-client-id")
    monkeypatch.setenv("VIRALCUT_GOOGLE_CLIENT_SECRET", "fake-client-secret")
    reset_settings_cache()
    cb = anon.get("/api/v1/auth/google/callback?code=abc&state=forged", follow_redirects=False)
    assert cb.status_code == 302
    assert "/login?error=" in cb.headers["location"]

    # Rate limiter blocks brute-force login attempts
    for _ in range(12):
        anon.post("/api/v1/auth/login", json={"email": "boss@clipcat.ai", "password": "wrong"})
    blocked_login = anon.post("/api/v1/auth/login", json={"email": "boss@clipcat.ai", "password": "wrong"})
    assert blocked_login.status_code == 429


def test_persistent_protected_google_admins_and_admin_allowlist_management(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock, patch
    from urllib.parse import parse_qs, urlparse
    from viralcut.projects.db import reset_engine

    anon, admin, _ = _setup_app(tmp_path, tmp_db_url, monkeypatch)

    # 1. Core owner emails are always seeded & visible in Admin allowlist
    aa_list = admin.get("/api/v1/admin/admin-accounts")
    assert aa_list.status_code == 200
    by_email = {row["email"]: row for row in aa_list.json()}
    for owner_email in ("casuallyjsc@gmail.com", "jscofficially@gmail.com"):
        assert owner_email in by_email
        assert by_email[owner_email]["is_protected"] is True

    # 2. Protected owners cannot be hijacked via local /register
    for owner_email in ("casuallyjsc@gmail.com", "jscofficially@gmail.com"):
        hijack = anon.post(
            "/api/v1/auth/register",
            json={"email": owner_email, "password": "EvilPassword123"},
        )
        assert hijack.status_code == 403

    # 3. Protected owners cannot be suspended, demoted, or deleted via Admin API
    users_list = admin.get("/api/v1/admin/users").json()
    for owner_email in ("casuallyjsc@gmail.com", "jscofficially@gmail.com"):
        row = next(u for u in users_list if u["email"] == owner_email)
        assert row["is_admin"] is True
        assert row["is_protected_admin"] is True
        assert admin.patch(f"/api/v1/admin/users/{row['id']}", json={"is_active": False}).status_code == 400
        assert admin.patch(f"/api/v1/admin/users/{row['id']}", json={"is_admin": False}).status_code == 400
        assert admin.delete(f"/api/v1/admin/admin-accounts/{owner_email}").status_code == 400

    # 4. Admin closes public signups & adds an extra Google Admin email
    admin.put("/api/v1/admin/site-settings", json={"allow_signups": False})
    add_res = admin.post(
        "/api/v1/admin/admin-accounts",
        json={"email": "Partner.Admin@gmail.com", "notes": "Co-Founder"},
    )
    assert add_res.status_code == 201
    assert add_res.json()["email"] == "partner.admin@gmail.com"
    assert add_res.json()["is_protected"] is False

    # Allowlisted extra admin email is also blocked from local /register squatting
    assert (
        anon.post(
            "/api/v1/auth/register",
            json={"email": "partner.admin@gmail.com", "password": "EvilPassword123"},
        ).status_code
        == 403
    )

    # 5. Simulated Google OAuth Sign-In for all 3 Google Admins succeeds even with signups closed
    monkeypatch.setenv("VIRALCUT_GOOGLE_CLIENT_ID", "test-google-client")
    monkeypatch.setenv("VIRALCUT_GOOGLE_CLIENT_SECRET", "test-google-secret")
    reset_settings_cache()

    def _google_login_as(client: TestClient, email: str, sub: str) -> TestClient:
        start = client.get("/api/v1/auth/google/start", follow_redirects=False)
        assert start.status_code == 302
        state_val = parse_qs(urlparse(start.headers["location"]).query)["state"][0]

        tok_resp = MagicMock(status_code=200)
        tok_resp.json.return_value = {"access_token": f"tok-{sub}"}
        info_resp = MagicMock(status_code=200)
        info_resp.json.return_value = {
            "sub": sub,
            "email": email,
            "email_verified": True,
            "name": f"Owner {email}",
        }
        mock_http = MagicMock()
        mock_http.post.return_value = tok_resp
        mock_http.get.return_value = info_resp
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_http
        mock_ctx.__exit__.return_value = None

        with patch("httpx.Client", return_value=mock_ctx):
            cb = client.get(
                f"/api/v1/auth/google/callback?code=authcode&state={state_val}",
                follow_redirects=False,
            )
        assert cb.status_code == 302
        assert cb.headers["location"].endswith("/admin")
        return client

    c1 = _google_login_as(TestClient(admin.app), "casuallyjsc@gmail.com", "google-sub-1")
    c2 = _google_login_as(TestClient(admin.app), "jscofficially@gmail.com", "google-sub-2")
    c3 = _google_login_as(TestClient(admin.app), "partner.admin@gmail.com", "google-sub-3")

    for cli, expected_email in (
        (c1, "casuallyjsc@gmail.com"),
        (c2, "jscofficially@gmail.com"),
        (c3, "partner.admin@gmail.com"),
    ):
        me = cli.get("/api/v1/auth/me").json()
        assert me["authenticated"] is True
        assert me["user"]["email"] == expected_email
        assert me["user"]["is_admin"] is True
        assert me["user"]["entitlement"]["is_unlimited"] is True
        assert cli.get("/api/v1/admin/overview").status_code == 200

    # 6. Persistence across DB engine re-initialization (simulated restart)
    reset_engine()
    init_db(tmp_db_url)
    with get_session_factory(tmp_db_url)() as s:
        assert db_ops.is_email_admin_allowlisted(s, "casuallyjsc@gmail.com") is True
        assert db_ops.is_email_admin_allowlisted(s, "jscofficially@gmail.com") is True
        assert db_ops.is_email_admin_allowlisted(s, "partner.admin@gmail.com") is True
        for em in ("casuallyjsc@gmail.com", "jscofficially@gmail.com", "partner.admin@gmail.com"):
            u = db_ops.get_user_by_email(s, em)
            assert u is not None and u.is_admin is True and u.is_active is True

    # 7. Removing custom non-protected Google admin revokes privileges & sessions, while core owners stay intact
    del_res = admin.delete("/api/v1/admin/admin-accounts/partner.admin@gmail.com")
    assert del_res.status_code == 204
    assert c3.get("/api/v1/admin/overview").status_code == 401
    assert c1.get("/api/v1/admin/overview").status_code == 200
    assert c2.get("/api/v1/admin/overview").status_code == 200


def test_cross_origin_vercel_cors_preflight_bearer_fallback_and_admin_reset(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viralcut.projects.db import reset_engine

    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "casuallyjsc@gmail.com")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "InitialPass123!")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD_RESET", "true")
    monkeypatch.setenv("VIRALCUT_COOKIE_SECURE", "true")
    monkeypatch.setenv("VIRALCUT_COOKIE_SAMESITE", "none")
    monkeypatch.setenv("VIRALCUT_PUBLIC_APP_URL", "https://clipcat-web.vercel.app/login/")
    monkeypatch.setenv("VIRALCUT_CORS_ORIGIN_REGEX", r"^https://[a-zA-Z0-9-]+\.vercel\.app$")
    monkeypatch.setenv("VIRALCUT_SESSION_SECRET", "test-session-secret-very-long-random-value-002")
    reset_settings_cache()
    auth_rate_limiter.reset()
    reset_engine()
    init_db(tmp_db_url)

    # Rotate password via env + reset flag (simulates Render Environment update)
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "UpdatedPass456!")
    reset_settings_cache()
    reset_engine()
    init_db(tmp_db_url)

    client = TestClient(create_app())

    # 1. Preflight OPTIONS from Vercel preview URL must succeed (200), not 400
    pre = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": "https://clippy-preview-99.vercel.app",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == "https://clippy-preview-99.vercel.app"

    # 2. Login with updated password succeeds and returns bearer fallback when SameSite=none
    res = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "https://clippy-preview-99.vercel.app"},
        json={"email": "casuallyjsc@gmail.com", "password": "UpdatedPass456!"},
    )
    assert res.status_code == 200
    token = res.json().get("session_token")
    assert isinstance(token, str) and len(token) > 20

    # 3. Bearer token authenticates even if cookies are stripped (Safari/Incognito fallback)
    anon = TestClient(client.app)
    me = anon.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["authenticated"] is True
    assert me.json()["user"]["email"] == "casuallyjsc@gmail.com"
    assert me.json()["user"]["is_admin"] is True


def test_local_pc_private_network_cors_and_fast_cpu_and_amf_args(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viralcut.core.ffmpeg import detect_hw_encoder, get_hw_encoder_args, clear_ffmpeg_cache
    from viralcut.editing.quality_profiles import resolve_quality_tier

    # 1. Local backend dev CORS accepts Vercel + grants Private Network Access for Admin hybrid mode
    monkeypatch.setenv("VIRALCUT_ENVIRONMENT", "development")
    monkeypatch.delenv("VIRALCUT_CORS_ORIGIN_REGEX", raising=False)
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_FAST_CPU_ENCODE", "true")
    reset_settings_cache()
    init_db(tmp_db_url)

    client = TestClient(create_app())
    pna = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://clippy-admin.vercel.app",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Private-Network": "true",
        },
    )
    assert pna.status_code == 200
    assert pna.headers.get("access-control-allow-origin") == "https://clippy-admin.vercel.app"
    assert pna.headers.get("access-control-allow-private-network") == "true"

    # 2. Render low-CPU preset accelerates libx264 presets cleanly
    assert resolve_quality_tier("high").cpu_preset == "veryfast"
    assert resolve_quality_tier("maximum").cpu_preset == "fast"

    # 3. AMD AMF h264 + h265 (hevc_amf) args resolve properly
    h264_amf = get_hw_encoder_args("h264_amf", 17, "medium", video_codec="h264")
    assert "h264_amf" in h264_amf
    hevc_amf = get_hw_encoder_args("h264_amf", 21, "medium", video_codec="h265")
    assert "hevc_amf" in hevc_amf

    # 4. Real hardware probe runs cleanly (returns h264_amf on AMD Radeon GPU or valid encoder)
    clear_ffmpeg_cache()
    detected = detect_hw_encoder()
    assert detected in {"h264_nvenc", "h264_qsv", "h264_amf", "libx264"}
