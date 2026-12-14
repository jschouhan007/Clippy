"""Tests for the deterministic seeded FX resolver (Phase 2).

The properties pinned here are the ones the rest of the pipeline relies on:

* **Determinism** - the same inputs always produce the same ``FxScene``.
* **Seed sensitivity** - a different seed produces different decisions.
* **Budget clamping** - a scene never exceeds the per-style :class:`Budget`.
* **Structural validity** - every cue respects the clock/kind invariants and the
  scene passes :func:`viralcut.editing.plan.validate_plan`.
* **Opt-in wiring** - :func:`attach_fx_plan` attaches FX without mutating the
  source plan or the default ``build_edit_plan`` behaviour.
"""

from __future__ import annotations

import pytest

from tests._fx_fixtures import demo_multi_clip_plan, demo_plan, demo_transcript
from viralcut.editing.plan import attach_fx_plan, fx_scene_id_for, validate_plan
from viralcut.fx.budgets import BUDGETS, DEFAULT_BUDGET, budget_for
from viralcut.fx.contracts import EditStyle, FxScene
from viralcut.fx.kinds import INSTANT_KINDS
from viralcut.fx.resolver import resolve_fx_plan, resolve_fx_scene

_STYLES = tuple(EditStyle)


def _scene(style: EditStyle, seed: int = 0) -> FxScene:
    transcript = demo_transcript()
    plan = demo_plan()
    return resolve_fx_scene(plan, plan.clips[0], transcript, style=style, seed=seed)


def _counts(scene: FxScene) -> dict[str, int]:
    counts: dict[str, int] = {}
    for cue in scene.cues:
        counts[cue.kind.value] = counts.get(cue.kind.value, 0) + 1
    return counts


def _assert_structurally_valid(scene: FxScene) -> None:
    ids = [cue.cue_id for cue in scene.cues]
    assert len(ids) == len(set(ids)), "cue ids must be unique"
    for cue in scene.cues:
        assert cue.start >= 0
        if cue.kind in INSTANT_KINDS:
            assert cue.end is None
        else:
            assert cue.end is not None
            assert cue.end >= cue.start
        if cue.clock == "S":
            assert cue.clip_ref, "S-clock cues must carry clip_ref"
        if cue.clock == "F":
            assert scene.warp is not None, "F-clock cues require a warp"
        if scene.warp is None:
            assert cue.clock != "F"


def test_resolve_is_deterministic() -> None:
    first = _scene(EditStyle.PUNCHY, seed=3)
    second = _scene(EditStyle.PUNCHY, seed=3)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_different_seed_changes_decisions() -> None:
    a = _scene(EditStyle.PUNCHY, seed=0)
    b = _scene(EditStyle.PUNCHY, seed=1)
    assert a.model_dump(mode="json") != b.model_dump(mode="json")
    intensities_a = [cue.intensity for cue in a.cues]
    intensities_b = [cue.intensity for cue in b.cues]
    assert intensities_a != intensities_b


def test_unknown_style_is_rejected() -> None:
    transcript = demo_transcript()
    plan = demo_plan()
    with pytest.raises(ValueError):
        resolve_fx_scene(plan, plan.clips[0], transcript, style="nonsense", seed=0)  # type: ignore[arg-type]


@pytest.mark.parametrize("style", _STYLES)
def test_scene_is_structurally_valid(style: EditStyle) -> None:
    _assert_structurally_valid(_scene(style, seed=7))


@pytest.mark.parametrize("style", _STYLES)
def test_scene_respects_budget(style: EditStyle) -> None:
    budget = BUDGETS[style]
    counts = _counts(_scene(style, seed=11))
    assert counts.get("zoom", 0) <= budget.max_punches
    assert counts.get("shake", 0) <= budget.max_shakes
    assert counts.get("transition", 0) <= budget.max_transitions
    callouts = counts.get("sticker", 0) + counts.get("reaction", 0)
    assert callouts <= budget.max_callouts
    if not budget.allow_glitch:
        assert counts.get("glitch", 0) == 0
    if not budget.allow_flash:
        assert counts.get("flash", 0) == 0


def test_clean_style_has_no_loud_or_transition_cues() -> None:
    counts = _counts(_scene(EditStyle.CLEAN, seed=0))
    assert counts.get("glitch", 0) == 0
    assert counts.get("flash", 0) == 0
    assert counts.get("transition", 0) == 0
    assert counts.get("shake", 0) <= BUDGETS[EditStyle.CLEAN].max_shakes


