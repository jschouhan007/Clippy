"""Resumable, dependency-light stage queue.

Stage status is persisted in SQLite (the ``stage_status`` table) so that when a
pipeline is re-run, stages already marked ``done`` are skipped. There is no
Celery/RQ dependency — this is a thin, deterministic state tracker around the
existing database.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralcut.projects.db import StageStatus, session_scope


class StageState(StrEnum):
    """Lifecycle states of a pipeline stage."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class StageRecord:
    """A snapshot of a stage's persisted status."""

    stage_name: str
    stage_version: str
    status: StageState
    error: str | None = None


class StageQueue:
    """Tracks stage status for one ``(project, source)`` pair.

    Usage::

        q = StageQueue(project_id, source_hash)
        if q.should_run("transcribe", "1"):
            q.mark_running("transcribe", "1")
            try:
                ...  # do work
                q.mark_done("transcribe", "1")
            except Exception as exc:
                q.mark_failed("transcribe", "1", str(exc))
    """

    def __init__(
        self,
        project_id: str,
        source_hash: str,
        *,
        database_url: str | None = None,
    ) -> None:
        self.project_id = project_id
        self.source_hash = source_hash
        self._database_url = database_url

    # -- internal -------------------------------------------------------
    def _query(self, session: Session, stage_name: str, stage_version: str) -> StageStatus | None:
        return session.scalars(
            select(StageStatus).where(
                StageStatus.project_id == self.project_id,
                StageStatus.source_hash == self.source_hash,
                StageStatus.stage_name == stage_name,
                StageStatus.stage_version == stage_version,
            )
        ).first()

    def _upsert(
        self, session: Session, stage_name: str, stage_version: str, **changes: object
    ) -> StageStatus:
        record = self._query(session, stage_name, stage_version)
        if record is None:
            record = StageStatus(
                project_id=self.project_id,
                source_hash=self.source_hash,
                stage_name=stage_name,
                stage_version=stage_version,
                params_hash="",
            )
            session.add(record)
        for key, value in changes.items():
            setattr(record, key, value)
        session.flush()
        return record

    # -- public API -----------------------------------------------------
    def status(self, stage_name: str, stage_version: str) -> StageState:
        """Return the current state, defaulting to ``PENDING``."""
        with session_scope(self._database_url) as session:
            record = self._query(session, stage_name, stage_version)
            if record is None:
                return StageState.PENDING
            return StageState(record.status)

    def is_done(self, stage_name: str, stage_version: str) -> bool:
        """Return whether the stage has completed successfully."""
        return self.status(stage_name, stage_version) == StageState.DONE

    def should_run(self, stage_name: str, stage_version: str) -> bool:
        """Return whether the stage still needs to run (i.e. not done)."""
        return not self.is_done(stage_name, stage_version)

    def mark_running(self, stage_name: str, stage_version: str) -> None:
        with session_scope(self._database_url) as session:
            self._upsert(
                session,
                stage_name,
                stage_version,
                status=StageState.RUNNING.value,
                error=None,
            )

    def mark_done(self, stage_name: str, stage_version: str) -> None:
        with session_scope(self._database_url) as session:
            self._upsert(
                session,
                stage_name,
                stage_version,
                status=StageState.DONE.value,
                error=None,
            )

    def mark_failed(self, stage_name: str, stage_version: str, error: str | None = None) -> None:
        with session_scope(self._database_url) as session:
            self._upsert(
                session,
                stage_name,
                stage_version,
                status=StageState.FAILED.value,
                error=error,
            )

    def reset(self, stage_name: str | None = None) -> None:
        """Reset one stage (or all stages) back to ``pending``."""
        with session_scope(self._database_url) as session:
            stmt = select(StageStatus).where(
                StageStatus.project_id == self.project_id,
                StageStatus.source_hash == self.source_hash,
            )
            if stage_name is not None:
                stmt = stmt.where(StageStatus.stage_name == stage_name)
            for record in session.scalars(stmt).all():
                record.status = StageState.PENDING.value
                record.error = None
            session.flush()

    def all_records(self) -> list[StageRecord]:
        """Return every persisted stage record for this project/source."""
        with session_scope(self._database_url) as session:
            rows = session.scalars(
                select(StageStatus)
                .where(
                    StageStatus.project_id == self.project_id,
                    StageStatus.source_hash == self.source_hash,
                )
                .order_by(StageStatus.id)
            ).all()
            return [
                StageRecord(
                    stage_name=row.stage_name,
                    stage_version=row.stage_version,
                    status=StageState(row.status),
                    error=row.error,
                )
                for row in rows
            ]
