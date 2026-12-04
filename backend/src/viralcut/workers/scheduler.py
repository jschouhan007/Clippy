"""SQLite-backed local job scheduler (Phase 5).

This is a **zero-cost, Windows-11-native** replacement for an external broker
(no Redis/RabbitMQ/cron). All state lives in the existing SQLite database via the
:class:`~viralcut.projects.db.JobQueue` / :class:`~viralcut.projects.db.DeadLetter`
ORM models.

Design highlights (ideas re-implemented independently — see plan §Phase 5):

* **Deduplication** — ``dedupe_key`` is a unique fingerprint of
  ``(project, stage, params)``; :func:`enqueue_job` therefore guarantees *at most
  one pending job* for a given unit of work.
* **Scheduling** — ``next_run_at`` is the earliest claim time, giving delayed /
  "unique scheduled" runs without cron.
* **Admission control** — :func:`claim_next_due` refuses to start a job while the
  number of ``running`` jobs is at ``max_concurrent``.
* **Retries + dead-lettering** — :func:`fail_job` reschedules with exponential
  backoff until ``max_attempts`` is exhausted, then records a
  :class:`~viralcut.projects.db.DeadLetter`.

The module exposes two flavours of the same API:

* module-level functions taking a SQLAlchemy ``Session`` (easy to unit-test and
  to compose inside an existing transaction); and
* :class:`JobScheduler`, a thin convenience wrapper that manages its own session
  scope from a ``database_url``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session

from viralcut.core.hashing import hash_payload
from viralcut.projects import db as db_ops
from viralcut.projects.db import DeadLetter, JobQueue, session_scope


class JobState(StrEnum):
    """Lifecycle states of a queued job."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    DEAD = "dead"


#: States from which a job will not be claimed again unless re-enqueued.
TERMINAL_STATES: frozenset[JobState] = frozenset(
    {JobState.DONE, JobState.FAILED, JobState.DEAD}
)
#: States that count as "in flight" for dedupe purposes.
ACTIVE_STATES: frozenset[JobState] = frozenset({JobState.PENDING, JobState.RUNNING})


@dataclass(frozen=True)
class JobRecord:
    """A detached snapshot of a queued job (session-independent)."""

    id: str
    project_id: str | None
    stage: str
    state: JobState
    attempts: int
    max_attempts: int
    dedupe_key: str
    payload: dict[str, Any] | None = None
    last_error: str | None = None


def _utcnow() -> datetime:
    """Naive UTC now.

    The SQLite dialect stores ``DateTime`` values as timezone-less strings, so we
    normalise to *naive UTC* everywhere to keep storage and comparisons
    consistent.
    """
    return datetime.now(UTC).replace(tzinfo=None)


def _as_naive_utc(value: datetime) -> datetime:
    """Normalise ``value`` to naive UTC (converting aware datetimes first)."""
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def make_dedupe_key(
    project_id: str | None, stage: str, params: dict[str, Any] | None = None
) -> str:
    """Return a stable dedupe fingerprint for ``(project, stage, params)``."""
    return hash_payload(
        {"project_id": project_id, "stage": stage, "params": params or {}}
    )


def to_record(job: JobQueue) -> JobRecord:
    """Convert a :class:`JobQueue` ORM row to a detached :class:`JobRecord`."""
    return JobRecord(
        id=job.id,
        project_id=job.project_id,
        stage=job.stage,
        state=JobState(job.state),
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        dedupe_key=job.dedupe_key,
        payload=dict(job.payload_json) if job.payload_json else None,
        last_error=job.last_error,
    )


