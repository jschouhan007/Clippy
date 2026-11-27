"""Tests for Face Detection, Smart Tracking, and Adaptive Cropping."""

from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from viralcut.core.schemas import (
    CandidateClip,
    CropBox,
    CropKeyframe,
    CropStrategy,
    MediaInfo,
)
from viralcut.editing.plan import PlanConfig, build_edit_plan
from viralcut.editing.render import (
    RenderConfig,
    build_dynamic_crop_filter,
    build_video_filter,
)
from viralcut.vision.face_tracker import (
    FaceBox,
    detect_faces_in_frame,
    track_face_crop_box,
    track_face_crop_keyframes,
)


def test_face_box_properties():
    box = FaceBox(x=100, y=200, width=80, height=80)
    assert box.center_x == 140.0
    assert box.center_y == 240.0
    assert box.area == 6400


def test_detect_faces_in_synthetic_frame():
    # Synthetic frame with a drawn face pattern
    import cv2

    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    cv2.circle(frame, (450, 400), 120, (180, 210, 240), -1)
    cv2.circle(frame, (400, 370), 15, (50, 50, 50), -1)
    cv2.circle(frame, (500, 370), 15, (50, 50, 50), -1)
    cv2.ellipse(frame, (450, 450), (40, 20), 0, 0, 180, (50, 50, 50), -1)

    faces = detect_faces_in_frame(frame)
    assert len(faces) >= 1
    primary = faces[0]
    # Center X should be near 450
    assert abs(primary.center_x - 450) < 50


def test_track_face_crop_box_fallback_on_missing_file(tmp_path: Path):
    res = track_face_crop_box(
        tmp_path / "nonexistent.mp4",
        in_point=0.0,
        out_point=10.0,
        source_width=1920,
        source_height=1080,
        target_width=1080,
        target_height=1920,
    )

    assert res.face_detected is False
    assert res.crop_box.width == 608
    assert res.crop_box.height == 1080
    assert res.crop_box.x == (1920 - 608) // 2


def test_track_face_crop_box_narrow_source_skips_crop():
    res = track_face_crop_box(
        "dummy.mp4",
        in_point=0.0,
        out_point=5.0,
        source_width=720,
        source_height=1280,
        target_width=1080,
        target_height=1920,
    )
    # 720/1280 (0.5625) <= 1080/1920 (0.5625): full frame kept
    assert res.crop_box.x == 0
    assert res.crop_box.width == 720


def test_build_video_filter_smart_face_custom_crop_box():
    config = RenderConfig(width=1080, height=1920)
    crop_box = CropBox(x=150, y=0, width=608, height=1080)

    vf = build_video_filter(config, CropStrategy.SMART_FACE, crop_box=crop_box)
    assert "crop=608:1080:150:0" in vf
    assert "scale=1080:1920" in vf


def test_build_edit_plan_preserves_crop_strategy():
    candidates = [CandidateClip(id="c1", start=0.0, end=15.0)]
    media = MediaInfo(path="video.mp4", duration=15.0, width=1920, height=1080)
    config = PlanConfig(width=1080, height=1920)

    plan = build_edit_plan(
        candidates,
        source_hash="h1",
        media=media,
        config=config,
        enable_face_tracking=False,
    )

    assert len(plan.clips) == 1
    assert plan.clips[0].crop_box is not None
    assert plan.clips[0].crop_box.width == 608


def test_track_face_crop_keyframes_fallback_on_missing_file(tmp_path: Path):
    kfs = track_face_crop_keyframes(
        tmp_path / "missing.mp4",
        in_point=0.0,
        out_point=10.0,
        source_width=1920,
        source_height=1080,
    )
    assert kfs == []


def test_track_face_crop_keyframes_narrow_source_skips():
    kfs = track_face_crop_keyframes(
        "dummy.mp4",
        in_point=0.0,
        out_point=5.0,
        source_width=720,
        source_height=1280,
    )
    assert kfs == []


def test_build_dynamic_crop_filter_fallback():
    # Empty falls back to centred static crop (crop_width // 2)
    res = build_dynamic_crop_filter([], 608, 1080, 1080, 1920)
    assert "crop=608:1080:304:0" in res

    single = [CropKeyframe(t=0.0, crop_x=200)]
    res2 = build_dynamic_crop_filter(single, 608, 1080, 1080, 1920)
    assert "crop=608:1080:200:0" in res2


def test_build_dynamic_crop_filter_multiple_keyframes():
    kfs = [
        CropKeyframe(t=0.0, crop_x=100),
        CropKeyframe(t=1.0, crop_x=250),
        CropKeyframe(t=2.0, crop_x=400),
    ]
    filt = build_dynamic_crop_filter(kfs, 608, 1080, 1080, 1920)
    assert "crop=608:1080:" in filt
    assert "min(in_w-out_w\\,max(0\\," in filt
    assert "scale=1080:1920" in filt
    assert "setsar=1" in filt


def test_build_video_filter_with_dynamic_crop_keyframes():
    config = RenderConfig(width=1080, height=1920)
    crop_box = CropBox(x=150, y=0, width=608, height=1080)
    kfs = [
        CropKeyframe(t=0.0, crop_x=100),
        CropKeyframe(t=2.0, crop_x=300),
    ]
    vf = build_video_filter(
        config,
        CropStrategy.SMART_FACE,
        crop_box=crop_box,
        crop_keyframes=kfs,
    )
    assert "crop=608:1080:'min(in_w-out_w\\,max(0\\," in vf
    assert "scale=1080:1920" in vf


def test_build_dynamic_crop_filter_instant_cut_on_scene_change():
    # Large movement (dx=500 > 90 cut threshold) or is_cut=True should cut instantly without slow pan
    kfs = [
        CropKeyframe(t=0.0, crop_x=100),
        CropKeyframe(t=1.0, crop_x=600, is_cut=True),
    ]
    filt = build_dynamic_crop_filter(kfs, 608, 1080, 1080, 1920)
    # The segment expression should hold 100 then snap to 600 at t=1.0, without linear ramp
    assert "if(lte(t\\,1.000)\\,100\\,600)" in filt


def test_build_dynamic_crop_filter_fast_responsive_pan():
    # Small movement (dx=40 <= 90) across 1.0s should pan rapidly in <=0.20s rather than taking full 1.0s
    kfs = [
        CropKeyframe(t=0.0, crop_x=200),
        CropKeyframe(t=1.0, crop_x=240, is_cut=False),
    ]
    filt = build_dynamic_crop_filter(kfs, 608, 1080, 1080, 1920)
    # Should transition in 0.20s (t <= 0.200) and then hold 240
    assert "if(lte(t\\,0.200)\\,200+(40*(t-0.000)/0.200)\\,240)" in filt

