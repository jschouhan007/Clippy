"""Deterministic, side-effect-free FX resolver (clean-room).

:func:`resolve_fx_scene` turns one clip of an :class:`~viralcut.core.schemas.EditPlan`
plus the :class:`~viralcut.core.schemas.Transcript` into a fully-populated,
contract-valid :class:`~viralcut.fx.contracts.FxScene`. It is a **pure function**:

* no I/O, no wall-clock time, no global :mod:`random`, no ``id()``/memory addresses;
* every "choice" is derived from :mod:`viralcut.fx.rng` (SHA-256 based) using
  ``hash01(cue_seed(seed, beat_id, purpose))``;
* identical ``(plan, instruction, transcript, style, seed)`` produce a byte-identical
  scene on every run, process and platform.

The decision layer never looks at timestamps
--------------------------------------------
Which beats get which effect is decided **only from word ids and hashes** - the
beat id is folded into a per-cue seed, and the ranking/threshold draws come from
that seed. Word timings are consulted *afterwards*, purely as geometry, to place
the already-decided cue on the E (edit) clock. This keeps the resolver immune to
sub-second timing jitter in upstream transcription.

Budgets
-------
:mod:`viralcut.fx.budgets` supplies a :class:`~viralcut.fx.kinds.Budget` per
:class:`~viralcut.fx.contracts.EditStyle`. The resolver clamps every counted
family (punches, shakes, transitions, callouts) to its budget and honours the
``allow_glitch`` / ``allow_flash`` gates, so a ``CLEAN`` scene stays calm while a
``CHAOTIC`` one may use every family.

Invariants upheld (checked again by ``validate_plan``)
------------------------------------------------------
* instant kinds (``sfx``/``freeze``/``transition``) never carry an ``end``;
* span kinds always carry one and ``end >= start``;
* every S-clock cue carries ``clip_ref``;
* a :class:`~viralcut.fx.contracts.WarpPlan` exists **iff** a ``speed`` or
  ``freeze`` cue is emitted, and every F-clock cue lives inside ``duration_f``;
* cue ids are unique and derived from the beat id plus a purpose label.

Provenance: this is an original implementation of the *concepts* described in
:file:`docs/analysis-supoclip.md` (typed cue taxonomy, seeded determinism, clock
model). No SupoClip source, schema, table of values or fixture was copied.
"""

from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Literal, cast

from viralcut.fx.budgets import budget_for
from viralcut.fx.clocks import e_to_f
from viralcut.fx.contracts import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    AccentCue,
    Beat,
    EditStyle,
    FlashCue,
    FreezeCue,
    FreezeSpan,
    FxCaptionStyle,
    FxCue,
    FxCueUnion,
    FxHookTitle,
    FxPlan,
    FxScene,
    GlitchCue,
    RateSegment,
    ReactionCue,
    SfxCue,
    ShakeCue,
    SpeedCue,
    StickerCue,
    TransitionCue,
    WarpPlan,
    ZoomCue,
)
from viralcut.fx.kinds import Budget
from viralcut.fx.rng import cue_seed, hash01, seed_from

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids a runtime import cycle
    from viralcut.core.schemas import ClipEditInstruction, EditPlan, Transcript

__all__ = [
    "RESOLVER_VERSION",
    "resolve_fx_plan",
    "resolve_fx_scene",
]

#: Version of the resolver's decision policy. Bump when a change to the algorithm
#: would alter output for otherwise-identical inputs (used in the cache key).
RESOLVER_VERSION = "1.0"

#: Styles that earn a speed ramp (which in turn creates the F clock).
_SPEED_STYLES = frozenset({EditStyle.PUNCHY, EditStyle.CHAOTIC})

#: Styles that earn a single frame freeze (also creating the F clock).
_FREEZE_STYLES = frozenset({EditStyle.CINEMATIC})

#: Minimum E length (seconds) before we consider adding a warp at all.
_MIN_WARP_DURATION = 2.0

