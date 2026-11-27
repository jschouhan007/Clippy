"""Tests for scheduling semantics: ``next_run_at`` + unique ``dedupe_key``.

Verifies that delayed jobs are not claimed early and that at most one job per
dedupe key can ever be pending (the "unique scheduled" concept).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from viralcut.projects import db as db_ops
from viralcut.projects.db import JobQueue, create_project, init_db, session_scope
from viralcut.workers import scheduler as jobs
from viralcut.workers.scheduler import JobState


def _make_project(url: str) -> str:
    with session_scope(url) as session:
        project = create_project(session, name="S", source_path="x")
        return project.id


def test_next_run_at_respected(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)
    now = datetime.now(UTC).replace(tzinfo=None)

    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(
            session,
            stage="render",
            project_id=project_id,
            params={"a": 1},
            next_run_at=now + timedelta(seconds=120),
        )

    with session_scope(tmp_db_url) as session:
        # Not due yet.
        assert jobs.claim_next_due(session, now=now, max_concurrent=2) is None

    with session_scope(tmp_db_url) as session:
        # Due once the scheduled time arrives.
        claimed = jobs.claim_next_due(
            session, now=now + timedelta(seconds=121), max_concurrent=2
        )
        assert claimed is not None
        assert claimed.state == JobState.RUNNING.value


def test_delay_seconds_schedules_future_run(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)
    now = datetime.now(UTC).replace(tzinfo=None)

    with session_scope(tmp_db_url) as session:
        job = jobs.enqueue_job(
            session,
            stage="render",
            project_id=project_id,
            params={"a": 1},
            delay_seconds=300.0,
        )
        assert job.next_run_at > now


def test_only_one_due_job_claimed_per_dedupe_key(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    # Enqueue the *same* logical job twice; dedupe must collapse them.
    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"clip": "x"}
        )
    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"clip": "x"}
        )

    # Capture "now" *after* enqueue so the default next_run_at is already due.
    now = datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=1)

    with session_scope(tmp_db_url) as session:
        assert db_ops.count_jobs_by_state(session, JobState.PENDING.value) == 1
        first = jobs.claim_next_due(session, now=now, max_concurrent=5)
        assert first is not None
        # Nothing else is claimable for the same dedupe key.
        assert jobs.claim_next_due(session, now=now, max_concurrent=5) is None

    with session_scope(tmp_db_url) as session:
        rows = list(session.scalars(select(JobQueue)).all())
        assert len(rows) == 1
        assert rows[0].id == first.id


def test_dedupe_key_is_stable_and_param_sensitive(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    key_a1 = jobs.make_dedupe_key(project_id, "render", {"clip_count": 3})
    key_a2 = jobs.make_dedupe_key(project_id, "render", {"clip_count": 3})
    key_b = jobs.make_dedupe_key(project_id, "render", {"clip_count": 4})
    key_c = jobs.make_dedupe_key(None, "render", {"clip_count": 3})

    assert key_a1 == key_a2  # stable
    assert key_a1 != key_b  # params-sensitive
    assert key_a1 != key_c  # project-sensitive


def test_unique_constraint_blocks_duplicate_dedupe_key(tmp_db_url: str) -> None:
    """Two raw inserts with the same dedupe_key must not both persist."""
    from sqlalchemy.exc import IntegrityError

    init_db(tmp_db_url)
    project_id = _make_project(tmp_db_url)

    with session_scope(tmp_db_url) as session:
        jobs.enqueue_job(
            session, stage="render", project_id=project_id, params={"a": 1}
        )

    failed = False
    try:
        with session_scope(tmp_db_url) as session:
            session.add(
                JobQueue(
                    stage="render",
                    project_id=project_id,
                    dedupe_key=jobs.make_dedupe_key(project_id, "render", {"a": 1}),
                    state=JobState.PENDING.value,
                )
            )
            session.flush()
    except IntegrityError:
        failed = True

    assert failed is True
    with session_scope(tmp_db_url) as session:
        assert len(list(session.scalars(select(JobQueue)).all())) == 1
