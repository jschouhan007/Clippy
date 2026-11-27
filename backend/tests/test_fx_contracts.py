"""Tests for the engine-independent FX contracts (Phase 1).

Covers: model construction and validation, strict ``extra="forbid"`` behaviour,
the ``INSTANT_KINDS`` end-``None`` rule, cue-id uniqueness, the
``F``-clock-requires-warp rule, ``EditPlan`` FX integration + ``validate_plan``
invariants, and JSON (de)serialisation round-trips.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from viralcut.core.exceptions import EditPlanError
from viralcut.core.schemas import ClipEditInstruction, EditPlan
from viralcut.editing.plan import validate_plan
from viralcut.fx.contracts import (
    Beat,
    EditBeats,
    EditStyle,
    FreezeCue,
    FreezeSpan,
    FxPlan,
    FxScene,
    GlitchCue,
    MatteWindow,
    RateSegment,
    SfxCue,
    TransitionCue,
    WarpPlan,
    ZoomCue,
)
from viralcut.fx.kinds import INSTANT_KINDS, FxCueKind, instant_is_safe

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _zoom(cue_id: str = "b1.zoom", **overrides: object) -> ZoomCue:
    payload: dict[str, object] = {
        "cue_id": cue_id,
        "clock": "E",
        "start": 1.0,
        "end": 2.0,
    }
    payload.update(overrides)
    return ZoomCue(**payload)  # type: ignore[arg-type]


def _scene(**overrides: object) -> FxScene:
    payload: dict[str, object] = {
        "scene_id": "scene-1",
        "duration_e": 10.0,
        "duration_f": 10.0,
    }
    payload.update(overrides)
    return FxScene(**payload)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Kinds
# ---------------------------------------------------------------------------


def test_taxonomy_has_thirteen_kinds() -> None:
    assert len(list(FxCueKind)) == 13


def test_instant_kinds_membership() -> None:
    assert {
        FxCueKind.SFX,
        FxCueKind.FREEZE,
        FxCueKind.TRANSITION,
    } == INSTANT_KINDS
    assert instant_is_safe(FxCueKind.SFX)
    assert not instant_is_safe(FxCueKind.ZOOM)


# ---------------------------------------------------------------------------
# Beat / EditBeats
# ---------------------------------------------------------------------------


def test_beat_requires_word_ids() -> None:
    with pytest.raises(ValidationError):
        Beat(beat_id="b1", word_ids=[], e_start=0.0, e_end=1.0)


def test_edit_beats_reject_duplicate_ids() -> None:
    beat = Beat(beat_id="b1", word_ids=["0"], e_start=0.0, e_end=1.0)
    with pytest.raises(ValidationError):
        EditBeats(beats=[beat, beat])


def test_edit_beats_hook_must_match_a_beat() -> None:
    beat = Beat(beat_id="b1", word_ids=["0"], e_start=0.0, e_end=1.0)
    with pytest.raises(ValidationError):
        EditBeats(beats=[beat], hook_beat_id="nope")
    EditBeats(beats=[beat], hook_beat_id="b1")


# ---------------------------------------------------------------------------
# Cue validation
# ---------------------------------------------------------------------------


def test_span_cue_requires_end() -> None:
    with pytest.raises(ValidationError):
        ZoomCue(cue_id="b1.zoom", clock="E", start=1.0)


def test_span_cue_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        ZoomCue(cue_id="b1.zoom", clock="E", start=2.0, end=1.0)


@pytest.mark.parametrize(
    "kind,cls",
    [
        (FxCueKind.SFX, SfxCue),
        (FxCueKind.FREEZE, FreezeCue),
        (FxCueKind.TRANSITION, TransitionCue),
    ],
)
def test_instant_cues_forbid_end(kind: FxCueKind, cls: type) -> None:
    cue = cls(cue_id=f"b1.{kind.value}", clock="E", start=1.0)
    assert cue.end is None
    with pytest.raises(ValidationError):
        cls(cue_id=f"b1.{kind.value}", clock="E", start=1.0, end=1.5)


def test_s_clock_cue_requires_clip_ref() -> None:
    with pytest.raises(ValidationError):
        GlitchCue(cue_id="b1.glitch", clock="S", start=1.0, end=2.0)
    GlitchCue(cue_id="b1.glitch", clock="S", start=1.0, end=2.0, clip_ref="clip-1")


def test_cue_intensity_bounds() -> None:
    with pytest.raises(ValidationError):
        _zoom(intensity=1.5)
    with pytest.raises(ValidationError):
        _zoom(intensity=-0.1)


def test_cue_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ZoomCue(cue_id="b1.zoom", clock="E", start=1.0, end=2.0, bogus=1)


# ---------------------------------------------------------------------------
# Scene validation
# ---------------------------------------------------------------------------


def test_scene_rejects_duplicate_cue_ids() -> None:
    with pytest.raises(ValidationError):
        _scene(cues=[_zoom("dup"), _zoom("dup")])


def test_scene_rejects_f_clock_without_warp() -> None:
    with pytest.raises(ValidationError):
        _scene(cues=[SfxCue(cue_id="b1.sfx", clock="F", start=1.0)])


def test_scene_allows_f_clock_with_warp() -> None:
    scene = _scene(
        warp=WarpPlan(freezes=[FreezeSpan(at_e=3.0, hold_f=1.0)]),
        duration_f=11.0,
        cues=[SfxCue(cue_id="b1.sfx", clock="F", start=1.0)],
    )
    assert scene.warp is not None


def test_scene_rejects_cue_beyond_clock_duration() -> None:
    with pytest.raises(ValidationError):
        _scene(cues=[_zoom("late", start=9.0, end=11.0)])


def test_scene_rejects_matte_window_beyond_duration() -> None:
    with pytest.raises(ValidationError):
        _scene(matte_windows=[MatteWindow(window_id="m1", e_start=0.0, e_end=20.0)])


def test_scene_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        _scene(nope=1)


def test_scene_json_round_trip() -> None:
    scene = _scene(
        style=EditStyle.PUNCHY,
        warp=WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=4.0, rate=2.0)]),
        duration_f=8.0,
        cues=[
            _zoom("b1.zoom"),
            SfxCue(cue_id="b1.sfx", clock="F", start=2.0),
        ],
    )
    restored = FxScene.model_validate_json(scene.model_dump_json())
    assert restored == scene


def test_fx_plan_scene_lookup_and_round_trip() -> None:
    plan = FxPlan(
        default_style=EditStyle.CINEMATIC,
        scenes=[_scene(scene_id="s1"), _scene(scene_id="s2")],
    )
    assert plan.scene_by_id("s2") is not None
    assert plan.scene_by_id("missing") is None
    restored = FxPlan.model_validate_json(plan.model_dump_json())
    assert restored == plan


def test_fx_plan_rejects_duplicate_scene_ids() -> None:
    with pytest.raises(ValidationError):
        FxPlan(scenes=[_scene(scene_id="s1"), _scene(scene_id="s1")])


# ---------------------------------------------------------------------------
# EditPlan integration + validate_plan
# ---------------------------------------------------------------------------


def _edit_plan(**overrides: object) -> EditPlan:
    payload: dict[str, object] = {
        "source_hash": "hash-1",
        "clips": [ClipEditInstruction(clip_id="c1", in_point=0.0, out_point=5.0)],
    }
    payload.update(overrides)
    return EditPlan(**payload)  # type: ignore[arg-type]


def test_edit_plan_defaults_fx_none_backwards_compatible() -> None:
    assert _edit_plan().fx is None


def test_edit_plan_carries_fx_plan() -> None:
    plan = _edit_plan(
        fx=FxPlan(scenes=[_scene(scene_id="s1")]),
    )
    validate_plan(plan, media_duration=60.0)
    assert plan.fx is not None


def test_validate_plan_rejects_unknown_fx_scene_ref() -> None:
    plan = _edit_plan(
        clips=[
            ClipEditInstruction(
                clip_id="c1", in_point=0.0, out_point=5.0, fx_scene_id="ghost"
            )
        ],
        fx=FxPlan(scenes=[_scene(scene_id="s1")]),
    )
    with pytest.raises(EditPlanError):
        validate_plan(plan, media_duration=60.0)


def test_validate_plan_accepts_known_fx_scene_ref() -> None:
    plan = _edit_plan(
        clips=[
            ClipEditInstruction(
                clip_id="c1", in_point=0.0, out_point=5.0, fx_scene_id="s1"
            )
        ],
        fx=FxPlan(scenes=[_scene(scene_id="s1")]),
    )
    validate_plan(plan, media_duration=60.0)


def test_edit_plan_json_round_trip_with_fx() -> None:
    plan = _edit_plan(
        clips=[
            ClipEditInstruction(
                clip_id="c1", in_point=0.0, out_point=5.0, fx_scene_id="s1"
            )
        ],
        fx=FxPlan(scenes=[_scene(scene_id="s1", cues=[_zoom("b1.zoom")])]),
    )
    restored = EditPlan.model_validate_json(plan.model_dump_json())
    assert restored == plan