#: Caption animation names accepted by the contract.
_CaptionAnimation = Literal["none", "karaoke", "pop", "fade", "bounce"]

#: Caption look per style (template name, animation, uppercase, words/line).
_CAPTION_PRESETS: dict[EditStyle, tuple[str, _CaptionAnimation, bool, int]] = {
    EditStyle.CLEAN: ("fx-clean", "none", False, 4),
    EditStyle.PUNCHY: ("fx-punchy", "pop", True, 4),
    EditStyle.CINEMATIC: ("fx-cinematic", "fade", False, 5),
    EditStyle.CHAOTIC: ("fx-chaotic", "bounce", True, 3),
}

#: Caption intensity per style (kept explicit so goldens are readable).
_CAPTION_INTENSITY: dict[EditStyle, float] = {
    EditStyle.CLEAN: 0.4,
    EditStyle.PUNCHY: 0.6,
    EditStyle.CINEMATIC: 0.5,
    EditStyle.CHAOTIC: 0.8,
}


def _t(seconds: float) -> float:
    """Round a time value to microseconds so goldens are stable and readable."""
    return round(float(seconds), 4)


def _clip_beats(
    transcript: Transcript,
    clip_start: float,
    duration_e: float,
) -> tuple[list[Beat], dict[str, str]]:
    """Return the clip's beats (one per overlapping segment) and word texts.

    Word ids are the canonical flat decimal ids from
    :func:`viralcut.fx.llm_schema.iter_word_ids`, so they line up with the LLM
    boundary. Only words that actually overlap the clip window contribute; a
    segment with no in-window words yields no beat. Times are converted to the
    warp-free E clock (``S - clip_start``) and clamped to the clip length.
    """
    beats: list[Beat] = []
    texts: dict[str, str] = {}
    position = 0
    for segment_index, segment in enumerate(transcript.segments):
        word_ids: list[str] = []
        e_start = duration_e
        e_end = 0.0
        for word in segment.words:
            word_id = str(position)
            position += 1
            texts[word_id] = word.text
            start = float(word.start) - clip_start
            end = float(word.end) - clip_start
            if end <= 0.0 or start >= duration_e:
                continue
            word_ids.append(word_id)
            e_start = min(e_start, max(0.0, start))
            e_end = max(e_end, min(duration_e, end))
        if not word_ids:
            continue
        if e_end < e_start:
            e_end = e_start
        beats.append(
            Beat(
                beat_id=f"seg{segment_index}",
                word_ids=word_ids,
                e_start=_t(e_start),
                e_end=_t(e_end),
            )
        )
    return beats, texts


def _rank(beat_seed: int, beat: Beat, purpose: str) -> float:
    """Return a stable ranking key in ``[0, 1)`` for ``beat``/``purpose``."""
    return hash01(cue_seed(beat_seed, beat.beat_id, purpose), "rank")


def _select(
    beats: list[Beat],
    beat_seed: int,
    purpose: str,
    limit: int,
) -> list[Beat]:
    """Return up to ``limit`` beats, chosen by stable rank then stable id order.

    Selection is by a per-beat deterministic draw, so each beat's *own* stream is
    independent of every other beat's (see :func:`viralcut.fx.rng.cue_seed`). The
    returned list is ordered by ``beat_id`` so cue construction is itself stable.
    """
    if limit <= 0 or not beats:
        return []
    ordered = sorted(beats, key=lambda beat: (_rank(beat_seed, beat, purpose), beat.beat_id))
    return sorted(ordered[:limit], key=lambda beat: beat.beat_id)


def _draw(beat_seed: int, beat: Beat, purpose: str, index: object) -> float:
    """Return a stable draw for a secondary choice within one cue."""
    return hash01(cue_seed(beat_seed, beat.beat_id, purpose), index)


def _intensity(beat_seed: int, beat: Beat, purpose: str) -> float:
    """Return a stable intensity in ``[0.35, 0.85]`` for one cue."""
    return round(0.35 + 0.5 * _draw(beat_seed, beat, purpose, "intensity"), 3)