# ---------------------------------------------------------------------------
# Enqueue (unique scheduled)
# ---------------------------------------------------------------------------
def enqueue_job(
    session: Session,
    *,
    stage: str,
    project_id: str | None = None,
    params: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    next_run_at: datetime | None = None,
    delay_seconds: float = 0.0,
    max_attempts: int = 3,
    dedupe_key: str | None = None,
) -> JobQueue:
    """Insert — or dedupe against — a queued job, returning the live row.

    At most one job exists per ``dedupe_key``. If an *active* (pending/running)
    job already matches, it is returned unchanged. If a *terminal* job matches,
    it is reset to ``pending`` (so re-enqueueing after success/failure works).
    ``params`` defaults to ``payload`` for fingerprinting when omitted.
    """
    key = dedupe_key or make_dedupe_key(
        project_id, stage, payload if params is None else params
    )
    now = _utcnow()
    when = (
        _as_naive_utc(next_run_at)
        if next_run_at is not None
        else now + timedelta(seconds=delay_seconds)
    )

    existing = db_ops.get_job_by_dedupe(session, key)
    if existing is not None:
        if JobState(existing.state) in ACTIVE_STATES:
            # Dedupe: a pending/running job already covers this unit of work.
            return existing
        # Terminal job: reset it in place so the unique key is preserved.
        existing.state = JobState.PENDING.value
        existing.attempts = 0
        existing.max_attempts = max_attempts
        existing.next_run_at = when
        existing.payload_json = payload if payload is not None else existing.payload_json
        existing.last_error = None
        existing.locked_at = None
        existing.worker_id = None
        session.flush()
        return existing

    from sqlalchemy.exc import IntegrityError

    try:
        with session.begin_nested():
            return db_ops.create_job(
                session,
                stage=stage,
                dedupe_key=key,
                project_id=project_id,
                payload=payload,
                next_run_at=when,
                max_attempts=max_attempts,
                state=JobState.PENDING.value,
            )
    except IntegrityError:
        concurrent = db_ops.get_job_by_dedupe(session, key)
        if concurrent is None:
            raise
        if JobState(concurrent.state) in ACTIVE_STATES:
            return concurrent
        concurrent.state = JobState.PENDING.value
        concurrent.attempts = 0
        concurrent.max_attempts = max_attempts
        concurrent.next_run_at = when
        concurrent.payload_json = payload if payload is not None else concurrent.payload_json
        concurrent.last_error = None
        concurrent.locked_at = None
        concurrent.worker_id = None
        session.flush()
        return concurrent


# ---------------------------------------------------------------------------
# Claim (with admission control)
# ---------------------------------------------------------------------------
def _begin_immediate_sqlite(session: Session) -> None:
    """Acquire an immediate SQLite write lock when starting an explicit write step."""
    try:
        bind = session.get_bind()
        if bind is not None and bind.dialect.name == "sqlite" and not session.in_transaction():
            from sqlalchemy import text

            session.execute(text("BEGIN IMMEDIATE"))
    except Exception:
        pass


def _reclaim_stale_locks(
    session: Session,
    *,
    now: datetime,
    stale_seconds: float | None = 3600.0,
) -> int:
    """Recover expired ``running`` locks, dead-lettering once max_attempts is reached."""
    if stale_seconds is None or stale_seconds <= 0:
        return 0
    from sqlalchemy import select

    cutoff = _as_naive_utc(now) - timedelta(seconds=stale_seconds)
    stale_rows = session.scalars(
        select(JobQueue).where(
            JobQueue.state == JobState.RUNNING.value,
            JobQueue.locked_at.is_not(None),
            JobQueue.locked_at < cutoff,
        )
    ).all()
    reclaimed = 0
    for row in stale_rows:
        if row.attempts < 1:
            row.attempts = 1
        effective_max = max(1, int(row.max_attempts or 1))
        if row.attempts >= effective_max:
            dead_letter(
                session,
                row.id,
                error=row.last_error or "Exceeded max attempts after stale running lock",
            )
        else:
            row.state = JobState.PENDING.value
            row.locked_at = None
            row.worker_id = None
            row.last_error = row.last_error or "Recovered stale running lock"
        reclaimed += 1
    if reclaimed:
        session.flush()
    return reclaimed


def heartbeat_job(
    session: Session,
    job_id: str,
    *,
    now: datetime | None = None,
    worker_id: str | None = None,
) -> bool:
    """Refresh ``locked_at`` for an active ``running`` job so long renders stay owned."""
    from sqlalchemy import update

    when = _as_naive_utc(now) if now is not None else _utcnow()
    stmt = update(JobQueue).where(
        JobQueue.id == job_id,
        JobQueue.state == JobState.RUNNING.value,
    )
    if worker_id is not None:
        stmt = stmt.where(JobQueue.worker_id == worker_id)
    res = session.execute(
        stmt.values(locked_at=when).execution_options(synchronize_session=False)
    )
    return int(res.rowcount or 0) == 1


def running_count(session: Session) -> int:
    """Return the number of jobs currently in the ``running`` state."""
    return db_ops.count_jobs_by_state(session, JobState.RUNNING.value)


