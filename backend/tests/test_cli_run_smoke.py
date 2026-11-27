"""End-to-end CLI smoke test for ``viralcut run`` (render + QA wired in).

The ingest/transcription/candidate artifacts are seeded (whisper is intentionally
never invoked) while the edit-plan → render → QA stages run for real against a
small synthetic video using the bundled ``static-ffmpeg``. The test skips when
ffmpeg is unavailable (the ``synthetic_video`` fixture handles that).
"""

from __future__ import annotations

import json
from pathlib import Path

from viralcut import cli
from viralcut.core.cache import StageCache
from viralcut.core.config import get_settings
from viralcut.core.hashing import hash_file
from viralcut.core.schemas import (
    CandidateClip,
    MediaInfo,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from viralcut.ingest.stage import IngestResult, IngestStage
from viralcut.intelligence.stage import CandidateResult, CandidateStage
from viralcut.projects.db import create_project, init_db, session_scope
from viralcut.transcription.stage import TranscriptionStage
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext


def _seed_upstream(tmp_path: Path, source: Path) -> None:
    """Seed cached ingest/transcribe/candidates so only render+QA run for real."""
    source_hash = hash_file(source)

    init_db(get_settings().resolved_database_url())
    with session_scope() as session:
        project = create_project(
            session, name=source.stem, source_path=str(source), source_hash=source_hash
        )
        project_id = project.id

    settings = get_settings()
    cache = StageCache(settings.resolved_cache_dir())

    audio_path = settings.resolved_cache_dir() / "audio" / "seeded.wav"
    audio_path.parent.mkdir(parents=True, exist_ok=True)
    audio_path.write_bytes(b"RIFF")

    media = MediaInfo(
        path=str(source), duration=1.0, width=320, height=240, has_audio=True
    )
    ingest = IngestResult(media, audio_path)
    cache.set(IngestStage().cache_key(_ctx(project_id, source_hash, cache, settings)), ingest.as_dict())

    word = TranscriptWord(text="hello", start=0.0, end=1.0)
    segment = TranscriptSegment(id=0, start=0.0, end=1.0, text="hello", words=[word])
    transcript = Transcript(language="en", segments=[segment])
    cache.set(
        TranscriptionStage().cache_key(_ctx(project_id, source_hash, cache, settings)),
        {"transcript": transcript.model_dump(mode="json"), "skipped": False},
    )

    candidate = CandidateResult(
        candidates=[CandidateClip(id="clip-a", start=0.0, end=1.0, text="hello")],
        unit_count=1,
        word_count=1,
    )
    cache.set(
        CandidateStage().cache_key(_ctx(project_id, source_hash, cache, settings)),
        candidate.model_dump(mode="json"),
    )

    queue = StageQueue(project_id, source_hash, database_url=settings.resolved_database_url())
    queue.mark_done(IngestStage.name, IngestStage.version)
    queue.mark_done(TranscriptionStage.name, TranscriptionStage.version)
    queue.mark_done(CandidateStage.name, CandidateStage.version)


def _ctx(
    project_id: str, source_hash: str, cache: StageCache, settings: object
) -> PipelineContext:
    return PipelineContext(
        project_id=project_id,
        source_path=Path("video.mp4"),
        source_hash=source_hash,
        cache=cache,
        settings=settings,  # type: ignore[arg-type]
        database_url=get_settings().resolved_database_url(),
    )


def test_cli_run_full_pipeline_smoke(
    tmp_path: Path, synthetic_video: Path, monkeypatch
) -> None:
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv(
        "VIRALCUT_DATABASE_URL", f"sqlite:///{(tmp_path / 'vc.db').as_posix()}"
    )
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "true")

    _seed_upstream(tmp_path, synthetic_video)

    exit_code = cli.main(["run", str(synthetic_video)])
    assert exit_code == 0

    exports = tmp_path / "exports"
    clips = list(exports.rglob("clip_*.mp4"))
    assert len(clips) == 1
    assert clips[0].stat().st_size > 0

    reports = list(exports.rglob("qa_report.json"))
    assert len(reports) == 1
    payload = json.loads(reports[0].read_text(encoding="utf-8"))
    assert payload["passed"] is True

    # Caption sidecars were written next to the clip.
    assert list(exports.rglob("clip_01.ass"))
    assert list(exports.rglob("clip_01.srt"))


def test_cli_run_second_invocation_resumes(
    tmp_path: Path, synthetic_video: Path, monkeypatch
) -> None:
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv(
        "VIRALCUT_DATABASE_URL", f"sqlite:///{(tmp_path / 'vc.db').as_posix()}"
    )
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "true")

    _seed_upstream(tmp_path, synthetic_video)

    assert cli.main(["run", str(synthetic_video)]) == 0
    exports = tmp_path / "exports"
    first_files = sorted(path.name for path in exports.rglob("clip_*.mp4"))

    # Second run should fully resume (stages + already-rendered clip skipped).
    assert cli.main(["run", str(synthetic_video)]) == 0
    second_files = sorted(path.name for path in exports.rglob("clip_*.mp4"))
    assert first_files == second_files
    assert len(second_files) == 1
