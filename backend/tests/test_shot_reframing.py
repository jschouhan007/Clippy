"""Comprehensive tests for shot-level whole-head tracking, QP crop planning, cut hygiene,
padded fallback, VFR/rotation handling, and end-to-end FFmpeg rendered visibility checks.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.schemas import CandidateClip, CropKeyframe, CropStrategy, MediaInfo
from viralcut.editing.plan import PlanConfig, build_edit_plan
from viralcut.editing.render import (
    ClipRenderRequest,
    RenderConfig,
    compute_output_paths,
    render_clip,
)
from viralcut.ingest.probe import probe_media
from viralcut.vision.crop_planner import (
    align_down,
    align_up,
    compute_feasible_interval_for_union,
    evaluate_piecewise_crop_at,
    expand_face_to_protected_head,
    plan_shot_crop,
    solve_constrained_camera_path,
    validate_shot_crop_containment,
)
from viralcut.vision.debug_overlay import render_debug_overlay_video
from viralcut.vision.face_tracker import (
    detect_faces_in_frame,
    inspect_clip_framing,
)
from viralcut.vision.tracker import (
    Detection,
    HardCutDetector,
    RealtimeSceneFaceTracker,
    map_box_to_source,
    normalize_frame_orientation,
)


# ---------------------------------------------------------------------------
# Helpers for synthetic test media
# ---------------------------------------------------------------------------
def _draw_face(canvas: np.ndarray, cx: int, cy: int, radius: int = 58) -> None:
    """Draw a clear high-contrast face reliably detected by OpenCV cascades."""
    cv2.circle(canvas, (cx, cy), radius, (190, 215, 240), -1)
    eye_dx = max(8, int(radius * 0.35))
    eye_dy = max(6, int(radius * 0.25))
    eye_r = max(4, int(radius * 0.13))
    cv2.circle(canvas, (cx - eye_dx, cy - eye_dy), eye_r, (35, 35, 35), -1)
    cv2.circle(canvas, (cx + eye_dx, cy - eye_dy), eye_r, (35, 35, 35), -1)
    cv2.ellipse(
        canvas,
        (cx, cy + int(radius * 0.35)),
        (max(8, int(radius * 0.33)), max(5, int(radius * 0.16))),
        0,
        0,
        180,
        (45, 45, 45),
        -1,
    )


def _draw_textured_bg(width: int, height: int, tint: tuple[int, int, int] = (24, 34, 48)) -> np.ndarray:
    """Build textured background so histogram / structural cuts differ clearly across scenes."""
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:] = tint
    for gx in range(0, width, 80):
        cv2.line(img, (gx, 0), (gx, height), (tint[0] + 15, tint[1] + 18, tint[2] + 20), 1)
    for gy in range(0, height, 80):
        cv2.line(img, (0, gy), (width, gy), (tint[0] + 15, tint[1] + 18, tint[2] + 20), 1)
    return img


def _write_mp4_with_audio(
    frames: list[np.ndarray],
    out_path: Path,
    *,
    fps: float = 15.0,
    audio_freq: float | None = 440.0,
) -> Path:
    """Write BGR frames to H.264 MP4 with optional sine audio (silent if audio_freq=None)."""
    h, w = frames[0].shape[:2]
    avi = out_path.with_suffix(".avi")
    writer = cv2.VideoWriter(str(avi), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    for fr in frames:
        writer.write(fr)
    writer.release()

    dur = len(frames) / fps
    if audio_freq is not None:
        run_ffmpeg([
            "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(avi),
            "-f", "lavfi", "-i", f"sine=frequency={audio_freq}:duration={dur:.3f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-shortest", str(out_path),
        ])
    else:
        run_ffmpeg([
            "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(avi),
            "-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate=16000:d={dur:.3f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-shortest", str(out_path),
        ])
    avi.unlink(missing_ok=True)
    return out_path


# ---------------------------------------------------------------------------
# 1. Pure Unit & Geometry Tests (No FFmpeg required)
# ---------------------------------------------------------------------------
def test_protected_head_expansion_margins_and_clipped_edge_logging() -> None:
    # Interior face: +20% left/right, +30% top, +20% bottom
    pb = expand_face_to_protected_head(200, 200, 100, 100, 1280, 720, kind="face", track_id=1)
    assert pb.x == 180
    assert pb.width == 140  # 100 + 20 + 20
    assert pb.y == 170
    assert pb.height == 150  # 100 + 30 + 20
    assert pb.partially_clipped is False

    # Already touching left & top source edges -> clamped safely & flagged
    pb_edge = expand_face_to_protected_head(0, 0, 100, 100, 1280, 720, kind="face", track_id=2)
    assert pb_edge.x == 0
    assert pb_edge.y == 0
    assert pb_edge.partially_clipped is True
    assert "left" in pb_edge.clipped_edges
    assert "top" in pb_edge.clipped_edges


def test_coordinate_mapping_undo_resize_letterbox_and_rotation() -> None:
    # Suppose 1920x1080 source resized + letterboxed into 640x480 with 60px top/bottom bars (640x360 content)
    sx, sy, sw, sh = map_box_to_source(
        320, 180, 64, 36,
        det_width=640, det_height=480,
        source_width=1920, source_height=1080,
        pad_left=0.0, pad_top=60.0,
        content_width=640.0, content_height=360.0,
    )
    assert sx == 960
    assert sy == 360
    assert sw == 192
    assert sh == 108

    # Rotation mismatch: un-rotated landscape (1280x720) vs vertical display (720x1280, rot=90)
    raw = np.zeros((720, 1280, 3), dtype=np.uint8)
    oriented = normalize_frame_orientation(raw, source_width=720, source_height=1280, rotation=90)
    assert oriented.shape[:2] == (1280, 720)


def test_feasible_interval_rounding_and_infeasible_detection() -> None:
    # Union width = 200 -> easily fits inside 608px vertical crop
    bounds = compute_feasible_interval_for_union((501, 101, 701, 301), 1920, 1080, 608, 1080, align=2)
    assert bounds is not None
    x_min, x_max, y_min, y_max = bounds
    assert x_min % 2 == 0 and x_max % 2 == 0
    assert x_min <= 501 and x_min + 608 >= 701
    assert x_max <= 501 and x_max + 608 >= 701

    # Wide group spanning 800px (> 608px crop) -> infeasible -> None
    assert compute_feasible_interval_for_union((100, 100, 900, 300), 1920, 1080, 608, 1080, align=2) is None


def test_qp_solver_stationary_hold_when_common_interval_exists() -> None:
    # Person moves slightly in center; one fixed crop around 656 keeps all frames contained
    times = [0.0, 0.25, 0.5, 0.75, 1.0]
    prefs = [650.0, 658.0, 662.0, 654.0, 656.0]
    lb = [520, 526, 530, 524, 522]
    ub = [780, 788, 790, 784, 782]
    sol, is_stat = solve_constrained_camera_path(times, prefs, lb, ub, [1.0] * 5, align=2)
    assert is_stat is True
    assert len(set(sol.tolist())) == 1
    assert 530 <= int(sol[0]) <= 780


def test_qp_solver_smooth_trajectory_and_hard_containment() -> None:
    times = [i * 0.25 for i in range(12)]
    # Target glides smoothly from x=100 to x=1100
    prefs = [100.0 + i * 90.0 for i in range(12)]
    lb = [max(0, int(p - 120)) for p in prefs]
    ub = [min(1312, int(p + 120)) for p in prefs]
    sol, is_stat = solve_constrained_camera_path(times, prefs, lb, ub, [1.0] * 12, speed_weight=15.0, accel_weight=4.0, align=2)
    assert is_stat is False
    for i in range(12):
        assert lb[i] <= int(sol[i]) <= ub[i]
        assert int(sol[i]) % 2 == 0


def test_post_rounding_validation_catches_missed_head() -> None:
    kfs = [CropKeyframe(t=0.0, crop_x=600), CropKeyframe(t=1.0, crop_x=600)]
    ok, reason, fails = validate_shot_crop_containment(
        kfs,
        [0.0, 1.0],
        [(100, 100, 300, 300), (650, 100, 850, 300)],
        1920, 1080, 608, 1080, align=2,
    )
    assert ok is False
    assert reason is not None
    assert fails == [0]


def test_realtime_tracker_cut_reset_stale_callback_and_flash_pan() -> None:
    rt = RealtimeSceneFaceTracker(max_stale_s=0.5)
    scene_a = _draw_textured_bg(320, 180, (20, 40, 80))
    _draw_face(scene_a, 90, 90, radius=32)

    # Frame 0 in Scene 0
    dec0, job0 = rt.submit_frame(scene_a, frame_id=0, timestamp_s=0.0)
    assert not dec0.is_cut and dec0.scene_id == 0
    assert job0 is not None
    ok0, _ = rt.apply_result(
        job_scene_id=0, job_frame_id=0, job_timestamp_s=0.0, job_enqueue_wall=job0[4],
        detections=[Detection(x=60, y=60, width=64, height=64, confidence=0.95)],
    )
    assert ok0 is True
    assert len(rt.current_overlay().boxes) == 1

    # Flash frame (+95 luminance spike on SAME scene) -> MUST NOT trigger cut!
    flash = np.clip(scene_a.astype(np.int16) + 95, 0, 255).astype(np.uint8)
    dec_flash, job_flash = rt.submit_frame(flash, frame_id=1, timestamp_s=0.03)
    assert dec_flash.is_cut is False
    assert dec_flash.scene_id == 0
    if job_flash:
        rt.apply_result(job_scene_id=0, job_frame_id=1, job_timestamp_s=0.03, job_enqueue_wall=job_flash[4], detections=[])

    # Fast pan of same scene by 18px -> MUST NOT false-trigger cut!
    pan = np.roll(scene_a, 18, axis=1)
    dec_pan, job_pan = rt.submit_frame(pan, frame_id=2, timestamp_s=0.06)
    assert dec_pan.is_cut is False
    if job_pan:
        rt.apply_result(job_scene_id=0, job_frame_id=2, job_timestamp_s=0.06, job_enqueue_wall=job_pan[4], detections=[])

    # Now queue a slow async job on Scene 0 while busy, then HARD CUT to Scene 1!
    _, slow_job0 = rt.submit_frame(scene_a, frame_id=3, timestamp_s=0.10)
    _, _ = rt.submit_frame(scene_a, frame_id=4, timestamp_s=0.13)  # occupies single pending slot
    _, _ = rt.submit_frame(scene_a, frame_id=5, timestamp_s=0.16)  # overwrites pending -> drops frame 4

    scene_b = _draw_textured_bg(320, 180, (170, 80, 30))
    cv2.rectangle(scene_b, (20, 20), (300, 160), (220, 200, 120), 6)
    dec_cut, _ = rt.submit_frame(scene_b, frame_id=6, timestamp_s=0.35)
    assert dec_cut.is_cut is True
    assert dec_cut.scene_id == 1
    # Overlay MUST immediately clear on cut before new inference finishes!
    assert rt.current_overlay().boxes == []
    assert rt.current_overlay().cleared_on_cut is True

    # Late callback from Scene 0 arrives AFTER cut -> MUST be rejected!
    assert slow_job0 is not None
    accepted, _ = rt.apply_result(
        job_scene_id=0, job_frame_id=3, job_timestamp_s=0.10, job_enqueue_wall=slow_job0[4],
        detections=[Detection(x=60, y=60, width=64, height=64)],
    )
    assert accepted is False
    assert rt.current_overlay().boxes == []
    m = rt.metrics()
    assert m["dropped_frames"] >= 1
    assert m["rejected_stale_callbacks"] >= 1


# ---------------------------------------------------------------------------
# 2. Real End-to-End Video Pipeline & Export Tests (require static-ffmpeg)
# ---------------------------------------------------------------------------
def _assert_face_visible_in_exported_clip(mp4_path: Path, expected_w: int, expected_h: int) -> None:
    """Decode sampled frames from rendered MP4 and confirm rendered dimensions & visible face."""
    media = probe_media(mp4_path)
    assert media.width == expected_w
    assert media.height == expected_h
    assert media.duration > 0.5

    cap = cv2.VideoCapture(str(mp4_path))
    assert cap.isOpened()
    found_face_frames = 0
    checked = 0
    while checked < 8:
        ret, fr = cap.read()
        if not ret or fr is None:
            break
        checked += 1
        assert fr.shape[1] == expected_w and fr.shape[0] == expected_h
        faces = detect_faces_in_frame(fr)
        if faces:
            f = faces[0]
            # Verify entire face (not sliced at left/right edge!)
            if f.x >= 0 and (f.x + f.width) <= expected_w:
                found_face_frames += 1
        # Advance ~5 frames
        for _ in range(4):
            cap.grab()
    cap.release()
    assert found_face_frames >= 1, f"Expected full visible face in exported {mp4_path.name}"


def test_e2e_stationary_speaker_stays_still_and_contained(tmp_path: Path) -> None:
    src = tmp_path / "stationary.mp4"
    frames: list[np.ndarray] = []
    for i in range(36):
        fr = _draw_textured_bg(1280, 720, (25, 35, 55))
        jitter = (i % 3) - 1
        _draw_face(fr, 340 + jitter * 3, 280, radius=62)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=12.0, audio_freq=320.0)

    insp = inspect_clip_framing(
        src, in_point=0.0, out_point=3.0, source_width=1280, source_height=720,
        target_width=1080, target_height=1920, sample_rate_fps=4.0,
    )
    assert insp.shots and insp.shots[0].layout == "crop"
    assert insp.shots[0].is_stationary is True
    assert insp.shots[0].validation_passed is True
    for obs in insp.observations:
        if obs.protected_union and obs.actual_crop_box:
            l, t, r, b = obs.protected_union
            cb = obs.actual_crop_box
            assert cb.x <= l and cb.x + cb.width >= r
            assert cb.y <= t and cb.y + cb.height >= b

    out_mp4, _ = compute_output_paths(tmp_path / "exp", "p1", 0, "stat")
    plan = build_edit_plan(
        [CandidateClip(id="stat", start=0.0, end=3.0)],
        source_hash="h_stat",
        source_path=src,
        media=MediaInfo(path=str(src), duration=3.0, width=1280, height=720, has_audio=True),
        config=PlanConfig(width=1080, height=1920),
    )
    render_clip(
        ClipRenderRequest(
            clip_id="stat", index=0, source_path=src, in_point=0.0, out_point=3.0,
            crop_strategy=plan.clips[0].crop_strategy, crop_box=plan.clips[0].crop_box,
            crop_keyframes=plan.clips[0].crop_keyframes, output_path=out_mp4,
            shot_plans=plan.clips[0].shot_plans,
        ),
        config=RenderConfig(width=1080, height=1920, thumbnail=False, burn_captions=False),
    )
    _assert_face_visible_in_exported_clip(out_mp4, 1080, 1920)


def test_e2e_fast_moving_speaker_containment_and_export(tmp_path: Path) -> None:
    src = tmp_path / "moving.mp4"
    frames: list[np.ndarray] = []
    n = 36
    for i in range(n):
        fr = _draw_textured_bg(1280, 720, (30, 45, 50))
        cx = int(260 + (i / (n - 1)) * 740)
        _draw_face(fr, cx, 300, radius=60)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=12.0, audio_freq=400.0)

    insp = inspect_clip_framing(
        src, in_point=0.0, out_point=3.0, source_width=1280, source_height=720,
        target_width=1080, target_height=1920, sample_rate_fps=4.0,
    )
    assert insp.shots and insp.shots[0].layout == "crop"
    assert insp.shots[0].is_stationary is False
    assert insp.shots[0].validation_passed is True
    for obs in insp.observations:
        if obs.protected_union and obs.actual_crop_box:
            l, t, r, b = obs.protected_union
            cb = obs.actual_crop_box
            assert cb.x <= l and cb.x + cb.width >= r

    out_mp4, _ = compute_output_paths(tmp_path / "exp", "p2", 0, "mov")
    plan = build_edit_plan(
        [CandidateClip(id="mov", start=0.0, end=3.0)],
        source_hash="h_mov",
        source_path=src,
        media=MediaInfo(path=str(src), duration=3.0, width=1280, height=720, has_audio=True),
        config=PlanConfig(width=1080, height=1920),
    )
    render_clip(
        ClipRenderRequest(
            clip_id="mov", index=0, source_path=src, in_point=0.0, out_point=3.0,
            crop_strategy=plan.clips[0].crop_strategy, crop_box=plan.clips[0].crop_box,
            crop_keyframes=plan.clips[0].crop_keyframes, output_path=out_mp4,
            shot_plans=plan.clips[0].shot_plans,
        ),
        config=RenderConfig(width=1080, height=1920, thumbnail=False, burn_captions=False),
    )
    _assert_face_visible_in_exported_clip(out_mp4, 1080, 1920)


def test_e2e_short_detection_dropout_interpolated(tmp_path: Path) -> None:
    src = tmp_path / "dropout.mp4"
    frames: list[np.ndarray] = []
    # 30 frames at 15fps = 2.0s; frames 13-15 (0.20s <= 0.30s) have face occluded
    for i in range(30):
        fr = _draw_textured_bg(1280, 720, (35, 35, 60))
        if not (13 <= i <= 15):
            _draw_face(fr, 400 + i * 4, 300, radius=60)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=15.0, audio_freq=350.0)

    insp = inspect_clip_framing(
        src, in_point=0.0, out_point=2.0, source_width=1280, source_height=720,
        target_width=1080, target_height=1920, sample_rate_fps=5.0,
    )
    assert insp.shots and insp.shots[0].layout == "crop"
    # Track should stay persistent across short dropout via interpolation or keep tight containment
    assert insp.shots[0].validation_passed is True
    assert insp.tracking_mode in ("face", "active_speaker")


def test_e2e_silent_group_two_people_that_fit_vs_wide_group_padded(tmp_path: Path) -> None:
    # A) Close silent group (faces 180px apart -> fits inside 404px vertical crop of 1280x720)
    src_fit = tmp_path / "silent_fit.mp4"
    frames_fit: list[np.ndarray] = []
    for _ in range(24):
        fr = _draw_textured_bg(1280, 720, (30, 50, 45))
        _draw_face(fr, 540, 300, radius=52)
        _draw_face(fr, 740, 300, radius=52)
        frames_fit.append(fr)
    _write_mp4_with_audio(frames_fit, src_fit, fps=12.0, audio_freq=None)

    insp_fit = inspect_clip_framing(
        src_fit, in_point=0.0, out_point=2.0, source_width=1280, source_height=720,
        target_width=1080, target_height=1920, sample_rate_fps=4.0,
    )
    assert insp_fit.shots and insp_fit.shots[0].layout == "crop"
    # Verify BOTH participants sit inside actual crop!
    checked_two = False
    for obs in insp_fit.observations:
        if len(obs.boxes) >= 2 and obs.actual_crop_box:
            checked_two = True
            cb = obs.actual_crop_box
            assert obs.protected_union is not None
            assert cb.x <= obs.protected_union[0] and cb.x + cb.width >= obs.protected_union[2]
    assert checked_two

    # B) Wide silent group (faces at x=220 and x=1060 -> span 940px > 404px crop -> PADDED FALLBACK!)
    src_wide = tmp_path / "wide_group.mp4"
    frames_wide: list[np.ndarray] = []
    for _ in range(24):
        fr = _draw_textured_bg(1280, 720, (45, 35, 65))
        _draw_face(fr, 220, 310, radius=58)
        _draw_face(fr, 1060, 310, radius=58)
        frames_wide.append(fr)
    _write_mp4_with_audio(frames_wide, src_wide, fps=12.0, audio_freq=None)

    insp_wide = inspect_clip_framing(
        src_wide, in_point=0.0, out_point=2.0, source_width=1280, source_height=720,
        target_width=1080, target_height=1920, sample_rate_fps=4.0,
    )
    assert insp_wide.shots and insp_wide.shots[0].layout == "padded"
    assert insp_wide.shots[0].tracking_mode == "padded_infeasible"

    plan_wide = build_edit_plan(
        [CandidateClip(id="wide", start=0.0, end=2.0)],
        source_hash="h_wide",
        source_path=src_wide,
        media=MediaInfo(path=str(src_wide), duration=2.0, width=1280, height=720, has_audio=True),
        config=PlanConfig(width=1080, height=1920),
    )
    assert plan_wide.clips[0].crop_strategy == CropStrategy.PAD
    assert plan_wide.clips[0].framing_mode == "blurred_fit"

    out_wide, _ = compute_output_paths(tmp_path / "exp", "p_wide", 0, "wide")
    render_clip(
        ClipRenderRequest(
            clip_id="wide", index=0, source_path=src_wide, in_point=0.0, out_point=2.0,
            crop_strategy=plan_wide.clips[0].crop_strategy,
            crop_box=plan_wide.clips[0].crop_box,
            output_path=out_wide,
            framing_mode=plan_wide.clips[0].framing_mode,
        ),
        config=RenderConfig(width=1080, height=1920, thumbnail=False, burn_captions=False),
    )
    _assert_face_visible_in_exported_clip(out_wide, 1080, 1920)

    # Now verify explicit "cropped" choice on the SAME wide group keeps 9:16 crop (no padded fallback)
    plan_cropped = build_edit_plan(
        [CandidateClip(id="wide_cropped", start=0.0, end=2.0)],
        source_hash="h_wide_crop",
        source_path=src_wide,
        media=MediaInfo(path=str(src_wide), duration=2.0, width=1280, height=720, has_audio=True),
        config=PlanConfig(width=1080, height=1920, default_framing_mode="cropped"),
    )
    instr_c = plan_cropped.clips[0]
    assert instr_c.framing_mode == "single_speaker"
    assert instr_c.crop_strategy != CropStrategy.PAD
    assert instr_c.crop_box is not None and instr_c.crop_box.width < 1280
    assert instr_c.shot_plans and all(s.layout == "crop" for s in instr_c.shot_plans)


def test_e2e_hard_cut_opposite_sides_and_debug_overlay(tmp_path: Path) -> None:
    src = tmp_path / "hardcut.mp4"
    frames: list[np.ndarray] = []
    # Shot 0 (0..1.5s): face on far LEFT (x=220), cool dark blue textured bg
    for _ in range(18):
        fr = _draw_textured_bg(1280, 720, (90, 35, 25))
        _draw_face(fr, 220, 300, radius=60)
        frames.append(fr)
    # Shot 1 (1.5..3.0s): totally different bright warm scene, face on far RIGHT (x=1040)
    for _ in range(18):
        fr = _draw_textured_bg(1280, 720, (55, 130, 175))
        cv2.rectangle(fr, (50, 50), (1230, 670), (200, 180, 140), 4)
        _draw_face(fr, 1040, 300, radius=60)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=12.0, audio_freq=440.0)

    insp = inspect_clip_framing(
        src, in_point=0.0, out_point=3.0, source_width=1280, source_height=720,
        target_width=1080, target_height=1920, sample_rate_fps=4.0,
    )
    assert len(insp.shots) >= 2
    assert insp.shots[0].layout == "crop"
    assert insp.shots[-1].layout == "crop"
    # Crop in Shot 0 stays left; Shot 1 snaps cleanly to right
    assert insp.shots[0].crop_box.x < 300
    assert insp.shots[-1].crop_box.x > 700
    assert any(kf.is_cut for kf in insp.keyframes)

    # Render actual clip + check audio sync & dimensions
    out_mp4, _ = compute_output_paths(tmp_path / "exp", "p_cut", 0, "cut1")
    plan = build_edit_plan(
        [CandidateClip(id="cut1", start=0.0, end=3.0)],
        source_hash="h_cut",
        source_path=src,
        media=MediaInfo(path=str(src), duration=3.0, width=1280, height=720, has_audio=True),
        config=PlanConfig(width=1080, height=1920),
    )
    render_clip(
        ClipRenderRequest(
            clip_id="cut1", index=0, source_path=src, in_point=0.0, out_point=3.0,
            crop_strategy=plan.clips[0].crop_strategy,
            crop_box=plan.clips[0].crop_box,
            crop_keyframes=plan.clips[0].crop_keyframes,
            output_path=out_mp4,
            shot_plans=plan.clips[0].shot_plans,
        ),
        config=RenderConfig(width=1080, height=1920, thumbnail=False, burn_captions=False),
    )
    m = probe_media(out_mp4)
    assert (m.width, m.height) == (1080, 1920)
    assert m.has_audio is True
    assert abs(m.duration - 3.0) < 0.35

    # Generate debug overlay video and validate
    dbg_mp4 = tmp_path / "debug_overlay.mp4"
    render_debug_overlay_video(src, insp, dbg_mp4, in_point=0.0, out_point=3.0)
    assert dbg_mp4.is_file()
    dm = probe_media(dbg_mp4)
    assert (dm.width, dm.height) == (1280, 720)


def test_e2e_vfr_and_mixed_shot_export(tmp_path: Path) -> None:
    # Build two segments at different frame rates and concatenate via ffmpeg to simulate VFR stream,
    # where Shot 0 is single speaker and Shot 1 is a wide group forcing shot_mixed layout!
    seg0 = tmp_path / "seg0.mp4"
    seg1 = tmp_path / "seg1.mp4"
    vfr_src = tmp_path / "vfr_mixed.mp4"

    f0 = []
    for _ in range(20):  # ~2.0s at 10fps
        fr = _draw_textured_bg(1280, 720, (20, 40, 60))
        _draw_face(fr, 250, 300, radius=58)
        f0.append(fr)
    _write_mp4_with_audio(f0, seg0, fps=10.0, audio_freq=300.0)

    f1 = []
    for _ in range(40):  # ~2.0s at 20fps
        fr = _draw_textured_bg(1280, 720, (130, 80, 45))
        _draw_face(fr, 200, 300, radius=55)
        _draw_face(fr, 1080, 300, radius=55)
        f1.append(fr)
    _write_mp4_with_audio(f1, seg1, fps=20.0, audio_freq=500.0)

    run_ffmpeg([
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(seg0), "-i", str(seg1),
        "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
        "-map", "[v]", "-map", "[a]",
        "-vsync", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-c:a", "aac",
        str(vfr_src),
    ])

    media = probe_media(vfr_src)
    plan = build_edit_plan(
        [CandidateClip(id="mix", start=0.0, end=min(4.0, media.duration))],
        source_hash="h_mix",
        source_path=vfr_src,
        media=media,
        config=PlanConfig(width=1080, height=1920),
    )
    instr = plan.clips[0]
    assert instr.shot_plans and len(instr.shot_plans) >= 2
    layouts = {s.layout for s in instr.shot_plans}
    assert "crop" in layouts and "padded" in layouts
    assert instr.framing_mode == "shot_mixed"

    out_mix, _ = compute_output_paths(tmp_path / "exp", "p_mix", 0, "mix")
    render_clip(
        ClipRenderRequest(
            clip_id="mix", index=0, source_path=vfr_src,
            in_point=instr.in_point, out_point=instr.out_point,
            crop_strategy=instr.crop_strategy, crop_box=instr.crop_box,
            crop_keyframes=instr.crop_keyframes, output_path=out_mix,
            framing_mode=instr.framing_mode, shot_plans=instr.shot_plans,
        ),
        config=RenderConfig(width=1080, height=1920, thumbnail=False, burn_captions=False),
    )
    m_out = probe_media(out_mix)
    assert (m_out.width, m_out.height) == (1080, 1920)
    assert m_out.has_audio is True
    assert abs(m_out.duration - (instr.out_point - instr.in_point)) < 0.45


def test_e2e_rotated_footage_display_coordinates(tmp_path: Path) -> None:
    """Verify display-matrix rotation metadata maps decoded coords to renderer space."""
    raw_mp4 = tmp_path / "raw_rot.mp4"
    rot_mp4 = tmp_path / "rotated.mp4"
    # Coded 720x1280 rotated 90deg -> effective display 1280x720
    fr = _draw_textured_bg(720, 1280, (28, 42, 62))
    # Rotate a drawn face 90deg CCW in coded pixels so after 90deg CW autorotate it appears upright!
    disp_fr = _draw_textured_bg(1280, 720, (28, 42, 62))
    _draw_face(disp_fr, 280, 320, radius=60)
    coded_fr = cv2.rotate(disp_fr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    assert coded_fr.shape[:2] == (1280, 720)
    _write_mp4_with_audio([coded_fr] * 18, raw_mp4, fps=12.0, audio_freq=380.0)

    run_ffmpeg([
        "-hide_banner", "-loglevel", "error", "-y",
        "-display_rotation:v:0", "90",
        "-i", str(raw_mp4),
        "-c", "copy", str(rot_mp4),
    ])

    media = probe_media(rot_mp4)
    # Build 9:16 edit plan; build_edit_plan must handle display dimensions cleanly without crashing or slicing!
    plan = build_edit_plan(
        [CandidateClip(id="rot", start=0.0, end=min(1.5, media.duration))],
        source_hash="h_rot",
        source_path=rot_mp4,
        media=media,
        config=PlanConfig(width=1080, height=1920),
    )
    instr = plan.clips[0]
    out_rot, _ = compute_output_paths(tmp_path / "exp", "p_rot", 0, "rot")
    render_clip(
        ClipRenderRequest(
            clip_id="rot", index=0, source_path=rot_mp4,
            in_point=instr.in_point, out_point=instr.out_point,
            crop_strategy=instr.crop_strategy, crop_box=instr.crop_box,
            crop_keyframes=instr.crop_keyframes, output_path=out_rot,
            framing_mode=instr.framing_mode, shot_plans=instr.shot_plans,
        ),
        config=RenderConfig(width=1080, height=1920, thumbnail=False, burn_captions=False),
    )
    out_m = probe_media(out_rot)
    assert (out_m.width, out_m.height) == (1080, 1920)
    assert out_m.has_audio is True


def test_speaker_switch_within_shot_snaps_cleanly() -> None:
    """When two speakers are far apart across a switch inside one shot, camera snaps with is_cut=True."""
    times = [0.0, 0.25, 0.5, 0.75, 1.0, 1.25]
    unions = [
        (160, 180, 340, 420),   # Left speaker
        (164, 180, 344, 420),
        (168, 180, 348, 420),
        (1340, 180, 1520, 420),  # Right speaker takes over
        (1344, 180, 1524, 420),
        (1348, 180, 1528, 420),
    ]
    prefs = [((u[0] + u[2]) / 2.0, (u[1] + u[3]) / 2.0) for u in unions]
    sol = plan_shot_crop(
        shot_id=0,
        scene_id=0,
        start_t=0.0,
        end_t=1.25,
        sample_times=times,
        protected_unions=unions,
        preferred_centers=prefs,
        source_width=1920,
        source_height=1080,
        crop_width=608,
        crop_height=1080,
        allow_padded_fallback=False,
        internal_cut_indices=[3],
    )
    assert sol.layout == "crop"
    assert sol.validation_passed is True
    assert any(kf.is_cut for kf in sol.keyframes)
    # Left segment frames stay near left speaker, right segment stays near right speaker (zero lag across middle)
    x_at_05, _ = evaluate_piecewise_crop_at(sol.keyframes, 0.50, 1920, 1080, 608, 1080)
    x_at_075, _ = evaluate_piecewise_crop_at(sol.keyframes, 0.75, 1920, 1080, 608, 1080)
    assert x_at_05 <= 168 and x_at_05 + 608 >= 348
    assert x_at_075 <= 1340 and x_at_075 + 608 >= 1520


def test_build_dynamic_crop_filter_smooth_glide_without_midpan_freeze() -> None:
    """RDP-simplified dense trajectories glide smoothly over dt <= 1.50s without halting mid-motion."""
    from viralcut.editing.render import build_dynamic_crop_filter

    kfs = [
        CropKeyframe(t=0.0, crop_x=100),
        CropKeyframe(t=0.9, crop_x=220),
        CropKeyframe(t=1.8, crop_x=340),
    ]
    filt = build_dynamic_crop_filter(kfs, 608, 1080, 1080, 1920)
    # Dense 3+ keyframe path spanning 0.90s interpolates across full 0.900s (not frozen at 0.200s!)
    assert "/0.900" in filt


def test_build_dynamic_crop_filter_many_keyframes_passes_ffmpeg(tmp_path: Path) -> None:
    """140+ keyframes use a balanced O(log N) if-tree so FFmpeg never overflows eval nesting depth."""
    from viralcut.editing.render import build_dynamic_crop_filter

    # Alternating non-collinear trajectory so _simplify_keyframes retains all 140 points
    kfs = [
        CropKeyframe(
            t=round(i * 0.25, 3),
            crop_x=300 + ((i * 37) % 400),
            crop_y=0,
            is_cut=(i % 15 == 0 and i > 0),
        )
        for i in range(145)
    ]
    filt = build_dynamic_crop_filter(kfs, 452, 804, 1080, 1920, max_keyframes=140)
    out_mp4 = tmp_path / "dense_tree.mp4"
    run_ffmpeg([
        "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=blue:s=1920x804:d=0.4:r=25",
        "-vf", filt,
        "-frames:v", "6",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ])
    m = probe_media(out_mp4)
    assert (m.width, m.height) == (1080, 1920)


def test_deadzone_and_outlier_rejection_eliminates_camera_shake() -> None:
    """Sub-deadband box jitter and 1-frame outlier spikes must not shake the solved camera path."""
    n = 30
    times = [i * 0.20 for i in range(n)]
    # Gentle shift from 400 -> 660 so common interval doesn't hold, plus +-20px frame jitter & 1 outlier spike
    prefs = [400.0 + (i / (n - 1)) * 260.0 + ((i % 2) * 40.0 - 20.0) for i in range(n)]
    prefs[15] += 180.0
    lb = [max(0, int(p - 110)) for p in prefs]
    ub = [min(1312, int(p + 110)) for p in prefs]

    sol, is_stat = solve_constrained_camera_path(times, prefs, lb, ub, [1.0] * n, align=2)
    assert is_stat is False
    for i in range(n):
        assert lb[i] <= int(sol[i]) <= ub[i]
        assert int(sol[i]) % 2 == 0

    diffs = np.diff(sol.astype(np.float64))
    # Monotonic gentle drift without back-and-forth micro-shake (no sign reversals)
    signs = [int(np.sign(d)) for d in diffs if abs(d) > 2]
    reversals = sum(1 for a, b in zip(signs[:-1], signs[1:]) if a * b < 0)
    assert reversals == 0
    # Outlier at index 15 must not cause a velocity spike
    assert abs(float(sol[15] - sol[14])) <= 36.0


def test_cropped_wide_group_centers_on_group_of_faces(tmp_path: Path) -> None:
    """When allow_padded_fallback=False ('cropped') on a silent/simultaneous group, center on the group."""
    src = tmp_path / "group_cropped.mp4"
    frames: list[np.ndarray] = []
    # Two faces symmetrically on left (x=280) and right-center (x=880) -> group center is x=580
    for _ in range(18):
        fr = _draw_textured_bg(1280, 720, (35, 45, 65))
        _draw_face(fr, 280, 300, radius=55)
        _draw_face(fr, 880, 300, radius=55)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=12.0, audio_freq=None)

    from viralcut.vision.face_tracker import CropOverride

    insp = inspect_clip_framing(
        src,
        in_point=0.0,
        out_point=1.5,
        source_width=1280,
        source_height=720,
        target_width=1080,
        target_height=1920,
        sample_rate_fps=4.0,
        override=CropOverride(framing_mode="cropped"),
    )
    assert insp.shots and insp.shots[0].layout == "crop"
    # Crop center (x + width/2) should sit near the midpoint ~580 rather than snapping solely to 280 or 880
    cb = insp.crop_box
    crop_cx = cb.x + cb.width / 2.0
    assert 430.0 <= crop_cx <= 730.0, f"Expected group-centered crop around 580, got {crop_cx}"


def test_no_faces_best_visuals_saliency_tracks_visual_subject(tmp_path: Path) -> None:
    """When no faces exist, framing locks onto high-detail visual saliency instead of blind center."""
    src = tmp_path / "best_visuals.mp4"
    frames: list[np.ndarray] = []
    # Plain dark-ish background with a bright high-detail colorful object exclusively on the right side (x ~ 960..1180)
    for _ in range(18):
        fr = np.full((720, 1280, 3), 20, dtype=np.uint8)
        cv2.rectangle(fr, (930, 180), (1200, 520), (40, 210, 250), -1)
        for step in range(950, 1190, 22):
            cv2.line(fr, (step, 195), (step, 505), (255, 60, 120), 4)
        cv2.circle(fr, (1065, 350), 75, (250, 250, 255), 5)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=12.0, audio_freq=400.0)

    insp = inspect_clip_framing(
        src,
        in_point=0.0,
        out_point=1.5,
        source_width=1280,
        source_height=720,
        target_width=1080,
        target_height=1920,
        sample_rate_fps=4.0,
    )
    assert insp.tracking_mode in ("visual_saliency", "motion")
    assert insp.shots and insp.shots[0].layout == "crop"
    crop_cx = insp.crop_box.x + insp.crop_box.width / 2.0
    assert crop_cx > 760.0, f"Expected crop to shift right toward best visual subject (~1065), got {crop_cx}"

    # Also verify Studio 2's analyze_frame_smart_framing detects the exact same best visuals
    from viralcut.vision.character_scanner import analyze_frame_smart_framing

    s2 = analyze_frame_smart_framing(src, t_sec=0.5, target_aspect=9.0 / 16.0)
    assert s2["mode"] in ("best_visual", "motion")
    assert s2["x_ratio"] > 0.62


def test_studio2_smart_framing_covers_complete_face_and_group_center(tmp_path: Path) -> None:
    """Studio 2's smart framing helper must find off-center single faces, group centers, and wide-group blurred fit."""
    from viralcut.vision.character_scanner import analyze_frame_smart_framing

    # 1. Single face on far left (x=240 / 1280 = 0.1875)
    vid_single = tmp_path / "s2_single.mp4"
    fr_s = _draw_textured_bg(1280, 720, (30, 40, 55))
    _draw_face(fr_s, 240, 320, radius=62)
    _write_mp4_with_audio([fr_s] * 12, vid_single, fps=12.0, audio_freq=None)
    res_s = analyze_frame_smart_framing(vid_single, t_sec=0.3, target_aspect=9.0 / 16.0)
    assert res_s["mode"] == "face"
    assert res_s["x_ratio"] < 0.32
    assert res_s["use_blurred_fit"] is False

    # 2. Close group of 2 faces centered around x=860 (x=760 and x=960) -> fits crop & centers at ~860
    vid_grp_fit = tmp_path / "s2_grp_fit.mp4"
    fr_g = _draw_textured_bg(1280, 720, (30, 40, 55))
    _draw_face(fr_g, 760, 320, radius=52)
    _draw_face(fr_g, 960, 320, radius=52)
    _write_mp4_with_audio([fr_g] * 12, vid_grp_fit, fps=12.0, audio_freq=None)
    res_gf = analyze_frame_smart_framing(vid_grp_fit, t_sec=0.3, target_aspect=9.0 / 16.0)
    assert res_gf["mode"] == "group_center"
    assert 0.56 <= res_gf["x_ratio"] <= 0.78
    assert res_gf["use_blurred_fit"] is False

    # 3. Wide group spanning 200..1080 -> sets use_blurred_fit=True so neither face gets cut off
    vid_grp_wide = tmp_path / "s2_grp_wide.mp4"
    fr_w = _draw_textured_bg(1280, 720, (30, 40, 55))
    _draw_face(fr_w, 200, 320, radius=58)
    _draw_face(fr_w, 1080, 320, radius=58)
    _write_mp4_with_audio([fr_w] * 12, vid_grp_wide, fps=12.0, audio_freq=None)
    res_gw = analyze_frame_smart_framing(vid_grp_wide, t_sec=0.3, target_aspect=9.0 / 16.0)
    assert res_gw["mode"] == "group_center"
    assert res_gw["use_blurred_fit"] is True