def can_admit(session: Session, *, max_concurrent: int) -> bool:
    """Return whether a new job may start under the concurrency limit."""
    return running_count(session) < max_concurrent


def claim_next_due(
    session: Session,
    *,
    now: datetime | None = None,
    max_concurrent: int = 2,
    worker_id: str | None = None,
    project_id: str | None = None,
    stale_lock_seconds: float | None = 3600.0,
) -> JobQueue | None:
    """Atomically claim the earliest due ``pending`` job, or return ``None``."""
    from sqlalchemy import select, update

    when = _as_naive_utc(now) if now is not None else _utcnow()
    _begin_immediate_sqlite(session)
    _reclaim_stale_locks(session, now=when, stale_seconds=stale_lock_seconds)

    while True:
        if not can_admit(session, max_concurrent=max_concurrent):
            return None

        stmt = select(JobQueue.id).where(
            JobQueue.state == JobState.PENDING.value,
            JobQueue.next_run_at <= when,
        )
        if project_id is not None:
            stmt = stmt.where(JobQueue.project_id == project_id)
        stmt = stmt.order_by(JobQueue.next_run_at, JobQueue.created_at, JobQueue.id).limit(1)

        cand_id = session.scalars(stmt).first()
        if cand_id is None:
            return None

        res = session.execute(
            update(JobQueue)
            .where(
                JobQueue.id == cand_id,
                JobQueue.state == JobState.PENDING.value,
            )
            .values(
                state=JobState.RUNNING.value,
                attempts=JobQueue.attempts + 1,
                locked_at=when,
                worker_id=worker_id,
            )
            .execution_options(synchronize_session=False)
        )
        if int(res.rowcount or 0) == 1:
            job = db_ops.get_job(session, cand_id)
            if job is not None:
                session.refresh(job)
            return job


def claim_job(
    session: Session,
    job_id: str,
    *,
    now: datetime | None = None,
    max_concurrent: int = 2,
    worker_id: str | None = None,
    stale_lock_seconds: float | None = 3600.0,
) -> JobQueue | None:
    """Atomically claim a *specific* pending job by id (admission-controlled)."""
    from sqlalchemy import update

    when = _as_naive_utc(now) if now is not None else _utcnow()
    _begin_immediate_sqlite(session)
    _reclaim_stale_locks(session, now=when, stale_seconds=stale_lock_seconds)
    if not can_admit(session, max_concurrent=max_concurrent):
        return None

    res = session.execute(
        update(JobQueue)
        .where(
            JobQueue.id == job_id,
            JobQueue.state == JobState.PENDING.value,
        )
        .values(
            state=JobState.RUNNING.value,
            attempts=JobQueue.attempts + 1,
            locked_at=when,
            worker_id=worker_id,
        )
        .execution_options(synchronize_session=False)
    )
    if int(res.rowcount or 0) != 1:
        return None
    job = db_ops.get_job(session, job_id)
    if job is not None:
        session.refresh(job)
    return job


# ---------------------------------------------------------------------------
# Completion / retry / dead-letter
# ---------------------------------------------------------------------------
def complete_job(session: Session, job_id: str) -> JobQueue | None:
    """Mark a claimed job ``done``; clears the lock and last error."""
    job = db_ops.get_job(session, job_id)
    if job is None:
        return None
    job.state = JobState.DONE.value
    job.last_error = None
    job.locked_at = None
    job.worker_id = None
    session.flush()
    return job


def reschedule(
    session: Session,
    job_id: str,
    *,
    delay_seconds: float = 0.0,
    error: str | None = None,
    now: datetime | None = None,
) -> JobQueue | None:
    """Return a job to ``pending`` with a new ``next_run_at`` (delayed retry)."""
    job = db_ops.get_job(session, job_id)
    if job is None:
        return None
    base = _as_naive_utc(now) if now is not None else _utcnow()
    job.state = JobState.PENDING.value
    job.next_run_at = base + timedelta(seconds=delay_seconds)
    job.locked_at = None
    job.worker_id = None
    if error is not None:
        job.last_error = error
    session.flush()
    return job


