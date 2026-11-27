"""Tests for edit-plan construction and invariant validation (offline, fast).

These exercise the pure-data planning layer: crop-strategy resolution, crop-box
geometry, plan building from ranked candidates, and the ``validate_plan``
invariants that must reject malformed plans before they reach the renderer.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from viralcut.core.exceptions import EditPlanError
from viralcut.core.schemas import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    CandidateClip,
    ClipEditInstruction,
    CropBox,
    CropStrategy,
    EditPlan,
    MediaInfo,
)
from viralcut.editing.plan import (
    PlanConfig,
    build_edit_plan,
    compute_crop_box,
    resolve_crop_strategy,
    validate_plan,
)

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _candidate(clip_id: str, start: float, end: float, text: str = "hello world") -> CandidateClip:
    return CandidateClip(id=clip_id, start=start, end=end, text=text)


def _media(width: int, height: int, duration: float) -> MediaInfo:
    return MediaInfo(path="video.mp4", duration=duration, width=width, height=height)


def _plan(clips: list[ClipEditInstruction], **overrides: object) -> EditPlan:
    payload: dict[str, object] = {
        "source_hash": "hash-plan",
        "aspect_ratio": "9:16",
        "width": DEFAULT_WIDTH,
        "height": DEFAULT_HEIGHT,
        "clips": clips,
    }
    payload.update(overrides)
    return EditPlan(**payload)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Crop strategy / geometry
# ---------------------------------------------------------------------------


def test_resolve_crop_strategy_auto_wide_source_crops() -> None:
    # 16:9 source (1920x1080) is wider than 9:16 -> centre-crop.
    assert (
        resolve_crop_strategy(CropStrategy.AUTO, 1920, 1080, 1080, 1920)
        == CropStrategy.CENTER
    )


def test_resolve_crop_strategy_auto_narrow_source_pads() -> None:
    # Source narrower than 9:16 (e.g. 500x1000 = 0.5 < 0.5625) -> pad.
    assert (
        resolve_crop_strategy(CropStrategy.AUTO, 500, 1000, 1080, 1920)
        == CropStrategy.PAD
    )


def test_resolve_crop_strategy_explicit_is_honoured() -> None:
    assert (
        resolve_crop_strategy(CropStrategy.PAD, 1920, 1080, 1080, 1920)
        == CropStrategy.PAD
    )
    assert (
        resolve_crop_strategy(CropStrategy.CENTER, 1000, 1000, 1080, 1920)
        == CropStrategy.CENTER
    )


def test_resolve_crop_strategy_unknown_dimensions_default_center() -> None:
    assert (
        resolve_crop_strategy(CropStrategy.AUTO, None, None, 1080, 1920)
        == CropStrategy.CENTER
    )


def test_compute_crop_box_centres_horizontal_window() -> None:
    box = compute_crop_box(1920, 1080, 1080, 1920, CropStrategy.CENTER)
    assert box.height == 1080
    assert box.width == int(round(1080 * (1080 / 1920)))  # 608
    assert box.y == 0
    assert box.x == (1920 - box.width) // 2


def test_compute_crop_box_pad_keeps_full_frame() -> None:
    box = compute_crop_box(1000, 1000, 1080, 1920, CropStrategy.PAD)
    assert box == CropBox(x=0, y=0, width=1000, height=1000)


def test_compute_crop_box_rejects_non_positive_source() -> None:
    with pytest.raises(EditPlanError):
        compute_crop_box(0, 100, 1080, 1920, CropStrategy.CENTER)


# ---------------------------------------------------------------------------
# Plan building
# ---------------------------------------------------------------------------


def test_build_edit_plan_from_candidates() -> None:
    candidates = [_candidate("a", 0.0, 20.0), _candidate("b", 30.0, 55.0)]
    plan = build_edit_plan(
        candidates,
        source_hash="hash-plan",
        media=_media(1920, 1080, 120.0),
    )
    assert plan.width == DEFAULT_WIDTH
    assert plan.height == DEFAULT_HEIGHT
    assert plan.aspect_ratio == "9:16"
    assert len(plan.clips) == 2
    assert plan.clips[0].clip_id == "a"
    assert plan.clips[0].in_point == 0.0
    assert plan.clips[0].out_point == 20.0
    # Wide source -> centre strategy applied to every clip.
    assert plan.clips[0].crop_strategy == CropStrategy.CENTER
    assert plan.clips[0].crop_box is not None
    assert plan.clips[0].caption_file == "clip_01.srt"
    assert plan.clips[1].caption_file == "clip_02.srt"


def test_build_edit_plan_respects_clip_order() -> None:
    candidates = [_candidate("a", 0.0, 20.0), _candidate("b", 30.0, 55.0)]
    plan = build_edit_plan(
        candidates,
        source_hash="hash-plan",
        media=_media(1920, 1080, 120.0),
        clip_order=["b", "a"],
    )
    assert [clip.clip_id for clip in plan.clips] == ["b", "a"]


def test_build_edit_plan_is_json_serialisable() -> None:
    plan = build_edit_plan(
        [_candidate("a", 0.0, 20.0)],
        source_hash="hash-plan",
        media=_media(1920, 1080, 120.0),
    )
    payload = plan.model_dump(mode="json")
    assert payload["schema_version"]
    restored = EditPlan.model_validate(payload)
    assert restored == plan


def test_build_edit_plan_rejects_oversized_clip() -> None:
    # 200s clip exceeds the 180s default max -> validate_plan raises during build.
    with pytest.raises(EditPlanError):
        build_edit_plan(
            [_candidate("a", 0.0, 200.0)],
            source_hash="hash-plan",
            media=_media(1920, 1080, 250.0),
        )


def test_build_edit_plan_clamps_out_point_exceeding_media_duration() -> None:
    # Candidate clip has out_point (166.5s) exceeding media duration (163.2s)
    # build_edit_plan clamps out_point to media_duration without failing
    plan = build_edit_plan(
        [_candidate("cand-1", 130.0, 166.549)],
        source_hash="hash-plan",
        media=_media(1920, 1080, 163.259),
    )
    assert len(plan.clips) == 1
    assert plan.clips[0].out_point <= 163.26
    assert plan.clips[0].in_point == 130.0
    assert plan.clips[0].out_point > plan.clips[0].in_point


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------


def test_validate_plan_accepts_well_formed_plan() -> None:
    plan = _plan([ClipEditInstruction(clip_id="a", in_point=0.0, out_point=20.0)])
    validate_plan(plan, media_duration=120.0)


def test_validate_plan_rejects_empty_clips() -> None:
    with pytest.raises(EditPlanError):
        validate_plan(_plan([]))


def test_validate_plan_rejects_missing_source_hash() -> None:
    plan = _plan(
        [ClipEditInstruction(clip_id="a", in_point=0.0, out_point=10.0)],
        source_hash="",
    )
    with pytest.raises(EditPlanError):
        validate_plan(plan)


def test_validate_plan_rejects_inverted_bounds() -> None:
    plan = _plan([ClipEditInstruction(clip_id="a", in_point=30.0, out_point=10.0)])
    with pytest.raises(EditPlanError):
        validate_plan(plan)


def test_validate_plan_rejects_negative_in_point() -> None:
    plan = _plan([ClipEditInstruction(clip_id="a", in_point=-5.0, out_point=10.0)])
    with pytest.raises(EditPlanError):
        validate_plan(plan)


def test_validate_plan_rejects_out_point_beyond_media() -> None:
    plan = _plan([ClipEditInstruction(clip_id="a", in_point=0.0, out_point=50.0)])
    with pytest.raises(EditPlanError):
        validate_plan(plan, media_duration=30.0)


def test_validate_plan_rejects_clip_below_min_duration() -> None:
    plan = _plan([ClipEditInstruction(clip_id="a", in_point=0.0, out_point=0.4)])
    with pytest.raises(EditPlanError):
        validate_plan(plan, config=PlanConfig(min_duration=1.0))


def test_validate_plan_rejects_clip_above_max_duration() -> None:
    plan = _plan([ClipEditInstruction(clip_id="a", in_point=0.0, out_point=80.0)])
    with pytest.raises(EditPlanError):
        validate_plan(plan, config=PlanConfig(max_duration=60.0))


def test_validate_plan_rejects_duplicate_clip_ids() -> None:
    plan = _plan(
        [
            ClipEditInstruction(clip_id="a", in_point=0.0, out_point=10.0),
            ClipEditInstruction(clip_id="a", in_point=20.0, out_point=30.0),
        ]
    )
    with pytest.raises(EditPlanError):
        validate_plan(plan, media_duration=120.0)


def test_validate_plan_rejects_crop_box_outside_source() -> None:
    plan = _plan(
        [
            ClipEditInstruction(
                clip_id="a",
                in_point=0.0,
                out_point=10.0,
                crop_box=CropBox(x=1500, y=0, width=600, height=1080),
            )
        ]
    )
    with pytest.raises(EditPlanError):
        validate_plan(plan, source_width=1920, source_height=1080)


def test_validate_plan_allows_crop_box_at_source_edge() -> None:
    plan = _plan(
        [
            ClipEditInstruction(
                clip_id="a",
                in_point=0.0,
                out_point=10.0,
                crop_box=CropBox(x=0, y=0, width=1920, height=1080),
            )
        ]
    )
    validate_plan(plan, media_duration=120.0, source_width=1920, source_height=1080)


def test_validate_plan_rejects_non_positive_dimensions() -> None:
    plan = _plan(
        [ClipEditInstruction(clip_id="a", in_point=0.0, out_point=10.0)],
        width=0,
    )
    with pytest.raises(EditPlanError):
        validate_plan(plan)


def test_build_edit_plan_media_none_defaults_to_center() -> None:
    plan = build_edit_plan([_candidate("a", 0.0, 20.0)], source_hash="hash-plan")
    assert plan.clips[0].crop_strategy == CropStrategy.CENTER
    assert plan.clips[0].crop_box is None


def test_edit_plan_record_path_helper(tmp_path: Path) -> None:
    # Sanity: the plan validates against an explicit config with custom bounds.
    config = PlanConfig(min_duration=5.0, max_duration=30.0)
    plan = build_edit_plan(
        [_candidate("a", 1.0, 25.0)],
        source_hash="hash-plan",
        media=_media(1080, 1920, 60.0),
        config=config,
    )
    validate_plan(plan, media_duration=60.0, config=config)
