"""Tests for audio extraction and the resumable ingest stage.

These use the resolved ffmpeg to generate a tiny synthetic video (see conftest)
and skip gracefully if ffmpeg is unavailable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import NoAudioTrackError
from viralcut.core.schemas import MediaInfo
from viralcut.ingest.audio import build_extract_args, extract_audio
from viralcut.ingest.probe import probe_media
from viralcut.ingest.stage import IngestResult, IngestStage
from viralcut.projects.db import get_project, init_db, session_scope
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext

from .conftest import ffmpeg_available


def test_build_extract_args() -> None:
    args = build_extract_args("in.mp4", "out.wav")
    assert "-ac" in args and "1" in args
    assert "-ar" in args and "16000" in args
    assert "pcm_s16le" in args


def test_extract_audio_rejects_missing_no_audio(tmp_path: Path) -> None:
    with pytest.raises(NoAudioTrackError):
        extract_audio(tmp_path / "nope.mp4", tmp_path / "o.wav", has_audio=False)


def test_probe_synthetic_video(synthetic_video: Path) -> None:
    info = probe_media(synthetic_video)
    assert isinstance(info, MediaInfo)
    assert info.has_video is True
    assert info.has_audio is True
    assert info.width == 320
    assert info.height == 240
    assert info.duration > 0


def test_extract_audio_from_synthetic_video(synthetic_video: Path, tmp_path: Path) -> None:
    info = probe_media(synthetic_video)
    target = tmp_path / "out.wav"
    result = extract_audio(synthetic_video, target, has_audio=info.has_audio)
    assert result == target.resolve()
    assert target.is_file() and target.stat().st_size > 0


def _make_ctx(
    tmp_path: Path, video: Path, source_hash: str, project_id: str = "proj-test"
) -> PipelineContext:
    settings = Settings(app_data_dir=tmp_path / "appdata", cache_dir=tmp_path / "cache")
    return PipelineContext(
        project_id=project_id,
        source_path=video,
        source_hash=source_hash,
        cache=StageCache(settings.resolved_cache_dir()),
        settings=settings,
        database_url=f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}",
    )


def test_ingest_stage_end_to_end_and_resume(synthetic_video: Path, tmp_path: Path) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    from viralcut.projects.db import create_project

    database_url = f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}"
    init_db(database_url)
    with session_scope(database_url) as session:
        project = create_project(
            session,
            name="p",
            source_path=str(synthetic_video),
            source_hash="hash-ingest",
        )
        project_id = project.id

    ctx = _make_ctx(tmp_path, synthetic_video, "hash-ingest", project_id)
    stage = IngestStage()
    result = stage.run(ctx)
    assert isinstance(result, IngestResult)
    assert result.skipped is False
    assert result.audio_path.is_file()
    assert result.media.has_audio is True

    # Media + audio persisted into SQLite.
    with session_scope(ctx.database_url) as session:
        project = get_project(session, project_id)
        assert project is not None
        assert project.has_audio is True
        assert project.settings_json is not None
        assert project.settings_json["ingest"]["audio_path"] == str(result.audio_path)

    queue = StageQueue(project_id, ctx.source_hash, database_url=ctx.database_url)
    assert queue.is_done("ingest", stage.version) is True

    # Second run should short-circuit via cache + stage queue.
    ctx2 = _make_ctx(tmp_path, synthetic_video, "hash-ingest", project_id)
    rerun = IngestStage().run(ctx2)
    assert rerun.skipped is True
    assert rerun.audio_path == result.audio_path


def test_ingest_stage_no_audio_marks_failed(synthetic_video_no_audio: Path, tmp_path: Path) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    from viralcut.projects.db import create_project

    database_url = f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}"
    init_db(database_url)
    with session_scope(database_url) as session:
        project = create_project(
            session,
            name="p",
            source_path=str(synthetic_video_no_audio),
            source_hash="hash-noaudio",
        )
        project_id = project.id

    ctx = _make_ctx(tmp_path, synthetic_video_no_audio, "hash-noaudio", project_id)
    with pytest.raises(NoAudioTrackError):
        IngestStage().run(ctx)

    queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=ctx.database_url)
    assert queue.should_run("ingest", IngestStage.version) is True