def dead_letter(
    session: Session,
    job_id: str,
    *,
    error: str | None = None,
) -> DeadLetter | None:
    """Terminally fail a job and record a :class:`DeadLetter`; returns the record."""
    job = db_ops.get_job(session, job_id)
    if job is None:
        return None
    if error is not None:
        job.last_error = error
    job.state = JobState.DEAD.value
    job.locked_at = None
    job.worker_id = None
    record = db_ops.create_dead_letter(
        session,
        job_id=job.id,
        stage=job.stage,
        dedupe_key=job.dedupe_key,
        attempts=job.attempts,
        project_id=job.project_id,
        payload=job.payload_json,
        error=job.last_error,
    )
    session.flush()
    return record


def fail_job(
    session: Session,
    job_id: str,
    *,
    error: str | None = None,
    max_attempts: int | None = None,
    backoff_seconds: float = 5.0,
    now: datetime | None = None,
) -> JobQueue | DeadLetter | None:
    """Record a job failure: retry with backoff, or dead-letter once exhausted.

    ``attempts`` was already incremented at claim time, so the effective limit
    is reached when ``attempts >= max_attempts``.
    """
    job = db_ops.get_job(session, job_id)
    if job is None:
        return None

    effective_max = max_attempts if max_attempts is not None else job.max_attempts
    if error is not None:
        job.last_error = error

    if job.attempts >= effective_max:
        return dead_letter(session, job_id, error=error)

    delay = backoff_seconds * (2 ** max(0, job.attempts - 1))
    return reschedule(session, job_id, delay_seconds=delay, error=error, now=now)


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------
class JobScheduler:
    """Self-contained helper managing its own SQLite sessions.

    Prefer the module-level functions when you already hold a session; use this
    class for standalone call sites (CLI, worker loop). ``database_url=None``
    defers to the settings-provided URL.
    """

    def __init__(self, *, database_url: str | None = None, worker_id: str | None = None) -> None:
        self._database_url = database_url
        self._worker_id = worker_id

    def enqueue(self, **kwargs: Any) -> JobRecord:
        with session_scope(self._database_url) as session:
            return to_record(enqueue_job(session, **kwargs))

    def claim_next_due(
        self,
        *,
        now: datetime | None = None,
        max_concurrent: int = 2,
        stale_lock_seconds: float | None = 3600.0,
    ) -> JobRecord | None:
        with session_scope(self._database_url) as session:
            job = claim_next_due(
                session,
                now=now,
                max_concurrent=max_concurrent,
                worker_id=self._worker_id,
                stale_lock_seconds=stale_lock_seconds,
            )
            return to_record(job) if job is not None else None

    def claim_job(
        self,
        job_id: str,
        *,
        max_concurrent: int = 2,
        stale_lock_seconds: float | None = 3600.0,
    ) -> JobRecord | None:
        with session_scope(self._database_url) as session:
            job = claim_job(
                session,
                job_id,
                max_concurrent=max_concurrent,
                worker_id=self._worker_id,
                stale_lock_seconds=stale_lock_seconds,
            )
            return to_record(job) if job is not None else None

    def heartbeat(self, job_id: str) -> bool:
        with session_scope(self._database_url) as session:
            return heartbeat_job(session, job_id, worker_id=self._worker_id)

    def complete(self, job_id: str) -> None:
        with session_scope(self._database_url) as session:
            complete_job(session, job_id)

    def reschedule(
        self, job_id: str, *, delay_seconds: float = 0.0, error: str | None = None
    ) -> None:
        with session_scope(self._database_url) as session:
            reschedule(session, job_id, delay_seconds=delay_seconds, error=error)

    def dead_letter(self, job_id: str, *, error: str | None = None) -> None:
        with session_scope(self._database_url) as session:
            dead_letter(session, job_id, error=error)

    def fail(
        self,
        job_id: str,
        *,
        error: str | None = None,
        max_attempts: int | None = None,
        backoff_seconds: float = 5.0,
    ) -> None:
        with session_scope(self._database_url) as session:
            fail_job(
                session,
                job_id,
                error=error,
                max_attempts=max_attempts,
                backoff_seconds=backoff_seconds,
            )

    def running_count(self) -> int:
        with session_scope(self._database_url) as session:
            return running_count(session)


__all__ = [
    "ACTIVE_STATES",
    "TERMINAL_STATES",
    "JobRecord",
    "JobScheduler",
    "JobState",
    "can_admit",
    "claim_job",
    "claim_next_due",
    "complete_job",
    "dead_letter",
    "enqueue_job",
    "fail_job",
    "heartbeat_job",
    "make_dedupe_key",
    "reschedule",
    "running_count",
    "to_record",
]
