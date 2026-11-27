"""Engine-independent FX contracts (clean-room).

This module is the conceptual core of the FX layer: a set of *pure* Pydantic
models that describe **what** effects should happen and **when** - never **how**
they are rendered. Nothing here imports FFmpeg, OpenCV, NumPy or any I/O, so the
contracts can be validated, cached and round-tripped independently of the render
backend (FFmpeg today, an OTIO/NLE graph later).

The design re-implements *ideas* from the SupoClip analysis document
(:file:`docs/analysis-supoclip.md`, section 6): a typed cue taxonomy, the
three-clock time model, and a word-id-based LLM boundary. No SupoClip source,
schema or fixture was copied.

-------------------------------------------------------------------------------
The three clocks (S / E / F)
-------------------------------------------------------------------------------
Every cue and every time-valued field belongs to exactly one clock, recorded in
:class:`FxCue.clock` and documented on each model:

* **S - Source seconds.** A position in the *original* source media, i.e. the
  timeline the decoder sees before any cut assembly.
* **E - Edit seconds.** A position *after* cut assembly but *before* any
  time-warp. For a single generated clip ``E == S - clip_start``; E is the
  timeline on which caption timing and most visual cues live because it is
  warp-free.
* **F - Final seconds.** A position in the *finished output* after speed ramps
  and freezes have been applied. Only cues that must land relative to the
  post-warp output (audio hits, freezes) use F.

Because E and F differ only by the (optional) :class:`WarpPlan`, a cue on the
``F`` clock is only meaningful when a warp exists - this is enforced by a
validator on :class:`FxScene`. Conversions between the clocks are pure,
deterministic functions in :mod:`viralcut.fx.clocks`.

All models use ``extra="forbid"`` so malformed AI/LLM output is rejected rather
than silently accepted, matching the style of :mod:`viralcut.core.schemas`.
"""

from __future__ import annotations

from enum import StrEnum
from itertools import pairwise
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from viralcut.fx.kinds import INSTANT_KINDS, OPTIONAL_SPAN_KINDS, FxCueKind

#: Default vertical short-form target, mirrored locally to avoid an import cycle
#: (``viralcut.core.schemas`` imports :class:`FxPlan` from this module).
DEFAULT_WIDTH = 1080
DEFAULT_HEIGHT = 1920

__all__ = [
    "FX_SCHEMA_VERSION",
    "AccentCue",
    "Beat",
    "BleepCue",
    "Clock",
    "DesaturateCue",
    "EditBeats",
    "EditStyle",
    "FaceBox",
    "FaceSample",
    "FaceTrack",
    "FlashCue",
    "FreezeCue",
    "FreezeSpan",
    "FxCaptionStyle",
    "FxCue",
    "FxCueUnion",
    "FxHookTitle",
    "FxPlan",
    "FxScene",
    "GlitchCue",
    "MatteWindow",
    "RateSegment",
    "ReactionCue",
    "SfxCue",
    "ShakeCue",
    "SpeedCue",
    "StickerCue",
    "TransitionCue",
    "WarpPiece",
    "WarpPlan",
    "ZoomCue",
]

#: Version of the FX contract payloads. Bumped when the schema changes.
FX_SCHEMA_VERSION = "1.0"

#: Strictness config shared by every FX model (rejects unknown fields).
_STRICT = ConfigDict(extra="forbid")

#: A clock identifier: ``"S"`` source, ``"E"`` edit, ``"F"`` final.
Clock = Literal["S", "E", "F"]


class EditStyle(StrEnum):
    """The user's high-level editing personality.

    The style seeds the (future) resolver's per-tier budgets; here it is only a
    validated label carried on :class:`FxPlan` and :class:`FxScene`. The four
    tiers are our own re-implementation of the "intensity" *concept*.
    """

    CLEAN = "clean"
    PUNCHY = "punchy"
    CINEMATIC = "cinematic"
    CHAOTIC = "chaotic"


# ---------------------------------------------------------------------------
# Beats - word-id anchored moments (never timestamps)
# ---------------------------------------------------------------------------
class Beat(BaseModel):
    """A speech/beat anchor derived from the transcript.

    A beat references words by their ids (``TranscriptWord`` indices represented
    as strings) - **never** by timestamp. The ``e_start``/``e_end`` here are
    E-clock *derived* conveniences computed by us from the referenced words, so
    the LLM boundary never has to invent timing.
    """

    model_config = _STRICT

    beat_id: str
    #: Ids of the transcript words this beat spans (never timestamps).
    word_ids: list[str]
    #: Derived E-clock bounds (seconds), inclusive start / exclusive-ish end.
    e_start: float
    e_end: float

    @model_validator(mode="after")
    def _check(self) -> Beat:
        if not self.word_ids:
            raise ValueError("Beat must reference at least one word id.")
        if self.e_end < self.e_start:
            raise ValueError("Beat e_end must be >= e_start.")
        return self


