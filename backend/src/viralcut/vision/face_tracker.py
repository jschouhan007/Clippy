"""Active-speaker, group, person, and motion reframing pipeline for ClipCat AI.

Upgraded shot-level reframing engine implementing:
1. Decoded-PTS sequential frame reading (VFR-accurate) & exact display
   coordinate alignment (undoing resize, letterboxing, and rotation transforms).
2. Flash/pan-resistant hard-cut shot segmentation (independent per-shot planning).
3. Multi-cascade face + upper-body + high-resolution gap retry + ByteTrack-style
   persistent track association with <=0.3s short-gap interpolation.
4. Whole-head protected boxes (+20% side, +30% above, +20% below), logging
   partially clipped source subjects.
5. Group protection for silent/ambiguous groups + audio-visual active-speaker
   hysteresis (requires ~0.5s consistent lead before switching in dialogue).
6. Constrained QP camera path solver within exact alignment-rounded containment
   intervals, zero-motion hold on stationary shots, and full-shot padded fallback
   when groups exceed crop width, paths exceed motion limits, or subjects vanish.
7. Post-rounding integer containment validation & debug inspection output.
"""

from __future__ import annotations

import math
import statistics
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from viralcut.core.logging import get_logger
from viralcut.core.schemas import CropBox, CropKeyframe
from viralcut.vision.crop_planner import (
    MotionLimits,
    ProtectedBox,
    ShotCropSolution,
    clamp_aligned,
    compute_feasible_interval_for_union,
    evaluate_piecewise_crop_at,
    expand_face_to_protected_head,
    plan_shot_crop,
    union_protected_boxes,
)
from viralcut.vision.tracker import (
    ByteStyleTracker,
    Detection,
    HardCutDetector,
    detect_faces_multi,
    detect_upper_bodies,
    interpolate_track_gaps,
    normalize_frame_orientation,
)

__all__ = [
    "CropOverride",
    "FaceBox",
    "FaceObservation",
    "FaceTrackResult",
    "FramingInspection",
    "_resolve_speaker_focal_x",
    "detect_faces_in_frame",
    "detect_people_in_frame",
    "inspect_clip_framing",
    "keyframes_for_framing",
    "track_face_crop_box",
    "track_face_crop_keyframes",
    "track_motion_region",
]

_logger = get_logger("vision.face_tracker")


@dataclass(frozen=True)
class FaceBox:
    """Bounding box of a detected face/person and its protected head region in source pixels."""

    x: int
    y: int
    width: int
    height: int
    mouth_activity: float = 0.0
    is_speaking: bool = False
    kind: str = "face"  # "face" | "person" | "upper_body" | "motion" | "head"
    track_id: int | None = None
    confidence: float = 1.0
    head_box: ProtectedBox | None = None
    partially_clipped: bool = False
    interpolated: bool = False
    source: str = "frontal"
    character_id: str | None = None
    character_name: str | None = None

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0

    @property
    def area(self) -> int:
        return self.width * self.height

    def as_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "center_x": round(self.center_x, 1),
            "center_y": round(self.center_y, 1),
            "mouth_activity": round(self.mouth_activity, 3),
            "is_speaking": self.is_speaking,
            "kind": self.kind,
            "track_id": self.track_id,
            "confidence": round(self.confidence, 3),
            "head_box": self.head_box.as_dict() if self.head_box is not None else None,
            "partially_clipped": self.partially_clipped,
            "interpolated": self.interpolated,
            "source": self.source,
            "character_id": self.character_id,
            "character_name": self.character_name,
        }


@dataclass(frozen=True)
class FaceObservation:
    """Per-frame detections, protected union, feasible crop range, and actual crop."""

    t: float
    boxes: list[FaceBox] = field(default_factory=list)
    active_index: int | None = None
    speech_energy: float = 0.0
    is_scene_change: bool = False
    scene_id: int = 0
    shot_id: int = 0
    frame_id: int = 0
    protected_union: tuple[int, int, int, int] | None = None
    feasible_x_range: tuple[int, int] | None = None
    feasible_y_range: tuple[int, int] | None = None
    actual_crop_box: CropBox | None = None
    shot_layout: str = "crop"

    def as_dict(self) -> dict[str, Any]:
        return {
            "t": round(self.t, 3),
            "boxes": [b.as_dict() for b in self.boxes],
            "active_index": self.active_index,
            "speech_energy": round(self.speech_energy, 3),
            "is_scene_change": self.is_scene_change,
            "scene_id": self.scene_id,
            "shot_id": self.shot_id,
            "frame_id": self.frame_id,
            "protected_union": list(self.protected_union) if self.protected_union is not None else None,
            "feasible_x_range": list(self.feasible_x_range) if self.feasible_x_range is not None else None,
            "feasible_y_range": list(self.feasible_y_range) if self.feasible_y_range is not None else None,
            "actual_crop_box": self.actual_crop_box.model_dump(mode="json") if self.actual_crop_box is not None else None,
            "shot_layout": self.shot_layout,
        }


@dataclass(frozen=True)
class CropOverride:
    """Optional manual framing override from the interactive Live Crop Preview."""

    lock_x: int | None = None
    lock_y: int | None = None
    target_face_index: int | None = None
    framing_mode: str = "auto"  # auto | single_speaker | interview_split | blurred_fit | center
    focal_bias_x: float = 0.0


@dataclass(frozen=True)
class FaceTrackResult:
    """Result of tracking faces/subjects across a clip interval."""

    face_detected: bool
    focal_x: float
    frames_sampled: int
    faces_detected_count: int
    crop_box: CropBox
    keyframes: list[CropKeyframe] | None = None
    tracking_mode: str = "center_fallback"
    fallback_reason: str | None = None
    is_two_person: bool = False
    faces_in_caption_zone: bool = False
    shots: list[ShotCropSolution] = field(default_factory=list)


@dataclass(frozen=True)
class FramingInspection:
    """Complete framing analysis, shot plans, crop trajectory, and debug observations."""

    source_width: int
    source_height: int
    crop_width: int
    crop_height: int
    target_width: int
    target_height: int
    tracking_mode: str
    fallback_reason: str | None
    is_two_person: bool
    faces_in_caption_zone: bool
    crop_box: CropBox
    keyframes: list[CropKeyframe]
    observations: list[FaceObservation]
    shots: list[ShotCropSolution] = field(default_factory=list)
    character_focus_used: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_width": self.source_width,
            "source_height": self.source_height,
            "crop_width": self.crop_width,
            "crop_height": self.crop_height,
            "target_width": self.target_width,
            "target_height": self.target_height,
            "tracking_mode": self.tracking_mode,
            "fallback_reason": self.fallback_reason,
            "is_two_person": self.is_two_person,
            "faces_in_caption_zone": self.faces_in_caption_zone,
            "crop_box": self.crop_box.model_dump(mode="json"),
            "keyframes": [kf.model_dump(mode="json") for kf in self.keyframes],
            "observations": [obs.as_dict() for obs in self.observations],
            "character_focus_used": list(self.character_focus_used),
            "shots": [
                {
                    "shot_id": s.shot_id,
                    "scene_id": s.scene_id,
                    "start_t": round(s.start_t, 4),
                    "end_t": round(s.end_t, 4),
                    "layout": s.layout,
                    "tracking_mode": s.tracking_mode,
                    "fallback_reason": s.fallback_reason,
                    "crop_box": s.crop_box.model_dump(mode="json"),
                    "keyframes": [kf.model_dump(mode="json") for kf in s.keyframes],
                    "validation_passed": s.validation_passed,
                    "is_stationary": s.is_stationary,
                    "max_speed_px_s": round(s.max_speed_px_s, 1),
                    "max_accel_px_s2": round(s.max_accel_px_s2, 1),
                }
                for s in self.shots
            ],
        }


@lru_cache(maxsize=1)
def _get_cascade() -> Any:
    """Load OpenCV frontal face Haar Cascade (kept for backwards compat)."""
    try:
        import cv2

        cascade_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(cascade_path)
        return None if cascade.empty() else cascade
    except Exception as exc:  # pragma: no cover
        _logger.warning("Failed to load OpenCV face cascade: %s", exc)
        return None


def detect_faces_in_frame(frame: Any, cascade: Any = None) -> list[FaceBox]:
    """Detect faces in a single BGR/grayscale video frame (multi-cascade + NMS)."""
    if frame is None:
        return []
    dets = detect_faces_multi(frame, cascade_override=cascade, high_res=False)
    fh, fw = frame.shape[:2]
    out: list[FaceBox] = []
    for d in dets:
        hb = expand_face_to_protected_head(d.x, d.y, d.width, d.height, fw, fh, kind="face")
        out.append(
            FaceBox(
                x=d.x,
                y=d.y,
                width=d.width,
                height=d.height,
                kind="face",
                confidence=d.confidence,
                head_box=hb,
                partially_clipped=hb.partially_clipped,
                source=d.source,
            )
        )
    return sorted(out, key=lambda b: b.area, reverse=True)


def detect_people_in_frame(frame: Any) -> list[FaceBox]:
    """Detect upper-body/full-person boxes when face detection misses."""
    if frame is None:
        return []
    dets = detect_upper_bodies(frame, include_hog=True)
    fh, fw = frame.shape[:2]
    out: list[FaceBox] = []
    for d in dets:
        hb = expand_face_to_protected_head(d.x, d.y, d.width, d.height, fw, fh, kind=d.kind)
        out.append(
            FaceBox(
                x=d.x,
                y=d.y,
                width=d.width,
                height=d.height,
                kind="person",
                confidence=d.confidence,
                head_box=hb,
                partially_clipped=hb.partially_clipped,
                source=d.source,
            )
        )
    return sorted(out, key=lambda b: b.area, reverse=True)


