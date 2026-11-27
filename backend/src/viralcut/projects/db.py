"""SQLite persistence layer.

Uses the **SQLAlchemy 2.0 ORM** (typed ``Mapped[...]`` declarative models) rather
than raw ``sqlite3`` so relationships, migrations and type-checking stay
manageable as the schema grows. A single SQLite database holds all entities.

Public entry points:

* :func:`init_db` / :func:`get_engine` / :func:`session_scope` — engine wiring.
* Repository helpers: :func:`create_project`, :func:`get_project`,
  :func:`save_transcript`, :func:`save_candidates`, :func:`save_edit_plan`,
  :func:`create_render_job`, :func:`update_render_job`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    delete,
    select,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    relationship,
    sessionmaker,
)

from viralcut.core.config import get_settings


def _utcnow() -> datetime:
    """Timezone-aware UTC timestamp for ``created_at`` / ``updated_at``."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class TimestampMixin:
    """Adds ``created_at`` / ``updated_at`` columns."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


# ---------------------------------------------------------------------------
# ORM models
# ---------------------------------------------------------------------------
class Project(TimestampMixin, Base):
    """A source media project."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    name: Mapped[str] = mapped_column(String(255))
    source_path: Mapped[str] = mapped_column(Text)
    source_hash: Mapped[str | None] = mapped_column(String(128), index=True)
    duration: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    fps: Mapped[float | None] = mapped_column(Float)
    codec: Mapped[str | None] = mapped_column(String(64))
    has_audio: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="created")
    settings_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    transcript_segments: Mapped[list[TranscriptSegment]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    scenes: Mapped[list[Scene]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    speakers: Mapped[list[Speaker]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    candidates: Mapped[list[CandidateClip]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    edit_plans: Mapped[list[EditPlanRecord]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    render_jobs: Mapped[list[RenderJob]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    job_queue: Mapped[list[JobQueue]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class TranscriptSegment(TimestampMixin, Base):
    """A transcript segment belonging to a project."""

    __tablename__ = "transcript_segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    segment_index: Mapped[int] = mapped_column(Integer)
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(16))
    speaker_id: Mapped[str | None] = mapped_column(String(64))
    confidence: Mapped[float | None] = mapped_column(Float)
    words_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)

    project: Mapped[Project] = relationship(back_populates="transcript_segments")


class Scene(TimestampMixin, Base):
    """A detected scene boundary."""

    __tablename__ = "scenes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    scene_index: Mapped[int] = mapped_column(Integer)
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    scene_type: Mapped[str | None] = mapped_column(String(64))

    project: Mapped[Project] = relationship(back_populates="scenes")


class Speaker(TimestampMixin, Base):
    """A diarised speaker (optional; single-speaker MVP may have none)."""

    __tablename__ = "speakers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(String(128))
    voice_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    face_crop_path: Mapped[str | None] = mapped_column(Text)

    project: Mapped[Project] = relationship(back_populates="speakers")


class CandidateClip(TimestampMixin, Base):
    """A candidate moment with scores and rationale."""

    __tablename__ = "candidate_clips"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    start: Mapped[float] = mapped_column(Float)
    end: Mapped[float] = mapped_column(Float)
    text: Mapped[str | None] = mapped_column(Text)
    topic: Mapped[str | None] = mapped_column(String(255))
    start_word_index: Mapped[int | None] = mapped_column(Integer)
    end_word_index: Mapped[int | None] = mapped_column(Integer)
    scores_json: Mapped[dict[str, float] | None] = mapped_column(JSON)
    rationale: Mapped[str | None] = mapped_column(Text)
    warnings_json: Mapped[list[str] | None] = mapped_column(JSON)

    project: Mapped[Project] = relationship(back_populates="candidates")


class EditPlanRecord(TimestampMixin, Base):
    """A versioned, engine-independent edit plan (stored as JSON)."""

    __tablename__ = "edit_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    source_hash: Mapped[str | None] = mapped_column(String(128))
    plan_json: Mapped[dict[str, Any]] = mapped_column(JSON)

    project: Mapped[Project] = relationship(back_populates="edit_plans")


class RenderJob(TimestampMixin, Base):
    """A render job: status, progress, outputs and logs."""

    __tablename__ = "render_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="pending")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    output_paths_json: Mapped[list[str] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    logs: Mapped[str | None] = mapped_column(Text)

    project: Mapped[Project] = relationship(back_populates="render_jobs")


class StylePack(TimestampMixin, Base):
    """A versioned style pack (visual/editing parameters as JSON)."""

    __tablename__ = "style_packs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(128))
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class UserPreference(TimestampMixin, Base):
    """Local feedback / preference record."""

    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(128), index=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class StageStatus(TimestampMixin, Base):
    """Persisted stage status enabling resumable pipelines."""

    __tablename__ = "stage_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(String(64), index=True)
    source_hash: Mapped[str] = mapped_column(String(128), index=True)
    stage_name: Mapped[str] = mapped_column(String(64))
    stage_version: Mapped[str] = mapped_column(String(32))
    params_hash: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    error: Mapped[str | None] = mapped_column(Text)


class JobQueue(TimestampMixin, Base):
    """A durable, schedulable background job row (SQLite-only local queue).

    Unlike :class:`StageStatus` (which tracks *per-stage* resumability inside a
    pipeline), ``JobQueue`` tracks *whole jobs* (e.g. an autopilot render) so the
    API can enqueue work, admit it under a concurrency limit, delay it via
    ``next_run_at`` and dedupe it via ``dedupe_key``.

    ``dedupe_key`` is **unique**: at most one row exists per
    ``(project, stage, params)`` fingerprint, which is what guarantees a
    "unique scheduled" job (the idea behind supoclip's unique cron, re-implemented
    with SQLite only — no cron, no broker).
    """

    __tablename__ = "job_queue"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[str] = mapped_column(String(64), index=True)
    #: Lifecycle state; see :class:`viralcut.workers.scheduler.JobState`.
    state: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    #: Number of execution attempts already made.
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    #: Maximum attempts before the job is dead-lettered.
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    #: Earliest time the job may be claimed; enables scheduled/delayed runs.
    next_run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, index=True
    )
    #: Stable fingerprint of (project, stage, params); unique to dedupe.
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    #: Engine-independent job payload (never a raw shell string).
    payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    #: Last error message, if any.
    last_error: Mapped[str | None] = mapped_column(Text)
    #: When the job was claimed (``state == running``); ``None`` otherwise.
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Free-form owner tag of the claiming worker (in-process loop).
    worker_id: Mapped[str | None] = mapped_column(String(64))

    project: Mapped[Project | None] = relationship(back_populates="job_queue")


class DeadLetter(TimestampMixin, Base):
    """Terminal record for a job that exhausted its retries.

    Dead-lettered jobs are retained for inspection/replay and are never claimed
    again. Kept as a separate table so the live queue stays small and fast.
    """

    __tablename__ = "dead_letter"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str | None] = mapped_column(String(64), index=True)
    stage: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    dedupe_key: Mapped[str] = mapped_column(String(128), index=True)
    payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)


class ClipAnalytics(TimestampMixin, Base):
    """Local performance tracking for rendered clips (powers ranking feedback loop)."""

    __tablename__ = "clip_analytics"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    clip_id: Mapped[str] = mapped_column(String(64), index=True)
    platform: Mapped[str] = mapped_column(String(32), default="tiktok")
    style_preset: Mapped[str | None] = mapped_column(String(64))
    caption_style: Mapped[str | None] = mapped_column(String(64))
    visual_effect: Mapped[str | None] = mapped_column(String(64))
    duration: Mapped[float | None] = mapped_column(Float)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    watch_time_avg: Mapped[float | None] = mapped_column(Float)
    completion_rate: Mapped[float | None] = mapped_column(Float)
    is_winner: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str | None] = mapped_column(Text)


class PublishRecord(TimestampMixin, Base):
    """History of social uploads and export bundles."""

    __tablename__ = "publish_records"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    clip_id: Mapped[str | None] = mapped_column(String(64))
    platform: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(32), default="queued")
    remote_id: Mapped[str | None] = mapped_column(String(128))
    remote_url: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)