class EditBeats(BaseModel):
    """A tagged set of beats for one clip, plus mood/sensitivity hints."""

    model_config = _STRICT

    beats: list[Beat] = Field(default_factory=list)
    mood: str | None = None
    sensitivity: float = Field(default=0.5, ge=0.0, le=1.0)
    #: Optional hook anchor expressed as a beat id (not a timestamp).
    hook_beat_id: str | None = None

    @model_validator(mode="after")
    def _check(self) -> EditBeats:
        seen: set[str] = set()
        for beat in self.beats:
            if beat.beat_id in seen:
                raise ValueError(f"Duplicate beat id: {beat.beat_id!r}")
            seen.add(beat.beat_id)
        if self.hook_beat_id is not None and self.hook_beat_id not in seen:
            raise ValueError(
                f"hook_beat_id {self.hook_beat_id!r} does not match any beat id."
            )
        return self


# ---------------------------------------------------------------------------
# Warp - the E -> F time transform
# ---------------------------------------------------------------------------
class RateSegment(BaseModel):
    """A constant playback-rate span on the **E** clock.

    ``rate`` is a multiplier (``2.0`` == twice as fast). The span
    ``[e_start, e_end)`` maps into the F clock by scaling with ``1 / rate``.
    """

    model_config = _STRICT

    e_start: float
    e_end: float
    rate: float = Field(gt=0.0)

    @model_validator(mode="after")
    def _check(self) -> RateSegment:
        if self.e_end <= self.e_start:
            raise ValueError("RateSegment e_end must be > e_start.")
        return self


class FreezeSpan(BaseModel):
    """A frozen frame: the E-clock instant ``at_e`` is held for ``hold_f`` F-seconds."""

    model_config = _STRICT

    at_e: float
    hold_f: float = Field(gt=0.0)


class WarpPiece(BaseModel):
    """A single normalised warp step for render iteration.

    This is a *derived* convenience shape (built from :class:`WarpPlan`): either a
    rate segment (``hold_f == 0``) or a freeze (``hold_f > 0`` and ``rate == 1``).
    Keeping one normalised piece type lets the render layer walk the warp in a
    single ordered pass.
    """

    model_config = _STRICT

    e_start: float
    e_end: float
    rate: float = Field(default=1.0, gt=0.0)
    hold_f: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _check(self) -> WarpPiece:
        if self.e_end < self.e_start:
            raise ValueError("WarpPiece e_end must be >= e_start.")
        return self


class WarpPlan(BaseModel):
    """The complete E -> F time transform: rate ramps plus freezes."""

    model_config = _STRICT

    rate_segments: list[RateSegment] = Field(default_factory=list)
    freezes: list[FreezeSpan] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> WarpPlan:
        ordered = sorted(self.rate_segments, key=lambda seg: seg.e_start)
        for prev, cur in pairwise(ordered):
            if cur.e_start < prev.e_end:
                raise ValueError(
                    "WarpPlan rate segments must not overlap "
                    f"({prev.e_start}-{prev.e_end} vs {cur.e_start}-{cur.e_end})."
                )
        return self

    def is_identity(self) -> bool:
        """Return ``True`` when the warp leaves the timeline unchanged."""
        if self.freezes:
            return False
        return all(seg.rate == 1.0 for seg in self.rate_segments)

    def pieces(self) -> list[WarpPiece]:
        """Return an ordered, normalised list of warp steps (E clock)."""
        pieces: list[WarpPiece] = [
            WarpPiece(e_start=seg.e_start, e_end=seg.e_end, rate=seg.rate)
            for seg in self.rate_segments
        ]
        pieces.extend(
            WarpPiece(e_start=freeze.at_e, e_end=freeze.at_e, hold_f=freeze.hold_f)
            for freeze in self.freezes
        )
        pieces.sort(key=lambda piece: (piece.e_start, piece.hold_f))
        return pieces


