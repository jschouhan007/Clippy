"""Integration tests for the FastAPI HTTP routes."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db


@pytest.fixture()
def client(tmp_db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from viralcut.core.config import reset_settings_cache
    from viralcut.core.security import auth_rate_limiter

    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "admin@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "AdminTestPass123!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(tmp_db_url)
    app = create_app()
    tc = TestClient(app)
    res = tc.post(
        "/api/v1/auth/login",
        json={"email": "admin@clipcat.ai", "password": "AdminTestPass123!"},
    )
    assert res.status_code == 200
    return tc


def test_health_check(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "viralcut-api"
    assert "version" in data


def test_diagnostics_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/diagnostics")
    assert response.status_code == 200
    data = response.json()
    assert "tools" in data
    assert "platform" in data
    assert "directories" in data


def test_providers_status_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/providers/status")
    assert response.status_code == 200
    data = response.json()
    assert "local_only" in data
    assert "active_tier" in data


def test_projects_crud(client: TestClient) -> None:
    # 1. Initially empty
    list_res = client.get("/api/v1/projects")
    assert list_res.status_code == 200
    assert list_res.json() == []

    # 2. Create project
    create_res = client.post("/api/v1/projects", json={"name": "Test Project"})
    assert create_res.status_code == 201
    created = create_res.json()
    project_id = created["id"]
    assert created["name"] == "Test Project"

    # 3. Get by ID
    get_res = client.get(f"/api/v1/projects/{project_id}")
    assert get_res.status_code == 200
    assert get_res.json()["name"] == "Test Project"

    # 4. List contains created project
    list_after = client.get("/api/v1/projects").json()
    assert len(list_after) == 1
    assert list_after[0]["id"] == project_id

    # 5. Delete project
    del_res = client.delete(f"/api/v1/projects/{project_id}")
    assert del_res.status_code == 204

    # 6. Verify 404 after deletion
    get_deleted = client.get(f"/api/v1/projects/{project_id}")
    assert get_deleted.status_code == 404


def test_batch_render_forwards_options(
    client: TestClient,
    tmp_db_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batch render must forward punch_in/tighten_silence/platform to the task."""
    session_factory = get_session_factory(tmp_db_url)
    source_file = tmp_path / "source.mp4"
    source_file.write_bytes(b"source data")

    with session_factory() as session:
        project = db_ops.create_project(
            session, name="Batch Project", source_path=str(source_file)
        )
        project_id = project.id
        session.commit()

    captured: dict[str, object] = {}

    def _stub(**kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(
        "viralcut.api.routes.renders._run_autopilot_task", _stub
    )

    response = client.post(
        f"/api/v1/projects/{project_id}/renders/batch",
        json={
            "clip_ids": ["c1", "c2"],
            "platform": "youtube",
            "caption_style": "hormozi",
            "punch_in": True,
            "tighten_silence": True,
            "framing_mode": "cropped",
        },
    )
    assert response.status_code == 202
    assert response.json()["status"] == "pending"

    from viralcut.api.routes.renders import wait_for_render_executor
    wait_for_render_executor()
    assert captured["punch_in"] is True
    assert captured["tighten_silence"] is True
    assert captured["platform"] == "youtube"
    assert captured["framing_mode"] == "cropped"
    assert captured["selected_clip_ids"] == ["c1", "c2"]


def test_batch_render_defaults_forwarded(
    client: TestClient,
    tmp_db_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Defaults are forwarded verbatim when the client omits the options."""
    session_factory = get_session_factory(tmp_db_url)
    source_file = tmp_path / "source.mp4"
    source_file.write_bytes(b"source data")

    with session_factory() as session:
        project = db_ops.create_project(
            session, name="Batch Defaults", source_path=str(source_file)
        )
        project_id = project.id
        session.commit()

    captured: dict[str, object] = {}

    def _stub(**kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(
        "viralcut.api.routes.renders._run_autopilot_task", _stub
    )

    response = client.post(
        f"/api/v1/projects/{project_id}/renders/batch",
        json={"clip_ids": ["c1"]},
    )
    assert response.status_code == 202
    from viralcut.api.routes.renders import wait_for_render_executor
    wait_for_render_executor()
    assert captured["punch_in"] is False
    assert captured["tighten_silence"] is False
    assert captured["platform"] == "tiktok"
    assert captured["framing_mode"] == "auto"