# ---------------------------------------------------------------------------
# Engine / session management
# ---------------------------------------------------------------------------
_engine: Engine | None = None
_SessionFactory: sessionmaker[Session] | None = None


def get_engine(database_url: str | None = None, *, create: bool = True) -> Engine:
    """Return (and memoise) the SQLAlchemy engine.

    Defaults to the settings-provided SQLite URL. For file-based SQLite the
    parent directory is created when ``create`` is true.
    """
    global _engine, _SessionFactory

    if _engine is not None and database_url is None:
        return _engine

    url = database_url or get_settings().resolved_database_url()

    if url.startswith("sqlite:///") and ":memory:" not in url:
        db_path = Path(url.removeprefix("sqlite:///"))
        if create:
            db_path.parent.mkdir(parents=True, exist_ok=True)

    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, future=True, connect_args=connect_args)

    if database_url is None:
        _engine = engine
        _SessionFactory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    return engine


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    """Return the memoised session factory, creating it if needed."""
    global _SessionFactory
    if _SessionFactory is None or database_url is not None:
        engine = get_engine(database_url)
        factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        if database_url is None:
            _SessionFactory = factory
        return factory
    return _SessionFactory


def init_db(database_url: str | None = None, *, engine: Engine | None = None) -> Engine:
    """Create the database file and all tables. Idempotent."""
    target = engine or get_engine(database_url)
    Base.metadata.create_all(target)
    return target