def _span_end(start: float, natural_end: float, minimum: float, limit: float) -> float:
    """Return a span end of at least ``minimum`` seconds, clamped to ``limit``."""
    end = min(limit, start + max(minimum, natural_end - start))
    return _t(max(start, end))


def _punch_cues(beats: list[Beat], beat_seed: int, budget: Budget) -> list[FxCue]:
    """Build zoom-punch and accent cues for the selected punch beats."""
    cues: list[FxCue] = []
    for beat in _select(beats, beat_seed, "punch", budget.max_punches):
        words = list(beat.word_ids)
        cues.append(
            ZoomCue(
                cue_id=f"{beat.beat_id}.zoom",
                clock="E",
                start=beat.e_start,
                end=_span_end(beat.e_start, beat.e_end, 0.25, max(beat.e_start, beat.e_end)),
                intensity=_intensity(beat_seed, beat, "punch"),
                params={
                    "origin": "fx.resolver",
                    "beat_id": beat.beat_id,
                    "word_ids": words,
                    "purpose": "punch",
                },
            )
        )
        cues.append(
            AccentCue(
                cue_id=f"{beat.beat_id}.accent",
                clock="E",
                start=beat.e_start,
                end=_span_end(beat.e_start, beat.e_end, 0.2, max(beat.e_start, beat.e_end)),
                intensity=round(0.4 + 0.4 * _draw(beat_seed, beat, "accent", 0), 3),
                params={
                    "origin": "fx.resolver",
                    "beat_id": beat.beat_id,
                    "word_ids": words,
                    "purpose": "accent",
                },
            )
        )
    return cues


def _shake_cues(beats: list[Beat], beat_seed: int, budget: Budget) -> list[FxCue]:
    """Build shake cues for the selected shake beats."""
    cues: list[FxCue] = []
    for beat in _select(beats, beat_seed, "shake", budget.max_shakes):
        cues.append(
            ShakeCue(
                cue_id=f"{beat.beat_id}.shake",
                clock="E",
                start=beat.e_start,
                end=_span_end(beat.e_start, beat.e_end, 0.2, max(beat.e_start, beat.e_end)),
                intensity=_intensity(beat_seed, beat, "shake"),
                params={
                    "origin": "fx.resolver",
                    "beat_id": beat.beat_id,
                    "word_ids": list(beat.word_ids),
                    "purpose": "shake",
                },
            )
        )
    return cues


def _transition_cues(beats: list[Beat], budget: Budget) -> list[FxCue]:
    """Build instant transition cues on the strongest beat boundaries.

    A transition is pinned to the *start* of the later beat of each consecutive
    pair, so it always lands on a speech boundary rather than an arbitrary time.
    Up to ``budget.max_transitions`` boundaries are used, taken in order.
    """
    if budget.max_transitions <= 0 or len(beats) < 2:
        return []
    cues: list[FxCue] = []
    for earlier, later in itertools.pairwise(beats):
        if len(cues) >= budget.max_transitions:
            break
        cues.append(
            TransitionCue(
                cue_id=f"{earlier.beat_id}.transition",
                clock="E",
                start=later.e_start,
                intensity=0.5,
                params={
                    "origin": "fx.resolver",
                    "beat_id": later.beat_id,
                    "after_beat_id": earlier.beat_id,
                    "purpose": "transition",
                },
            )
        )
    return cues


