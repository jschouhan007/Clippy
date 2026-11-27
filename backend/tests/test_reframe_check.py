"""Tests for the reframe QA checks (:mod:`viralcut.quality.reframe_check`).

Pure, offline tests: they feed synthetic face samples / crop geometry and assert
that empty-frame spans, cut-off faces and excessive motion are flagged (and that
a well-framed crop passes). No FFmpeg process is started here.
"""

from __future__ import annotations

from viralcut.core.schemas import CropBox, CropKeyframe
from viralcut.quality.reframe_check import ReframeCheckConfig, check_reframe
from viralcut.vision.face_tracker import FaceBox

# A typical 16:9 source (1920x1080) cropped to a 9:16 window of width 608.
CROP_WIDTH = 608
CROP_BOX = CropBox(x=656, y=0, width=CROP_WIDTH, height=1080)  # covers x 656..1264
CENTER_FACE = FaceBox(x=860, y=300, width=200, height=300)  # 860..1060, inside crop
OFFSCREEN_FACE = FaceBox(x=200, y=300, width=200, height=300)  # 200..400, left of crop


def _faces(boxes_per_sample: list[list[FaceBox] | None], step: float = 0.5):
    return {
        "samples": [
            (i * step, boxes) for i, boxes in enumerate(boxes_per_sample)
        ]
    }


def _as_samples(pairs: list[tuple[float, list[FaceBox] | None]]) -> list[dict]:
    return [{"t": t, "boxes": boxes or []} for t, boxes in pairs]


def _by_name(checks, name: str):
    return next((check for check in checks if check.name == name), None)


# ---------------------------------------------------------------------------
# Presence / absence
# ---------------------------------------------------------------------------
def test_no_data_returns_no_checks() -> None:
    assert check_reframe() == []
    assert check_reframe(None, None, None) == []


def test_faces_without_crop_only_yield_empty_and_motion_checks() -> None:
    samples = _as_samples([(i * 0.5, [CENTER_FACE]) for i in range(4)])
    checks = check_reframe(faces=samples)
    names = {check.name for check in checks}
    assert names == {"reframe_empty_spans"}


def test_is_deterministic() -> None:
    samples = _as_samples([(i * 0.5, [CENTER_FACE]) for i in range(4)])
    keyframes = [CropKeyframe(t=0.0, crop_x=656), CropKeyframe(t=1.5, crop_x=656)]
    first = check_reframe(faces=samples, crop_path=keyframes, crop_box=CROP_BOX)
    second = check_reframe(faces=samples, crop_path=keyframes, crop_box=CROP_BOX)
    assert first == second


# ---------------------------------------------------------------------------
# Good crop passes
# ---------------------------------------------------------------------------
def test_good_crop_passes_all_checks() -> None:
    samples = _as_samples([(i * 0.5, [CENTER_FACE]) for i in range(6)])
    keyframes = [
        CropKeyframe(t=0.0, crop_x=656, focal_x=960.0, face_detected=True),
        CropKeyframe(t=1.0, crop_x=660, focal_x=964.0, face_detected=True),
        CropKeyframe(t=2.5, crop_x=656, focal_x=960.0, face_detected=True),
    ]
    checks = check_reframe(faces=samples, crop_path=keyframes, crop_box=CROP_BOX)
    names = {check.name for check in checks}
    assert names == {"reframe_empty_spans", "reframe_face_in_frame", "reframe_motion"}
    assert all(check.passed for check in checks)


# ---------------------------------------------------------------------------
# Empty-frame spans
# ---------------------------------------------------------------------------
def test_majority_empty_is_fatal() -> None:
    pairs = [(0.0, [CENTER_FACE])] + [(i * 0.5, None) for i in range(1, 8)]
    checks = check_reframe(faces=_as_samples(pairs), crop_box=CROP_BOX)
    empty = _by_name(checks, "reframe_empty_spans")
    assert empty is not None
    assert empty.passed is False
    assert empty.fatal is True
    assert "empty" in (empty.measured or "")


