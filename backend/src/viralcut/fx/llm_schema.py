"""Word-id-only LLM boundary for FX hints (clean-room).

This module is the **only** place where LLM output for editing is modelled, and it
is deliberately minimal and *memory-safe*:

* The LLM addresses content by **word id only** - it never emits, and cannot
  smuggle, a timestamp. Every model here forbids unknown fields *and* explicitly
  rejects a curated set of timestamp-looking field names before validation.
* Every list is length-capped so a runaway model response cannot exhaust memory.
* All numeric strength fields are clamped to ``[0, 1]``; the (future) resolver
  re-clamps anyway, so the LLM is never trusted for geometry or timing.

Timing is *derived by us* from the :class:`~viralcut.core.schemas.Transcript`
word ids, on the **E** clock (clip-local edit seconds). The conversion is pure and
deterministic:

    EditPlanLLM --(resolve_llm_hints, transcript)--> FxHints (internal)
    FxHints    --(to_llm)------------------------> EditPlanLLM

``resolve_llm_hints`` maps each hint's ``word_ids`` to a
:class:`~viralcut.fx.contracts.Beat` (resolved from the transcript) and to internal
:class:`~viralcut.fx.contracts.FxCue` objects, all still carrying their originating
word ids in ``params`` so the round-trip back to the LLM schema is lossless for
word ids while timestamps are dropped.

Word ids are canonical flat decimal strings (``"0"``, ``"1"``, ...) in reading
order across all segments - the same scheme the analysis describes ("words are
identified by index; times are derived by code"). No SupoClip code or schema was
copied.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator

from viralcut.fx.clocks import s_to_e
from viralcut.fx.contracts import (
    FX_SCHEMA_VERSION,
    AccentCue,
    Beat,
    BleepCue,
    EditBeats,
    EditStyle,
    FxCue,
    FxCueUnion,
    FxHookTitle,
    ReactionCue,
    StickerCue,
    ZoomCue,
)
from viralcut.fx.kinds import FxCueKind

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids a runtime import cycle
    from viralcut.core.schemas import Transcript, TranscriptWord

__all__ = [
    "BeatHintLLM",
    "CalloutHintLLM",
    "CensorHintLLM",
    "EditPlanLLM",
    "EmphasisHintLLM",
    "FxHints",
    "HookHintLLM",
    "index_transcript_words",
    "iter_word_ids",
    "resolve_llm_hints",
    "to_llm",
]

_STRICT = ConfigDict(extra="forbid")

#: Exact (lower-cased) field names that look like timestamps and are rejected on
#: any LLM-facing model. Exact matching avoids false positives (e.g. ``"text"``).
_TIMESTAMP_FIELDS = frozenset(
    {
        "at",
        "begin",
        "duration",
        "e_end",
        "e_start",
        "end",
        "f_end",
        "f_start",
        "finish",
        "from",
        "offset",
        "s_end",
        "s_start",
        "sec",
        "seconds",
        "start",
        "t",
        "time",
        "timestamp",
        "ts",
        "to",
    }
)

#: Hard caps keeping a rogue LLM response bounded in memory.
_MAX_BEATS = 200
_MAX_HINTS = 200
_MAX_WORD_IDS = 32


class _WordIdModel(BaseModel):
    """Base for LLM-facing models: forbid extras and reject timestamp fields."""

    model_config = _STRICT

    @model_validator(mode="before")
    @classmethod
    def _reject_timestamps(cls, data: object) -> object:
        if isinstance(data, dict):
            for key in data:
                if str(key).lower() in _TIMESTAMP_FIELDS:
                    raise ValueError(
                        "LLM-facing models must address words by id, not time; "
                        f"timestamp-like field {key!r} is not allowed."
                    )
        return data


class BeatHintLLM(_WordIdModel):
    """A beat anchor requested by the LLM: an id plus the words it spans."""

    beat_id: str
    word_ids: list[str] = Field(min_length=1, max_length=_MAX_WORD_IDS)


class HookHintLLM(_WordIdModel):
    """A hook title anchored to a beat (never a timestamp)."""

    hint_id: str
    beat_id: str
    text: str


class EmphasisHintLLM(_WordIdModel):
    """Emphasise one or more words (e.g. a zoom or accent)."""

    hint_id: str
    word_ids: list[str] = Field(min_length=1, max_length=_MAX_WORD_IDS)
    kind: Literal[FxCueKind.ZOOM, FxCueKind.ACCENT] = FxCueKind.ZOOM
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)


class CensorHintLLM(_WordIdModel):
    """Censor one or more words (audio bleep and/or visual cover)."""

    hint_id: str
    word_ids: list[str] = Field(min_length=1, max_length=_MAX_WORD_IDS)
    cover: Literal["bleep", "bar", "pixelate", "none"] = "bleep"


class CalloutHintLLM(_WordIdModel):
    """A sticker/reaction callout anchored to a beat."""

    hint_id: str
    beat_id: str
    emoji: str = ""
    kind: Literal["sticker", "reaction"] = "sticker"


class EditPlanLLM(_WordIdModel):
    """The complete, word-id-addressed editing request.

    Timestamps are intentionally absent: the LLM names words, we resolve time.
    """

    style: EditStyle = EditStyle.CLEAN
    mood: str | None = None
    sensitivity: float = Field(default=0.5, ge=0.0, le=1.0)
    beats: list[BeatHintLLM] = Field(default_factory=list, max_length=_MAX_BEATS)
    hooks: list[HookHintLLM] = Field(default_factory=list, max_length=_MAX_HINTS)
    emphasis: list[EmphasisHintLLM] = Field(default_factory=list, max_length=_MAX_HINTS)
    censors: list[CensorHintLLM] = Field(default_factory=list, max_length=_MAX_HINTS)
    callouts: list[CalloutHintLLM] = Field(default_factory=list, max_length=_MAX_HINTS)

    @model_validator(mode="after")
    def _check_refs(self) -> EditPlanLLM:
        beat_ids = {beat.beat_id for beat in self.beats}
        for hook in self.hooks:
            if hook.beat_id not in beat_ids:
                raise ValueError(f"Hook references unknown beat_id {hook.beat_id!r}.")
        for callout in self.callouts:
            if callout.beat_id not in beat_ids:
                raise ValueError(
                    f"Callout references unknown beat_id {callout.beat_id!r}."
                )
        return self


class FxHints(BaseModel):
    """Internal, resolved FX hints (word ids resolved to E-clock timing)."""

    model_config = _STRICT

    schema_version: str = FX_SCHEMA_VERSION
    style: EditStyle = EditStyle.CLEAN
    mood: str | None = None
    beats: EditBeats = Field(default_factory=EditBeats)
    cues: list[FxCueUnion] = Field(default_factory=list)
    hook_title: FxHookTitle | None = None
    #: Origin hook hints retained so :func:`to_llm` can reconstruct the request.
    hook_hints: list[HookHintLLM] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Transcript word indexing (canonical word ids)
# ---------------------------------------------------------------------------
def iter_word_ids(transcript: Transcript) -> Iterator[tuple[str, TranscriptWord]]:
    """Yield ``(word_id, word)`` pairs in reading order.

    Word ids are flat decimal strings (``"0"``, ``"1"``, ...) assigned across all
    segments in order, which is stable and deterministic for a given transcript.
    """
    index = 0
    for segment in transcript.segments:
        for word in segment.words:
            yield str(index), word
            index += 1


def index_transcript_words(transcript: Transcript) -> dict[str, TranscriptWord]:
    """Return a ``{word_id: TranscriptWord}`` mapping for ``transcript``."""
    return dict(iter_word_ids(transcript))


def _resolve_word_span(
    word_ids: list[str],
    index: dict[str, TranscriptWord],
    clip_start: float,
) -> tuple[float, float]:
    """Return the E-clock ``(start, end)`` span covering ``word_ids``."""
    words: list[TranscriptWord] = []
    for word_id in word_ids:
        word = index.get(word_id)
        if word is None:
            raise ValueError(f"Unknown word id {word_id!r} referenced by LLM output.")
        words.append(word)
    start = s_to_e(min(word.start for word in words), clip_start)
    end = s_to_e(max(word.end for word in words), clip_start)
    if end < start:
        end = start
    return start, end


def _emphasis_cue(hint: EmphasisHintLLM, start: float, end: float) -> FxCue:
    params = {
        "origin": "llm.emphasis",
        "hint_id": hint.hint_id,
        "word_ids": list(hint.word_ids),
        "kind": hint.kind.value,
    }
    if hint.kind == FxCueKind.ACCENT:
        return AccentCue(
            cue_id=f"{hint.hint_id}.accent",
            clock="E",
            start=start,
            end=end,
            intensity=hint.intensity,
            params=params,
        )
    return ZoomCue(
        cue_id=f"{hint.hint_id}.zoom",
        clock="E",
        start=start,
        end=end,
        intensity=hint.intensity,
        params=params,
    )


def _censor_cue(hint: CensorHintLLM, start: float, end: float) -> FxCue:
    return BleepCue(
        cue_id=f"{hint.hint_id}.bleep",
        clock="E",
        start=start,
        end=end,
        params={
            "origin": "llm.censor",
            "hint_id": hint.hint_id,
            "word_ids": list(hint.word_ids),
            "cover": hint.cover,
        },
    )


def _callout_cue(hint: CalloutHintLLM, beat: Beat) -> FxCue:
    params = {
        "origin": "llm.callout",
        "hint_id": hint.hint_id,
        "beat_id": hint.beat_id,
        "emoji": hint.emoji,
        "kind": hint.kind,
    }
    if hint.kind == "reaction":
        return ReactionCue(
            cue_id=f"{hint.hint_id}.reaction",
            clock="E",
            start=beat.e_start,
            end=beat.e_end,
            params=params,
        )
    return StickerCue(
        cue_id=f"{hint.hint_id}.sticker",
        clock="E",
        start=beat.e_start,
        end=beat.e_end,
        params=params,
    )


def resolve_llm_hints(
    plan: EditPlanLLM,
    transcript: Transcript,
    *,
    clip_start: float = 0.0,
) -> FxHints:
    """Resolve a word-id-only :class:`EditPlanLLM` into internal FX hints.

    Pure and deterministic: word ids are mapped to E-clock timing via the
    ``transcript`` and the clip's source in-point ``clip_start``. Unknown word ids
    raise :class:`ValueError` so bad LLM output fails loudly rather than silently
    mis-timing a cue.
    """
    index = index_transcript_words(transcript)

    beats: list[Beat] = []
    beats_by_id: dict[str, Beat] = {}
    for hint in plan.beats:
        start, end = _resolve_word_span(hint.word_ids, index, clip_start)
        beat = Beat(
            beat_id=hint.beat_id, word_ids=list(hint.word_ids), e_start=start, e_end=end
        )
        beats.append(beat)
        beats_by_id[beat.beat_id] = beat

    cues: list[FxCue] = []
    for emphasis_hint in plan.emphasis:
        start, end = _resolve_word_span(emphasis_hint.word_ids, index, clip_start)
        cues.append(_emphasis_cue(emphasis_hint, start, end))
    for censor_hint in plan.censors:
        start, end = _resolve_word_span(censor_hint.word_ids, index, clip_start)
        cues.append(_censor_cue(censor_hint, start, end))
    for callout_hint in plan.callouts:
        callout_beat = beats_by_id.get(callout_hint.beat_id)
        if callout_beat is None:
            raise ValueError(
                f"Callout {callout_hint.hint_id!r} references unknown beat "
                f"{callout_hint.beat_id!r}."
            )
        cues.append(_callout_cue(callout_hint, callout_beat))

    hook_title: FxHookTitle | None = None
    if plan.hooks:
        first = plan.hooks[0]
        beat = beats_by_id[first.beat_id]
        hook_title = FxHookTitle(
            text=first.text,
            e_start=beat.e_start,
            e_end=beat.e_end,
        )

    hook_beat_id = plan.hooks[0].beat_id if plan.hooks else None
    return FxHints(
        style=plan.style,
        mood=plan.mood,
        beats=EditBeats(
            beats=beats, mood=plan.mood, sensitivity=plan.sensitivity,
            hook_beat_id=hook_beat_id,
        ),
        cues=cast("list[FxCueUnion]", cues),
        hook_title=hook_title,
        hook_hints=list(plan.hooks),
    )


def to_llm(hints: FxHints) -> EditPlanLLM:
    """Reconstruct a word-id-only :class:`EditPlanLLM` from internal hints.

    Emphasis/censor/callout hints are rebuilt from the internal cues' originating
    word ids (held in ``params``); hook hints are echoed from their retained
    origin. No timestamp is ever emitted.
    """
    emphasis: list[EmphasisHintLLM] = []
    censors: list[CensorHintLLM] = []
    callouts: list[CalloutHintLLM] = []
    for cue in hints.cues:
        params = cue.params
        origin = params.get("origin")
        if origin == "llm.emphasis":
            emphasis.append(
                EmphasisHintLLM(
                    hint_id=str(params["hint_id"]),
                    word_ids=[str(w) for w in params["word_ids"]],
                    kind=(
                        FxCueKind.ACCENT
                        if cue.kind == FxCueKind.ACCENT
                        else FxCueKind.ZOOM
                    ),
                    intensity=cue.intensity,
                )
            )
        elif origin == "llm.censor":
            censors.append(
                CensorHintLLM(
                    hint_id=str(params["hint_id"]),
                    word_ids=[str(w) for w in params["word_ids"]],
                    cover=params.get("cover", "bleep"),
                )
            )
        elif origin == "llm.callout":
            callouts.append(
                CalloutHintLLM(
                    hint_id=str(params["hint_id"]),
                    beat_id=str(params["beat_id"]),
                    emoji=str(params.get("emoji", "")),
                    kind=params.get("kind", "sticker"),
                )
            )

    beat_hints = [
        BeatHintLLM(beat_id=beat.beat_id, word_ids=list(beat.word_ids))
        for beat in hints.beats.beats
    ]
    return EditPlanLLM(
        style=hints.style,
        mood=hints.mood,
        sensitivity=hints.beats.sensitivity,
        beats=beat_hints,
        hooks=list(hints.hook_hints),
        emphasis=emphasis,
        censors=censors,
        callouts=callouts,
    )