def _callout_cues(beats: list[Beat], beat_seed: int, budget: Budget) -> list[FxCue]:
    """Build sticker/reaction callout cues for the selected beats."""
    cues: list[FxCue] = []
    for beat in _select(beats, beat_seed, "callout", budget.max_callouts):
        reaction = _draw(beat_seed, beat, "callout", "kind") < 0.5
        params = {
            "origin": "fx.resolver",
            "beat_id": beat.beat_id,
            "word_ids": list(beat.word_ids),
            "purpose": "callout",
            "kind": "reaction" if reaction else "sticker",
        }
        start = beat.e_start
        end = _span_end(start, beat.e_end, 0.4, max(start, beat.e_end))
        if reaction:
            cues.append(
                ReactionCue(
                    cue_id=f"{beat.beat_id}.reaction",
                    clock="E",
                    start=start,
                    end=end,
                    intensity=_intensity(beat_seed, beat, "callout"),
                    params=params,
                )
            )
        else:
            cues.append(
                StickerCue(
                    cue_id=f"{beat.beat_id}.sticker",
                    clock="E",
                    start=start,
                    end=end,
                    intensity=_intensity(beat_seed, beat, "callout"),
                    params=params,
                )
            )
    return cues


def _single_instant(
    beats: list[Beat],
    beat_seed: int,
    purpose: str,
    budget: Budget,
    gate: bool,
) -> Beat | None:
    """Return the top-ranked beat for an instant effect, or ``None`` if gated off."""
    if not gate or not beats:
        return None
    return _select(beats, beat_seed, purpose, 1)[0]


def _loud_cues(beats: list[Beat], beat_seed: int, budget: Budget) -> list[FxCue]:
    """Build the gated glitch / flash cues (at most one of each).

    Both are **span** kinds in the taxonomy (only ``sfx``/``freeze``/``transition``
    are instant), so each gets a short span pinned to the beat start: a glitch runs
    a little longer than a flash.
    """
    cues: list[FxCue] = []
    glitch_beat = _single_instant(
        beats, beat_seed, "glitch", budget, gate=budget.allow_glitch
    )
    if glitch_beat is not None:
        glitch_start = glitch_beat.e_start
        cues.append(
            GlitchCue(
                cue_id=f"{glitch_beat.beat_id}.glitch",
                clock="E",
                start=glitch_start,
                end=_t(glitch_start + 0.18),
                intensity=round(0.5 + 0.4 * _draw(beat_seed, glitch_beat, "glitch", 0), 3),
                params={
                    "origin": "fx.resolver",
                    "beat_id": glitch_beat.beat_id,
                    "word_ids": list(glitch_beat.word_ids),
                    "purpose": "glitch",
                },
            )
        )
    flash_beat = _single_instant(
        beats, beat_seed, "flash", budget, gate=budget.allow_flash
    )
    if flash_beat is not None:
        flash_start = flash_beat.e_start
        cues.append(
            FlashCue(
                cue_id=f"{flash_beat.beat_id}.flash",
                clock="E",
                start=flash_start,
                end=_t(flash_start + 0.12),
                intensity=round(0.4 + 0.4 * _draw(beat_seed, flash_beat, "flash", 0), 3),
                params={
                    "origin": "fx.resolver",
                    "beat_id": flash_beat.beat_id,
                    "word_ids": list(flash_beat.word_ids),
                    "purpose": "flash",
                },
            )
        )
    return cues


def _sfx_cues(
    beats: list[Beat],
    beat_seed: int,
    budget: Budget,
    *,
    clip_id: str,
) -> list[FxCue]:
    """Build S-clock impact SFX cues on the selected punch beats.

    These are the only S-clock cues the resolver emits; they carry ``clip_ref`` so
    the S -> E mapping is well defined, and they are instant (no ``end``). The
    cue ``start`` is the source offset *within* the clip (i.e. ``source - clip
    start``), which is exactly the well-defined S -> E base once ``clip_ref`` names
    the clip -- so it also satisfies the scene's clip-relative cue bound.
    """
    cues: list[FxCue] = []
    for beat in _select(beats, beat_seed, "punch", budget.max_punches):
        cues.append(
            SfxCue(
                cue_id=f"{beat.beat_id}.sfx",
                clock="S",
                start=_t(beat.e_start),
                clip_ref=clip_id,
                intensity=_intensity(beat_seed, beat, "sfx"),
                params={
                    "origin": "fx.resolver",
                    "beat_id": beat.beat_id,
                    "word_ids": list(beat.word_ids),
                    "purpose": "sfx",
                    "sample": "impact",
                },
            )
        )
    return cues


