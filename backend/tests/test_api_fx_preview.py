"""Tests for the lightweight FX preview read endpoint (Phase 6).

These are hermetic and offline: the transcript is injected straight into the
stage cache (no Whisper) and no FFmpeg/render work happens. They exercise both
the "no transcript yet" and "resolved cues" paths, and confirm the resolved
style is honoured.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.cache import StageCache
from viralcut.core.config import get_settings
from viralcut.core.schemas import (
    CandidateClip,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.stage import PipelineContext


@pytest.fixture()
def client(
    tmp_db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    """An authenticated Admin TestClient whose cache/database point at isolated temp dirs."""
    from viralcut.core.config import reset_settings_cache
    from viralcut.core.security import auth_rate_limiter

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cache_dir))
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


def _seed_project(
    tmp_db_url: str, tmp_path: Path
) -> tuple[str, str, str]:
    """Create a project with one candidate; return (project_id, source_path, hash)."""
    session_factory = get_session_factory(tmp_db_url)
    source_file = tmp_path / "source.mp4"
    source_file.write_bytes(b"source data")
    source_hash = "deadbeef00"
    with session_factory() as session:
        project = db_ops.create_project(
            session,
            name="FX Preview",
            source_path=str(source_file),
            source_hash=source_hash,
        )
        db_ops.save_candidates(
            session,
            project.id,
            [CandidateClip(id="c1", start=0.0, end=6.0, text="hello world")],
        )
        session.commit()
        return project.id, str(source_file), source_hash


def _seed_transcript_cache(source_path: str, source_hash: str) -> None:
    """Write a synthetic transcript into the transcription stage cache."""
    settings = get_settings()
    cache = StageCache(settings.resolved_cache_dir())
    ctx = PipelineContext(
        project_id="seed",
        source_path=Path(source_path),
        source_hash=source_hash,
        cache=cache,
        database_url=settings.resolved_database_url(),
        settings=settings,
    )
    stage = TranscriptionStage(
        cache=cache,
        settings=settings,
        database_url=settings.resolved_database_url(),
    )
    transcript = Transcript(
        language="en",
        source_hash=source_hash,
        segments=[
            TranscriptSegment(
                id=0,
                start=0.5,
                end=6.0,
                text="hello world and welcome back to the show today",
                words=[
                    TranscriptWord(text=w, start=0.5 + i * 0.45, end=0.5 + i * 0.45 + 0.4)
                    for i, w in enumerate(
                        ["hello", "world", "and", "welcome", "back", "to",
                         "the", "show", "today", "right", "now", "go"]
                    )
                ],
            )
        ],
    )
    cache.set(stage.cache_key(ctx), TranscriptResult(transcript=transcript).as_dict())


def test_fx_preview_without_transcript_reports_unavailable(
    client: TestClient, tmp_db_url: str, tmp_path: Path
) -> None:
    project_id, _source, _hash = _seed_project(tmp_db_url, tmp_path)

    response = client.get(f"/api/v1/projects/{project_id}/renders/fx-preview")

    assert response.status_code == 200
    data = response.json()
    assert data["available"] is False
    assert data["clips"] == []
    assert data["note"]


def test_fx_preview_resolves_cues_and_style(
    client: TestClient, tmp_db_url: str, tmp_path: Path
) -> None:
    project_id, source_path, source_hash = _seed_project(tmp_db_url, tmp_path)
    _seed_transcript_cache(source_path, source_hash)

    response = client.get(
        f"/api/v1/projects/{project_id}/renders/fx-preview?style=punchy"
    )

    assert response.status_code == 200
    data = response.json()
    assert data["available"] is True
    assert data["style"] == "punchy"
    assert len(data["clips"]) == 1

    scene = data["clips"][0]
    assert scene["clip_id"] == "c1"
    assert scene["scene_id"] == "c1.fx"
    assert scene["style"] == "punchy"
    assert scene["duration_e"] > 0
    assert "cues" in scene
    # Each cue summary exposes the textual fields the UI renders.
    for cue in scene["cues"]:
        assert set({"cue_id", "kind", "clock", "start"}).issubset(cue.keys())
        assert cue["clock"] in {"S", "E", "F"}


def test_fx_preview_invalid_style_falls_back(client: TestClient, tmp_db_url: str, tmp_path: Path) -> None:
    project_id, source_path, source_hash = _seed_project(tmp_db_url, tmp_path)
    _seed_transcript_cache(source_path, source_hash)

    response = client.get(
        f"/api/v1/projects/{project_id}/renders/fx-preview?style=not_a_style"
    )

    assert response.status_code == 200
    assert response.json()["style"] == "clean"
