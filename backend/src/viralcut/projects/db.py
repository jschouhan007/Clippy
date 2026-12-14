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

import secrets
import threading
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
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
    func,
    select,
    text,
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
from viralcut.core.logging import get_logger

_logger = get_logger("projects.db")


def _utcnow() -> datetime:
    """Timezone-aware UTC timestamp for ``created_at`` / ``updated_at``."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize SQLite naive timestamps to UTC-aware datetimes."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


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
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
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


class User(TimestampMixin, Base):
    """Registered SaaS account (regular subscriber or platform admin)."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(255), default="")
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_provider: Mapped[str] = mapped_column(String(32), default="local")
    google_sub: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    subscriptions: Mapped[list[UserSubscription]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(TimestampMixin, Base):
    """Server-side revocable login session storing only a SHA-256 token hash."""

    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class SubscriptionPlan(TimestampMixin, Base):
    """Subscription tier configuration editable by Admin."""

    __tablename__ = "subscription_plans"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    tagline: Mapped[str] = mapped_column(String(255), default="")
    price_monthly_cents: Mapped[int] = mapped_column(Integer, default=1900)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    max_clips_per_month: Mapped[int] = mapped_column(Integer, default=30)
    max_projects: Mapped[int] = mapped_column(Integer, default=15)
    max_video_minutes: Mapped[int] = mapped_column(Integer, default=60)
    features_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class UserSubscription(TimestampMixin, Base):
    """User subscription ledger enforced server-side before clipping."""

    __tablename__ = "user_subscriptions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    plan_id: Mapped[str] = mapped_column(ForeignKey("subscription_plans.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending_payment", index=True)
    current_period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clips_used_this_period: Mapped[int] = mapped_column(Integer, default=0)
    payment_provider: Mapped[str] = mapped_column(String(32), default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    user: Mapped[User] = relationship(back_populates="subscriptions")
    plan: Mapped[SubscriptionPlan] = relationship()


class PromoCode(TimestampMixin, Base):
    """Admin-issued activation / promo codes granting instant plan access."""

    __tablename__ = "promo_codes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    code_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    code_hint: Mapped[str] = mapped_column(String(32))
    plan_id: Mapped[str] = mapped_column(ForeignKey("subscription_plans.id"))
    duration_days: Mapped[int] = mapped_column(Integer, default=30)
    max_uses: Mapped[int] = mapped_column(Integer, default=1)
    uses_count: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LandingClip(TimestampMixin, Base):
    """Curated showcase clip displayed on the public ClipCat AI landing page."""

    __tablename__ = "landing_clips"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: uuid.uuid4().hex)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(64), default="Viral Shorts")
    source_project_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    video_path: Mapped[str] = mapped_column(Text)
    thumbnail_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    aspect_ratio: Mapped[str] = mapped_column(String(16), default="9:16")
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    views_label: Mapped[str] = mapped_column(String(64), default="Featured")
    is_featured: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_published: Mapped[bool] = mapped_column(Boolean, default=True)


class AdminAllowlistEmail(TimestampMixin, Base):
    """Persistent Google / Admin email allowlist enforced across restarts."""

    __tablename__ = "admin_allowlist_emails"

    email: Mapped[str] = mapped_column(String(255), primary_key=True)
    is_protected: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(String(255), default="")
    added_by: Mapped[str] = mapped_column(String(255), default="system")


CORE_PROTECTED_ADMIN_EMAILS: tuple[str, ...] = (
    "casuallyjsc@gmail.com",
    "jscofficially@gmail.com",
)


# ---------------------------------------------------------------------------
# Engine / session management
# ---------------------------------------------------------------------------
_engine: Engine | None = None
_SessionFactory: sessionmaker[Session] | None = None
_ENGINES_BY_URL: dict[str, tuple[Engine, sessionmaker[Session]]] = {}
_ENGINE_CACHE_LOCK = threading.Lock()