def test_secondary_face_dropout_and_occlusion_bridged(tmp_path: Path) -> None:
    """When one person stays visible and a co-host briefly drops for ~0.6s, tracking bridges smoothly without losing the group."""
    src = tmp_path / "cohost_dropout.mp4"
    frames: list[np.ndarray] = []
    # 36 frames @ 12 fps = 3.0s.
    # Left face at x=545, right face at x=735 (fit inside 404px crop); right face vanishes mid-shot (frames 14..18).
    for i in range(36):
        fr = _draw_textured_bg(1280, 720, (32, 42, 60))
        _draw_face(fr, 545, 310, radius=52)
        if not (14 <= i <= 18):
            _draw_face(fr, 735, 310, radius=52)
        frames.append(fr)
    _write_mp4_with_audio(frames, src, fps=12.0, audio_freq=None)

    insp = inspect_clip_framing(
        src,
        in_point=0.0,
        out_point=3.0,
        source_width=1280,
        source_height=720,
        target_width=1080,
        target_height=1920,
        sample_rate_fps=5.0,
    )
    assert insp.shots and insp.shots[0].layout == "crop"
    assert insp.is_two_person is True
    # Crop stays centered across both speakers throughout the shot without snapping left during dropout
    mid_obs = [o for o in insp.observations if 1.0 <= o.t <= 1.7 and o.actual_crop_box is not None]
    assert mid_obs
    for o in mid_obs:
        cx = o.actual_crop_box.x + o.actual_crop_box.width / 2.0
        assert 560.0 <= cx <= 700.0, f"Crop drifted during co-host occlusion at t={o.t}: cx={cx}"


def test_tilted_face_detected_by_high_res_rescue() -> None:
    """A tilted head (rotated -18 deg) must still be caught cleanly by detect_faces_multi(high_res=True)."""
    from viralcut.vision.tracker import detect_faces_multi

    base = _draw_textured_bg(960, 540, (28, 38, 52))
    _draw_face(base, 480, 270, radius=74)
    rot_m = cv2.getRotationMatrix2D((480.0, 270.0), -18.0, 1.0)
    tilted = cv2.warpAffine(base, rot_m, (960, 540), borderMode=cv2.BORDER_REPLICATE)

    dets = detect_faces_multi(tilted, source_width=960, source_height=540, high_res=True, allow_haar=True)
    assert len(dets) >= 1
    assert any(abs(d.center_x - 480) < 60 and abs(d.center_y - 270) < 60 for d in dets)