# ---------------------------------------------------------------------------
# Cues - the discriminated union on ``kind``
# ---------------------------------------------------------------------------
class FxCue(BaseModel):
    """Base cue: a single effect instance somewhere on a named clock.

    Concrete kinds subclass this and pin ``kind`` to a literal, forming a
    discriminated union (:data:`FxCueUnion`). The base carries the shared fields:

    * ``cue_id`` - stable ``f"{beat_id}.{purpose}"`` style id (unique per scene),
    * ``kind`` - the :class:`FxCueKind`,
    * ``clock`` - which timeline ``start``/``end`` are expressed in (S/E/F),
    * ``start`` / ``end`` - the span on that clock (``end`` is ``None`` for the
      instantaneous kinds in :data:`~viralcut.fx.kinds.INSTANT_KINDS`),
    * ``intensity`` - a 0..1 strength hint,
    * ``clip_ref`` - clip-local context; **required for S-clock cues** so the
      S -> E mapping is well defined,
    * ``params`` - kind-specific open parameters (engine-independent).
    """

    model_config = _STRICT

    cue_id: str
    kind: FxCueKind
    clock: Clock
    start: float
    end: float | None = None
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    clip_ref: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> FxCue:
        if self.start < 0:
            raise ValueError("Cue start must be non-negative.")
        instant = self.kind in INSTANT_KINDS
        if instant:
            if self.end is not None:
                raise ValueError(
                    f"Instant cue kind {self.kind.value!r} must not carry an end."
                )
        else:
            # Span kinds must carry an end; optional-span kinds (e.g. bleep) may
            # be either a span or an instant point, so a missing end is allowed.
            if self.end is None and self.kind not in OPTIONAL_SPAN_KINDS:
                raise ValueError(
                    f"Span cue kind {self.kind.value!r} must carry an end."
                )
            if self.end is not None and self.end < self.start:
                raise ValueError("Cue end must be >= start.")
        if self.clock == "S" and not self.clip_ref:
            raise ValueError(
                "S-clock cue must carry clip-local context (clip_ref)."
            )
        return self


class AccentCue(FxCue):
    kind: Literal[FxCueKind.ACCENT] = FxCueKind.ACCENT


class ZoomCue(FxCue):
    kind: Literal[FxCueKind.ZOOM] = FxCueKind.ZOOM


class ShakeCue(FxCue):
    kind: Literal[FxCueKind.SHAKE] = FxCueKind.SHAKE


class FlashCue(FxCue):
    kind: Literal[FxCueKind.FLASH] = FxCueKind.FLASH


class GlitchCue(FxCue):
    kind: Literal[FxCueKind.GLITCH] = FxCueKind.GLITCH


class DesaturateCue(FxCue):
    kind: Literal[FxCueKind.DESATURATE] = FxCueKind.DESATURATE


class TransitionCue(FxCue):
    kind: Literal[FxCueKind.TRANSITION] = FxCueKind.TRANSITION


class SfxCue(FxCue):
    kind: Literal[FxCueKind.SFX] = FxCueKind.SFX


class BleepCue(FxCue):
    kind: Literal[FxCueKind.BLEEP] = FxCueKind.BLEEP


class SpeedCue(FxCue):
    kind: Literal[FxCueKind.SPEED] = FxCueKind.SPEED


class FreezeCue(FxCue):
    kind: Literal[FxCueKind.FREEZE] = FxCueKind.FREEZE


class StickerCue(FxCue):
    kind: Literal[FxCueKind.STICKER] = FxCueKind.STICKER


class ReactionCue(FxCue):
    kind: Literal[FxCueKind.REACTION] = FxCueKind.REACTION


#: The cue union, discriminated by the ``kind`` field.
FxCueUnion = Annotated[
    AccentCue
    | ZoomCue
    | ShakeCue
    | FlashCue
    | GlitchCue
    | DesaturateCue
    | TransitionCue
    | SfxCue
    | BleepCue
    | SpeedCue
    | FreezeCue
    | StickerCue
    | ReactionCue,
    Field(discriminator="kind"),
]


# ---------------------------------------------------------------------------
# Face track / matte / caption / hook side data
# ---------------------------------------------------------------------------
class FaceBox(BaseModel):
    """A normalised face box (0..1 of frame width/height)."""

    model_config = _STRICT

    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    width: float = Field(gt=0.0, le=1.0)
    height: float = Field(gt=0.0, le=1.0)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class FaceSample(BaseModel):
    """Face boxes seen at one instant (E clock)."""

    model_config = _STRICT

    t: float = Field(ge=0.0)
    boxes: list[FaceBox] = Field(default_factory=list, max_length=2)


class FaceTrack(BaseModel):
    """A downsampled speaker-face track used to drive framing/accents."""

    model_config = _STRICT

    fps: float = Field(default=30.0, gt=0.0, le=30.0)
    source_width: int = Field(default=DEFAULT_WIDTH, gt=0)
    source_height: int = Field(default=DEFAULT_HEIGHT, gt=0)
    samples: list[FaceSample] = Field(default_factory=list)