@contextmanager
def session_scope(database_url: str | None = None) -> Iterator[Session]:
    """Provide a transactional session scope.

    Commits on success, rolls back on exception, always closes.
    """
    session = get_session_factory(database_url)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_engine() -> None:
    """Dispose the memoised engine (primarily for tests)."""
    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None


# ---------------------------------------------------------------------------
# Repository helpers
# ---------------------------------------------------------------------------
def _as_dict(value: Any, *, default: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if value is None:
        return default
    if hasattr(value, "model_dump"):
        return cast("dict[str, Any]", value.model_dump(mode="json"))
    return dict(value)


def create_project(
    session: Session,
    *,
    name: str,
    source_path: str,
    source_hash: str | None = None,
    duration: float | None = None,
    width: int | None = None,
    height: int | None = None,
    fps: float | None = None,
    codec: str | None = None,
    has_audio: bool = False,
    settings: dict[str, Any] | None = None,
) -> Project:
    """Insert and return a new :class:`Project`."""
    project = Project(
        name=name,
        source_path=source_path,
        source_hash=source_hash,
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        codec=codec,
        has_audio=has_audio,
        settings_json=settings,
    )
    session.add(project)
    session.flush()
    return project


def get_project(session: Session, project_id: str) -> Project | None:
    """Return a project by id, or ``None``."""
    return session.get(Project, project_id)


def get_project_by_source_hash(session: Session, source_hash: str) -> Project | None:
    """Return the most recent project for ``source_hash``, or ``None``.

    Lets repeated ``viralcut run`` invocations reuse an existing project row
    (and therefore its stage-queue records) so the pipeline resumes instead of
    reprocessing unchanged sources.
    """
    stmt = (
        select(Project)
        .where(Project.source_hash == source_hash)
        .order_by(Project.created_at.desc())
    )
    return session.scalars(stmt).first()


def list_projects(session: Session) -> Sequence[Project]:
    """Return all projects ordered by creation time descending."""
    return session.scalars(select(Project).order_by(Project.created_at.desc())).all()


def delete_project(session: Session, project_id: str) -> bool:
    """Delete a project (cascading children). Returns ``True`` if found."""
    project = session.get(Project, project_id)
    if project is None:
        return False
    session.delete(project)
    return True


def update_project_media(
    session: Session,
    project_id: str,
    media: Any,
    *,
    source_hash: str | None = None,
    audio_path: str | None = None,
    extra: dict[str, Any] | None = None,
) -> Project | None:
    """Persist probed media metadata (and the extracted audio path) on a project.

    ``media`` may be a Pydantic ``MediaInfo`` model or a mapping with the same
    keys. The audio path and any extras are stored under an ``ingest`` section of
    ``settings_json`` so no schema migration is required. Returns the updated
    project or ``None`` if not found.
    """
    project = session.get(Project, project_id)
    if project is None:
        return None
    data = media.model_dump(mode="json") if hasattr(media, "model_dump") else dict(media)

    project.duration = data.get("duration", project.duration)
    project.width = data.get("width", project.width)
    project.height = data.get("height", project.height)
    project.fps = data.get("fps", project.fps)
    project.codec = data.get("codec", project.codec)
    project.has_audio = bool(data.get("has_audio", project.has_audio))
    if source_hash is not None:
        project.source_hash = source_hash

    settings_json = dict(project.settings_json or {})
    ingest_section = dict(settings_json.get("ingest") or {})
    if audio_path is not None:
        ingest_section["audio_path"] = audio_path
    if extra:
        ingest_section.update(extra)
    settings_json["ingest"] = ingest_section
    project.settings_json = settings_json
    session.flush()
    return project


def get_project_ingest(session: Session, project_id: str) -> dict[str, Any]:
    """Return the persisted ``ingest`` section for a project (or ``{}``)."""
    project = session.get(Project, project_id)
    if project is None or not project.settings_json:
        return {}
    section = project.settings_json.get("ingest")
    return dict(section) if isinstance(section, dict) else {}


def save_transcript(
    session: Session,
    project_id: str,
    segments: Sequence[Any],
    *,
    language: str | None = None,
) -> int:
    """Persist transcript segments for a project; returns the count saved.

    ``segments`` may be Pydantic ``TranscriptSegment`` models or mappings with
    ``id``/``start``/``end``/``text``/``words`` keys. Existing segments for the
    project are replaced.
    """
    for existing in session.scalars(
        select(TranscriptSegment).where(TranscriptSegment.project_id == project_id)
    ).all():
        session.delete(existing)

    count = 0
    for index, segment in enumerate(segments):
        data = segment.model_dump(mode="json") if hasattr(segment, "model_dump") else dict(segment)
        words = data.get("words")
        record = TranscriptSegment(
            project_id=project_id,
            segment_index=int(data.get("id", index)),
            start=float(data["start"]),
            end=float(data["end"]),
            text=str(data.get("text", "")),
            language=language,
            words_json=list(words) if words else None,
        )
        session.add(record)
        count += 1
    session.flush()
    return count


def save_scenes(session: Session, project_id: str, scenes: Sequence[Any]) -> int:
    """Persist scene boundaries for a project; returns the count saved."""
    for existing in session.scalars(
        select(Scene).where(Scene.project_id == project_id)
    ).all():
        session.delete(existing)

    count = 0
    for index, scene in enumerate(scenes):
        data = scene.model_dump(mode="json") if hasattr(scene, "model_dump") else dict(scene)
        session.add(
            Scene(
                project_id=project_id,
                scene_index=int(data.get("index", index)),
                start=float(data["start"]),
                end=float(data["end"]),
            )
        )
        count += 1
    session.flush()
    return count


def save_candidates(session: Session, project_id: str, candidates: Sequence[Any]) -> int:
    """Persist candidate clips, replacing any existing ones for the project."""
    session.execute(delete(CandidateClip).where(CandidateClip.project_id == project_id))
    session.flush()

    count = 0
    seen_ids: set[str] = set()
    for candidate in candidates:
        data = (
            candidate.model_dump(mode="json")
            if hasattr(candidate, "model_dump")
            else dict(candidate)
        )
        cid = str(data["id"])

        # Check if this ID already exists under another project (e.g. from same source file)
        # and scope it to project_id to avoid primary key collisions
        if cid in seen_ids:
            continue

        existing_other = session.scalar(
            select(CandidateClip.id).where(CandidateClip.id == cid).limit(1)
        )
        if existing_other is not None:
            cid = f"cand-{project_id[:8]}-{cid.removeprefix('cand-')}"
            if cid in seen_ids:
                continue

        seen_ids.add(cid)

        session.add(
            CandidateClip(
                id=cid,
                project_id=project_id,
                start=float(data["start"]),
                end=float(data["end"]),
                text=data.get("text"),
                scores_json=_as_dict(data.get("scores"), default={}),
                rationale=data.get("rationale"),
            )
        )
        count += 1
    session.flush()
    return count


def get_candidates(session: Session, project_id: str) -> Sequence[CandidateClip]:
    """Return all candidate clips for a project."""
    return session.scalars(
        select(CandidateClip)
        .where(CandidateClip.project_id == project_id)
        .order_by(CandidateClip.start)
    ).all()


def save_edit_plan(
    session: Session,
    project_id: str,
    plan: Any,
    *,
    version: int | None = None,
    source_hash: str | None = None,
) -> EditPlanRecord:
    """Persist an edit plan (Pydantic model or mapping) and return the record."""
    plan_json = _as_dict(plan, default={})
    assert plan_json is not None
    record = EditPlanRecord(
        project_id=project_id,
        version=int(version or plan_json.get("version", 1)),
        source_hash=source_hash or plan_json.get("source_hash"),
        plan_json=plan_json,
    )
    session.add(record)
    session.flush()
    return record


def get_latest_edit_plan(session: Session, project_id: str) -> EditPlanRecord | None:
    """Return the most recent edit plan for a project, or ``None``."""
    return session.scalars(
        select(EditPlanRecord)
        .where(EditPlanRecord.project_id == project_id)
        .order_by(EditPlanRecord.version.desc(), EditPlanRecord.id.desc())
    ).first()


def create_render_job(session: Session, project_id: str) -> RenderJob:
    """Create a pending render job for a project."""
    job = RenderJob(project_id=project_id, status="pending", progress=0.0)
    session.add(job)
    session.flush()
    return job


def get_render_job(session: Session, job_id: str) -> RenderJob | None:
    """Return a render job by id, or ``None``."""
    return session.get(RenderJob, job_id)


def update_render_job(
    session: Session,
    job_id: str,
    *,
    status: str | None = None,
    progress: float | None = None,
    output_paths: list[str] | None = None,
    error: str | None = None,
    logs: str | None = None,
    increment_retry: bool = False,
) -> RenderJob | None:
    """Update a render job in place; returns the updated job or ``None``."""
    job = session.get(RenderJob, job_id)
    if job is None:
        return None
    if status is not None:
        job.status = status
    if progress is not None:
        job.progress = progress
    if output_paths is not None:
        job.output_paths_json = output_paths
    if error is not None:
        job.error = error
    if logs is not None:
        job.logs = logs
    if increment_retry:
        job.retry_count += 1
    session.flush()
    return job


def create_job(
    session: Session,
    *,
    stage: str,
    dedupe_key: str,
    project_id: str | None = None,
    payload: dict[str, Any] | None = None,
    next_run_at: datetime | None = None,
    max_attempts: int = 3,
    state: str = "pending",
) -> JobQueue:
    """Insert and return a new :class:`JobQueue` row.

    ``dedupe_key`` must be unique across the table; callers wanting upsert-style
    semantics should use the scheduler layer instead.
    """
    job = JobQueue(
        project_id=project_id,
        stage=stage,
        state=state,
        attempts=0,
        max_attempts=max_attempts,
        next_run_at=next_run_at or _utcnow(),
        dedupe_key=dedupe_key,
        payload_json=payload,
    )
    session.add(job)
    session.flush()
    return job


def get_job(session: Session, job_id: str) -> JobQueue | None:
    """Return a queued job by id, or ``None``."""
    return session.get(JobQueue, job_id)


def get_job_by_dedupe(session: Session, dedupe_key: str) -> JobQueue | None:
    """Return the queued job matching ``dedupe_key``, or ``None``."""
    return session.scalars(
        select(JobQueue).where(JobQueue.dedupe_key == dedupe_key)
    ).first()


def list_jobs(
    session: Session,
    *,
    state: str | None = None,
    project_id: str | None = None,
) -> Sequence[JobQueue]:
    """Return queued jobs, optionally filtered by ``state``/``project_id``."""
    stmt = select(JobQueue)
    if state is not None:
        stmt = stmt.where(JobQueue.state == state)
    if project_id is not None:
        stmt = stmt.where(JobQueue.project_id == project_id)
    return session.scalars(stmt.order_by(JobQueue.next_run_at, JobQueue.created_at)).all()


def count_jobs_by_state(session: Session, state: str) -> int:
    """Return how many jobs are currently in ``state`` (admission control)."""
    rows = session.scalars(select(JobQueue.id).where(JobQueue.state == state)).all()
    return len(rows)


def update_job(
    session: Session,
    job_id: str,
    *,
    state: str | None = None,
    attempts: int | None = None,
    next_run_at: datetime | None = None,
    last_error: str | None = None,
    locked_at: datetime | None = None,
    worker_id: str | None = None,
) -> JobQueue | None:
    """Update a queued job in place; returns the updated job or ``None``."""
    job = session.get(JobQueue, job_id)
    if job is None:
        return None
    if state is not None:
        job.state = state
    if attempts is not None:
        job.attempts = attempts
    if next_run_at is not None:
        job.next_run_at = next_run_at
    if last_error is not None:
        job.last_error = last_error
    if locked_at is not None:
        job.locked_at = locked_at
    if worker_id is not None:
        job.worker_id = worker_id
    session.flush()
    return job


def delete_job(session: Session, job_id: str) -> bool:
    """Delete a queued job by id. Returns ``True`` if a row was removed."""
    job = session.get(JobQueue, job_id)
    if job is None:
        return False
    session.delete(job)
    return True


def create_dead_letter(
    session: Session,
    *,
    job_id: str,
    stage: str,
    dedupe_key: str,
    attempts: int,
    project_id: str | None = None,
    payload: dict[str, Any] | None = None,
    error: str | None = None,
) -> DeadLetter:
    """Persist a terminal :class:`DeadLetter` record."""
    record = DeadLetter(
        job_id=job_id,
        project_id=project_id,
        stage=stage,
        attempts=attempts,
        dedupe_key=dedupe_key,
        payload_json=payload,
        error=error,
    )
    session.add(record)
    session.flush()
    return record


def list_dead_letters(session: Session) -> Sequence[DeadLetter]:
    """Return every dead-letter record, newest first."""
    return session.scalars(
        select(DeadLetter).order_by(DeadLetter.created_at.desc())
    ).all()


def save_user_preference(session: Session, key: str, value: dict[str, Any]) -> UserPreference:
    """Insert or update a user preference by key."""
    existing = session.scalars(
        select(UserPreference).where(UserPreference.key == key)
    ).first()
    if existing is not None:
        existing.value_json = value
        session.flush()
        return existing
    pref = UserPreference(key=key, value_json=value)
    session.add(pref)
    session.flush()
    return pref


def get_user_preference(session: Session, key: str) -> dict[str, Any] | None:
    """Return a persisted preference dict by key, or ``None``."""
    existing = session.scalars(
        select(UserPreference).where(UserPreference.key == key)
    ).first()
    return dict(existing.value_json) if existing and existing.value_json else None


def record_clip_analytics(
    session: Session,
    *,
    project_id: str,
    clip_id: str,
    platform: str = "tiktok",
    style_preset: str | None = None,
    caption_style: str | None = None,
    visual_effect: str | None = None,
    duration: float | None = None,
    views: int = 0,
    likes: int = 0,
    comments: int = 0,
    shares: int = 0,
    watch_time_avg: float | None = None,
    completion_rate: float | None = None,
    is_winner: bool = False,
    notes: str | None = None,
) -> ClipAnalytics:
    """Persist a clip performance analytics record."""
    row = ClipAnalytics(
        project_id=project_id,
        clip_id=clip_id,
        platform=platform,
        style_preset=style_preset,
        caption_style=caption_style,
        visual_effect=visual_effect,
        duration=duration,
        views=max(0, int(views)),
        likes=max(0, int(likes)),
        comments=max(0, int(comments)),
        shares=max(0, int(shares)),
        watch_time_avg=watch_time_avg,
        completion_rate=completion_rate,
        is_winner=bool(is_winner),
        notes=notes,
    )
    session.add(row)
    session.flush()
    return row


def list_clip_analytics(
    session: Session, *, project_id: str | None = None
) -> Sequence[ClipAnalytics]:
    """List recorded analytics entries newest first."""
    stmt = select(ClipAnalytics)
    if project_id:
        stmt = stmt.where(ClipAnalytics.project_id == project_id)
    return session.scalars(stmt.order_by(ClipAnalytics.created_at.desc())).all()


def get_analytics_summary(session: Session) -> dict[str, Any]:
    """Aggregate clip performance & derive ranking feedback signals."""
    rows = list_clip_analytics(session)
    if not rows:
        return {
            "total_records": 0,
            "total_views": 0,
            "total_likes": 0,
            "avg_completion_rate": None,
            "top_platform": None,
            "top_caption_style": None,
            "top_visual_effect": None,
            "top_style_preset": None,
            "preferred_duration": None,
            "by_platform": {},
            "by_caption_style": {},
        }

    def _engagement(r: ClipAnalytics) -> float:
        base = r.views + 4.0 * r.likes + 8.0 * r.comments + 12.0 * r.shares
        if r.is_winner:
            base += 500.0
        if r.completion_rate:
            base *= 1.0 + float(r.completion_rate)
        return float(base)

    by_platform: dict[str, dict[str, Any]] = {}
    by_caption: dict[str, dict[str, Any]] = {}
    by_effect: dict[str, float] = {}
    by_preset: dict[str, float] = {}
    comp_rates: list[float] = []
    weighted_durs: list[tuple[float, float]] = []

    for r in rows:
        score = _engagement(r)
        plat = r.platform or "tiktok"
        p_entry = by_platform.setdefault(plat, {"count": 0, "views": 0, "likes": 0, "score": 0.0})
        p_entry["count"] += 1
        p_entry["views"] += r.views
        p_entry["likes"] += r.likes
        p_entry["score"] += score

        if r.caption_style:
            c_entry = by_caption.setdefault(r.caption_style, {"count": 0, "views": 0, "likes": 0, "score": 0.0})
            c_entry["count"] += 1
            c_entry["views"] += r.views
            c_entry["likes"] += r.likes
            c_entry["score"] += score

        if r.visual_effect:
            by_effect[r.visual_effect] = by_effect.get(r.visual_effect, 0.0) + score
        if r.style_preset:
            by_preset[r.style_preset] = by_preset.get(r.style_preset, 0.0) + score
        if r.completion_rate is not None:
            comp_rates.append(float(r.completion_rate))
        if r.duration is not None and r.duration > 0:
            weighted_durs.append((float(r.duration), max(1.0, score)))

    preferred_duration = None
    if weighted_durs:
        total_w = sum(w for _, w in weighted_durs)
        preferred_duration = round(sum(d * w for d, w in weighted_durs) / total_w, 1)

    return {
        "total_records": len(rows),
        "total_views": sum(r.views for r in rows),
        "total_likes": sum(r.likes for r in rows),
        "avg_completion_rate": round(sum(comp_rates) / len(comp_rates), 3) if comp_rates else None,
        "top_platform": max(by_platform, key=lambda k: by_platform[k]["score"]) if by_platform else None,
        "top_caption_style": max(by_caption, key=lambda k: by_caption[k]["score"]) if by_caption else None,
        "top_visual_effect": max(by_effect, key=by_effect.get) if by_effect else None,  # type: ignore[arg-type]
        "top_style_preset": max(by_preset, key=by_preset.get) if by_preset else None,  # type: ignore[arg-type]
        "preferred_duration": preferred_duration,
        "by_platform": by_platform,
        "by_caption_style": by_caption,
    }


def create_publish_record(
    session: Session,
    *,
    project_id: str,
    platform: str,
    title: str = "",
    clip_id: str | None = None,
    status: str = "queued",
    remote_id: str | None = None,
    remote_url: str | None = None,
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> PublishRecord:
    """Create and persist a social publishing record."""
    rec = PublishRecord(
        project_id=project_id,
        clip_id=clip_id,
        platform=platform,
        title=title,
        status=status,
        remote_id=remote_id,
        remote_url=remote_url,
        error=error,
        metadata_json=metadata,
    )
    session.add(rec)
    session.flush()
    return rec


def list_publish_records(
    session: Session, *, project_id: str | None = None
) -> Sequence[PublishRecord]:
    """List publish records newest first."""
    stmt = select(PublishRecord)
    if project_id:
        stmt = stmt.where(PublishRecord.project_id == project_id)
    return session.scalars(stmt.order_by(PublishRecord.created_at.desc())).all()


__all__ = [
    "Base",
    "CandidateClip",
    "ClipAnalytics",
    "EditPlanRecord",
    "Project",
    "PublishRecord",
    "RenderJob",
    "Scene",
    "Speaker",
    "StageStatus",
    "StylePack",
    "TranscriptSegment",
    "UserPreference",
    "count_jobs_by_state",
    "create_dead_letter",
    "create_job",
    "create_project",
    "create_publish_record",
    "create_render_job",
    "delete_job",
    "delete_project",
    "get_analytics_summary",
    "get_candidates",
    "get_engine",
    "get_job",
    "get_job_by_dedupe",
    "get_latest_edit_plan",
    "get_project",
    "get_project_by_source_hash",
    "get_project_ingest",
    "get_render_job",
    "get_session_factory",
    "get_user_preference",
    "init_db",
    "list_clip_analytics",
    "list_dead_letters",
    "list_jobs",
    "list_projects",
    "list_publish_records",
    "record_clip_analytics",
    "reset_engine",
    "save_candidates",
    "save_edit_plan",
    "save_scenes",
    "save_transcript",
    "save_user_preference",
    "session_scope",
    "update_job",
    "update_project_media",
    "update_render_job",
]