def _extract_speech_energy_timeline(
    source_path: Path,
    in_point: float,
    out_point: float,
    sample_times_rel: list[float],
) -> list[float]:
    """Extract normalized [0..1] speech RMS energy at each PTS sample time via ffmpeg."""
    if not sample_times_rel:
        return []
    try:
        import numpy as np
        from viralcut.core.ffmpeg import resolve_ffmpeg

        ff = str(resolve_ffmpeg().path)
        sr = 8000
        dur = max(0.2, out_point - in_point)
        cmd = [
            ff,
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{in_point:.3f}",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(source_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "s16le",
            "-",
        ]
        completed = subprocess.run(cmd, capture_output=True, timeout=15.0, check=False)
        if completed.returncode != 0 or not completed.stdout:
            return [0.5] * len(sample_times_rel)

        pcm = np.frombuffer(completed.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        if pcm.size == 0:
            return [0.5] * len(sample_times_rel)

        win_half = int(0.15 * sr)
        raw_rms: list[float] = []
        for t_rel in sample_times_rel:
            center = int(t_rel * sr)
            i0 = max(0, center - win_half)
            i1 = min(pcm.size, center + win_half)
            chunk = pcm[i0:i1]
            raw_rms.append(float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0)

        peak = max(raw_rms, default=0.0)
        if peak < 1e-4:
            # Effectively silent audio track! Return 0.0 so silent groups stay framed together
            return [0.0] * len(sample_times_rel)
        return [min(1.0, r / peak) for r in raw_rms]
    except Exception:
        return [0.5] * len(sample_times_rel)


def _measure_mouth_activity(prev_gray: Any, curr_gray: Any, det: Detection | FaceBox) -> float:
    """Measure normalized mouth ROI motion minus upper-face head-motion baseline [0..1]."""
    if prev_gray is None or curr_gray is None or prev_gray.shape != curr_gray.shape:
        return 0.0
    try:
        import numpy as np

        h_img, w_img = curr_gray.shape[:2]
        m_box = getattr(det, "mouth_box", None)
        if m_box is not None:
            mx0 = max(0, int(m_box[0]))
            my0 = max(0, int(m_box[1]))
            mx1 = min(w_img, int(m_box[0] + m_box[2]))
            my1 = min(h_img, int(m_box[1] + m_box[3]))
        else:
            mx0 = max(0, int(det.x + det.width * 0.25))
            mx1 = min(w_img, int(det.x + det.width * 0.75))
            my0 = max(0, int(det.y + det.height * 0.62))
            my1 = min(h_img, int(det.y + det.height * 0.90))
        if mx1 <= mx0 + 4 or my1 <= my0 + 4:
            return 0.0

        roi_prev = prev_gray[my0:my1, mx0:mx1].astype(np.float32)
        roi_curr = curr_gray[my0:my1, mx0:mx1].astype(np.float32)
        mouth_diff = float(np.mean(np.abs(roi_curr - roi_prev)))

        # Subtract upper-forehead rigid head translation / camera motion baseline
        fx0 = max(0, int(det.x + det.width * 0.28))
        fx1 = min(w_img, int(det.x + det.width * 0.72))
        fy0 = max(0, int(det.y + det.height * 0.12))
        fy1 = min(h_img, int(det.y + det.height * 0.34))
        baseline = 0.0
        if fx1 > fx0 + 4 and fy1 > fy0 + 4:
            f_prev = prev_gray[fy0:fy1, fx0:fx1].astype(np.float32)
            f_curr = curr_gray[fy0:fy1, fx0:fx1].astype(np.float32)
            baseline = float(np.mean(np.abs(f_curr - f_prev))) * 0.75

        net_motion = max(0.0, mouth_diff - baseline)
        return min(1.0, max(0.0, (net_motion - 1.2) / 11.0))
    except Exception:
        return 0.0


def _resolve_speaker_focal_x(centers: list[float], source_width: int) -> float:
    """Pick dominant speaker cluster median X rather than averaging separated faces."""
    if not centers:
        return source_width / 2.0
    if len(centers) == 1:
        return float(centers[0])
    spread = max(centers) - min(centers)
    if spread < source_width * 0.25:
        return float(statistics.median(centers))
    mid = (min(centers) + max(centers)) / 2.0
    left = [c for c in centers if c <= mid]
    right = [c for c in centers if c > mid]
    dominant = left if len(left) >= len(right) else right
    return float(statistics.median(dominant))


def _compute_crop_dims(
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
    *,
    align: int = 2,
) -> tuple[int, int]:
    """Compute crop (width, height) in source pixels matching target aspect and renderer alignment."""
    target_aspect = target_width / max(1, target_height)
    source_aspect = source_width / max(1, source_height)
    if source_aspect >= target_aspect:
        crop_height = source_height
        crop_width = round(source_height * target_aspect)
        crop_width = max(1, min(crop_width, source_width))
    else:
        crop_width = source_width
        crop_height = round(source_width / target_aspect)
        crop_height = max(1, min(crop_height, source_height))
    step = max(1, align)
    if crop_width % step != 0 and crop_width != source_width:
        crop_width = max(step, crop_width - (crop_width % step))
    if crop_height % step != 0 and crop_height != source_height:
        crop_height = max(step, crop_height - (crop_height % step))
    return crop_width, crop_height


def _clamp_crop_x(focal_x: float, crop_width: int, source_width: int) -> int:
    return clamp_aligned(focal_x - crop_width / 2.0, 0, max(0, source_width - crop_width), align=1)


def _clamp_crop_y(focal_y: float, crop_height: int, source_height: int) -> int:
    return clamp_aligned(focal_y - crop_height * 0.38, 0, max(0, source_height - crop_height), align=1)


@dataclass
class _DecodedSample:
    """A single decoded video frame tagged with presentation timestamp & hard-cut info."""

    frame_id: int
    t_rel: float
    frame: Any
    gray: Any
    cut_is_change: bool
    scene_id: int


def _read_clip_frames_with_pts(
    path: Path,
    in_point: float,
    out_point: float,
    *,
    source_width: int,
    source_height: int,
    sample_rate_fps: float = 4.0,
    rotation: int = 0,
) -> list[_DecodedSample]:
    """Sequentially decode frames in [in_point, out_point] using true PTS & detecting hard cuts.

    Why sequential over random ``CAP_PROP_POS_MSEC`` seeks:
    - VFR streams & Open GOP B-frames seek inaccurately with random ``set(POS_MSEC)``;
    - Checking EVERY decoded frame with ``HardCutDetector`` guarantees zero missed
      cuts and immediate scene resets between consecutive frames;
    - Sampling at ``sample_rate_fps`` (plus every cut's first frame) keeps inference fast.
    """
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return []

    duration = max(0.1, out_point - in_point)
    step = 1.0 / max(0.5, sample_rate_fps)
    stream_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    if stream_fps <= 1.0 or stream_fps > 240.0:
        stream_fps = 30.0

    # Seek slightly before in_point once so decoder settles cleanly on preceding keyframe
    if in_point > 0.25:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, (in_point - 0.25) * 1000.0))

    cut_detector = HardCutDetector()
    samples: list[_DecodedSample] = []
    next_keep_t = -1.0
    next_cut_check_t = -1.0
    cut_check_step = 0.085  # ~12 Hz cut scan avoids expensive YUV->BGR swscale on every 30-60fps frame
    last_pts_abs = -1.0
    frame_idx = 0
    seen_pos_msec_advancing = False
    prev_pos_msec: float | None = None
    last_decoded: tuple[int, float, Any, int] | None = None

    # Cap max raw frames decoded to guard runaway corrupt streams
    max_raw_frames = int(max(300, (duration + 2.0) * min(120.0, stream_fps) + 120))

    while frame_idx < max_raw_frames:
        if not cap.grab():
            break

        pos_msec = float(cap.get(cv2.CAP_PROP_POS_MSEC))
        if prev_pos_msec is not None and pos_msec > prev_pos_msec + 0.5:
            seen_pos_msec_advancing = True
        prev_pos_msec = pos_msec

        if seen_pos_msec_advancing or pos_msec > 0.0 or frame_idx == 0:
            pts_abs = max(0.0, pos_msec / 1000.0)
        else:
            pts_abs = max(0.0, in_point - 0.25) + (frame_idx / stream_fps)

        # Enforce strictly monotonic PTS even on glitchy packets
        if pts_abs <= last_pts_abs and frame_idx > 0:
            pts_abs = last_pts_abs + (1.0 / stream_fps)
        last_pts_abs = pts_abs
        frame_idx += 1

        if pts_abs < in_point - 0.015:
            continue
        if pts_abs > out_point + 0.02:
            break

        t_rel = round(max(0.0, min(duration, pts_abs - in_point)), 4)
        due_keep = (not samples or t_rel >= next_keep_t - 1e-4)
        due_cut = (t_rel >= next_cut_check_t - 1e-4)
        if not due_keep and not due_cut:
            continue

        ret, raw_frame = cap.retrieve()
        if not ret or raw_frame is None:
            continue

        # Run lightweight 160x90 cut check directly on raw_frame; only orient & full-res
        # grayscale the frames actually kept for face detection.
        cut_dec = cut_detector.evaluate(raw_frame, frame_id=frame_idx, timestamp_s=t_rel)
        next_cut_check_t = t_rel + cut_check_step

        should_sample = (
            due_keep
            or cut_dec.is_cut
        )
        if should_sample:
            if samples and abs(t_rel - samples[-1].t_rel) < 1e-3 and not cut_dec.is_cut:
                continue
            oriented = normalize_frame_orientation(raw_frame, source_width, source_height, rotation=rotation)
            gray = cv2.cvtColor(oriented, cv2.COLOR_BGR2GRAY) if len(oriented.shape) == 3 else oriented
            samples.append(
                _DecodedSample(
                    frame_id=frame_idx,
                    t_rel=t_rel,
                    frame=oriented,
                    gray=gray,
                    cut_is_change=cut_dec.is_cut,
                    scene_id=cut_dec.scene_id,
                )
            )
            next_keep_t = t_rel + step
        last_decoded = (frame_idx, t_rel, raw_frame, cut_dec.scene_id)

    # Ensure tail frame is represented if gap from last sample >= 0.15s
    if last_decoded is not None and samples:
        lf_id, lf_t, lf_raw, lf_sid = last_decoded
        if lf_t - samples[-1].t_rel >= 0.15:
            lf_fr = normalize_frame_orientation(lf_raw, source_width, source_height, rotation=rotation)
            lf_gr = cv2.cvtColor(lf_fr, cv2.COLOR_BGR2GRAY) if len(lf_fr.shape) == 3 else lf_fr
            samples.append(
                _DecodedSample(
                    frame_id=lf_id,
                    t_rel=lf_t,
                    frame=lf_fr,
                    gray=lf_gr,
                    cut_is_change=(lf_sid != samples[-1].scene_id),
                    scene_id=lf_sid,
                )
            )

    cap.release()
    return samples