def test_isolated_empty_span_is_warning() -> None:
    # One empty sample among five, with a tight tolerance -> warning, not fatal.
    pairs = [
        (0.0, [CENTER_FACE]),
        (0.5, [CENTER_FACE]),
        (1.0, None),
        (1.5, [CENTER_FACE]),
        (2.0, [CENTER_FACE]),
    ]
    config = ReframeCheckConfig(empty_span_seconds=0.4, empty_majority_ratio=0.9)
    checks = check_reframe(faces=_as_samples(pairs), crop_box=CROP_BOX, config=config)
    empty = _by_name(checks, "reframe_empty_spans")
    assert empty is not None
    assert empty.passed is False
    assert empty.fatal is False


# ---------------------------------------------------------------------------
# Cut-off faces
# ---------------------------------------------------------------------------
def test_face_fully_outside_crop_is_flagged() -> None:
    samples = _as_samples([(i * 0.5, [OFFSCREEN_FACE]) for i in range(4)])
    checks = check_reframe(faces=samples, crop_box=CROP_BOX)
    face_check = _by_name(checks, "reframe_face_in_frame")
    assert face_check is not None
    assert face_check.passed is False
    assert face_check.fatal is False  # warning by default


def test_face_bisected_by_crop_edge_is_flagged() -> None:
    # 600..800 with crop starting at 656 -> only 144px of 200px visible.
    straddling = FaceBox(x=600, y=300, width=200, height=300)
    samples = _as_samples([(i * 0.5, [straddling]) for i in range(4)])
    checks = check_reframe(faces=samples, crop_box=CROP_BOX)
    assert _by_name(checks, "reframe_face_in_frame").passed is False


def test_cutoff_check_can_be_fatal() -> None:
    samples = _as_samples([(i * 0.5, [OFFSCREEN_FACE]) for i in range(4)])
    config = ReframeCheckConfig(cutoff_is_fatal=True)
    checks = check_reframe(faces=samples, crop_box=CROP_BOX, config=config)
    assert _by_name(checks, "reframe_face_in_frame").fatal is True


# ---------------------------------------------------------------------------
# Excessive motion
# ---------------------------------------------------------------------------
def test_excessive_motion_is_flagged() -> None:
    keyframes = [
        CropKeyframe(t=0.0, crop_x=300, focal_x=604.0, face_detected=True),
        CropKeyframe(t=1.0, crop_x=1500, focal_x=1804.0, face_detected=True),
    ]
    checks = check_reframe(crop_path=keyframes, crop_box=CROP_BOX)
    motion = _by_name(checks, "reframe_motion")
    assert motion is not None
    assert motion.passed is False
    assert motion.fatal is False


def test_motion_check_skips_cuts() -> None:
    keyframes = [
        CropKeyframe(t=0.0, crop_x=300, focal_x=604.0, face_detected=True),
        CropKeyframe(t=1.0, crop_x=1500, focal_x=1804.0, is_cut=True),
    ]
    checks = check_reframe(crop_path=keyframes, crop_box=CROP_BOX)
    # The only large jump is a shot cut, so no motion failure is reported.
    assert _by_name(checks, "reframe_motion") is None


def test_calm_motion_passes() -> None:
    keyframes = [
        CropKeyframe(t=0.0, crop_x=600, focal_x=904.0, face_detected=True),
        CropKeyframe(t=1.0, crop_x=620, focal_x=924.0, face_detected=True),
    ]
    checks = check_reframe(crop_path=keyframes, crop_box=CROP_BOX)
    assert _by_name(checks, "reframe_motion").passed is True


# ---------------------------------------------------------------------------
# Permissive inputs
# ---------------------------------------------------------------------------
def test_accepts_plain_dict_inputs() -> None:
    faces = [
        {"t": 0.0, "boxes": [{"x": 860, "width": 200, "y": 300, "height": 300}]},
        {"t": 0.5, "boxes": [{"x": 860, "width": 200, "y": 300, "height": 300}]},
    ]
    checks = check_reframe(faces=faces, crop_box={"x": 656, "width": 608, "height": 1080})
    names = {check.name for check in checks}
    assert "reframe_empty_spans" in names
    assert "reframe_face_in_frame" in names
    assert _by_name(checks, "reframe_face_in_frame").passed is True
