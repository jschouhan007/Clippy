"""Tests for the resumable stage queue, job queue integration and stage interface."""

from __future__ import annotations

from pathlib import Path

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.projects import db as db_ops
from viralcut.projects.db import create_project, init_db, session_scope
from viralcut.workers import scheduler as jobs
from viralcut.workers.queue import StageQueue, StageState
from viralcut.workers.scheduler import JobState
from viralcut.workers.stage import PipelineContext, PipelineStage
from viralcut.workers.worker_loop import WorkerLoop, register_handler


def test_stage_queue_resume_semantics(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="Q", source_path="x")
        project_id = project.id

    queue = StageQueue(project_id, "sourcehash", database_url=tmp_db_url)
    assert queue.should_run("transcribe", "1") is True
    assert queue.status("transcribe", "1") == StageState.PENDING

    queue.mark_running("transcribe", "1")
    assert queue.status("transcribe", "1") == StageState.RUNNING

    queue.mark_failed("transcribe", "1", "boom")
    assert queue.should_run("transcribe", "1") is True

    queue.mark_done("transcribe", "1")
    assert queue.is_done("transcribe", "1") is True
    assert queue.should_run("transcribe", "1") is False

    queue.reset("transcribe")
    assert queue.should_run("transcribe", "1") is True


def test_stage_queue_all_records(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="Q2", source_path="x")
        project_id = project.id

    queue = StageQueue(project_id, "src", database_url=tmp_db_url)
    queue.mark_done("transcribe", "1")
    queue.mark_done("scenes", "1")
    records = {record.stage_name: record for record in queue.all_records()}
    assert records["transcribe"].status == StageState.DONE
    assert records["scenes"].status == StageState.DONE


class _DummyStage(PipelineStage):
    name = "dummy"
    version = "1.0.0"

    def cache_params(self, ctx: PipelineContext) -> dict[str, object]:
        return {"language": "en"}

    def run(self, ctx: PipelineContext) -> str:
        return "done"


def test_pipeline_stage_cache_key_and_context(tmp_path: Path) -> None:
    cache = StageCache(tmp_path)
    stage = _DummyStage()
    ctx = PipelineContext(
        project_id="p1",
        source_path=tmp_path / "video.mp4",
        source_hash="srchash",
        cache=cache,
    )
    key = stage.cache_key(ctx)
    assert key.stage_name == "dummy"
    assert key.stage_version == "1.0.0"
    assert ctx.artifacts == {}
    assert stage.run(ctx) == "done"


# ---------------------------------------------------------------------------
# Job queue integration (Phase 5)
# ---------------------------------------------------------------------------
def test_worker_loop_processes_queued_job(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="W", source_path="x")
        project_id = project.id

    seen: list[dict[str, object]] = []

    def handler(payload: dict[str, object], record: object) -> None:
        seen.append(dict(payload))

    stage = "test-stage-process"
    register_handler(stage, handler)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session,
            stage=stage,
            project_id=project_id,
            params={"n": 1},
            payload={"n": 1},
        )
        job_id = job.id

    loop = WorkerLoop(database_url=tmp_db_url, max_concurrent=2)
    record = loop.process_once()
    assert record is not None
    assert record.id == job_id
    assert seen == [{"n": 1}]

    with session_scope(tmp_db_url) as session:
        assert db_ops.get_job(session, job_id).state == JobState.DONE.value


def test_worker_loop_retries_then_dead_letters(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="W2", source_path="x")
        project_id = project.id

    attempts: list[int] = []

    def failing_handler(payload: dict[str, object], record: object) -> None:
        attempts.append(1)
        raise RuntimeError("handler boom")

    stage = "test-stage-fail"
    register_handler(stage, failing_handler)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session,
            stage=stage,
            project_id=project_id,
            params={"n": 1},
            max_attempts=2,
        )
        job_id = job.id

    loop = WorkerLoop(database_url=tmp_db_url, max_concurrent=2, backoff_seconds=0.0)

    # First failure -> rescheduled (pending), not dead-lettered.
    first = loop.process_once()
    assert first is not None
    with session_scope(tmp_db_url) as session:
        assert db_ops.get_job(session, job_id).state == JobState.PENDING.value

    # Second failure exhausts max_attempts -> dead-lettered.
    second = loop.process_once()
    assert second is not None
    assert len(attempts) == 2

    with session_scope(tmp_db_url) as session:
        assert db_ops.get_job(session, job_id).state == JobState.DEAD.value
        letters = db_ops.list_dead_letters(session)
        assert any(letter.job_id == job_id for letter in letters)

    # Dead jobs are never claimed again.
    assert loop.process_once() is None


def test_worker_loop_respects_admission_limit(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="W3", source_path="x")
        project_id = project.id

    stage = "test-stage-admit"
    register_handler(stage, lambda payload, record: None)

    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(session, stage=stage, project_id=project_id, params={"n": 1})
        jobs.enqueue_job(session, stage=stage, project_id=project_id, params={"n": 2})

    # Saturate the single slot directly.
    with session_scope(tmp_db_url) as session:
        assert jobs.claim_next_due(session, max_concurrent=1) is not None

    loop = WorkerLoop(database_url=tmp_db_url, max_concurrent=1)
    assert loop.process_once() is None

    with session_scope(tmp_db_url) as session:
        assert jobs.running_count(session) == 1
        # The second job is untouched and still pending.
        assert db_ops.count_jobs_by_state(session, JobState.PENDING.value) == 1


def test_worker_loop_from_settings(tmp_db_url: str) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=tmp_db_url,
        max_concurrent_renders=3,
        worker_poll_interval_seconds=0.25,
    )
    loop = WorkerLoop.from_settings(settings)
    assert loop.running is False


def test_render_payload_is_engine_independent() -> None:
    """The queued payload must be plain JSON data, never a shell string."""
    from viralcut.api.routes.renders import _build_render_payload

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    payload = _build_render_payload(
        render_job_id="rj-1",
        settings=settings,
        clips_count=3,
        burn_captions=True,
        thumbnail=True,
        caption_style="hormozi",
        visual_effect="none",
        punch_in=True,
    )
    assert payload["render_job_id"] == "rj-1"
    assert payload["punch_in"] is True
    assert payload["settings_update"] == {"fx_style": settings.fx_style}
    # No raw shell-string markers anywhere in the serialised payload.
    import json

    blob = json.dumps(payload)
    for token in ("ffmpeg", "-filter_complex", ";", "&&", "|"):
        assert token not in blob