def track_motion_region(
    source_path: str | Path,
    *,
    in_point: float,
    out_point: float,
    source_width: int,
    source_height: int,
    target_width: int = 1080,
    target_height: int = 1920,
    sample_rate_fps: float = 4.0,
) -> list[CropKeyframe]:
    """Track moving foreground regions for faceless footage with whole-region protection."""
    path = Path(source_path)
    if not path.is_file():
        return []
    target_aspect = target_width / max(1, target_height)
    source_aspect = source_width / max(1, source_height)
    if abs(source_aspect - target_aspect) <= 0.02:
        return []

    insp = inspect_clip_framing(
        path,
        in_point=in_point,
        out_point=out_point,
        source_width=source_width,
        source_height=source_height,
        target_width=target_width,
        target_height=target_height,
        sample_rate_fps=sample_rate_fps,
    )
    return insp.keyframes


def _rebase_timeline_rules(
    character_focus: dict[str, Any] | None,
    in_point: float,
    out_point: float,
) -> list[dict[str, Any]]:
    """Rebase main-video timeline rules onto clip-relative ``[0, duration]``."""
    if not character_focus:
        return []
    duration = max(0.1, out_point - in_point)
    raw_rules = character_focus.get("timeline_rules") or []
    rebased: list[dict[str, Any]] = []
    for raw in raw_rules:
        if not isinstance(raw, dict):
            continue
        try:
            r_start = float(raw.get("start", 0.0))
            r_end = float(raw.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        if r_end <= in_point or r_start >= out_point:
            continue
        rel_start = max(0.0, r_start - in_point)
        rel_end = min(duration, r_end - in_point)
        if rel_end - rel_start <= 0.05:
            continue
        rebased.append(
            {
                "id": raw.get("id") or "",
                "rel_start": round(rel_start, 4),
                "rel_end": round(rel_end, 4),
                "character_id": raw.get("character_id"),
                "mode": str(raw.get("mode") or "focus_character"),
                "stability_mode": str(raw.get("stability_mode") or "steady_lock"),
            }
        )
    rebased.sort(key=lambda r: (r["rel_start"], r["rel_end"]))
    return rebased


def _active_rule_for_shot(
    rebased_rules: list[dict[str, Any]],
    shot_start_t: float,
    shot_end_t: float,
) -> dict[str, Any] | None:
    """Return the timeline rule covering the majority of a shot span."""
    if not rebased_rules:
        return None
    mid_t = 0.5 * (shot_start_t + shot_end_t)
    for r in rebased_rules:
        if r["rel_start"] - 1e-4 <= mid_t <= r["rel_end"] + 1e-4:
            return r
    best_rule: dict[str, Any] | None = None
    best_ov = 0.0
    for r in rebased_rules:
        ov = min(shot_end_t, r["rel_end"]) - max(shot_start_t, r["rel_start"])
        if ov > best_ov:
            best_ov = ov
            best_rule = r
    return best_rule if best_ov > 0.05 else None


def _resolve_smoothness_settings(
    character_focus: dict[str, Any] | None,
    active_rule: dict[str, Any] | None,
    base_switch_lead_s: float,
) -> tuple[float, MotionLimits]:
    """Tune switch hysteresis and QP camera motion limits from stability preset."""
    if not character_focus and not active_rule:
        return base_switch_lead_s, MotionLimits()

    preset = str((character_focus or {}).get("smoothness_preset") or "ultra_steady").strip().lower()
    rule_stab = str((active_rule or {}).get("stability_mode") or "").strip().lower()

    if rule_stab == "steady_lock" or preset == "ultra_steady":
        return (
            max(base_switch_lead_s, 1.35),
            MotionLimits(
                speed_weight=18.0,
                accel_weight=6.5,
                max_speed_ratio=1.15,
                max_accel_ratio=4.0,
                brief_gap_max_s=1.80,
            ),
        )
    if preset == "responsive" or rule_stab == "smooth_follow":
        return max(base_switch_lead_s, 0.45), MotionLimits()
    # balanced
    return (
        max(base_switch_lead_s, 0.85),
        MotionLimits(
            speed_weight=11.0,
            accel_weight=4.0,
            max_speed_ratio=1.80,
            max_accel_ratio=6.0,
            brief_gap_max_s=1.40,
        ),
    )


def _match_shot_tracks_to_characters(
    shot_samples: list[_DecodedSample],
    shot_tracks: list[dict[int, Detection]],
    profiles: list[dict[str, Any]],
    *,
    source_width: int,
) -> dict[int, dict[str, Any]]:
    """Match shot tracks cleanly 1-to-1 against scanned CharacterProfile entries."""
    if not profiles or not shot_tracks:
        return {}

    from viralcut.vision.character_scanner import compute_face_descriptor, descriptor_similarity

    track_frames: dict[int, list[tuple[Any, Detection]]] = {}
    track_xs: dict[int, list[float]] = {}
    for fi, fdict in enumerate(shot_tracks):
        frame = shot_samples[fi].frame if fi < len(shot_samples) else None
        for tid, det in fdict.items():
            track_xs.setdefault(tid, []).append(det.center_x / max(1, source_width))
            if frame is not None:
                lst = track_frames.setdefault(tid, [])
                if len(lst) < 5:
                    lst.append((frame, det))

    if not track_xs:
        return {}

    track_descs: dict[int, list[float]] = {}
    for tid, samples_for_tid in track_frames.items():
        vecs: list[list[float]] = []
        for frame, det in samples_for_tid:
            vec = compute_face_descriptor(frame, det.x, det.y, det.width, det.height)
            if vec:
                vecs.append(vec)
        if vecs:
            dim = len(vecs[0])
            mean_vec = [sum(v[k] for v in vecs) / len(vecs) for k in range(dim)]
            norm = math.sqrt(sum(val * val for val in mean_vec))
            if norm > 1e-8:
                track_descs[tid] = [val / norm for val in mean_vec]

    candidates: list[tuple[float, int, dict[str, Any]]] = []
    for tid, xs in track_xs.items():
        med_x = statistics.median(xs)
        t_desc = track_descs.get(tid) or []
        for prof in profiles:
            pid = prof.get("id")
            if not pid:
                continue
            p_desc = prof.get("descriptor") or []
            p_x = float(prof.get("avg_x_ratio", 0.5))
            spatial_prox = max(0.0, 1.0 - abs(med_x - p_x) * 2.2)
            if t_desc and p_desc and len(t_desc) == len(p_desc):
                sim = descriptor_similarity(t_desc, p_desc)
                if sim >= 0.42:
                    score = sim * 0.92 + spatial_prox * 0.08
                    candidates.append((score, tid, prof))
            else:
                if abs(med_x - p_x) <= 0.34:
                    candidates.append((0.65 + spatial_prox * 0.30, tid, prof))

    candidates.sort(key=lambda item: item[0], reverse=True)
    matched: dict[int, dict[str, Any]] = {}
    used_chars: set[str] = set()
    for _score, tid, prof in candidates:
        cid = str(prof["id"])
        if tid in matched or cid in used_chars:
            continue
        matched[tid] = {
            "id": cid,
            "name": str(prof.get("name") or cid),
        }
        used_chars.add(cid)
    return matched


def _choose_protected_tracks_for_shot(
    shot_samples: list[_DecodedSample],
    shot_tracks: list[dict[int, Detection]],
    shot_mouth_scores: list[dict[int, float]],
    shot_speech: list[float],
    *,
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    override: CropOverride | None = None,
    speaker_switch_lead_s: float = 0.50,
    allow_padded_fallback: bool = True,
    track_character_map: dict[int, dict[str, Any]] | None = None,
    selected_character_ids: set[str] | None = None,
    active_rule: dict[str, Any] | None = None,
) -> tuple[list[list[int]], list[int | None], int, bool]:
    """Choose required track_id(s) to protect per frame inside one contiguous shot.

    Rules:
    - Override target_face_index picks that participant track consistently.
    - Single foreground track: always protect that person's head.
    - Multi-person / group shot:
      * Persistent foreground participants (seen >=2 frames or sole majority and
        area >= 22% of primary subject) stay protected together whenever they fit
        inside ``(crop_width, crop_height)`` OR whenever speaker evidence is silent/ambiguous!
      * Only when a group is wider than crop AND audio-visual speech clearly switches
        with a challenger leading >= ``speaker_switch_lead_s`` (0.5s default) does it
        focus on the active speaker cleanly; silent or simultaneous wide groups protect
        ALL persistent participants (cleanly triggering padded layout upstream!).
    """
    n = len(shot_samples)
    if n == 0:
        return [], [], 0, False

    # Collect track stats across this shot (track whether face detections exist)
    stats: dict[int, dict[str, Any]] = {}
    for fi, fdict in enumerate(shot_tracks):
        for tid, det in fdict.items():
            st = stats.setdefault(
                tid,
                {"hits": 0, "face_hits": 0, "areas": [], "xs": [], "first_t": shot_samples[fi].t_rel},
            )
            st["hits"] += 1
            if det.kind in ("face", "head"):
                st["face_hits"] += 1
            st["areas"].append(det.area)
            st["xs"].append(det.center_x)

    if not stats:
        return [[] for _ in range(n)], [None] * n, 0, False

    has_any_face_track = any(v["face_hits"] > 0 for v in stats.values())
    candidate_stats = (
        {tid: v for tid, v in stats.items() if v["face_hits"] > 0}
        if has_any_face_track
        else stats
    )
    max_med_area = max(statistics.median(v["areas"]) for v in candidate_stats.values())
    min_hits = max(2, int(round(n * 0.25))) if n >= 5 else (2 if n >= 3 else 1)
    foreground_tids = [
        tid for tid, v in candidate_stats.items()
        if v["hits"] >= min_hits and statistics.median(v["areas"]) >= max_med_area * 0.38
    ]
    if not foreground_tids:
        foreground_tids = [
            max(candidate_stats, key=lambda tid: (candidate_stats[tid]["face_hits"], candidate_stats[tid]["hits"], statistics.median(candidate_stats[tid]["areas"])))
        ]
    # Left-to-right spatial order for deterministic UI override index mapping
    foreground_ltr = sorted(foreground_tids, key=lambda tid: statistics.median(candidate_stats[tid]["xs"]))

    # Override target participant
    if override and override.target_face_index is not None and foreground_ltr:
        chosen = foreground_ltr[min(max(0, override.target_face_index), len(foreground_ltr) - 1)]
        req_per_frame = [[chosen] if chosen in fdict else ([next(iter(fdict))] if fdict else []) for fdict in shot_tracks]
        leaders = [chosen if chosen in fdict else None for fdict in shot_tracks]
        return req_per_frame, leaders, 0, len(foreground_tids) >= 2

    # Timeline character rule overrides (when no per-clip face index override is active)
    tmap = track_character_map or {}
    if active_rule:
        rule_mode = str(active_rule.get("mode") or "focus_character").lower()
        if rule_mode == "center":
            return [[] for _ in range(n)], [None] * n, 0, False
        if rule_mode == "focus_character":
            target_cid = active_rule.get("character_id")
            if target_cid:
                matching_tids = [
                    tid for tid in stats
                    if (tmap.get(tid) or {}).get("id") == target_cid
                ]
                if matching_tids:
                    chosen = max(
                        matching_tids,
                        key=lambda tid: (
                            stats[tid]["face_hits"],
                            stats[tid]["hits"],
                            statistics.median(stats[tid]["areas"]),
                        ),
                    )
                    steady_hold = str(active_rule.get("stability_mode") or "steady_lock").lower() == "steady_lock"
                    req_per_frame = [
                        [chosen]
                        if chosen in fdict
                        else ([] if steady_hold else ([next(iter(fdict))] if fdict else []))
                        for fdict in shot_tracks
                    ]
                    leaders = [chosen if chosen in fdict else None for fdict in shot_tracks]
                    return req_per_frame, leaders, 0, False
        elif rule_mode == "group_all":
            pool = foreground_ltr
            if selected_character_ids:
                sel_pool = [
                    tid for tid in foreground_ltr
                    if (tmap.get(tid) or {}).get("id") in selected_character_ids
                ]
                if sel_pool:
                    pool = sel_pool
            req_group = [
                [tid for tid in pool if tid in fdict] or ([next(iter(fdict))] if fdict else [])
                for fdict in shot_tracks
            ]
            leaders = [pool[0] if pool and pool[0] in fdict else None for fdict in shot_tracks]
            return req_group, leaders, 0, len(pool) >= 2

    # Restrict candidate selection to selected characters (checking all candidate tracks so
    # smaller/further-back selected subjects are still preserved cleanly).
    if selected_character_ids and tmap:
        selected_fg = [
            tid for tid in foreground_tids
            if (tmap.get(tid) or {}).get("id") in selected_character_ids
        ]
        if not selected_fg:
            selected_fg = [
                tid for tid in candidate_stats
                if (tmap.get(tid) or {}).get("id") in selected_character_ids
            ]
        if selected_fg:
            foreground_tids = selected_fg
            foreground_ltr = sorted(foreground_tids, key=lambda tid: statistics.median(candidate_stats[tid]["xs"]))

    # Single persistent subject
    if len(foreground_tids) == 1:
        tid = foreground_tids[0]
        req = [[tid] if tid in fdict else ([next(iter(fdict))] if fdict else []) for fdict in shot_tracks]
        leaders = [tid if tid in fdict else None for fdict in shot_tracks]
        return req, leaders, 0, False

    # Multi-person group shot: compute A/V active speaker score & check if whole group fits in crop
    group_fits_frames = 0
    group_checked_frames = 0
    av_scores: list[dict[int, float]] = []
    for fi in range(n):
        fdict = shot_tracks[fi]
        speech = shot_speech[fi] if fi < len(shot_speech) else 0.0
        mouths = shot_mouth_scores[fi]
        sc_map: dict[int, float] = {}
        fg_boxes: list[ProtectedBox] = []
        for tid in foreground_tids:
            if tid not in fdict:
                continue
            d = fdict[tid]
            fg_boxes.append(
                expand_face_to_protected_head(d.x, d.y, d.width, d.height, source_width, source_height, kind=d.kind, track_id=tid)
            )
            m = mouths.get(tid, 0.0)
            sc_map[tid] = (speech * (0.25 + 2.4 * m)) if speech >= 0.14 else 0.0
        av_scores.append(sc_map)
        if len(fg_boxes) >= 2:
            group_checked_frames += 1
            u = union_protected_boxes(fg_boxes)
            if u is not None and compute_feasible_interval_for_union(u, source_width, source_height, crop_width, crop_height) is not None:
                group_fits_frames += 1

    # Can we safely fit the entire group inside the vertical crop across most multi-person frames?
    whole_group_usually_fits = group_checked_frames > 0 and (group_fits_frames / group_checked_frames) >= 0.85

    # Track A/V dialogue speaker lead with strict >= 0.5s consistent lead requirement
    leader_tid: int | None = None
    challenger_tid: int | None = None
    challenger_accum_s = 0.0
    leaders_per_frame: list[int | None] = []
    clear_speech_frames = 0
    switches = 0

    for fi in range(n):
        dt = (shot_samples[fi].t_rel - shot_samples[fi - 1].t_rel) if fi > 0 else 0.25
        sc_map = av_scores[fi]
        speech = shot_speech[fi] if fi < len(shot_speech) else 0.0
        mouths = shot_mouth_scores[fi]
        if not sc_map or speech < 0.14:
            challenger_tid = None
            challenger_accum_s = 0.0
            leaders_per_frame.append(leader_tid)
            continue

        ranked_tids = sorted(sc_map.keys(), key=lambda t: sc_map[t], reverse=True)
        top_tid = ranked_tids[0]
        top_sc = sc_map[top_tid]
        sec_sc = sc_map[ranked_tids[1]] if len(ranked_tids) > 1 else 0.0
        top_mouth = mouths.get(top_tid, 0.0)

        is_clear_speaker = top_mouth >= 0.16 and top_sc >= sec_sc + 0.18 and (sec_sc <= 0.01 or top_sc >= 1.45 * sec_sc)
        if is_clear_speaker:
            clear_speech_frames += 1
            if leader_tid is None:
                if challenger_tid == top_tid:
                    challenger_accum_s += dt
                else:
                    challenger_tid = top_tid
                    challenger_accum_s = dt
                # Confirm initial speaker lead (at least ~0.25s or shot duration)
                if challenger_accum_s >= min(speaker_switch_lead_s * 0.5, max(0.1, shot_samples[-1].t_rel * 0.35)):
                    leader_tid = top_tid
                    challenger_tid = None
                    challenger_accum_s = 0.0
            elif top_tid == leader_tid:
                challenger_tid = None
                challenger_accum_s = 0.0
            else:
                if challenger_tid == top_tid:
                    challenger_accum_s += dt
                else:
                    challenger_tid = top_tid
                    challenger_accum_s = dt
                if challenger_accum_s >= speaker_switch_lead_s:
                    leader_tid = top_tid
                    challenger_tid = None
                    challenger_accum_s = 0.0
                    switches += 1
        else:
            challenger_tid = None
            challenger_accum_s = 0.0

        leaders_per_frame.append(leader_tid)

    # Check if dialogue mode is unambiguously justified (wide group + explicit clear dialogue evidence).
    # Silent groups or ambiguous audio keep ALL foreground participants protected!
    is_clear_dialogue = (
        not whole_group_usually_fits
        and leader_tid is not None
        and (clear_speech_frames / max(1, n)) >= 0.30
    )
    if override and override.framing_mode in ("single_speaker", "cropped", "crop_only") and leader_tid is not None:
        is_clear_dialogue = True
    primary_tid = max(
        foreground_tids,
        key=lambda tid: (stats[tid]["hits"], statistics.median(stats[tid]["areas"])),
    )

    req_per_frame = []
    for fi in range(n):
        fdict = shot_tracks[fi]
        present_fg = [tid for tid in foreground_ltr if tid in fdict]
        if is_clear_dialogue and leaders_per_frame[fi] is not None and leaders_per_frame[fi] in fdict:
            req_per_frame.append([leaders_per_frame[fi]])  # type: ignore[list-item]
        elif not allow_padded_fallback and not whole_group_usually_fits:
            leader_here = leaders_per_frame[fi]
            if leader_here is not None and leader_here in fdict:
                req_per_frame.append([leader_here])
            elif primary_tid in fdict:
                req_per_frame.append([primary_tid])
            elif present_fg:
                req_per_frame.append([present_fg[0]])
            elif fdict:
                req_per_frame.append([next(iter(fdict))])
            else:
                req_per_frame.append([])
        elif present_fg:
            # Protect ALL persistent foreground participants simultaneously!
            req_per_frame.append(present_fg)
        else:
            req_per_frame.append(list(fdict.keys()))

    return req_per_frame, leaders_per_frame, switches, True


def inspect_clip_framing(
    source_path: str | Path,
    *,
    in_point: float,
    out_point: float,
    source_width: int,
    source_height: int,
    target_width: int = 1080,
    target_height: int = 1920,
    sample_rate_fps: float = 6.0,
    smoothing: float = 0.80,
    override: CropOverride | None = None,
    rotation: int = 0,
    speaker_switch_lead_s: float = 0.50,
    max_gap_interpolate_s: float = 0.45,
    character_focus: dict[str, Any] | None = None,
) -> FramingInspection:
    """Analyze original source frames, split hard cuts into shots, protect whole heads,
    solve smoothed shot-level crop trajectories with containment guarantees, and trigger
    padded fallback when groups/motion exceed crop bounds or subjects are uncertain.
    """
    crop_width, crop_height = _compute_crop_dims(source_width, source_height, target_width, target_height, align=2)
    default_x = clamp_aligned((source_width - crop_width) / 2.0, 0, max(0, source_width - crop_width), align=2)
    default_y = clamp_aligned((source_height - crop_height) / 2.0, 0, max(0, source_height - crop_height), align=2)
    default_box = CropBox(x=default_x, y=default_y, width=crop_width, height=crop_height)

    target_aspect = target_width / max(1, target_height)
    source_aspect = source_width / max(1, source_height)
    path = Path(source_path)
    req_mode_raw = override.framing_mode if override else "auto"
    allow_padded_fallback = req_mode_raw not in ("cropped", "single_speaker", "crop_only")

    # Explicit blurred_fit override: whole-frame blurred background layout without tight vertical crop
    if override and req_mode_raw == "blurred_fit":
        full_box = CropBox(x=0, y=0, width=source_width, height=source_height)
        clip_dur = max(0.1, out_point - in_point)
        return FramingInspection(
            source_width=source_width,
            source_height=source_height,
            crop_width=source_width,
            crop_height=source_height,
            target_width=target_width,
            target_height=target_height,
            tracking_mode="blurred_fit",
            fallback_reason="Full original frame preserved over blurred vertical backdrop.",
            is_two_person=False,
            faces_in_caption_zone=False,
            crop_box=full_box,
            keyframes=[],
            observations=[],
            shots=[
                ShotCropSolution(
                    shot_id=0,
                    scene_id=0,
                    start_t=0.0,
                    end_t=round(clip_dur, 4),
                    layout="padded",
                    tracking_mode="blurred_fit",
                    fallback_reason="Full original frame preserved over blurred vertical backdrop.",
                    crop_box=full_box,
                    keyframes=[],
                    validation_passed=True,
                )
            ],
        )

    # Explicit overrides without full analysis
    if override and override.framing_mode == "center":
        return FramingInspection(
            source_width=source_width,
            source_height=source_height,
            crop_width=crop_width,
            crop_height=crop_height,
            target_width=target_width,
            target_height=target_height,
            tracking_mode="center_override",
            fallback_reason="User locked centered crop.",
            is_two_person=False,
            faces_in_caption_zone=False,
            crop_box=default_box,
            keyframes=[],
            observations=[],
            shots=[],
        )

    if override and override.lock_x is not None:
        lx = clamp_aligned(float(override.lock_x), 0, max(0, source_width - crop_width), align=2)
        ly = clamp_aligned(float(override.lock_y or 0), 0, max(0, source_height - crop_height), align=2)
        locked_box = CropBox(x=lx, y=ly, width=crop_width, height=crop_height)
        return FramingInspection(
            source_width=source_width,
            source_height=source_height,
            crop_width=crop_width,
            crop_height=crop_height,
            target_width=target_width,
            target_height=target_height,
            tracking_mode="manual_lock",
            fallback_reason="Manual crop position locked by user.",
            is_two_person=False,
            faces_in_caption_zone=False,
            crop_box=locked_box,
            keyframes=[CropKeyframe(t=0.0, crop_x=lx, crop_y=ly, focal_x=lx + crop_width / 2.0, face_detected=True)],
            observations=[],
            shots=[],
        )

    if abs(source_aspect - target_aspect) <= 0.02:
        full_box = CropBox(x=0, y=0, width=source_width, height=source_height)
        return FramingInspection(
            source_width=source_width,
            source_height=source_height,
            crop_width=source_width,
            crop_height=source_height,
            target_width=target_width,
            target_height=target_height,
            tracking_mode="native_aspect",
            fallback_reason="Source already matches target aspect ratio — no crop needed.",
            is_two_person=False,
            faces_in_caption_zone=False,
            crop_box=full_box,
            keyframes=[],
            observations=[],
            shots=[],
        )

    if not path.is_file():
        return FramingInspection(
            source_width=source_width,
            source_height=source_height,
            crop_width=crop_width,
            crop_height=crop_height,
            target_width=target_width,
            target_height=target_height,
            tracking_mode="center_fallback",
            fallback_reason="Source media unavailable during planning — using centered crop.",
            is_two_person=False,
            faces_in_caption_zone=False,
            crop_box=default_box,
            keyframes=[],
            observations=[],
            shots=[],
        )

    try:
        samples = _read_clip_frames_with_pts(
            path,
            in_point,
            out_point,
            source_width=source_width,
            source_height=source_height,
            sample_rate_fps=sample_rate_fps,
            rotation=rotation,
        )
    except Exception as exc:
        _logger.warning("Video decoding failed during framing inspection: %s", exc)
        samples = []

    if not samples:
        return FramingInspection(
            source_width=source_width,
            source_height=source_height,
            crop_width=crop_width,
            crop_height=crop_height,
            target_width=target_width,
            target_height=target_height,
            tracking_mode="center_fallback",
            fallback_reason="Could not decode frames from video stream — using centered crop.",
            is_two_person=False,
            faces_in_caption_zone=False,
            crop_box=default_box,
            keyframes=[],
            observations=[],
            shots=[],
        )

    # Extract speech RMS aligned strictly to decoded PTS timestamps
    sample_times_all = [s.t_rel for s in samples]
    speech_energy_all = _extract_speech_energy_timeline(path, in_point, out_point, sample_times_all)

    duration = max(0.1, out_point - in_point)
    rebased_rules = _rebase_timeline_rules(character_focus, in_point, out_point)
    character_profiles = list((character_focus or {}).get("characters") or [])
    raw_selected_ids = (character_focus or {}).get("selected_character_ids") or []
    selected_character_ids: set[str] = {str(cid) for cid in raw_selected_ids if cid}

    # Split samples cleanly into shots on hard cuts (scene_id transitions)
    shot_slices: list[tuple[int, int]] = []
    s_start = 0
    for idx in range(1, len(samples)):
        if samples[idx].scene_id != samples[idx - 1].scene_id or samples[idx].cut_is_change:
            shot_slices.append((s_start, idx))
            s_start = idx
    shot_slices.append((s_start, len(samples)))

    # Split shots cleanly at timeline character rule boundaries so focus changes snap
    # intentionally between timeline spans instead of whipping mid-shot.
    if rebased_rules and len(samples) > 1:
        rule_cuts = sorted({
            round(t_val, 4)
            for r in rebased_rules
            for t_val in (r["rel_start"], r["rel_end"])
            if 0.05 < t_val < duration - 0.05
        })
        if rule_cuts:
            split_slices: list[tuple[int, int]] = []
            for s0, s1 in shot_slices:
                cur_start = s0
                for idx in range(s0 + 1, s1):
                    t_prev = samples[idx - 1].t_rel
                    t_curr = samples[idx].t_rel
                    if any(t_prev < rc <= t_curr for rc in rule_cuts):
                        split_slices.append((cur_start, idx))
                        cur_start = idx
                split_slices.append((cur_start, s1))
            shot_slices = split_slices

    tracker = ByteStyleTracker(max_gap_s=max_gap_interpolate_s)
    bias_x = float(override.focal_bias_x) if override else 0.0
    src_diag = math.hypot(source_width, source_height)
    focus_used_ids: list[str] = []
    focus_used_seen: set[str] = set()

    all_shots: list[ShotCropSolution] = []
    all_observations: list[FaceObservation] = []
    all_keyframes: list[CropKeyframe] = []
    total_face_hits = 0
    total_person_hits = 0
    total_motion_hits = 0
    total_switches = 0
    any_two_person = False
    low_face_frames = 0
    total_clipped_subjects = 0

    for shot_idx, (idx0, idx1) in enumerate(shot_slices):
        shot_samples = samples[idx0:idx1]
        shot_speech = speech_energy_all[idx0:idx1]
        shot_scene_id = shot_samples[0].scene_id
        shot_start_t = shot_samples[0].t_rel if shot_idx > 0 else 0.0
        shot_end_t = samples[idx1].t_rel if idx1 < len(samples) else duration

        # Strict cut hygiene: reset tracker completely on new shot / scene_id!
        tracker.reset_scene(shot_scene_id)

        shot_tracks: list[dict[int, Detection]] = []
        shot_mouths: list[dict[int, float]] = []
        shot_fallback_dets: list[Detection | None] = []
        prev_shot_gray = None
        yunet_hit_count = 0
        shot_haar_confirmed = False

        for local_i, smp in enumerate(shot_samples):
            is_cut_first = (local_i == 0 and shot_idx > 0)
            # Fast neural pass (~8-12ms via YuNet 640px; never emit Haar ghosts ahead of YuNet retry)
            raw_dets = detect_faces_multi(
                smp.frame,
                source_width=source_width,
                source_height=source_height,
                high_res=is_cut_first,
                allow_haar=False,
            )

            # Targeted high-res ROI retry for lost active tracks, then full-frame high-res YuNet
            if not raw_dets:
                recovery_tracks = tracker.needs_gap_recovery(smp.t_rel)
                if recovery_tracks:
                    for tr in recovery_tracks:
                        px, py, pw, ph = tr.predict_box(smp.t_rel)
                        roi_pad_w = max(160, int(pw * 2.6))
                        roi_pad_h = max(160, int(ph * 2.6))
                        roi_box = (
                            int(px - roi_pad_w * 0.30),
                            int(py - roi_pad_h * 0.30),
                            roi_pad_w,
                            roi_pad_h,
                        )
                        raw_dets.extend(
                            detect_faces_multi(
                                smp.frame,
                                source_width=source_width,
                                source_height=source_height,
                                high_res=True,
                                roi=roi_box,
                                allow_haar=False,
                            )
                        )
                if not raw_dets and (is_cut_first or recovery_tracks or local_i == 0 or local_i % 6 == 0):
                    raw_dets = detect_faces_multi(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        high_res=True,
                        allow_haar=False,
                    )
                # Strict Haar probe ONLY on frame 0 (for synthetic/stylized shots) or when already confirmed
                strong_yunet_confirmed = yunet_hit_count >= 2
                if not raw_dets and not strong_yunet_confirmed and (local_i <= 2 or local_i % 3 == 0 or shot_haar_confirmed):
                    raw_dets = detect_faces_multi(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        high_res=False,
                        allow_haar=True,
                    )
                    if raw_dets:
                        shot_haar_confirmed = True
                if not raw_dets and not tracker.active_tracks and not strong_yunet_confirmed and (local_i == 0 or local_i % 6 == 0):
                    ub_dets = detect_upper_bodies(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        include_hog=False,
                    )
                    raw_dets.extend(ub_dets)

            if any(d.source.startswith("yunet") and d.confidence >= 0.62 for d in raw_dets):
                yunet_hit_count += 2
            elif any(d.source.startswith("yunet") for d in raw_dets):
                yunet_hit_count += 1

            tracked_map = tracker.update(
                raw_dets,
                t=smp.t_rel,
                frame_id=smp.frame_id,
                scene_id=shot_scene_id,
                source_diag=src_diag,
            )

            # Associate unmatched upper-body/person or bounded motion fallback ONLY when no face track exists in shot
            fb_det: Detection | None = None
            if not tracked_map:
                if raw_dets:
                    fb_det = max(raw_dets, key=lambda d: (d.confidence, d.area))
                    total_person_hits += 1
                elif yunet_hit_count == 0 and prev_shot_gray is not None and prev_shot_gray.shape == smp.gray.shape:
                    import cv2

                    diff = cv2.absdiff(prev_shot_gray, smp.gray)
                    fh, fw = diff.shape[:2]
                    sd = min(1.0, 480.0 / max(1, fw))
                    small_diff = cv2.resize(diff, (max(32, int(fw * sd)), max(32, int(fh * sd)))) if sd < 1.0 else diff
                    _, thresh = cv2.threshold(small_diff, 22, 255, cv2.THRESH_BINARY)
                    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    if contours:
                        largest = max(contours, key=cv2.contourArea)
                        if cv2.contourArea(largest) > 220:
                            rx, ry, rw, rh = cv2.boundingRect(largest)
                            mx = max(0, int(rx / sd))
                            my = max(0, int(ry / sd))
                            mw = min(source_width - mx, max(16, int(rw / sd)))
                            mh = min(source_height - my, max(16, int(rh / sd)))
                            # Reject global fade/lighting contours spanning >65% frame width
                            if mw <= source_width * 0.65 and (mw * mh) <= source_width * source_height * 0.45:
                                fb_det = Detection(x=mx, y=my, width=mw, height=mh, confidence=0.5, kind="motion", source="motion")
                                total_motion_hits += 1

            # Measure mouth motion ONLY inside same shot (prev_shot_gray is None on cut!)
            mouths_here: dict[int, float] = {}
            for tid, det in tracked_map.items():
                if det.kind == "face":
                    mouths_here[tid] = _measure_mouth_activity(prev_shot_gray, smp.gray, det)
                    total_face_hits += 1
                elif det.kind in ("upper_body", "person"):
                    total_person_hits += 1

            shot_tracks.append(tracked_map)
            shot_mouths.append(mouths_here)
            shot_fallback_dets.append(fb_det)
            prev_shot_gray = smp.gray

        # Interpolate short <= 0.3s detection gaps between reliable observations in this shot
        shot_times = [s.t_rel for s in shot_samples]
        interpolate_track_gaps(shot_times, shot_tracks, max_gap_s=max_gap_interpolate_s)

        active_rule = _active_rule_for_shot(rebased_rules, shot_start_t, shot_end_t)
        shot_switch_lead, shot_motion_limits = _resolve_smoothness_settings(
            character_focus,
            active_rule,
            speaker_switch_lead_s,
        )
        track_character_map = (
            _match_shot_tracks_to_characters(
                shot_samples,
                shot_tracks,
                character_profiles,
                source_width=source_width,
            )
            if character_profiles
            else {}
        )
        rule_is_center = bool(active_rule and str(active_rule.get("mode") or "").lower() == "center")
        rule_mode_low = str(active_rule.get("mode") or "").lower() if active_rule else ""
        rule_target_cid = active_rule.get("character_id") if active_rule else None
        target_visible_in_shot = bool(
            rule_mode_low == "focus_character"
            and rule_target_cid
            and any(v.get("id") == rule_target_cid for v in track_character_map.values())
        )
        hold_missing_for_rule = bool(
            not (override and override.target_face_index is not None)
            and (rule_is_center or target_visible_in_shot)
        )
        # Whenever timeline rules are used and this shot lies in an empty unassigned gap,
        # let automatic AI framing handle the scene freely without restricting tracks.
        has_any_project_rules = bool((character_focus or {}).get("timeline_rules"))
        shot_selected_ids = (
            None
            if (has_any_project_rules and active_rule is None)
            else (selected_character_ids or None)
        )

        # Choose required tracks per frame (active speaker / timeline character lock vs group protection)
        req_tids_per_frame, leaders_per_frame, switches, is_shot_group = _choose_protected_tracks_for_shot(
            shot_samples,
            shot_tracks,
            shot_mouths,
            shot_speech,
            source_width=source_width,
            source_height=source_height,
            crop_width=crop_width,
            crop_height=crop_height,
            override=override,
            speaker_switch_lead_s=shot_switch_lead,
            allow_padded_fallback=allow_padded_fallback,
            track_character_map=track_character_map,
            selected_character_ids=shot_selected_ids,
            active_rule=active_rule,
        )
        total_switches += switches
        if is_shot_group:
            any_two_person = True

        # Build per-frame protected head boxes & unions
        shot_unions: list[tuple[int, int, int, int] | None] = []
        shot_prefs: list[tuple[float, float] | None] = []
        shot_face_boxes: list[list[FaceBox]] = []
        shot_active_indices: list[int | None] = []
        shot_clipped_logged = False
        shot_has_faces = any(
            d.kind == "face" for ft in shot_tracks for d in ft.values()
        )
        shot_has_person = any(
            d.kind in ("person", "upper_body") for ft in shot_tracks for d in ft.values()
        ) or any(fb is not None and fb.kind in ("person", "upper_body") for fb in shot_fallback_dets)
        shot_has_motion = any(fb is not None and fb.kind == "motion" for fb in shot_fallback_dets)

        for local_i, smp in enumerate(shot_samples):
            fdict = shot_tracks[local_i]
            mouths = shot_mouths[local_i]
            speech = shot_speech[local_i] if local_i < len(shot_speech) else 0.0
            leader_tid = leaders_per_frame[local_i]
            req_tids = set(req_tids_per_frame[local_i]) if local_i < len(req_tids_per_frame) else set()

            boxes_ui: list[FaceBox] = []
            required_pboxes: list[ProtectedBox] = []
            active_idx: int | None = None

            # Deterministic LTR sorting for consistent UI ordering
            ordered_items = sorted(fdict.items(), key=lambda kv: kv[1].center_x)
            for ui_idx, (tid, det) in enumerate(ordered_items):
                hb = expand_face_to_protected_head(
                    det.x, det.y, det.width, det.height,
                    source_width, source_height,
                    kind=det.kind,
                    track_id=tid,
                )
                if hb.partially_clipped:
                    shot_clipped_logged = True
                    total_clipped_subjects += 1
                    _logger.debug(
                        "Shot %d t=%.2fs track=%d already clipped at edges %s",
                        shot_idx, smp.t_rel, tid, hb.clipped_edges,
                    )
                m_act = mouths.get(tid, 0.0)
                is_spk = bool(speech >= 0.14 and m_act >= 0.16 and (leader_tid is None or tid == leader_tid))
                char_info = track_character_map.get(tid)
                fb = FaceBox(
                    x=det.x,
                    y=det.y,
                    width=det.width,
                    height=det.height,
                    mouth_activity=m_act,
                    is_speaking=is_spk,
                    kind="person" if det.kind in ("person", "upper_body") else det.kind,
                    track_id=tid,
                    confidence=det.confidence,
                    head_box=hb,
                    partially_clipped=hb.partially_clipped,
                    interpolated=(det.source == "interpolated"),
                    source=det.source,
                    character_id=char_info["id"] if char_info else None,
                    character_name=char_info["name"] if char_info else None,
                )
                boxes_ui.append(fb)
                if (tid in req_tids) or (not req_tids and not hold_missing_for_rule):
                    required_pboxes.append(hb)
                    if char_info and char_info["id"] not in focus_used_seen:
                        focus_used_seen.add(char_info["id"])
                        focus_used_ids.append(char_info["id"])
                    if leader_tid == tid or active_idx is None:
                        active_idx = ui_idx

            # When a face shot already exists, ignore stray motion-only fallback boxes so they never widen/break crop bounds
            if not boxes_ui and shot_fallback_dets[local_i] is not None and not shot_has_faces and not rule_is_center:
                fbd = shot_fallback_dets[local_i]
                assert fbd is not None
                hb = expand_face_to_protected_head(
                    fbd.x, fbd.y, fbd.width, fbd.height,
                    source_width, source_height,
                    kind=fbd.kind,
                )
                boxes_ui.append(
                    FaceBox(
                        x=fbd.x,
                        y=fbd.y,
                        width=fbd.width,
                        height=fbd.height,
                        kind="person" if fbd.kind in ("person", "upper_body") else fbd.kind,
                        confidence=fbd.confidence,
                        head_box=hb,
                        partially_clipped=hb.partially_clipped,
                        source=fbd.source,
                    )
                )
                required_pboxes.append(hb)
                active_idx = 0

            # Single-subject tight close-up guard: keep crop locked around core face center instead of
            # letting +40% hair/ear padding exceed narrow vertical crop_width and trigger padded_infeasible
            if len(required_pboxes) == 1 and not is_shot_group:
                only_pb = required_pboxes[0]
                if only_pb.width > crop_width or only_pb.height > crop_height:
                    max_pw = max(32, crop_width - 8)
                    max_ph = max(32, crop_height - 8)
                    new_w = min(only_pb.width, max_pw)
                    new_h = min(only_pb.height, max_ph)
                    cx = only_pb.center_x
                    cy = only_pb.center_y
                    nx = max(0, min(source_width - new_w, int(round(cx - new_w / 2.0))))
                    ny = max(0, min(source_height - new_h, int(round(cy - new_h * 0.45))))
                    required_pboxes = [
                        ProtectedBox(
                            x=nx,
                            y=ny,
                            width=new_w,
                            height=new_h,
                            track_id=only_pb.track_id,
                            kind=only_pb.kind,
                            partially_clipped=only_pb.partially_clipped,
                            clipped_edges=only_pb.clipped_edges,
                        )
                    ]

            union_b = union_protected_boxes(required_pboxes)
            # If a close pair of faces fits within 112% of crop_width (just outer hair margin spillover),
            # gently trim the outer margins symmetrically so both speakers stay framed without padding.
            if union_b is not None and len(required_pboxes) >= 2:
                uw = union_b[2] - union_b[0]
                if crop_width < uw <= int(crop_width * 1.12):
                    ucx = 0.5 * (union_b[0] + union_b[2])
                    half_fit = max(16, (crop_width - 8) / 2.0)
                    tx0 = max(0, int(round(ucx - half_fit)))
                    tx1 = min(source_width, tx0 + crop_width - 8)
                    union_b = (tx0, union_b[1], tx1, union_b[3])
            if union_b is not None:
                if union_b[3] > source_height * 0.72:
                    low_face_frames += 1
                shot_unions.append(union_b)
                shot_prefs.append(((union_b[0] + union_b[2]) / 2.0 + bias_x, (union_b[1] + union_b[3]) / 2.0))
            else:
                shot_unions.append(None)
                shot_prefs.append(None)

            shot_face_boxes.append(boxes_ui)
            shot_active_indices.append(active_idx)

        # Detect intra-shot speaker switches or sudden whip/jump cuts across adjacent frames
        internal_cuts: list[int] = []
        for local_i in range(1, len(shot_samples)):
            prev_tids = set(req_tids_per_frame[local_i - 1]) if local_i - 1 < len(req_tids_per_frame) else set()
            curr_tids = set(req_tids_per_frame[local_i]) if local_i < len(req_tids_per_frame) else set()
            u_prev = shot_unions[local_i - 1]
            u_curr = shot_unions[local_i]
            if u_prev is None or u_curr is None:
                continue
            cx_prev = 0.5 * (u_prev[0] + u_prev[2])
            cx_curr = 0.5 * (u_curr[0] + u_curr[2])
            dt_step = shot_samples[local_i].t_rel - shot_samples[local_i - 1].t_rel
            speaker_switch_jump = prev_tids and curr_tids and prev_tids != curr_tids and abs(cx_curr - cx_prev) >= crop_width * 0.35
            instant_whip_jump = dt_step <= 0.35 and abs(cx_curr - cx_prev) >= crop_width * 0.55
            if speaker_switch_jump or instant_whip_jump:
                internal_cuts.append(local_i)

        shot_mode = (
            "active_speaker" if (shot_has_faces and (switches > 0 or is_shot_group))
            else "face" if shot_has_faces
            else "person" if shot_has_person
            else "motion" if shot_has_motion
            else "center_fallback"
        )
        solution = plan_shot_crop(
            shot_id=shot_idx,
            scene_id=shot_scene_id,
            start_t=shot_start_t,
            end_t=shot_end_t,
            sample_times=shot_times,
            protected_unions=shot_unions,
            preferred_centers=shot_prefs,
            source_width=source_width,
            source_height=source_height,
            crop_width=crop_width,
            crop_height=crop_height,
            tracking_mode_if_crop=shot_mode,
            clipped_subject_logged=shot_clipped_logged,
            limits=shot_motion_limits,
            allow_padded_fallback=allow_padded_fallback,
            internal_cut_indices=internal_cuts,
        )
        all_shots.append(solution)

        # Build per-frame debug FaceObservations with exact rendered/aligned crop rectangles
        for local_i, smp in enumerate(shot_samples):
            u = shot_unions[local_i]
            iv = compute_feasible_interval_for_union(u, source_width, source_height, crop_width, crop_height) if u is not None else None
            if solution.layout == "padded":
                act_crop = CropBox(x=0, y=0, width=source_width, height=source_height)
            else:
                rx, ry = evaluate_piecewise_crop_at(
                    solution.keyframes, smp.t_rel, source_width, source_height, crop_width, crop_height
                )
                act_crop = CropBox(x=rx, y=ry, width=crop_width, height=crop_height)

            all_observations.append(
                FaceObservation(
                    t=smp.t_rel,
                    boxes=shot_face_boxes[local_i],
                    active_index=shot_active_indices[local_i],
                    speech_energy=shot_speech[local_i] if local_i < len(shot_speech) else 0.0,
                    is_scene_change=(local_i == 0 and shot_idx > 0),
                    scene_id=smp.scene_id,
                    shot_id=shot_idx,
                    frame_id=smp.frame_id,
                    protected_union=u,
                    feasible_x_range=(iv[0], iv[1]) if iv is not None else None,
                    feasible_y_range=(iv[2], iv[3]) if iv is not None else None,
                    actual_crop_box=act_crop,
                    shot_layout=solution.layout,
                )
            )

        # Stitch shot keyframes with crisp cut snap boundaries BEFORE first_new.t
        if solution.layout == "crop" and solution.keyframes:
            if all_keyframes and solution.keyframes:
                prev_kf = all_keyframes[-1]
                first_new = solution.keyframes[0]
                hold_t = round(max(prev_kf.t + 0.001, first_new.t - 0.004), 4)
                snap_t = round(max(hold_t + 0.001, first_new.t - 0.002), 4)
                if snap_t < first_new.t:
                    if hold_t > prev_kf.t:
                        all_keyframes.append(
                            CropKeyframe(
                                t=hold_t,
                                crop_x=prev_kf.crop_x,
                                crop_y=prev_kf.crop_y,
                                focal_x=prev_kf.focal_x,
                                face_detected=prev_kf.face_detected,
                                is_cut=False,
                            )
                        )
                    all_keyframes.append(
                        CropKeyframe(
                            t=snap_t,
                            crop_x=first_new.crop_x,
                            crop_y=first_new.crop_y,
                            focal_x=first_new.focal_x,
                            face_detected=first_new.face_detected,
                            is_cut=True,
                        )
                    )
                    all_keyframes.append(
                        CropKeyframe(
                            t=first_new.t,
                            crop_x=first_new.crop_x,
                            crop_y=first_new.crop_y,
                            focal_x=first_new.focal_x,
                            face_detected=first_new.face_detected,
                            is_cut=False,
                        )
                    )
                    all_keyframes.extend(solution.keyframes[1:])
                else:
                    all_keyframes.extend(solution.keyframes)
            else:
                all_keyframes.extend(solution.keyframes)
        elif solution.layout == "padded" and not all(s.layout == "padded" for s in all_shots):
            # If previous shots cropped cleanly and a padded shot appears, keep representative center keyframe
            if all_keyframes:
                all_keyframes.append(
                    CropKeyframe(
                        t=shot_samples[0].t_rel,
                        crop_x=default_x,
                        crop_y=default_y,
                        focal_x=source_width / 2.0,
                        face_detected=False,
                        is_cut=True,
                    )
                )

    total_samples = max(1, len(samples))
    faces_in_caption_zone = (low_face_frames / total_samples) >= 0.25

    all_padded = bool(all_shots) and all(s.layout == "padded" for s in all_shots)
    any_padded = any(s.layout == "padded" for s in all_shots)

    if all_padded:
        tracking_mode = all_shots[0].tracking_mode
        fallback_reason = " | ".join(dict.fromkeys(s.fallback_reason for s in all_shots if s.fallback_reason)) or (
            "Wide group or uncertain subject — fitted full frame with padded background."
        )
        rep_crop_box = CropBox(x=0, y=0, width=source_width, height=source_height)
    else:
        crop_shots = [s for s in all_shots if s.layout == "crop"]
        if any_padded:
            fb_reasons = [s.fallback_reason for s in all_shots if s.layout == "padded" and s.fallback_reason]
            fallback_reason = " | ".join(dict.fromkeys(fb_reasons))
        else:
            fallback_reason = next((s.fallback_reason for s in all_shots if s.fallback_reason), None)

        if total_face_hits > 0:
            tracking_mode = "active_speaker" if (total_switches > 0 or any_two_person) else "face"
        elif total_person_hits > 0:
            tracking_mode = "person"
            fallback_reason = fallback_reason or "No clear frontal/profile face — tracking upper-body subject."
        elif total_motion_hits > 0:
            tracking_mode = "motion"
            fallback_reason = fallback_reason or "No faces detected — framing around primary visual motion."
        else:
            tracking_mode = "center_fallback"
            fallback_reason = fallback_reason or "No faces or reliable motion detected — centered crop."

        if crop_shots:
            med_x = clamp_aligned(statistics.median(s.crop_box.x for s in crop_shots), 0, max(0, source_width - crop_width), align=2)
            med_y = clamp_aligned(statistics.median(s.crop_box.y for s in crop_shots), 0, max(0, source_height - crop_height), align=2) if crop_height < source_height else 0
            rep_crop_box = CropBox(x=med_x, y=med_y, width=crop_width, height=crop_height)
        else:
            rep_crop_box = default_box

    _logger.info(
        "Framing [%s] [%.1f-%.1f]: mode=%s shots=%d padded=%s faces=%d person=%d motion=%d clipped=%d",
        path.name,
        in_point,
        out_point,
        tracking_mode,
        len(all_shots),
        [s.shot_id for s in all_shots if s.layout == "padded"],
        total_face_hits,
        total_person_hits,
        total_motion_hits,
        total_clipped_subjects,
    )

    return FramingInspection(
        source_width=source_width,
        source_height=source_height,
        crop_width=crop_width,
        crop_height=crop_height,
        target_width=target_width,
        target_height=target_height,
        tracking_mode=tracking_mode,
        fallback_reason=fallback_reason,
        is_two_person=any_two_person,
        faces_in_caption_zone=faces_in_caption_zone,
        crop_box=rep_crop_box,
        keyframes=all_keyframes,
        observations=all_observations,
        shots=all_shots,
        character_focus_used=focus_used_ids,
    )


def track_face_crop_keyframes(
    source_path: str | Path,
    *,
    in_point: float,
    out_point: float,
    source_width: int,
    source_height: int,
    target_width: int = 1080,
    target_height: int = 1920,
    sample_rate_fps: float = 6.0,
    smoothing: float = 0.80,
) -> list[CropKeyframe]:
    """Return shot-planned smooth crop keyframes for [in_point, out_point]."""
    path = Path(source_path)
    if not path.is_file():
        return []
    target_aspect = target_width / max(1, target_height)
    source_aspect = source_width / max(1, source_height)
    if source_aspect <= target_aspect:
        return []

    inspection = inspect_clip_framing(
        source_path,
        in_point=in_point,
        out_point=out_point,
        source_width=source_width,
        source_height=source_height,
        target_width=target_width,
        target_height=target_height,
        sample_rate_fps=sample_rate_fps,
        smoothing=smoothing,
    )
    return inspection.keyframes


def keyframes_for_framing(
    source_path: str | Path,
    *,
    in_point: float,
    out_point: float,
    source_width: int,
    source_height: int,
    framing_policy: Any,
    target_width: int = 1080,
    target_height: int = 1920,
    sample_rate_fps: float = 6.0,
    smoothing: float = 0.80,
) -> list[CropKeyframe]:
    """Return crop keyframes consistent with a chosen :class:`FramingPolicy`."""
    policy_value = getattr(framing_policy, "value", None)
    if policy_value is None:
        from viralcut.fx.framing import FramingPolicy

        policy_value = FramingPolicy(framing_policy).value

    if policy_value != "single_speaker":
        return []

    kfs = track_face_crop_keyframes(
        source_path=source_path,
        in_point=in_point,
        out_point=out_point,
        source_width=source_width,
        source_height=source_height,
        target_width=target_width,
        target_height=target_height,
        sample_rate_fps=sample_rate_fps,
        smoothing=smoothing,
    )
    if kfs and not any(kf.face_detected for kf in kfs):
        motion_kfs = track_motion_region(
            source_path=source_path,
            in_point=in_point,
            out_point=out_point,
            source_width=source_width,
            source_height=source_height,
            target_width=target_width,
            target_height=target_height,
            sample_rate_fps=sample_rate_fps,
        )
        if motion_kfs:
            return motion_kfs
    return kfs


def track_face_crop_box(
    source_path: str | Path,
    *,
    in_point: float,
    out_point: float,
    source_width: int,
    source_height: int,
    target_width: int = 1080,
    target_height: int = 1920,
    samples: int = 8,
    rotation: int = 0,
) -> FaceTrackResult:
    """Compute an optimal shot-planned crop or padded layout in [in_point, out_point]."""
    target_aspect = target_width / max(1, target_height)
    source_aspect = source_width / max(1, source_height)

    if source_aspect <= target_aspect:
        return FaceTrackResult(
            face_detected=False,
            focal_x=source_width / 2.0,
            frames_sampled=0,
            faces_detected_count=0,
            crop_box=CropBox(x=0, y=0, width=source_width, height=source_height),
            tracking_mode="native_aspect",
            fallback_reason="Source already narrower than or equal to target aspect ratio.",
        )

    crop_width, crop_height = _compute_crop_dims(source_width, source_height, target_width, target_height)
    default_x = (source_width - crop_width) // 2
    default_box = CropBox(x=default_x, y=0, width=crop_width, height=crop_height)

    path = Path(source_path)
    if not path.is_file():
        return FaceTrackResult(
            face_detected=False,
            focal_x=source_width / 2.0,
            frames_sampled=0,
            faces_detected_count=0,
            crop_box=default_box,
            tracking_mode="center_fallback",
            fallback_reason="Source video file missing.",
        )

    fps = max(2.0, samples / max(0.1, out_point - in_point))
    inspection = inspect_clip_framing(
        source_path=source_path,
        in_point=in_point,
        out_point=out_point,
        source_width=source_width,
        source_height=source_height,
        target_width=target_width,
        target_height=target_height,
        sample_rate_fps=fps,
        smoothing=0.8,
        rotation=rotation,
    )

    if not inspection.observations:
        return FaceTrackResult(
            face_detected=False,
            focal_x=source_width / 2.0,
            frames_sampled=0,
            faces_detected_count=0,
            crop_box=default_box,
            tracking_mode=inspection.tracking_mode,
            fallback_reason=inspection.fallback_reason,
            shots=inspection.shots,
        )

    detected_kfs = [kf for kf in inspection.keyframes if kf.face_detected]
    face_detected = bool(detected_kfs) or any(bool(o.boxes) for o in inspection.observations)
    focal_x = (
        statistics.median(kf.focal_x for kf in detected_kfs)
        if detected_kfs
        else (source_width / 2.0)
    )

    return FaceTrackResult(
        face_detected=face_detected,
        focal_x=focal_x,
        frames_sampled=len(inspection.observations),
        faces_detected_count=sum(len(o.boxes) for o in inspection.observations),
        crop_box=inspection.crop_box,
        keyframes=inspection.keyframes,
        tracking_mode=inspection.tracking_mode,
        fallback_reason=inspection.fallback_reason,
        is_two_person=inspection.is_two_person,
        faces_in_caption_zone=inspection.faces_in_caption_zone,
        shots=inspection.shots,
    )
