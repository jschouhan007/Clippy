"""Versioned Pydantic schemas for the ViralCut AI pipeline.

These are the shared, engine-independent contracts between pipeline stages. The
foundation defines the core models; later subtasks extend fields but must keep
backwards compatibility or bump ``SCHEMA_VERSION``.

Orchestration-critical models use ``model_config = ConfigDict(extra="forbid")``
so malformed AI/LLM output is rejected instead of silently accepted.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from viralcut import SCHEMA_VERSION
from viralcut.fx.contracts import FxPlan

# Orchestration models forbid extra fields; leaf value objects are lenient so
# they can carry provider-specific extras without breaking validation.
StrictModelConfig = ConfigDict(extra="forbid")

#: Default vertical short-form target.
DEFAULT_ASPECT_RATIO = "9:16"
DEFAULT_WIDTH = 1080
DEFAULT_HEIGHT = 1920
DEFAULT_MAX_DURATION = 180.0

#: Default caption style reference (a later style-pack subtask registers more).
DEFAULT_CAPTION_STYLE_REF = "default"

Seconds = Annotated[float, Field(ge=0.0)]


class CropStrategy(StrEnum):
    """How a source frame is mapped into the vertical target frame.

    * ``CENTER`` - centre-crop when the source is wider than the target aspect.
    * ``PAD`` - letter/pillar-box (scale to fit, pad the remainder) when narrower.
    * ``SMART_FACE`` - face-tracking smart crop centered on the speaker.
    * ``AUTO`` - choose ``SMART_FACE`` / ``CENTER`` or ``PAD`` per clip from the source aspect.
    """

    CENTER = "center"
    PAD = "pad"
    SMART_FACE = "smart_face"
    AUTO = "auto"


# ---------------------------------------------------------------------------
# Media
# ---------------------------------------------------------------------------
class MediaInfo(BaseModel):
    """Metadata describing an ingested source media file.

    Populated by the ingest stage using ``ffprobe``; defined here so all
    downstream stages share one validated shape.

    Fields are optional/defensive because real-world samples may be missing an
    audio track, carry rotation metadata, be variable frame rate (VFR) or be 4K.
    """

    schema_version: str = SCHEMA_VERSION
    path: str
    duration: Seconds
    fps: float | None = None
    width: int | None = None
    height: int | None = None
    codec: str | None = None
    has_video: bool = True
    has_audio: bool = False
    audio_codec: str | None = None
    audio_channels: int | None = None
    channel_layout: str | None = None
    audio_bitrate: int | None = None
    audio_sample_rate: int | None = None
    video_bitrate: int | None = None
    pix_fmt: str | None = None
    bit_depth: int | None = None
    color_space: str | None = None
    color_transfer: str | None = None
    color_primaries: str | None = None
    color_range: str | None = None
    is_hdr: bool = False
    rotation: int = 0
    is_vfr: bool = False

    model_config = StrictModelConfig


# ---------------------------------------------------------------------------
# Transcription
# ---------------------------------------------------------------------------
class TranscriptWord(BaseModel):
    """A single word with timing and optional confidence."""

    text: str
    start: Seconds
    end: Seconds
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class TranscriptSegment(BaseModel):
    """A sentence/segment made of timed words."""

    id: int
    start: Seconds
    end: Seconds
    text: str
    words: list[TranscriptWord] = Field(default_factory=list)


class Transcript(BaseModel):
    """A full transcript plus provenance for cache invalidation."""

    schema_version: str = SCHEMA_VERSION
    language: str
    segments: list[TranscriptSegment] = Field(default_factory=list)
    model: str | None = None
    version: str | None = None
    source_hash: str | None = None

    model_config = StrictModelConfig


# ---------------------------------------------------------------------------
# Scenes
# ---------------------------------------------------------------------------
class Scene(BaseModel):
    """A detected scene / shot boundary range."""

    index: int
    start: Seconds
    end: Seconds


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------
class CandidateClip(BaseModel):
    """A candidate moment selected for possible use as a clip.

    ``scores`` is an open mapping so new ranking signals can be added without a
    schema bump. ``rationale`` explains *why* the moment was selected.
    """

    id: str
    start: Seconds
    end: Seconds
    text: str | None = None
    scores: dict[str, float] = Field(default_factory=dict)
    rationale: str | None = None
    hook_caption: str | None = None
    retention_highlights: list[str] = Field(default_factory=list)

    model_config = StrictModelConfig


# ---------------------------------------------------------------------------
# Edit plan
# ---------------------------------------------------------------------------
class CropBox(BaseModel):
    """Rectangle describing a vertical crop window in source coordinates."""

    x: int
    y: int
    width: int
    height: int


class CropKeyframe(BaseModel):
    """A single face-tracking keyframe: timestamp + horizontal crop origin.

    ``t`` is relative to the clip's ``in_point`` (i.e. 0.0 = first frame of
    the clip). ``crop_x`` is the left edge of the crop window in *source*
    coordinates. ``face_detected`` is True when a face was actually seen at
    this timestamp (False = interpolated / fallback center-crop).
    ``is_cut`` is True when this keyframe marks a shot boundary or speaker switch.
    """

    t: float
    crop_x: int
    crop_y: int = 0
    focal_x: float = 0.0
    face_detected: bool = False
    is_cut: bool = False


class ShotFramingPlan(BaseModel):
    """Engine-independent per-shot framing plan inside a clip."""

    shot_id: int
    scene_id: int = 0
    start_t: float
    end_t: float
    layout: str = "crop"  # "crop" | "padded"
    tracking_mode: str = "center"
    fallback_reason: str | None = None
    crop_box: CropBox | None = None
    keyframes: list[CropKeyframe] = Field(default_factory=list)
    validation_passed: bool = True


class CharacterAppearance(BaseModel):
    """A timestamped detection of a recurring character in the main video."""

    t: Seconds
    x: int
    y: int
    width: int
    height: int
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class CharacterProfile(BaseModel):
    """Engine-independent profile of a detected character in the source video."""

    id: str
    name: str
    thumbnail_url: str | None = None
    appearance_count: int = 0
    avg_x_ratio: float = Field(default=0.5, ge=0.0, le=1.0)
    first_seen: Seconds = 0.0
    last_seen: Seconds = 0.0
    sample_times: list[float] = Field(default_factory=list)
    appearances: list[CharacterAppearance] = Field(default_factory=list)
    descriptor: list[float] = Field(default_factory=list)
    selected: bool = True


class TimelineCharacterRule(BaseModel):
    """Main-video timeline range assigning focus to a character or framing mode."""

    id: str
    start: Seconds
    end: Seconds
    character_id: str | None = None
    mode: Literal["focus_character", "keep_selected", "group_all", "center", "auto"] = "focus_character"
    stability_mode: Literal["steady_lock", "smooth_follow"] = "steady_lock"


class CharacterFocusPlan(BaseModel):
    """Project-wide character selection and timeline crop focus configuration."""

    characters: list[CharacterProfile] = Field(default_factory=list)
    selected_character_ids: list[str] = Field(default_factory=list)
    filter_clips_by_selected: bool = False
    timeline_rules: list[TimelineCharacterRule] = Field(default_factory=list)
    smoothness_preset: Literal["ultra_steady", "balanced", "responsive"] = "ultra_steady"
    scanned_at: str | None = None


class ClipEditInstruction(BaseModel):
    """Per-clip edit instruction produced by the editing director.

    ``crop_strategy`` records the intent (centre-crop vs pad) while ``crop_box``
    carries the concrete source rectangle when the director computed one. Both
    are engine-independent: a later renderer (FFmpeg, OTIO) interprets them.
    ``caption_file`` names the generated subtitle sidecar (relative to the clip
    output), when captions were requested.

    ``crop_keyframes`` carries the per-frame dynamic face-tracking data when
    ``SMART_FACE`` is active. When present and contains >1 point the renderer
    generates a time-varying crop filter instead of a static box.

    ``shot_plans`` preserves shot-by-shot crop vs padded layout decisions inside
    multi-shot clips so cuts snap cleanly and infeasible groups fall back per shot.

    ``fx_scene_id`` optionally links this clip to the matching scene in the
    plan's :class:`~viralcut.fx.contracts.FxPlan` (``EditPlan.fx``). It is a plain
    id reference so the plan stays serialisable and renderer-agnostic.
    """

    clip_id: str
    in_point: float
    out_point: float
    crop_box: CropBox | None = None
    crop_keyframes: list[CropKeyframe] | None = None
    crop_strategy: CropStrategy = CropStrategy.AUTO
    caption_style_ref: str | None = None
    caption_file: str | None = None
    visual_effect: str = "none"
    fx_scene_id: str | None = None
    tracking_mode: str = "center"
    fallback_reason: str | None = None
    hook_text: str | None = None
    framing_mode: str = "single_speaker"
    caption_safe_margin_v: int | None = None
    shot_plans: list[ShotFramingPlan] | None = None
    character_focus_used: list[str] | None = None


class EditPlan(BaseModel):
    """Engine-independent plan for turning candidates into vertical clips.

    ``fx`` optionally carries the FX layer (see :mod:`viralcut.fx.contracts`): a
    resolved :class:`~viralcut.fx.contracts.FxPlan` whose scenes a clip references
    via ``ClipEditInstruction.fx_scene_id``. It defaults to ``None`` so existing
    plans remain valid (backwards compatible).
    """

    schema_version: str = SCHEMA_VERSION
    version: int = 1
    source_hash: str
    aspect_ratio: str = DEFAULT_ASPECT_RATIO
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    clips: list[ClipEditInstruction] = Field(default_factory=list)
    fx: FxPlan | None = None

    model_config = StrictModelConfig


# ---------------------------------------------------------------------------
# Render jobs
# ---------------------------------------------------------------------------
class RenderStatus(StrEnum):
    """Lifecycle states for a render job."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class RenderJob(BaseModel):
    """A render job and its progress/outputs."""

    schema_version: str = SCHEMA_VERSION
    id: str
    project_id: str
    status: RenderStatus = RenderStatus.PENDING
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    output_paths: list[str] = Field(default_factory=list)
    error: str | None = None

    model_config = StrictModelConfig