class MatteWindow(BaseModel):
    """An E-clock span that requests a person matte (for behind-head effects)."""

    model_config = _STRICT

    window_id: str
    e_start: float
    e_end: float

    @model_validator(mode="after")
    def _check(self) -> MatteWindow:
        if self.e_end <= self.e_start:
            raise ValueError("MatteWindow e_end must be > e_start.")
        return self


class FxCaptionStyle(BaseModel):
    """Desired caption look (style descriptor only; no rendering details)."""

    model_config = _STRICT

    template: str = "default"
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    animation: Literal["none", "karaoke", "pop", "fade", "bounce"] = "none"
    uppercase: bool = False
    max_words_per_line: int = Field(default=4, ge=1, le=12)
    position_y: float = Field(default=0.72, ge=0.0, le=1.0)


class FxHookTitle(BaseModel):
    """A hook title overlaid near the start of the clip (E clock)."""

    model_config = _STRICT

    text: str
    style: Literal["stack", "outline", "slam", "neon"] = "stack"
    e_start: float = 0.0
    e_end: float = 2.5

    @model_validator(mode="after")
    def _check(self) -> FxHookTitle:
        if self.e_end <= self.e_start:
            raise ValueError("FxHookTitle e_end must be > e_start.")
        return self


# ---------------------------------------------------------------------------
# Scene / plan
# ---------------------------------------------------------------------------
class FxScene(BaseModel):
    """A fully-resolved FX scene for one clip.

    ``duration_e`` is the warp-free edit length; ``duration_f`` is the final
    length after the optional :class:`WarpPlan`. Cue bounds are validated against
    the clock they live on (S/E against ``duration_e``, F against ``duration_f``).
    """

    model_config = _STRICT

    scene_id: str
    schema_version: str = FX_SCHEMA_VERSION
    style: EditStyle = EditStyle.CLEAN
    seed: int = 0
    width: int = Field(default=DEFAULT_WIDTH, gt=0)
    height: int = Field(default=DEFAULT_HEIGHT, gt=0)
    duration_e: float = Field(ge=0.0)
    duration_f: float = Field(ge=0.0)
    warp: WarpPlan | None = None
    cues: list[FxCueUnion] = Field(default_factory=list)
    caption: FxCaptionStyle | None = None
    hook: FxHookTitle | None = None
    face_track: FaceTrack | None = None
    matte_windows: list[MatteWindow] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> FxScene:
        seen: set[str] = set()
        for cue in self.cues:
            if cue.cue_id in seen:
                raise ValueError(f"Duplicate cue id in scene: {cue.cue_id!r}")
            seen.add(cue.cue_id)
            limit = self.duration_f if cue.clock == "F" else self.duration_e
            if cue.clock == "F" and self.warp is None:
                raise ValueError(
                    f"F-clock cue {cue.cue_id!r} requires a WarpPlan."
                )
            if cue.start > limit:
                raise ValueError(
                    f"Cue {cue.cue_id!r} start {cue.start} exceeds {cue.clock}-clock "
                    f"duration {limit}."
                )
            if cue.end is not None and cue.end > limit:
                raise ValueError(
                    f"Cue {cue.cue_id!r} end {cue.end} exceeds {cue.clock}-clock "
                    f"duration {limit}."
                )
        for window in self.matte_windows:
            if window.e_end > self.duration_e:
                raise ValueError(
                    f"MatteWindow {window.window_id!r} exceeds duration_e."
                )
        return self


class FxPlan(BaseModel):
    """The FX plan attached to an :class:`~viralcut.core.schemas.EditPlan`.

    Holds one :class:`FxScene` per clip, keyed by ``scene_id`` (which a clip's
    ``fx_scene_id`` references). The plan is engine-independent pure data.
    """

    model_config = _STRICT

    schema_version: str = FX_SCHEMA_VERSION
    default_style: EditStyle = EditStyle.CLEAN
    scenes: list[FxScene] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> FxPlan:
        seen: set[str] = set()
        for scene in self.scenes:
            if scene.scene_id in seen:
                raise ValueError(f"Duplicate scene id in FxPlan: {scene.scene_id!r}")
            seen.add(scene.scene_id)
        return self

    def scene_by_id(self, scene_id: str) -> FxScene | None:
        """Return the scene with ``scene_id`` or ``None`` when absent."""
        for scene in self.scenes:
            if scene.scene_id == scene_id:
                return scene
        return None