def _build_warp(
    beats: list[Beat],
    beat_seed: int,
    style: EditStyle,
    duration_e: float,
) -> tuple[WarpPlan | None, list[FxCue]]:
    """Build the optional warp and the E/F cues that require it.

    A warp is produced **only** for the styles that earn one and only when the clip
    is long enough. When a warp exists we always emit both the E-clock ``speed``
    cue (span) for each rate segment and a ``freeze`` cue on the **F** clock for
    each freeze, so the F clock is always exercised.
    """
    if duration_e < _MIN_WARP_DURATION or not beats:
        return None, []

    rate_segments: list[RateSegment] = []
    freezes: list[FreezeSpan] = []
    cues: list[FxCue] = []
    #: E-clock anchors for the freeze cues, aligned with ``cues`` insertion order.
    freeze_anchors: dict[str, float] = {}

    if style in _SPEED_STYLES:
        beat = _select(beats, beat_seed, "speed", 1)[0]
        span_end = _t(min(duration_e, beat.e_start + max(0.5, beat.e_end - beat.e_start)))
        if span_end > beat.e_start:
            rate = round(1.15 + 0.3 * _draw(beat_seed, beat, "speed", "rate"), 2)
            rate_segments.append(
                RateSegment(e_start=beat.e_start, e_end=span_end, rate=rate)
            )
            cues.append(
                SpeedCue(
                    cue_id=f"{beat.beat_id}.speed",
                    clock="E",
                    start=beat.e_start,
                    end=span_end,
                    intensity=0.5,
                    params={
                        "origin": "fx.resolver",
                        "beat_id": beat.beat_id,
                        "word_ids": list(beat.word_ids),
                        "purpose": "speed",
                        "rate": rate,
                    },
                )
            )

    if style in _FREEZE_STYLES:
        beat = _select(beats, beat_seed, "freeze", 1)[0]
        if beat.e_start < duration_e:
            hold = round(0.25 + 0.35 * _draw(beat_seed, beat, "freeze", "hold"), 2)
            freezes.append(FreezeSpan(at_e=beat.e_start, hold_f=hold))
            freeze_anchors[f"{beat.beat_id}.freeze"] = beat.e_start
            cues.append(
                FreezeCue(
                    cue_id=f"{beat.beat_id}.freeze",
                    clock="F",
                    start=0.0,  # placeholder; recomputed once the warp is known
                    intensity=0.5,
                    params={
                        "origin": "fx.resolver",
                        "beat_id": beat.beat_id,
                        "word_ids": list(beat.word_ids),
                        "purpose": "freeze",
                        "hold_f": hold,
                    },
                )
            )

    if not rate_segments and not freezes:
        return None, []

    warp = WarpPlan(rate_segments=rate_segments, freezes=freezes)
    if warp.is_identity():  # pragma: no cover - defensive; rates are never 1.0
        return None, []

    # Re-pin F-clock cues now that the warp (and therefore duration_f) is known.
    resolved: list[FxCue] = []
    for cue in cues:
        if cue.clock != "F":
            resolved.append(cue)
            continue
        at_e = freeze_anchors[cue.cue_id]
        resolved.append(cue.model_copy(update={"start": _t(e_to_f(at_e, warp))}))
    return warp, resolved


def _caption_for(style: EditStyle) -> FxCaptionStyle:
    """Return the deterministic caption descriptor for ``style``."""
    template, animation, uppercase, max_words = _CAPTION_PRESETS[style]
    return FxCaptionStyle(
        template=template,
        intensity=_CAPTION_INTENSITY[style],
        animation=animation,
        uppercase=uppercase,
        max_words_per_line=max_words,
    )


