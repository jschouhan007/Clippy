"""Tests for the SQLite-backed local job queue (Phase 5).

Covers enqueue / claim / dedupe / admission control / retry + dead-lettering.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from viralcut.projects import db as db_ops
from viralcut.projects.db import (
    DeadLetter,
    JobQueue,
    create_project,
    init_db,
    session_scope,
)
from viralcut.workers import scheduler as jobs
from viralcut.workers.scheduler import JobState


def _make_project(url: str) -> str:
    with session_scope(url) as session:
        project = create_project(session, name="J", source_path="x")
        return project.id


def test_enqueue_creates_pending_job(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session,
            stage="render",
            project_id=project_id,
            params={"clip_count": 3},
            payload={"clip_count": 3},
        )
        job_id = job.id
        assert job.state == JobState.PENDING.value
        assert job.attempts == 0
        assert job.dedupe_key

    with session_scope(tmp_db_url) as session:
        fetched = db_ops.get_job(session, job_id)
        assert fetched is not None
        assert fetched.project_id == project_id
        assert fetched.payload_json == {"clip_count": 3}


def test_enqueue_dedupes_same_params(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        first = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )
        first_id = first.id

    with session_scope(tmp_db_url) as session:
        second = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )
        # Dedupe: same (project, stage, params) => identical row.
        assert second.id == first_id

    with session_scope(tmp_db_url) as session:
        rows = list(session.scalars(select(JobQueue)).all())
        assert len(rows) == 1


def test_enqueue_distinct_params_creates_new_job(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(session, stage="render", project_id=project_id, params={"a": 1})
        jobs.enqueue_job(session, stage="render", project_id=project_id, params={"a": 2})

    with session_scope(tmp_db_url) as session:
        assert db_ops.count_jobs_by_state(session, JobState.PENDING.value) == 2


def test_reenqueue_after_terminal_resets_same_row(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )
        job_id = job.id

    with session_scope(tmp_db_url) as session:
        jobs.complete_job(session, job_id)
        assert db_ops.get_job(session, job_id).state == JobState.DONE.value

    with session_scope(tmp_db_url) as session:
        again = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )
        # Terminal job is reset in place under the same unique dedupe key.
        assert again.id == job_id
        assert again.state == JobState.PENDING.value
        assert again.attempts == 0

    with session_scope(tmp_db_url) as session:
        assert len(list(session.scalars(select(JobQueue)).all())) == 1


def test_claim_next_due_moves_to_running(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(session, stage="render", project_id=project_id, params={"a": 1})

    with session_scope(tmp_db_url) as session:
        claimed = jobs.claim_next_due(session, max_concurrent=2)
        assert claimed is not None
        assert claimed.state == JobState.RUNNING.value
        assert claimed.attempts == 1
        assert claimed.locked_at is not None
        claimed_id = claimed.id

    with session_scope(tmp_db_url) as session:
        # No further pending jobs remain.
        assert jobs.claim_next_due(session, max_concurrent=2) is None
        assert db_ops.get_job(session, claimed_id).state == JobState.RUNNING.value


def test_admission_control_limits_concurrency(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(session, stage="render", project_id=project_id, params={"a": 1})
        jobs.enqueue_job(session, stage="render", project_id=project_id, params={"a": 2})
        jobs.enqueue_job(session, stage="render", project_id=project_id, params={"a": 3})

    with session_scope(tmp_db_url) as session:
        first = jobs.claim_next_due(session, max_concurrent=1)
        assert first is not None
        # Saturated: further claims are refused even though jobs are pending.
        assert jobs.claim_next_due(session, max_concurrent=1) is None
        assert jobs.running_count(session) == 1
        assert jobs.can_admit(session, max_concurrent=1) is False

    with session_scope(tmp_db_url) as session:
        jobs.complete_job(session, first.id)
        # A slot freed up, so the next job can be admitted.
        second = jobs.claim_next_due(session, max_concurrent=1)
        assert second is not None
        assert second.id != first.id


def test_claim_specific_job_respects_admission(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        first = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )
        second = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 2}
        )
        first_id, second_id = first.id, second.id

    with session_scope(tmp_db_url) as session:
        assert jobs.claim_job(session, first_id, max_concurrent=1) is not None
        # Limit reached: the second specific claim is refused and stays pending.
        assert jobs.claim_job(session, second_id, max_concurrent=1) is None
        assert db_ops.get_job(session, second_id).state == JobState.PENDING.value


def test_dead_letter_after_n_failures(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session,
            stage="render",
            project_id=project_id,
            params={"a": 1},
            max_attempts=3,
        )
        job_id = job.id
        assert job.max_attempts == 3

    # Fail three times (attempts increments at claim); the third exhausts retries.
    for expected_attempt in (1, 2, 3):
        with session_scope(tmp_db_url) as session:
            claimed = jobs.claim_next_due(session, max_concurrent=2)
            assert claimed is not None
            assert claimed.attempts == expected_attempt
            result = jobs.fail_job(session, job_id, error=f"boom-{expected_attempt}",
                                   backoff_seconds=0.0)
            if expected_attempt < 3:
                assert isinstance(result, JobQueue)
                assert result.state == JobState.PENDING.value
            else:
                assert isinstance(result, DeadLetter)
                assert result.attempts == 3

    with session_scope(tmp_db_url) as session:
        job_row = db_ops.get_job(session, job_id)
        assert job_row.state == JobState.DEAD.value
        assert job_row.last_error == "boom-3"

        letters = db_ops.list_dead_letters(session)
        assert len(letters) == 1
        assert letters[0].job_id == job_id
        assert letters[0].stage == "render"
        assert letters[0].error == "boom-3"

    # A dead job is never claimed again.
    with session_scope(tmp_db_url) as session:
        assert jobs.claim_next_due(session, max_concurrent=2) is None


def test_reschedule_delays_next_run(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )
        job_id = job.id

    now = datetime.now(UTC).replace(tzinfo=None)

    with session_scope(tmp_db_url) as session:
        claimed = jobs.claim_next_due(session, now=now, max_concurrent=2)
        assert claimed is not None
        jobs.reschedule(session, job_id, delay_seconds=60.0, now=now, error="later")

    with session_scope(tmp_db_url) as session:
        row = db_ops.get_job(session, job_id)
        assert row.state == JobState.PENDING.value
        # Not due yet at ``now`` ...
        assert jobs.claim_next_due(session, now=now, max_concurrent=2) is None
        # ... but due once the delay elapses.
        later = now + timedelta(seconds=61)
        claimed = jobs.claim_next_due(session, now=later, max_concurrent=2)
        assert claimed is not None
        assert claimed.id == job_id


def test_concurrent_claim_single_winner_and_stale_reclaim_dead_letters(tmp_db_url: str) -> None:
    """H-01 & H-03: Concurrent claims yield one winner; stale locks dead-letter at cap; heartbeats prevent reclaim."""
    from concurrent.futures import ThreadPoolExecutor

    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session,
            stage="render",
            project_id=project_id,
            params={"race": 1},
            max_attempts=2,
        )
        job_id = job.id

    def _racer(idx: int) -> str | None:
        with session_scope(tmp_db_url) as s:
            won = jobs.claim_job(s, job_id, max_concurrent=4, worker_id=f"w-{idx}")
            return won.id if won is not None else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        winners = [w for w in pool.map(_racer, range(6)) if w is not None]
    assert len(winners) == 1

    # Heartbeat refreshes locked_at so a healthy long render is NOT reclaimed
    base_t = datetime.now(UTC).replace(tzinfo=None)
    with session_scope(tmp_db_url) as session:
        assert jobs.heartbeat_job(session, job_id, now=base_t + timedelta(minutes=50)) is True
        assert jobs.claim_next_due(
            session,
            now=base_t + timedelta(minutes=80),
            stale_lock_seconds=3600.0,
            max_concurrent=4,
        ) is None

    # After stale timeout without heartbeat: 1st reclaim sets pending (attempts=1 < max_attempts=2)
    with session_scope(tmp_db_url) as session:
        second = jobs.claim_next_due(
            session,
            now=base_t + timedelta(minutes=120),
            stale_lock_seconds=3600.0,
            max_concurrent=4,
            worker_id="w-2",
        )
        assert second is not None
        assert second.attempts == 2

    # Crash again on attempt 2 -> stale reclaim dead-letters permanently (attempts >= max_attempts=2)
    with session_scope(tmp_db_url) as session:
        assert jobs.claim_next_due(
            session,
            now=base_t + timedelta(minutes=240),
            stale_lock_seconds=3600.0,
            max_concurrent=4,
        ) is None
        row = db_ops.get_job(session, job_id)
        assert row is not None and row.state == JobState.DEAD.value
        letters = db_ops.list_dead_letters(session)
        assert any(dl.job_id == job_id for dl in letters)
