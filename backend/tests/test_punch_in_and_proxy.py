"""Tests for dynamic punch-in zoom and proxy video generation."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import app
from viralcut.api.deps import get_current_settings, get_db
from viralcut.core.config import Settings
from viralcut.core.schemas import CropStrategy
from viralcut.editing.punch_in import PunchInConfig, build_punch_in_crop_filter
from viralcut.editing.render import RenderConfig, build_video_filter
from viralcut.ingest.proxy import generate_proxy_video
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db


# ---------------------------------------------------------------------------
# Punch-In Zoom Tests
# ---------------------------------------------------------------------------
def test_punch_in_config_validation() -> None:
    cfg = PunchInConfig(zoom=1.12, start=3.0, duration=2.5)
    assert cfg.zoom == 1.12
    assert cfg.start == 3.0
    assert cfg.duration == 2.5

    with pytest.raises(ValueError, match="strictly greater than 1.0"):
        PunchInConfig(zoom=1.0)


def test_build_punch_in_crop_filter() -> None:
    cfg = PunchInConfig(zoom=1.15, start=2.0, duration=3.0)
    filter_expr = build_punch_in_crop_filter(cfg, 1080, 1920)

    assert "crop=w='if(between(t,2.00,5.00)" in filter_expr
    assert "iw/1.150" in filter_expr
    assert "scale=1080:1920" in filter_expr
    assert "setsar=1" in filter_expr


def test_build_video_filter_with_punch_in() -> None:
    cfg = RenderConfig(width=1080, height=1920, punch_in=True)
    vf = build_video_filter(cfg, CropStrategy.CENTER)

    assert "crop=" in vf
    assert "between(t," in vf


# ---------------------------------------------------------------------------
# Proxy Video Generation Tests
# ---------------------------------------------------------------------------
def test_generate_proxy_video_missing_source(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        generate_proxy_video(tmp_path / "nonexistent.mp4", tmp_path / "proxy.mp4")


def test_generate_proxy_video_success_mocked(tmp_path: Path) -> None:
    source_file = tmp_path / "master.mp4"
    source_file.write_bytes(b"dummy 4k video bytes")
    out_proxy = tmp_path / "proxy_720p.mp4"

    def _fake_run_ffmpeg(cmd: list[str]) -> None:
        target_path = Path(cmd[-1])
        target_path.write_bytes(b"lightweight 720p bytes")

    with patch("viralcut.ingest.proxy.run_ffmpeg", side_effect=_fake_run_ffmpeg):
        res = generate_proxy_video(source_file, out_proxy)

    assert res == out_proxy
    assert out_proxy.is_file()
    assert out_proxy.stat().st_size > 0


# ---------------------------------------------------------------------------
# API Route Tests (Proxy & Batch Render)
# ---------------------------------------------------------------------------
def test_api_create_proxy_and_batch_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from viralcut.core.config import reset_settings_cache
    from viralcut.core.security import auth_rate_limiter

    db_path = tmp_path / "test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "admin@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "AdminTestPass123!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(db_url)
    session_factory = get_session_factory(db_url)

    test_settings = Settings(
        app_data_dir=tmp_path / "data",
        projects_dir=tmp_path / "projects",
        database_url=db_url,
        admin_email="admin@clipcat.ai",
        admin_password="AdminTestPass123!",
    )

    def _override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_settings] = lambda: test_settings

    # Create dummy source and project
    source_file = tmp_path / "source.mp4"
    source_file.write_bytes(b"source data")

    with session_factory() as s:
        proj = db_ops.create_project(s, name="Test Project", source_path=str(source_file))
        proj_id = proj.id
        s.commit()

    try:
        client = TestClient(app)
        login_res = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@clipcat.ai", "password": "AdminTestPass123!"},
        )
        assert login_res.status_code == 200

        with patch("viralcut.api.routes.projects.generate_proxy_video") as mock_proxy:
            def _fake_proxy(src, dst):
                p = Path(dst)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"proxy")
                return p

            mock_proxy.side_effect = _fake_proxy
            res = client.post(f"/api/v1/projects/{proj_id}/proxy")
            assert res.status_code == 200
            assert "proxy_path" in res.json()

        # Batch render route
        with patch("viralcut.api.routes.renders._run_autopilot_task"):
            res_batch = client.post(
                f"/api/v1/projects/{proj_id}/renders/batch",
                json={
                    "clip_ids": ["c1", "c2"],
                    "platform": "tiktok",
                    "caption_style": "hormozi",
                    "punch_in": True,
                },
            )
            assert res_batch.status_code == 202
            assert res_batch.json()["status"] == "pending"
    finally:
        app.dependency_overrides.clear()