def _hook_for(
    beats: list[Beat],
    texts: dict[str, str],
    duration_e: float,
) -> FxHookTitle | None:
    """Return a hook title over the first beat, or ``None`` when too short."""
    if not beats or duration_e < 1.0:
        return None
    beat = beats[0]
    text = " ".join(texts.get(word_id, "") for word_id in beat.word_ids).strip()
    if not text:
        return None
    start = beat.e_start
    end = _t(min(duration_e, max(beat.e_end, start + 0.8)))
    if end <= start:
        return None
    return FxHookTitle(text=text[:60], e_start=start, e_end=end)


def resolve_fx_scene(
    plan: EditPlan,
    instruction: ClipEditInstruction,
    transcript: Transcript,
    *,
    style: EditStyle,
    seed: int,
) -> FxScene:
    """Resolve one clip into a deterministic, contract-valid :class:`FxScene`.

    Pure: the result depends only on the arguments. The ``plan`` supplies the clip
    graph (``source_hash``, clip ids) used to derive a per-clip seed; the
    ``instruction`` supplies the clip window and its ``clip_id``; the ``transcript``
    supplies the word ids and (as geometry only) their timings.

    Raises :class:`ValueError` when ``style`` is not a valid
    :class:`~viralcut.fx.contracts.EditStyle`.
    """
    try:
        resolved_style = EditStyle(style)
    except ValueError as exc:
        raise ValueError(f"Unknown edit style {style!r}.") from exc

    clip_start = float(instruction.in_point)
    duration_e = _t(max(0.0, float(instruction.out_point) - clip_start))

    # Per-clip seed: fold the source hash and clip id in so sibling clips of the
    # same source do not draw identical streams.
    beat_seed = seed_from(seed, plan.source_hash, instruction.clip_id, resolved_style.value)

    beats, texts = _clip_beats(transcript, clip_start, duration_e)
    budget = budget_for(resolved_style)

    warp, warp_cues = _build_warp(beats, beat_seed, resolved_style, duration_e)
    duration_f = _t(e_to_f(duration_e, warp))

    cues: list[FxCue] = []
    cues.extend(_punch_cues(beats, beat_seed, budget))
    cues.extend(_shake_cues(beats, beat_seed, budget))
    cues.extend(_transition_cues(beats, budget))
    cues.extend(_callout_cues(beats, beat_seed, budget))
    cues.extend(_loud_cues(beats, beat_seed, budget))
    cues.extend(
        _sfx_cues(
            beats,
            beat_seed,
            budget,
            clip_id=instruction.clip_id,
        )
    )
    cues.extend(warp_cues)
    cues.sort(key=lambda cue: (cue.start, cue.cue_id))

    return FxScene(
        scene_id=f"{instruction.clip_id}.fx",
        style=resolved_style,
        seed=seed,
        width=int(getattr(plan, "width", None) or DEFAULT_WIDTH),
        height=int(getattr(plan, "height", None) or DEFAULT_HEIGHT),
        duration_e=duration_e,
        duration_f=duration_f,
        warp=warp,
        cues=cast("list[FxCueUnion]", cues),
        caption=_caption_for(resolved_style),
        # Do not auto-copy the opening transcript line into a yellow top hook banner.
        hook=None,
    )


def resolve_fx_plan(
    plan: EditPlan,
    transcript: Transcript,
    *,
    style: EditStyle | None = None,
    seed: int | None = None,
) -> FxPlan:
    """Resolve every clip in ``plan`` into an :class:`FxPlan` (one scene each).

    ``style`` defaults to the plan's existing ``fx.default_style`` (or ``CLEAN``);
    ``seed`` defaults to a stable value derived from ``plan.source_hash`` so the
    same source always resolves identically without the caller passing a seed.
    """
    resolved_style = EditStyle(
        style if style is not None else (plan.fx.default_style if plan.fx else EditStyle.CLEAN)
    )
    resolved_seed = (
        int(seed)
        if seed is not None
        else seed_from(plan.source_hash, resolved_style.value)
    )

    scenes = [
        resolve_fx_scene(
            plan,
            clip,
            transcript,
            style=resolved_style,
            seed=resolved_seed,
        )
        for clip in plan.clips
    ]
    return FxPlan(default_style=resolved_style, scenes=scenes)