# ---------------------------------------------------------------------------
# QA
# ---------------------------------------------------------------------------
class QACheck(BaseModel):
    """A single quality-assurance check result.

    ``expected`` / ``measured`` are free-form string renderings so a report is
    human-readable without a schema change per new check. ``fatal`` marks a
    failure that must fail the clip; non-fatal failures are warnings that still
    let a run succeed.
    """

    name: str
    passed: bool
    message: str | None = None
    expected: str | None = None
    measured: str | None = None
    fatal: bool = True


class QAReport(BaseModel):
    """Aggregate QA result for a rendered clip or batch."""

    schema_version: str = SCHEMA_VERSION
    checks: list[QACheck] = Field(default_factory=list)
    passed: bool = False
    details: dict[str, str] = Field(default_factory=dict)

    model_config = StrictModelConfig


# ---------------------------------------------------------------------------
# Shared aliases
# ---------------------------------------------------------------------------
AspectRatio = Literal["9:16", "1:1", "4:5", "16:9"]

__all__ = [
    "DEFAULT_ASPECT_RATIO",
    "DEFAULT_CAPTION_STYLE_REF",
    "DEFAULT_HEIGHT",
    "DEFAULT_MAX_DURATION",
    "DEFAULT_WIDTH",
    "AspectRatio",
    "CandidateClip",
    "ClipEditInstruction",
    "CropBox",
    "CropKeyframe",
    "CropStrategy",
    "EditPlan",
    "MediaInfo",
    "QACheck",
    "QAReport",
    "RenderJob",
    "RenderStatus",
    "Scene",
    "ShotFramingPlan",
    "Transcript",
    "TranscriptSegment",
    "TranscriptWord",
]