def get_engine(database_url: str | None = None, *, create: bool = True) -> Engine:
    """Return (and memoise) the SQLAlchemy engine keyed by resolved URL."""
    global _engine, _SessionFactory

    if _engine is not None and database_url is None:
        return _engine

    url = database_url or get_settings().resolved_database_url()
    with _ENGINE_CACHE_LOCK:
        if url in _ENGINES_BY_URL:
            eng, factory = _ENGINES_BY_URL[url]
            if database_url is None:
                _engine = eng
                _SessionFactory = factory
            return eng

        if url.startswith("sqlite:///") and ":memory:" not in url:
            db_path = Path(url.removeprefix("sqlite:///"))
            if create:
                db_path.parent.mkdir(parents=True, exist_ok=True)

        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        engine = create_engine(url, future=True, connect_args=connect_args)
        factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        _ENGINES_BY_URL[url] = (engine, factory)
        if database_url is None:
            _engine = engine
            _SessionFactory = factory
        return engine


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    """Return the memoised session factory, creating it if needed."""
    global _SessionFactory
    url = database_url or get_settings().resolved_database_url()
    if database_url is None and _SessionFactory is not None:
        return _SessionFactory
    with _ENGINE_CACHE_LOCK:
        if url in _ENGINES_BY_URL:
            _eng, factory = _ENGINES_BY_URL[url]
            if database_url is None:
                _SessionFactory = factory
            return factory
    get_engine(url)
    with _ENGINE_CACHE_LOCK:
        return _ENGINES_BY_URL[url][1]


DEFAULT_SUBSCRIPTION_PLANS: list[dict[str, Any]] = [
    {
        "id": "starter",
        "name": "Creator Starter",
        "tagline": "For solo creators launching weekly Shorts & Reels.",
        "price_monthly_cents": 1900,
        "currency": "USD",
        "max_clips_per_month": 30,
        "max_projects": 15,
        "max_video_minutes": 45,
        "features_json": [
            "30 AI-cut viral clips / month",
            "Active-speaker 9:16 face tracking",
            "19 kinetic caption styles + custom size",
            "YouTube URL & local video upload",
        ],
        "is_active": True,
        "sort_order": 1,
    },
    {
        "id": "pro",
        "name": "Pro Studio",
        "tagline": "Built for high-output channels, podcasters & growth teams.",
        "price_monthly_cents": 3900,
        "currency": "USD",
        "max_clips_per_month": 150,
        "max_projects": 100,
        "max_video_minutes": 180,
        "features_json": [
            "150 AI-cut viral clips / month",
            "Split-screen interview & blurred-fit modes",
            "A/B variant testing & strict <60s cap",
            "Custom brand kit, watermark & translation",
        ],
        "is_active": True,
        "sort_order": 2,
    },
    {
        "id": "agency",
        "name": "Agency Unlimited",
        "tagline": "Unlimited clipping power for studios and multi-brand teams.",
        "price_monthly_cents": 7900,
        "currency": "USD",
        "max_clips_per_month": -1,
        "max_projects": -1,
        "max_video_minutes": 360,
        "features_json": [
            "Unlimited AI clips & concurrent renders",
            "Unlimited source projects & batch URLs",
            "AI viral metadata & script coach included",
            "Priority GPU hardware acceleration",
        ],
        "is_active": True,
        "sort_order": 3,
    },
]

DEFAULT_SITE_SETTINGS: dict[str, Any] = {
    "hero_badge": "Autonomous AI Video Clipping SaaS",
    "hero_title": "Turn Long Videos Into Viral Shorts in Minutes.",
    "hero_subtitle": (
        "ClipCat AI finds your highest-retention moments, tracks every speaker smoothly, "
        "burns trending kinetic captions, and exports platform-ready 9:16 Reels, Shorts, and TikToks."
    ),
    "cta_primary_text": "Start Creating Clips",
    "allow_signups": True,
    "maintenance_mode": False,
    "payment_instructions": (
        "Choose a plan to submit an upgrade request, redeem an activation code, or complete Stripe checkout when enabled."
    ),
    "support_email": "support@clipcat.ai",
}

SITE_SETTINGS_PREF_KEY = "site_settings"


def _migrate_sqlite_schema(target: Engine) -> None:
    """Apply safe additive column migrations on existing SQLite databases."""
    if not str(target.url).startswith("sqlite"):
        return
    with target.begin() as conn:
        cols = {
            row[1]
            for row in conn.execute(text("PRAGMA table_info(projects)")).fetchall()
        }
        if cols and "user_id" not in cols:
            conn.execute(text("ALTER TABLE projects ADD COLUMN user_id VARCHAR(64)"))