def test_chaotic_style_enables_glitch_and_flash() -> None:
    counts = _counts(_scene(EditStyle.CHAOTIC, seed=0))
    assert counts.get("glitch", 0) == 1
    assert counts.get("flash", 0) == 1


def test_chaotic_allows_more_punches_than_clean() -> None:
    clean = _counts(_scene(EditStyle.CLEAN, seed=0))
    chaotic = _counts(_scene(EditStyle.CHAOTIC, seed=0))
    assert chaotic.get("zoom", 0) >= clean.get("zoom", 0)


def test_warp_present_only_for_eligible_styles() -> None:
    assert _scene(EditStyle.CLEAN, seed=0).warp is None
    for style in (EditStyle.PUNCHY, EditStyle.CINEMATIC, EditStyle.CHAOTIC):
        assert _scene(style, seed=0).warp is not None


def test_freeze_styles_emit_an_f_clock_cue() -> None:
    scene = _scene(EditStyle.CINEMATIC, seed=7)
    assert scene.warp is not None
    assert any(cue.clock == "F" for cue in scene.cues)


def test_s_clock_cues_carry_clip_ref() -> None:
    scene = _scene(EditStyle.PUNCHY, seed=0)
    s_cues = [cue for cue in scene.cues if cue.clock == "S"]
    assert s_cues
    assert all(cue.clip_ref == "clip01" for cue in s_cues)


def test_resolve_fx_plan_resolves_every_clip() -> None:
    plan = demo_multi_clip_plan()
    fx_plan = resolve_fx_plan(plan, demo_transcript(), style=EditStyle.PUNCHY, seed=0)
    assert [scene.scene_id for scene in fx_plan.scenes] == ["clip01.fx", "clip02.fx"]
    assert fx_plan.default_style == EditStyle.PUNCHY


def test_resolve_fx_plan_defaults_are_stable() -> None:
    plan = demo_plan()
    first = resolve_fx_plan(plan, demo_transcript())
    second = resolve_fx_plan(plan, demo_transcript())
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_budget_table_and_lookup() -> None:
    assert set(BUDGETS) == set(EditStyle)
    assert budget_for(EditStyle.PUNCHY) == BUDGETS[EditStyle.PUNCHY]
    assert budget_for(None) == DEFAULT_BUDGET
    assert DEFAULT_BUDGET.total_cues() == sum(DEFAULT_BUDGET.count_limits().values())


def test_fx_scene_id_for_is_canonical() -> None:
    assert fx_scene_id_for("clip01") == "clip01.fx"


def test_attach_fx_plan_updates_without_mutating_source() -> None:
    plan = demo_multi_clip_plan()
    updated = attach_fx_plan(plan, demo_transcript(), style=EditStyle.CLEAN, seed=0)
    assert plan.fx is None
    assert updated.fx is not None
    assert updated.version == plan.version + 1
    assert [clip.fx_scene_id for clip in updated.clips] == ["clip01.fx", "clip02.fx"]
    assert updated.fx.default_style == EditStyle.CLEAN
    # The re-validation inside attach_fx_plan already ran; assert it stays valid.
    validate_plan(updated)


def test_attach_fx_plan_is_idempotent_for_same_seed() -> None:
    plan = demo_plan()
    transcript = demo_transcript()
    first = attach_fx_plan(plan, transcript, style=EditStyle.PUNCHY, seed=5)
    second = attach_fx_plan(plan, transcript, style=EditStyle.PUNCHY, seed=5)
    assert first.fx is not None and second.fx is not None
    assert first.fx.model_dump(mode="json") == second.fx.model_dump(mode="json")


@pytest.mark.parametrize("style", _STYLES)
def test_no_automatic_shake_cues_injected_by_default(style: EditStyle) -> None:
    """Clips must never get automatic ShakeCue jitter unless shake is explicitly opted."""
    assert BUDGETS[style].max_shakes == 0
    assert DEFAULT_BUDGET.max_shakes == 0
    for seed in (0, 3, 7, 42):
        scene = _scene(style, seed=seed)
        assert not any(c.kind.value == "shake" for c in scene.cues)