def seed_defaults_and_admin(target: Engine) -> None:
    """Seed subscription plans, landing site config, and bootstrap admin account."""
    from viralcut.core.security import hash_password

    settings = get_settings()
    factory = sessionmaker(bind=target, expire_on_commit=False, future=True)
    with factory() as session:
        # 1. Seed default subscription plans if none exist
        existing_plans = {p.id for p in session.scalars(select(SubscriptionPlan)).all()}
        for plan_data in DEFAULT_SUBSCRIPTION_PLANS:
            if plan_data["id"] not in existing_plans:
                session.add(SubscriptionPlan(**plan_data))

        # 2. Seed site settings if missing
        site_pref = session.scalars(
            select(UserPreference).where(UserPreference.key == SITE_SETTINGS_PREF_KEY)
        ).first()
        if site_pref is None:
            session.add(
                UserPreference(key=SITE_SETTINGS_PREF_KEY, value_json=dict(DEFAULT_SITE_SETTINGS))
            )

        # 3. Bootstrap / sync Admin account
        admin_email = (settings.admin_email or "admin@clipcat.ai").strip().lower()
        admin_row = session.scalars(
            select(User).where(User.email == admin_email)
        ).first()
        any_admin = session.scalars(select(User).where(User.is_admin.is_(True))).first()

        configured_pw = (settings.admin_password or "").strip()
        bootstrap_action = "kept_existing"
        if admin_row is None and any_admin is None:
            raw_pw = configured_pw
            generated_bootstrap = False
            if not raw_pw:
                raw_pw = secrets.token_urlsafe(16)
                generated_bootstrap = True
            admin_row = User(
                email=admin_email,
                full_name=(settings.admin_name or "ClipCat Admin").strip(),
                password_hash=hash_password(raw_pw),
                auth_provider="local",
                is_admin=True,
                is_active=True,
            )
            session.add(admin_row)
            session.flush()
            bootstrap_action = "created_bootstrap" if generated_bootstrap else "created"
            if generated_bootstrap:
                try:
                    cred_path = settings.resolved_app_data_dir() / "admin_credentials.txt"
                    cred_path.parent.mkdir(parents=True, exist_ok=True)
                    cred_path.write_text(
                        f"ClipCat AI Bootstrap Admin Credentials\nEmail: {admin_email}\nPassword: {raw_pw}\n"
                        "Change or configure VIRALCUT_ADMIN_PASSWORD in .env immediately.\n",
                        encoding="utf-8",
                    )
                except Exception:
                    pass
        elif admin_row is not None:
            admin_row.is_admin = True
            admin_row.is_active = True
            should_reset_pw = bool(
                configured_pw
                and (
                    not admin_row.password_hash
                    or getattr(settings, "admin_password_reset", False)
                )
            )
            if should_reset_pw:
                admin_row.password_hash = hash_password(configured_pw)
                if admin_row.auth_provider == "google":
                    admin_row.auth_provider = "both"
                bootstrap_action = "password_updated"
        elif configured_pw and any_admin is not None:
            if not any_admin.password_hash or getattr(settings, "admin_password_reset", False):
                any_admin.email = admin_email
                any_admin.password_hash = hash_password(configured_pw)
                any_admin.is_active = True
                bootstrap_action = "migrated_and_password_updated"

        _logger.info(
            "Admin bootstrap synced email=%s action=%s password_configured=%s reset_flag=%s",
            admin_email,
            bootstrap_action,
            bool(configured_pw),
            bool(getattr(settings, "admin_password_reset", False)),
        )

        # 4. Seed & lock persistent core Google Admin accounts + allowlist
        ensure_admin_allowlist_seeded(session, settings)

        # Assign any legacy orphaned projects to admin so ownership is always deterministic
        owner = admin_row or any_admin
        if owner is not None:
            orphans = session.scalars(
                select(Project).where(Project.user_id.is_(None))
            ).all()
            for proj in orphans:
                proj.user_id = owner.id

        session.commit()


def init_db(database_url: str | None = None, *, engine: Engine | None = None) -> Engine:
    """Create the database file, migrate schema, seed defaults, and ensure admin."""
    target = engine or get_engine(database_url)
    Base.metadata.create_all(target)
    _migrate_sqlite_schema(target)
    seed_defaults_and_admin(target)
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
    """Dispose every memoised engine (primarily for tests)."""
    global _engine, _SessionFactory
    with _ENGINE_CACHE_LOCK:
        disposed: set[Engine] = set()
        if _engine is not None:
            _engine.dispose()
            disposed.add(_engine)
        for eng, _ in _ENGINES_BY_URL.values():
            if eng not in disposed:
                eng.dispose()
                disposed.add(eng)
        _ENGINES_BY_URL.clear()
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
    user_id: str | None = None,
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
        user_id=user_id,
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


def list_projects(session: Session, *, user_id: str | None = None) -> Sequence[Project]:
    """Return projects ordered by creation time descending, optionally scoped to ``user_id``."""
    stmt = select(Project)
    if user_id is not None:
        stmt = stmt.where(Project.user_id == user_id)
    return session.scalars(stmt.order_by(Project.created_at.desc())).all()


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
            from viralcut.core.hashing import short_hash

            cid = f"cand-{short_hash(project_id, length=8)}-{cid.removeprefix('cand-')}"
            if cid in seen_ids:
                continue

        seen_ids.add(cid)

        raw_topic = data.get("hook_caption") or data.get("topic")
        topic_val = str(raw_topic).strip()[:255] if raw_topic else None
        raw_highlights = data.get("retention_highlights") or data.get("warnings")
        highlights_val = (
            [str(item) for item in raw_highlights if str(item).strip()]
            if isinstance(raw_highlights, list)
            else None
        )

        session.add(
            CandidateClip(
                id=cid,
                project_id=project_id,
                start=float(data["start"]),
                end=float(data["end"]),
                text=data.get("text"),
                topic=topic_val,
                scores_json=_as_dict(data.get("scores"), default={}),
                rationale=data.get("rationale"),
                warnings_json=highlights_val or None,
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
    return int(
        session.scalar(
            select(func.count()).select_from(JobQueue).where(JobQueue.state == state)
        )
        or 0
    )


_UNSET = object()


def update_job(
    session: Session,
    job_id: str,
    *,
    state: str | None = None,
    attempts: int | None = None,
    next_run_at: datetime | None = None,
    last_error: str | None | object = _UNSET,
    locked_at: datetime | None | object = _UNSET,
    worker_id: str | None | object = _UNSET,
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
    if last_error is not _UNSET:
        job.last_error = cast(str | None, last_error)
    if locked_at is not _UNSET:
        job.locked_at = cast(datetime | None, locked_at)
    if worker_id is not _UNSET:
        job.worker_id = cast(str | None, worker_id)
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
    session: Session, *, project_id: str | None = None, user_id: str | None = None
) -> Sequence[ClipAnalytics]:
    """List recorded analytics entries newest first, optionally scoped by project or owner."""
    stmt = select(ClipAnalytics)
    if user_id is not None:
        stmt = stmt.join(Project, ClipAnalytics.project_id == Project.id).where(
            Project.user_id == user_id
        )
    if project_id:
        stmt = stmt.where(ClipAnalytics.project_id == project_id)
    return session.scalars(stmt.order_by(ClipAnalytics.created_at.desc())).all()


def get_analytics_summary(session: Session, *, user_id: str | None = None) -> dict[str, Any]:
    """Aggregate clip performance & derive ranking feedback signals."""
    rows = list_clip_analytics(session, user_id=user_id)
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
    session: Session, *, project_id: str | None = None, user_id: str | None = None
) -> Sequence[PublishRecord]:
    """List publish records newest first, optionally filtered by project or project owner."""
    stmt = select(PublishRecord)
    if user_id is not None:
        stmt = stmt.join(Project, PublishRecord.project_id == Project.id).where(
            Project.user_id == user_id
        )
    if project_id:
        stmt = stmt.where(PublishRecord.project_id == project_id)
    return session.scalars(stmt.order_by(PublishRecord.created_at.desc())).all()


# ---------------------------------------------------------------------------
# User, Session, Subscription, Promo & Landing Showcase helpers
# ---------------------------------------------------------------------------
def get_user(session: Session, user_id: str) -> User | None:
    return session.get(User, user_id)


def get_user_by_email(session: Session, email: str) -> User | None:
    return session.scalars(
        select(User).where(User.email == email.strip().lower())
    ).first()


def get_user_by_google_sub(session: Session, sub: str) -> User | None:
    return session.scalars(select(User).where(User.google_sub == sub)).first()


def create_user(
    session: Session,
    *,
    email: str,
    full_name: str = "",
    password_hash: str | None = None,
    auth_provider: str = "local",
    google_sub: str | None = None,
    avatar_url: str | None = None,
    is_admin: bool = False,
    is_active: bool = True,
) -> User:
    user = User(
        email=email.strip().lower(),
        full_name=full_name.strip(),
        password_hash=password_hash,
        auth_provider=auth_provider,
        google_sub=google_sub,
        avatar_url=avatar_url,
        is_admin=is_admin,
        is_active=is_active,
        last_login_at=_utcnow(),
    )
    session.add(user)
    session.flush()
    return user


def create_user_session(
    session: Session,
    *,
    user_id: str,
    token_hash: str,
    ttl_hours: int = 168,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> UserSession:
    row = UserSession(
        user_id=user_id,
        token_hash=token_hash,
        expires_at=_utcnow() + timedelta(hours=max(1, ttl_hours)),
        ip_address=(ip_address or "")[:64] or None,
        user_agent=(user_agent or "")[:255] or None,
    )
    session.add(row)
    session.flush()
    return row


def get_active_session(session: Session, token_hash: str) -> UserSession | None:
    row = session.scalars(
        select(UserSession).where(UserSession.token_hash == token_hash)
    ).first()
    if row is None or row.revoked_at is not None:
        return None
    exp = ensure_utc(row.expires_at)
    if exp is not None and exp <= _utcnow():
        return None
    return row


def revoke_session(session: Session, token_hash: str) -> None:
    row = session.scalars(
        select(UserSession).where(UserSession.token_hash == token_hash)
    ).first()
    if row is not None and row.revoked_at is None:
        row.revoked_at = _utcnow()


def revoke_all_user_sessions(session: Session, user_id: str) -> None:
    rows = session.scalars(
        select(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
    ).all()
    now = _utcnow()
    for row in rows:
        row.revoked_at = now


def list_subscription_plans(
    session: Session, *, active_only: bool = True
) -> Sequence[SubscriptionPlan]:
    stmt = select(SubscriptionPlan)
    if active_only:
        stmt = stmt.where(SubscriptionPlan.is_active.is_(True))
    return session.scalars(stmt.order_by(SubscriptionPlan.sort_order.asc())).all()


def get_active_subscription(session: Session, user_id: str) -> UserSubscription | None:
    now = _utcnow()
    subs = session.scalars(
        select(UserSubscription)
        .where(
            UserSubscription.user_id == user_id,
            UserSubscription.status == "active",
        )
        .order_by(UserSubscription.created_at.desc())
    ).all()
    for sub in subs:
        end = ensure_utc(sub.current_period_end)
        if end is None or end > now:
            return sub
        sub.status = "expired"
    return None


def get_latest_subscription(session: Session, user_id: str) -> UserSubscription | None:
    return session.scalars(
        select(UserSubscription)
        .where(UserSubscription.user_id == user_id)
        .order_by(UserSubscription.created_at.desc())
    ).first()


def activate_user_subscription(
    session: Session,
    *,
    user_id: str,
    plan_id: str,
    duration_days: int = 30,
    payment_provider: str = "admin_grant",
    external_ref: str | None = None,
    notes: str | None = None,
) -> UserSubscription:
    now = _utcnow()
    # Mark older active/pending rows superseded
    old_rows = session.scalars(
        select(UserSubscription).where(
            UserSubscription.user_id == user_id,
            UserSubscription.status.in_(["active", "pending_payment"]),
        )
    ).all()
    for row in old_rows:
        row.status = "cancelled"

    sub = UserSubscription(
        user_id=user_id,
        plan_id=plan_id,
        status="active",
        current_period_start=now,
        current_period_end=now + timedelta(days=max(1, duration_days)),
        clips_used_this_period=0,
        payment_provider=payment_provider,
        external_ref=external_ref,
        notes=notes,
    )
    session.add(sub)
    session.flush()
    return sub


def increment_subscription_clip_usage(
    session: Session, user_id: str, delta: int = 1
) -> None:
    sub = get_active_subscription(session, user_id)
    if sub is not None and delta > 0:
        sub.clips_used_this_period = int(sub.clips_used_this_period or 0) + int(delta)


def get_site_settings(session: Session) -> dict[str, Any]:
    saved = get_user_preference(session, SITE_SETTINGS_PREF_KEY) or {}
    merged = dict(DEFAULT_SITE_SETTINGS)
    merged.update(saved)
    return merged


def save_site_settings(session: Session, updates: dict[str, Any]) -> dict[str, Any]:
    current = get_site_settings(session)
    current.update({k: v for k, v in updates.items() if v is not None})
    save_user_preference(session, SITE_SETTINGS_PREF_KEY, current)
    session.flush()
    return current


def list_landing_clips(
    session: Session, *, published_only: bool = True
) -> Sequence[LandingClip]:
    stmt = select(LandingClip)
    if published_only:
        stmt = stmt.where(LandingClip.is_published.is_(True))
    return session.scalars(
        stmt.order_by(LandingClip.sort_order.asc(), LandingClip.created_at.desc())
    ).all()


def _parse_csv_emails(raw: str | None) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip().lower()
        if cleaned and "@" in cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def is_protected_admin_email(email: str, settings: Any | None = None) -> bool:
    """Return True for immutable core owner admin accounts that cannot be deleted."""
    norm = email.strip().lower()
    if norm in CORE_PROTECTED_ADMIN_EMAILS:
        return True
    cfg = settings or get_settings()
    primary = (getattr(cfg, "admin_email", "") or "").strip().lower()
    return bool(primary and norm == primary)


def is_email_admin_allowlisted(
    session: Session, email: str, settings: Any | None = None
) -> bool:
    """Return True if ``email`` is permitted to sign in as a persistent Admin."""
    norm = email.strip().lower()
    if not norm:
        return False
    if is_protected_admin_email(norm, settings):
        return True
    cfg = settings or get_settings()
    if norm in _parse_csv_emails(getattr(cfg, "admin_google_emails", None)):
        return True
    row = session.get(AdminAllowlistEmail, norm)
    return row is not None


def list_admin_allowlist_emails(session: Session) -> Sequence[AdminAllowlistEmail]:
    """List persistent admin allowlist rows, protected owners first."""
    return session.scalars(
        select(AdminAllowlistEmail).order_by(
            AdminAllowlistEmail.is_protected.desc(),
            AdminAllowlistEmail.created_at.asc(),
        )
    ).all()


def add_admin_allowlist_email(
    session: Session,
    email: str,
    *,
    added_by: str = "admin",
    notes: str = "",
    is_protected: bool = False,
) -> AdminAllowlistEmail:
    """Persistently allowlist ``email`` for Google Admin access."""
    norm = email.strip().lower()
    row = session.get(AdminAllowlistEmail, norm)
    if row is None:
        row = AdminAllowlistEmail(
            email=norm,
            is_protected=is_protected,
            notes=notes.strip(),
            added_by=added_by.strip().lower() or "admin",
        )
        session.add(row)
    else:
        if is_protected:
            row.is_protected = True
        if notes.strip():
            row.notes = notes.strip()
    session.flush()
    return row


def remove_admin_allowlist_email(
    session: Session, email: str, settings: Any | None = None
) -> bool:
    """Delete a non-protected entry from ``admin_allowlist_emails``."""
    norm = email.strip().lower()
    if is_protected_admin_email(norm, settings):
        raise ValueError("Protected owner admin accounts cannot be removed.")
    row = session.get(AdminAllowlistEmail, norm)
    if row is None:
        return False
    if row.is_protected:
        raise ValueError("Protected owner admin accounts cannot be removed.")
    session.delete(row)
    session.flush()
    return True


def ensure_admin_allowlist_seeded(session: Session, settings: Any | None = None) -> None:
    """Guarantee core owner Gmail admins and allowlisted admins persist forever."""
    cfg = settings or get_settings()
    core_set = set(CORE_PROTECTED_ADMIN_EMAILS)
    primary = (getattr(cfg, "admin_email", "") or "").strip().lower()
    if primary:
        core_set.add(primary)
    extra_env = _parse_csv_emails(getattr(cfg, "admin_google_emails", None))

    # 1. Seed protected core owner emails & pre-provision passwordless Google User rows
    for email in sorted(core_set):
        add_admin_allowlist_email(
            session,
            email,
            added_by="system",
            notes="Permanent Owner Admin",
            is_protected=True,
        )

    for email in extra_env:
        add_admin_allowlist_email(
            session,
            email,
            added_by="system",
            notes="Configured Admin Google Account",
            is_protected=email in CORE_PROTECTED_ADMIN_EMAILS,
        )

    for core_google_email in CORE_PROTECTED_ADMIN_EMAILS:
        user = get_user_by_email(session, core_google_email)
        if user is None:
            session.add(
                User(
                    email=core_google_email,
                    full_name="ClipCat Owner Admin",
                    password_hash=None,
                    auth_provider="google",
                    is_admin=True,
                    is_active=True,
                )
            )
            session.flush()
        else:
            user.is_admin = True
            user.is_active = True

    # 2. Enforce persistence across every allowlisted email that already has a User row
    for row in list_admin_allowlist_emails(session):
        user = get_user_by_email(session, row.email)
        if user is not None:
            user.is_admin = True
            user.is_active = True


__all__ = [
    "AdminAllowlistEmail",
    "Base",
    "CORE_PROTECTED_ADMIN_EMAILS",
    "CandidateClip",
    "ClipAnalytics",
    "DEFAULT_SITE_SETTINGS",
    "DEFAULT_SUBSCRIPTION_PLANS",
    "DeadLetter",
    "EditPlanRecord",
    "JobQueue",
    "LandingClip",
    "Project",
    "PromoCode",
    "PublishRecord",
    "RenderJob",
    "SITE_SETTINGS_PREF_KEY",
    "Scene",
    "Speaker",
    "StageStatus",
    "StylePack",
    "SubscriptionPlan",
    "TranscriptSegment",
    "User",
    "UserPreference",
    "UserSession",
    "UserSubscription",
    "activate_user_subscription",
    "add_admin_allowlist_email",
    "count_jobs_by_state",
    "create_dead_letter",
    "create_job",
    "create_project",
    "create_publish_record",
    "create_render_job",
    "create_user",
    "create_user_session",
    "delete_job",
    "delete_project",
    "ensure_admin_allowlist_seeded",
    "ensure_utc",
    "get_active_session",
    "get_active_subscription",
    "get_analytics_summary",
    "get_candidates",
    "get_engine",
    "get_job",
    "get_job_by_dedupe",
    "get_latest_edit_plan",
    "get_latest_subscription",
    "get_project",
    "get_project_by_source_hash",
    "get_project_ingest",
    "get_render_job",
    "get_session_factory",
    "get_site_settings",
    "get_user",
    "get_user_by_email",
    "get_user_by_google_sub",
    "get_user_preference",
    "increment_subscription_clip_usage",
    "init_db",
    "is_email_admin_allowlisted",
    "is_protected_admin_email",
    "list_admin_allowlist_emails",
    "list_clip_analytics",
    "list_dead_letters",
    "list_jobs",
    "list_landing_clips",
    "list_projects",
    "list_publish_records",
    "list_subscription_plans",
    "record_clip_analytics",
    "remove_admin_allowlist_email",
    "reset_engine",
    "revoke_all_user_sessions",
    "revoke_session",
    "save_candidates",
    "save_edit_plan",
    "save_scenes",
    "save_site_settings",
    "save_transcript",
    "save_user_preference",
    "session_scope",
    "update_job",
    "update_project_media",
    "update_render_job",
]
