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
import queue
import statistics
import subprocess
import threading
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from viralcut.core.logging import get_logger
from viralcut.core.resources import (
    apply_opencv_thread_cap,
    downsample_and_gray_igpu,
    low_priority_worker_context,
    subprocess_priority_kwargs,
)
from viralcut.core.schemas import CropBox, CropKeyframe
from viralcut.vision.crop_planner import (
    MotionLimits,
    ProtectedBox,
    ShotCropSolution,
    choose_best_complete_face_subset,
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
    _nms_detections,
    detect_best_visual_region,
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


def _load_speech_pcm_chunk(
    source_path: Path,
    in_point: float,
    out_point: float,
    *,
    audio_wav_path: str | Path | None = None,
) -> tuple[Any, int] | None:
    """Load mono float32 audio PCM in [in_point, out_point] cleanly.

    Reads directly from IngestStage's cached 16 kHz mono WAV when provided
    (zero subprocess overhead), falling back to a low-priority ffmpeg pipe.
    """
    import numpy as np

    if audio_wav_path is not None:
        wav_p = Path(audio_wav_path)
        if wav_p.is_file():
            try:
                with wave.open(str(wav_p), "rb") as wf:
                    sr = wf.getframerate() or 16000
                    n_ch = wf.getnchannels() or 1
                    sw = wf.getsampwidth() or 2
                    total_f = wf.getnframes()
                    s_f = max(0, min(total_f, int(round(max(0.0, in_point) * sr))))
                    e_f = max(s_f, min(total_f, int(round(max(in_point + 0.1, out_point) * sr))))
                    if e_f > s_f:
                        wf.setpos(s_f)
                        raw = wf.readframes(e_f - s_f)
                        if sw == 2:
                            pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) * np.float32(1.0 / 32768.0)
                        elif sw == 4:
                            pcm = np.frombuffer(raw, dtype=np.int32).astype(np.float32) * np.float32(1.0 / 2147483648.0)
                        else:
                            pcm = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) * np.float32(1.0 / 128.0) - np.float32(1.0)
                        if n_ch > 1 and pcm.size >= n_ch:
                            pcm = pcm[: (pcm.size // n_ch) * n_ch].reshape(-1, n_ch).mean(axis=1)
                        if pcm.size > 0:
                            return pcm, sr
            except Exception:
                pass

    try:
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
        completed = subprocess.run(
            cmd,
            capture_output=True,
            timeout=15.0,
            check=False,
            **subprocess_priority_kwargs(low_priority=True),
        )
        if completed.returncode != 0 or not completed.stdout:
            return None
        pcm = np.frombuffer(completed.stdout, dtype=np.int16).astype(np.float32) * np.float32(1.0 / 32768.0)
        return (pcm, sr) if pcm.size > 0 else None
    except Exception:
        return None


def _compute_speech_energy_from_pcm(
    pcm_info: tuple[Any, int] | None,
    sample_times_rel: list[float],
) -> list[float]:
    if not sample_times_rel:
        return []
    if pcm_info is None:
        return [0.5] * len(sample_times_rel)
    import numpy as np

    pcm, sr = pcm_info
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


def _extract_speech_energy_timeline(
    source_path: Path,
    in_point: float,
    out_point: float,
    sample_times_rel: list[float],
    *,
    audio_wav_path: str | Path | None = None,
) -> list[float]:
    """Extract normalized [0..1] speech RMS energy at each PTS sample time."""
    if not sample_times_rel:
        return []
    pcm_info = _load_speech_pcm_chunk(
        source_path,
        in_point,
        out_point,
        audio_wav_path=audio_wav_path,
    )
    return _compute_speech_energy_from_pcm(pcm_info, sample_times_rel)


def _measure_mouth_activity(
    prev_gray: Any,
    curr_gray: Any,
    det: Detection | FaceBox,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
) -> float:
    """Measure normalized mouth ROI motion minus upper-face head-motion baseline [0..1]."""
    if prev_gray is None or curr_gray is None or prev_gray.shape != curr_gray.shape:
        return 0.0
    try:
        import numpy as np

        h_img, w_img = curr_gray.shape[:2]
        sx = w_img / float(source_width) if source_width and source_width > 0 else 1.0
        sy = h_img / float(source_height) if source_height and source_height > 0 else 1.0
        m_box = getattr(det, "mouth_box", None)
        if m_box is not None:
            mx0 = max(0, int(m_box[0] * sx))
            my0 = max(0, int(m_box[1] * sy))
            mx1 = min(w_img, int((m_box[0] + m_box[2]) * sx))
            my1 = min(h_img, int((m_box[1] + m_box[3]) * sy))
        else:
            mx0 = max(0, int((det.x + det.width * 0.25) * sx))
            mx1 = min(w_img, int((det.x + det.width * 0.75) * sx))
            my0 = max(0, int((det.y + det.height * 0.62) * sy))
            my1 = min(h_img, int((det.y + det.height * 0.90) * sy))
        if mx1 <= mx0 + 4 or my1 <= my0 + 4:
            return 0.0

        roi_prev = prev_gray[my0:my1, mx0:mx1].astype(np.float32)
        roi_curr = curr_gray[my0:my1, mx0:mx1].astype(np.float32)
        mouth_diff = float(np.mean(np.abs(roi_curr - roi_prev)))

        # Subtract upper-forehead rigid head translation / camera motion baseline
        fx0 = max(0, int((det.x + det.width * 0.28) * sx))
        fx1 = min(w_img, int((det.x + det.width * 0.72) * sx))
        fy0 = max(0, int((det.y + det.height * 0.12) * sy))
        fy1 = min(h_img, int((det.y + det.height * 0.34) * sy))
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


def _prepare_sample(
    cv2: Any,
    frame_id: int,
    t_rel: float,
    raw_frame: Any,
    *,
    source_width: int,
    source_height: int,
    rotation: int,
    cut_is_change: bool,
    scene_id: int,
    max_det_width: int = 960,
) -> _DecodedSample:
    """Orient and downscale large (>=1 MP) decoded frames once on unified-memory iGPU UMat."""
    oriented = normalize_frame_orientation(raw_frame, source_width, source_height, rotation=rotation)
    oriented, gray = downsample_and_gray_igpu(oriented, max_width=max_det_width, with_gray=True)
    return _DecodedSample(
        frame_id=frame_id,
        t_rel=t_rel,
        frame=oriented,
        gray=gray,
        cut_is_change=cut_is_change,
        scene_id=scene_id,
    )


def _stream_clip_frames_with_pts(
    path: Path,
    in_point: float,
    out_point: float,
    *,
    source_width: int,
    source_height: int,
    sample_rate_fps: float = 4.0,
    rotation: int = 0,
    emit: Any,
) -> None:
    """Sequentially decode frames in [in_point, out_point] with hard-cut detection and emit samples."""
    import cv2

    apply_opencv_thread_cap()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return

    duration = max(0.1, out_point - in_point)
    step = 1.0 / max(0.5, sample_rate_fps)
    stream_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    if stream_fps <= 1.0 or stream_fps > 240.0:
        stream_fps = 30.0

    # Seek slightly before in_point once so decoder settles cleanly on preceding keyframe
    if in_point > 0.25:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, (in_point - 0.25) * 1000.0))

    cut_detector = HardCutDetector()
    next_keep_t = -1.0
    next_cut_check_t = -1.0
    cut_check_step = 0.16  # ~6 Hz cut scan halves full-frame YUV->BGR decodes vs 12 Hz without missing cuts
    last_pts_abs = -1.0
    frame_idx = 0
    seen_pos_msec_advancing = False
    prev_pos_msec: float | None = None
    last_emitted_t = -1.0
    last_emitted_sid = -1
    last_decoded: tuple[int, float, Any, int] | None = None

    # Cap max raw frames decoded to guard runaway corrupt streams
    max_raw_frames = int(max(300, (duration + 2.0) * min(120.0, stream_fps) + 120))

    try:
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
            due_keep = (last_emitted_t < 0.0 or t_rel >= next_keep_t - 1e-4)
            due_cut = (t_rel >= next_cut_check_t - 1e-4)
            if not due_keep and not due_cut:
                continue

            ret, raw_frame = cap.retrieve()
            if not ret or raw_frame is None:
                continue

            # Run lightweight 160x90 cut check directly on raw_frame; only orient & keep sampled frames.
            cut_dec = cut_detector.evaluate(raw_frame, frame_id=frame_idx, timestamp_s=t_rel)
            next_cut_check_t = t_rel + cut_check_step

            should_sample = due_keep or cut_dec.is_cut
            if should_sample:
                if last_emitted_t >= 0.0 and abs(t_rel - last_emitted_t) < 1e-3 and not cut_dec.is_cut:
                    continue
                smp = _prepare_sample(
                    cv2,
                    frame_idx,
                    t_rel,
                    raw_frame,
                    source_width=source_width,
                    source_height=source_height,
                    rotation=rotation,
                    cut_is_change=cut_dec.is_cut,
                    scene_id=cut_dec.scene_id,
                )
                emit(smp)
                last_emitted_t = t_rel
                last_emitted_sid = cut_dec.scene_id
                next_keep_t = t_rel + step
            last_decoded = (frame_idx, t_rel, raw_frame, cut_dec.scene_id)

        # Ensure tail frame is represented if gap from last sample >= 0.15s
        if last_decoded is not None and last_emitted_t >= 0.0:
            lf_id, lf_t, lf_raw, lf_sid = last_decoded
            if lf_t - last_emitted_t >= 0.15:
                emit(
                    _prepare_sample(
                        cv2,
                        lf_id,
                        lf_t,
                        lf_raw,
                        source_width=source_width,
                        source_height=source_height,
                        rotation=rotation,
                        cut_is_change=(lf_sid != last_emitted_sid),
                        scene_id=lf_sid,
                    )
                )
    finally:
        cap.release()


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
    """Sequentially decode frames in [in_point, out_point] using true PTS & detecting hard cuts."""
    samples: list[_DecodedSample] = []
    _stream_clip_frames_with_pts(
        path,
        in_point,
        out_point,
        source_width=source_width,
        source_height=source_height,
        sample_rate_fps=sample_rate_fps,
        rotation=rotation,
        emit=samples.append,
    )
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
        return max(base_switch_lead_s, 0.80), MotionLimits()

    preset = str((character_focus or {}).get("smoothness_preset") or "ultra_steady").strip().lower()
    rule_stab = str((active_rule or {}).get("stability_mode") or "").strip().lower()

    if rule_stab == "steady_lock" or preset == "ultra_steady":
        return (
            max(base_switch_lead_s, 1.35),
            MotionLimits(
                speed_weight=24.0,
                accel_weight=8.5,
                max_speed_ratio=1.15,
                max_accel_ratio=4.0,
                brief_gap_max_s=1.80,
                deadzone_px=38.0,
            ),
        )
    if preset == "responsive" or rule_stab == "smooth_follow":
        return (
            max(base_switch_lead_s, 0.50),
            MotionLimits(
                speed_weight=10.5,
                accel_weight=3.8,
                max_speed_ratio=2.10,
                max_accel_ratio=6.8,
                brief_gap_max_s=1.30,
                deadzone_px=18.0,
            ),
        )
    # balanced cinema default
    return (
        max(base_switch_lead_s, 0.90),
        MotionLimits(),
    )


def _match_shot_tracks_to_characters(
    shot_samples: list[_DecodedSample],
    shot_tracks: list[dict[int, Detection]],
    profiles: list[dict[str, Any]],
    *,
    source_width: int,
    source_height: int = 0,
) -> dict[int, dict[str, Any]]:
    """Match shot tracks cleanly 1-to-1 against scanned CharacterProfile entries."""
    if not profiles or not shot_tracks:
        return {}

    import numpy as np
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
    sw = max(1, int(source_width))
    sh = max(1, int(source_height)) if source_height > 0 else 0
    for tid, samples_for_tid in track_frames.items():
        vecs: list[list[float]] = []
        for frame, det in samples_for_tid:
            fh, fw = frame.shape[:2]
            sx = fw / float(sw) if fw != sw else 1.0
            sy = (fh / float(sh)) if (sh > 0 and fh != sh) else sx
            vec = compute_face_descriptor(
                frame,
                int(round(det.x * sx)),
                int(round(det.y * sy)),
                max(2, int(round(det.width * sx))),
                max(2, int(round(det.height * sy))),
            )
            if vec:
                vecs.append(vec)
        if vecs:
            mat = np.asarray(vecs, dtype=np.float32)
            mean_vec = mat.mean(axis=0)
            norm = float(np.linalg.norm(mean_vec))
            if norm > 1e-8:
                track_descs[tid] = (mean_vec / norm).tolist()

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
    speaker_switch_lead_s: float = 0.80,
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
        if v["hits"] >= min_hits and statistics.median(v["areas"]) >= max_med_area * 0.22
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
        fg_dets: list[Detection] = []
        fg_tids_present: list[int] = []
        for tid in foreground_tids:
            if tid not in fdict:
                continue
            d = fdict[tid]
            fg_dets.append(d)
            fg_tids_present.append(tid)
            m = mouths.get(tid, 0.0)
            sc_map[tid] = (speech * (0.25 + 2.4 * m)) if speech >= 0.14 else 0.0
        av_scores.append(sc_map)
        if len(fg_dets) >= 2:
            group_checked_frames += 1
            fg_items = [
                ((d.x, d.y, d.width, d.height), float(d.area) * max(0.3, float(d.confidence)))
                for d in fg_dets
            ]
            # Check if ALL present foreground faces fit simultaneously without half-cutting bystanders
            other_face_boxes = [
                (od.x, od.y, od.x + od.width, od.y + od.height)
                for otid, od in fdict.items()
                if otid not in fg_tids_present and od.kind in ("face", "head")
            ]
            # Try standard head margin then snug head margin to see if entire group fits cleanly
            snug_pboxes = [
                expand_face_to_protected_head(
                    d.x, d.y, d.width, d.height, source_width, source_height,
                    kind=d.kind, margin_side=0.09, margin_top=0.18, margin_bottom=0.10, track_id=tid,
                )
                for tid, d in zip(fg_tids_present, fg_dets, strict=False)
            ]
            u_snug = union_protected_boxes(snug_pboxes)
            if u_snug is not None and compute_feasible_interval_for_union(u_snug, source_width, source_height, crop_width, crop_height) is not None:
                if not other_face_boxes:
                    group_fits_frames += 1
                else:
                    chosen_all, _, _, zero_hc_all, _ = choose_best_complete_face_subset(
                        fg_items + [((bx0, by0, bx1 - bx0, by1 - by0), 0.1) for bx0, by0, bx1, by1 in other_face_boxes],
                        source_width,
                        source_height,
                        crop_width,
                        crop_height,
                    )
                    if set(range(len(fg_items))).issubset(set(chosen_all)) and zero_hc_all:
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
    is_clear_dialogue = (
        not whole_group_usually_fits
        and leader_tid is not None
        and (clear_speech_frames / max(1, n)) >= 0.30
    )
    if override and override.framing_mode in ("single_speaker", "cropped", "crop_only") and leader_tid is not None:
        is_clear_dialogue = True
    primary_tid = max(
        foreground_tids,
        key=lambda tid: (stats[tid]["face_hits"], stats[tid]["hits"], statistics.median(stats[tid]["areas"])),
    )

    # When < 4 faces are detected in a wide shot (or full-bleed crop mode is forced on 4+),
    # NEVER center blindly between far faces or drop < 4 faces to blurred_fit: instead elect
    # the largest complete face subset fitting cleanly inside crop_width without cutting any face in half.
    elected_subset: set[int] | None = None
    if (not is_clear_dialogue) and (not whole_group_usually_fits):
        use_subset_crop = (len(foreground_tids) < 4) or (not allow_padded_fallback)
        if use_subset_crop:
            subset_votes: dict[frozenset[int], int] = {}
            subset_scores: dict[frozenset[int], float] = {}
            subset_zero_hc: dict[frozenset[int], int] = {}
            for fi in range(n):
                fdict = shot_tracks[fi]
                frame_tids = [tid for tid in foreground_ltr if tid in fdict]
                if not frame_tids:
                    continue
                extra_tids = [
                    tid for tid, d in sorted(fdict.items(), key=lambda kv: kv[1].center_x)
                    if tid not in frame_tids and d.kind in ("face", "head")
                ]
                all_frame_tids = frame_tids + extra_tids
                items = [
                    (
                        (fdict[tid].x, fdict[tid].y, fdict[tid].width, fdict[tid].height),
                        (float(fdict[tid].area) * max(0.3, float(fdict[tid].confidence)))
                        if tid in frame_tids
                        else float(fdict[tid].area) * 0.25,
                    )
                    for tid in all_frame_tids
                ]
                prio = (all_frame_tids.index(leader_tid),) if (leader_tid is not None and leader_tid in all_frame_tids) else ()
                chosen_idxs, _, _, zero_hc, _ = choose_best_complete_face_subset(
                    items,
                    source_width,
                    source_height,
                    crop_width,
                    crop_height,
                    priority_indices=prio,
                )
                picked_fg = frozenset(all_frame_tids[idx] for idx in chosen_idxs if all_frame_tids[idx] in frame_tids)
                if not picked_fg and chosen_idxs:
                    picked_fg = frozenset(all_frame_tids[idx] for idx in chosen_idxs)
                if picked_fg:
                    subset_votes[picked_fg] = subset_votes.get(picked_fg, 0) + 1
                    subset_zero_hc[picked_fg] = subset_zero_hc.get(picked_fg, 0) + (1 if zero_hc else 0)
                    sc_tot = sum(float(fdict[t].area) * max(0.3, float(fdict[t].confidence)) for t in picked_fg if t in fdict)
                    subset_scores[picked_fg] = subset_scores.get(picked_fg, 0.0) + sc_tot

            if subset_votes:
                # Filter out multi-face candidates that cannot stay feasible together across >= 75% of frames
                total_voted = max(1, sum(subset_votes.values()))
                eligible = [
                    sk for sk, vt in subset_votes.items()
                    if len(sk) == 1 or (vt / total_voted) >= 0.65
                ] or list(subset_votes.keys())
                best_sk = max(
                    eligible,
                    key=lambda sk: (
                        1 if subset_zero_hc.get(sk, 0) >= max(1, subset_votes[sk] // 2) else 0,
                        len(sk),
                        1 if (leader_tid is not None and leader_tid in sk) else 0,
                        subset_votes[sk],
                        1 if primary_tid in sk else 0,
                        subset_scores.get(sk, 0.0),
                    ),
                )
                elected_subset = set(best_sk)
            else:
                elected_subset = {primary_tid}

    req_per_frame = []
    for fi in range(n):
        fdict = shot_tracks[fi]
        present_fg = [tid for tid in foreground_ltr if tid in fdict]
        if is_clear_dialogue and leaders_per_frame[fi] is not None and leaders_per_frame[fi] in fdict:
            req_per_frame.append([leaders_per_frame[fi]])  # type: ignore[list-item]
        elif whole_group_usually_fits and present_fg:
            req_per_frame.append(present_fg)
        elif elected_subset is not None:
            chosen = [tid for tid in foreground_ltr if tid in elected_subset and tid in fdict]
            if chosen:
                req_per_frame.append(chosen)
            elif primary_tid in fdict:
                req_per_frame.append([primary_tid])
            elif present_fg:
                req_per_frame.append([present_fg[0]])
            else:
                req_per_frame.append([next(iter(fdict))] if fdict else [])
        elif present_fg:
            # 4+ wide group in auto mode -> keep all foreground faces protected for clean blurred-fit layout
            req_per_frame.append(present_fg)
        else:
            req_per_frame.append(list(fdict.keys()))

    return req_per_frame, leaders_per_frame, switches, len(foreground_tids) >= 2


def inspect_clip_framing(
    source_path: str | Path,
    *,
    in_point: float,
    out_point: float,
    source_width: int,
    source_height: int,
    target_width: int = 1080,
    target_height: int = 1920,
    sample_rate_fps: float = 3.0,
    smoothing: float = 0.80,
    override: CropOverride | None = None,
    rotation: int = 0,
    speaker_switch_lead_s: float = 0.80,
    max_gap_interpolate_s: float = 0.90,
    character_focus: dict[str, Any] | None = None,
    audio_wav_path: str | Path | None = None,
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

    duration = max(0.1, out_point - in_point)
    rebased_rules = _rebase_timeline_rules(character_focus, in_point, out_point)
    character_profiles = list((character_focus or {}).get("characters") or [])
    raw_selected_ids = (character_focus or {}).get("selected_character_ids") or []
    selected_character_ids: set[str] = {str(cid) for cid in raw_selected_ids if cid}
    rule_cuts = sorted({
        round(t_val, 4)
        for r in rebased_rules
        for t_val in (r["rel_start"], r["rel_end"])
        if 0.05 < t_val < duration - 0.05
    }) if rebased_rules else []

    # Overlap speech audio loading (cached WAV or low-priority FFmpeg) concurrently with frame decode,
    # and overlap frame decode (4-slot bounded ring queue) with YuNet detection so memory stays flat (~12 MB).
    frame_q: queue.Queue[Any] = queue.Queue(maxsize=4)
    _SENTINEL = object()
    decode_errors: list[Exception] = []

    def _decode_producer() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                _stream_clip_frames_with_pts(
                    path,
                    in_point,
                    out_point,
                    source_width=source_width,
                    source_height=source_height,
                    sample_rate_fps=sample_rate_fps,
                    rotation=rotation,
                    emit=frame_q.put,
                )
        except Exception as exc:  # pragma: no cover - surfaced below
            decode_errors.append(exc)
        finally:
            frame_q.put(_SENTINEL)

    with (
        ThreadPoolExecutor(max_workers=1) as audio_exec,
        low_priority_worker_context(low_priority=True),
    ):
        speech_fut: Future[tuple[Any, int] | None] = audio_exec.submit(
            _load_speech_pcm_chunk,
            path,
            in_point,
            out_point,
            audio_wav_path=audio_wav_path,
        )
        prod_thread = threading.Thread(target=_decode_producer, daemon=True, name="vc-frame-dec")
        prod_thread.start()

        # Stream detection & per-shot state assembly directly as frames arrive (zero full-clip frame retention!)
        tracker = ByteStyleTracker(
            max_gap_s=max_gap_interpolate_s,
            max_lost_s=max(1.45, max_gap_interpolate_s + 0.55),
        )
        src_diag = math.hypot(source_width, source_height)
        total_face_hits = 0
        total_person_hits = 0
        total_motion_hits = 0
        total_visual_hits = 0

        streamed_shots: list[dict[str, Any]] = []
        samples_meta: list[_DecodedSample] = []

        cur_samples: list[_DecodedSample] = []
        cur_tracks: list[dict[int, Detection]] = []
        cur_mouths: list[dict[int, float]] = []
        cur_fallbacks: list[Detection | None] = []
        cur_char_vecs: dict[int, list[list[float]]] = {}
        cur_char_xs: dict[int, list[float]] = {}
        prev_shot_gray: Any = None
        yunet_hit_count = 0
        shot_haar_confirmed = False
        shot_empty_streak = 0
        cur_shot_scene_id = 0

        def _flush_cur_shot(next_t_rel: float | None) -> None:
            nonlocal prev_shot_gray, yunet_hit_count, shot_haar_confirmed, shot_empty_streak
            if not cur_samples:
                return
            streamed_shots.append(
                {
                    "samples": list(cur_samples),
                    "tracks": list(cur_tracks),
                    "mouths": list(cur_mouths),
                    "fallbacks": list(cur_fallbacks),
                    "char_vecs": dict(cur_char_vecs),
                    "char_xs": dict(cur_char_xs),
                    "scene_id": cur_shot_scene_id,
                    "start_t": cur_samples[0].t_rel if streamed_shots else 0.0,
                    "end_t": next_t_rel if next_t_rel is not None else duration,
                }
            )
            cur_samples.clear()
            cur_tracks.clear()
            cur_mouths.clear()
            cur_fallbacks.clear()
            cur_char_vecs.clear()
            cur_char_xs.clear()
            prev_shot_gray = None
            yunet_hit_count = 0
            shot_haar_confirmed = False
            shot_empty_streak = 0

        while True:
            item = frame_q.get()
            if item is _SENTINEL:
                break
            smp: _DecodedSample = item
            if cur_samples:
                prev_smp = cur_samples[-1]
                crossed_rule = bool(
                    rule_cuts and any(prev_smp.t_rel < rc <= smp.t_rel for rc in rule_cuts)
                )
                if smp.scene_id != prev_smp.scene_id or smp.cut_is_change or crossed_rule:
                    _flush_cur_shot(smp.t_rel)
                    cur_shot_scene_id = smp.scene_id
                    tracker.reset_scene(cur_shot_scene_id)
            else:
                cur_shot_scene_id = smp.scene_id
                tracker.reset_scene(cur_shot_scene_id)

            local_i = len(cur_samples)
            is_cut_first = (local_i == 0)
            periodic_hr = (local_i % 4 == 0) and (shot_empty_streak < 2 or bool(tracker.active_tracks))
            raw_dets = detect_faces_multi(
                smp.frame,
                source_width=source_width,
                source_height=source_height,
                high_res=(is_cut_first or periodic_hr),
                allow_haar=(is_cut_first or (periodic_hr and yunet_hit_count == 0)),
            )

            # Recover ANY active missing tracks (co-hosts / turned heads), even if another person was detected
            recovery_tracks = tracker.needs_gap_recovery(smp.t_rel)
            missing_tracks = [
                tr
                for tr in recovery_tracks
                if not any(
                    math.hypot(d.center_x - (tr.predict_box(smp.t_rel)[0] + tr.predict_box(smp.t_rel)[2] / 2.0),
                               d.center_y - (tr.predict_box(smp.t_rel)[1] + tr.predict_box(smp.t_rel)[3] / 2.0))
                    < max(70.0, max(d.width, tr.box.width) * 1.15)
                    for d in raw_dets
                )
            ]
            if missing_tracks:
                for tr in missing_tracks:
                    px, py, pw, ph = tr.predict_box(smp.t_rel)
                    roi_pad_w = max(200, int(pw * 3.2))
                    roi_pad_h = max(200, int(ph * 3.2))
                    roi_box = (
                        int(px + pw * 0.5 - roi_pad_w * 0.5),
                        int(py + ph * 0.5 - roi_pad_h * 0.5),
                        roi_pad_w,
                        roi_pad_h,
                    )
                    rec_dets = detect_faces_multi(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        high_res=True,
                        roi=roi_box,
                        allow_haar=True,
                        score_threshold=0.28,
                    )
                    if not rec_dets and local_i % 3 == 0:
                        ub_cands = detect_upper_bodies(
                            smp.frame,
                            source_width=source_width,
                            source_height=source_height,
                            include_hog=False,
                        )
                        rx0, ry0, rw0, rh0 = roi_box
                        rec_dets = [
                            u for u in ub_cands
                            if rx0 <= u.center_x <= rx0 + rw0 and ry0 <= u.center_y <= ry0 + rh0
                        ]
                    raw_dets.extend(rec_dets)
                if raw_dets:
                    raw_dets = _nms_detections(raw_dets, iou_thresh=0.35)

            if not raw_dets:
                if not (is_cut_first or periodic_hr) and (shot_empty_streak < 2 or tracker.active_tracks):
                    raw_dets = detect_faces_multi(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        high_res=False,
                        allow_haar=False,
                        score_threshold=0.30,
                    )
                strong_yunet_confirmed = yunet_hit_count >= 2
                if not raw_dets and shot_empty_streak < 2 and (not strong_yunet_confirmed or recovery_tracks or local_i <= 1 or shot_haar_confirmed):
                    raw_dets = detect_faces_multi(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        high_res=True,
                        allow_haar=True,
                    )
                    if raw_dets:
                        shot_haar_confirmed = True
                if not raw_dets and not tracker.active_tracks and not strong_yunet_confirmed and local_i == 0:
                    ub_dets = detect_upper_bodies(
                        smp.frame,
                        source_width=source_width,
                        source_height=source_height,
                        include_hog=False,
                    )
                    raw_dets.extend(ub_dets)

            shot_empty_streak = 0 if raw_dets else (shot_empty_streak + 1)

            if any(d.source.startswith("yunet") and d.confidence >= 0.55 for d in raw_dets):
                yunet_hit_count += 2
            elif any(d.source.startswith("yunet") for d in raw_dets):
                yunet_hit_count += 1

            tracked_map = tracker.update(
                raw_dets,
                t=smp.t_rel,
                frame_id=smp.frame_id,
                scene_id=cur_shot_scene_id,
                source_diag=src_diag,
            )

            fb_det: Detection | None = None
            if not tracked_map:
                if raw_dets:
                    fb_det = max(raw_dets, key=lambda d: (d.confidence, d.area))
                    total_person_hits += 1
                elif yunet_hit_count == 0 and prev_shot_gray is not None and prev_shot_gray.shape == smp.gray.shape:
                    import cv2

                    diff = cv2.absdiff(prev_shot_gray, smp.gray)
                    fh_d, fw_d = diff.shape[:2]
                    sd = min(1.0, 480.0 / max(1, fw_d))
                    sx_m = source_width / float(max(1, fw_d))
                    sy_m = source_height / float(max(1, fh_d))
                    small_diff = cv2.resize(diff, (max(32, int(fw_d * sd)), max(32, int(fh_d * sd)))) if sd < 1.0 else diff
                    _, thresh = cv2.threshold(small_diff, 22, 255, cv2.THRESH_BINARY)
                    contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    if contours:
                        largest = max(contours, key=cv2.contourArea)
                        if cv2.contourArea(largest) > 220:
                            rx, ry, rw, rh = cv2.boundingRect(largest)
                            mx = max(0, int(rx / sd * sx_m))
                            my = max(0, int(ry / sd * sy_m))
                            mw = min(source_width - mx, max(16, int(rw / sd * sx_m)))
                            mh = min(source_height - my, max(16, int(rh / sd * sy_m)))
                            if mw <= source_width * 0.65 and (mw * mh) <= source_width * source_height * 0.45:
                                fb_det = Detection(x=mx, y=my, width=mw, height=mh, confidence=0.5, kind="motion", source="motion")
                                total_motion_hits += 1

                if fb_det is None and yunet_hit_count == 0 and smp.frame is not None:
                    sal_det = detect_best_visual_region(
                        smp.frame,
                        prev_gray=prev_shot_gray,
                        source_width=source_width,
                        source_height=source_height,
                        target_aspect=target_aspect,
                    )
                    if sal_det is not None:
                        fb_det = sal_det
                        total_visual_hits += 1

            mouths_here: dict[int, float] = {}
            for tid, det in tracked_map.items():
                if det.kind == "face":
                    mouths_here[tid] = _measure_mouth_activity(
                        prev_shot_gray,
                        smp.gray,
                        det,
                        source_width=source_width,
                        source_height=source_height,
                    )
                    total_face_hits += 1
                elif det.kind in ("upper_body", "person"):
                    total_person_hits += 1

                if character_profiles and smp.frame is not None:
                    cur_char_xs.setdefault(tid, []).append(det.center_x / max(1, source_width))
                    c_vecs = cur_char_vecs.setdefault(tid, [])
                    if len(c_vecs) < 5:
                        from viralcut.vision.character_scanner import compute_face_descriptor

                        fh_f, fw_f = smp.frame.shape[:2]
                        sx_f = fw_f / float(max(1, source_width))
                        sy_f = fh_f / float(max(1, source_height))
                        vec = compute_face_descriptor(
                            smp.frame,
                            int(round(det.x * sx_f)),
                            int(round(det.y * sy_f)),
                            max(2, int(round(det.width * sx_f))),
                            max(2, int(round(det.height * sy_f))),
                        )
                        if vec:
                            c_vecs.append(vec)

            prev_shot_gray = smp.gray
            # Drop heavy pixel arrays immediately after inline processing to keep peak RAM < 15 MB.
            smp.frame = None
            smp.gray = None

            samples_meta.append(smp)
            cur_samples.append(smp)
            cur_tracks.append(tracked_map)
            cur_mouths.append(mouths_here)
            cur_fallbacks.append(fb_det)

        _flush_cur_shot(None)
        prod_thread.join(timeout=2.0)
        pcm_info = speech_fut.result()

    if decode_errors and not samples_meta:
        _logger.warning("Video decoding failed during framing inspection: %s", decode_errors[0])

    if not samples_meta:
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

    samples = samples_meta
    sample_times_all = [s.t_rel for s in samples]
    speech_energy_all = _compute_speech_energy_from_pcm(pcm_info, sample_times_all)

    bias_x = float(override.focal_bias_x) if override else 0.0
    focus_used_ids: list[str] = []
    focus_used_seen: set[str] = set()

    all_shots: list[ShotCropSolution] = []
    all_observations: list[FaceObservation] = []
    all_keyframes: list[CropKeyframe] = []
    total_switches = 0
    any_two_person = False
    low_face_frames = 0
    total_clipped_subjects = 0

    speech_cursor = 0
    for shot_idx, s_data in enumerate(streamed_shots):
        shot_samples = s_data["samples"]
        shot_tracks = s_data["tracks"]
        shot_mouths = s_data["mouths"]
        shot_fallback_dets = s_data["fallbacks"]
        shot_len = len(shot_samples)
        shot_speech = speech_energy_all[speech_cursor : speech_cursor + shot_len]
        speech_cursor += shot_len
        shot_scene_id = int(s_data["scene_id"])
        shot_start_t = float(s_data["start_t"])
        shot_end_t = float(s_data["end_t"])

        # Interpolate short <= 0.90s detection gaps and backfill brief opening warmup misses
        shot_times = [s.t_rel for s in shot_samples]
        interpolate_track_gaps(shot_times, shot_tracks, max_gap_s=max_gap_interpolate_s)
        if len(shot_times) >= 2:
            all_tids = {tid for ft in shot_tracks for tid in ft}
            for tid in all_tids:
                obs_idx = [idx for idx, ft in enumerate(shot_tracks) if tid in ft]
                if len(obs_idx) >= 2 and obs_idx[0] > 0:
                    first_i = obs_idx[0]
                    if shot_times[first_i] - shot_times[0] <= 0.45:
                        d0 = shot_tracks[first_i][tid]
                        for b_i in range(first_i):
                            shot_tracks[b_i][tid] = Detection(
                                x=d0.x, y=d0.y, width=d0.width, height=d0.height,
                                confidence=d0.confidence * 0.9, kind=d0.kind, source="interpolated",
                            )

        active_rule = _active_rule_for_shot(rebased_rules, shot_start_t, shot_end_t)
        shot_switch_lead, shot_motion_limits = _resolve_smoothness_settings(
            character_focus,
            active_rule,
            speaker_switch_lead_s,
        )
        track_character_map: dict[int, dict[str, Any]] = {}
        if character_profiles:
            import numpy as np
            from viralcut.vision.character_scanner import descriptor_similarity

            char_vecs_map: dict[int, list[list[float]]] = s_data["char_vecs"]
            char_xs_map: dict[int, list[float]] = s_data["char_xs"]
            track_descs_f: dict[int, list[float]] = {}
            for tid, vecs in char_vecs_map.items():
                if vecs:
                    mat = np.asarray(vecs, dtype=np.float32)
                    mv = mat.mean(axis=0)
                    nm = float(np.linalg.norm(mv))
                    if nm > 1e-8:
                        track_descs_f[tid] = (mv / nm).tolist()
            cands: list[tuple[float, int, dict[str, Any]]] = []
            for tid, xs in char_xs_map.items():
                med_x = statistics.median(xs)
                t_desc = track_descs_f.get(tid) or []
                for prof in character_profiles:
                    pid = prof.get("id")
                    if not pid:
                        continue
                    p_desc = prof.get("descriptor") or []
                    p_x = float(prof.get("avg_x_ratio", 0.5))
                    spatial_prox = max(0.0, 1.0 - abs(med_x - p_x) * 2.2)
                    if t_desc and p_desc and len(t_desc) == len(p_desc):
                        sim = descriptor_similarity(t_desc, p_desc)
                        if sim >= 0.42:
                            cands.append((sim * 0.92 + spatial_prox * 0.08, tid, prof))
                    elif abs(med_x - p_x) <= 0.34:
                        cands.append((0.65 + spatial_prox * 0.30, tid, prof))
            cands.sort(key=lambda item: item[0], reverse=True)
            used_chars: set[str] = set()
            for _sc, tid, prof in cands:
                cid = str(prof["id"])
                if tid in track_character_map or cid in used_chars:
                    continue
                track_character_map[tid] = {"id": cid, "name": str(prof.get("name") or cid)}
                used_chars.add(cid)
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

        # Build per-frame protected head boxes, unselected half-cut guard boxes, & unions
        shot_unions: list[tuple[int, int, int, int] | None] = []
        shot_prefs: list[tuple[float, float] | None] = []
        shot_excluded_faces: list[list[tuple[int, int, int, int]]] = []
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
        shot_has_visual = any(fb is not None and fb.kind == "visual" for fb in shot_fallback_dets)

        for local_i, smp in enumerate(shot_samples):
            fdict = shot_tracks[local_i]
            mouths = shot_mouths[local_i]
            speech = shot_speech[local_i] if local_i < len(shot_speech) else 0.0
            leader_tid = leaders_per_frame[local_i]
            req_tids = set(req_tids_per_frame[local_i]) if local_i < len(req_tids_per_frame) else set()

            boxes_ui: list[FaceBox] = []
            required_pboxes: list[ProtectedBox] = []
            required_raw_dets: list[Detection] = []
            required_det_tids: list[int] = []
            excluded_raw_boxes: list[tuple[int, int, int, int]] = []
            max_frame_face_area = max(
                (d.area for d in fdict.values() if d.kind in ("face", "head")),
                default=0,
            )
            active_idx: int | None = None

            # Deterministic LTR sorting for consistent UI ordering
            ordered_items = sorted(fdict.items(), key=lambda kv: kv[1].center_x)
            for ui_idx, (tid, det) in enumerate(ordered_items):
                if det.kind == "face":
                    hb = expand_face_to_protected_head(
                        det.x, det.y, det.width, det.height,
                        source_width, source_height,
                        kind=det.kind,
                        margin_side=0.26,
                        margin_top=0.35,
                        margin_bottom=0.22,
                        track_id=tid,
                    )
                else:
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
                    required_raw_dets.append(det)
                    required_det_tids.append(tid)
                    if char_info and char_info["id"] not in focus_used_seen:
                        focus_used_seen.add(char_info["id"])
                        focus_used_ids.append(char_info["id"])
                    if leader_tid == tid or active_idx is None:
                        active_idx = ui_idx
                elif det.kind in ("face", "head") and (
                    max_frame_face_area <= 0 or det.area >= max_frame_face_area * 0.18
                ):
                    excluded_raw_boxes.append(
                        (
                            max(0, int(det.x)),
                            max(0, int(det.y)),
                            min(source_width, int(det.x + det.width)),
                            min(source_height, int(det.y + det.height)),
                        )
                    )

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

            # Single-subject close-up protection: never slice off part of a complete face when
            # crop_width can fit the raw face; only trim excess outer margin when safe, or let
            # padded blurred-fit handle true ultra-close faces in auto mode.
            if len(required_pboxes) == 1:
                only_pb = required_pboxes[0]
                if only_pb.width > crop_width or only_pb.height > crop_height:
                    raw_det = required_raw_dets[0] if required_raw_dets else None
                    raw_fits_w = (raw_det is None) or (int(round(raw_det.width * 1.12)) <= crop_width - 8)
                    raw_fits_h = (raw_det is None) or (int(round(raw_det.height * 1.12)) <= crop_height - 8)
                    if (not allow_padded_fallback) or (raw_fits_w and raw_fits_h):
                        max_pw = max(32, crop_width - 8)
                        max_ph = max(32, crop_height - 8)
                        min_safe_w = int(round(raw_det.width * 1.10)) if (raw_det and allow_padded_fallback) else 32
                        new_w = max(min(max_pw, min_safe_w), min(only_pb.width, max_pw))
                        new_h = min(only_pb.height, max_ph)
                        cx = raw_det.center_x if raw_det else only_pb.center_x
                        cy = raw_det.center_y if raw_det else only_pb.center_y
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
            # If >= 2 faces fit together cleanly inside crop_width only under snug head margins
            # (instead of +26% generous hair padding), adopt snug protected boxes. When faces walk
            # apart mid-shot in a < 4 group (or cropped mode), resolve cleanly to complete subset
            # rather than forcing padded layout or half-cutting faces!
            if union_b is not None and len(required_pboxes) >= 2 and required_raw_dets:
                if compute_feasible_interval_for_union(union_b, source_width, source_height, crop_width, crop_height, align=2) is None:
                    snug_boxes = [
                        expand_face_to_protected_head(
                            d.x, d.y, d.width, d.height,
                            source_width, source_height,
                            kind=d.kind, margin_side=0.09, margin_top=0.18, margin_bottom=0.10,
                            track_id=tid,
                        )
                        for tid, d in zip(required_det_tids, required_raw_dets, strict=False)
                    ]
                    snug_u = union_protected_boxes(snug_boxes)
                    if snug_u is not None and compute_feasible_interval_for_union(snug_u, source_width, source_height, crop_width, crop_height, align=2) is not None:
                        union_b = snug_u
                    elif (len(fdict) < 4) or (not allow_padded_fallback):
                        items_f = [
                            ((d.x, d.y, d.width, d.height), float(d.area) * max(0.3, float(d.confidence)))
                            for d in required_raw_dets
                        ]
                        prio_f = (
                            (required_det_tids.index(leader_tid),)
                            if (leader_tid is not None and leader_tid in required_det_tids)
                            else ()
                        )
                        sub_idx, sub_u, _, _, _ = choose_best_complete_face_subset(
                            items_f,
                            source_width,
                            source_height,
                            crop_width,
                            crop_height,
                            priority_indices=prio_f,
                        )
                        if sub_idx and sub_u is not None:
                            sub_set = set(sub_idx)
                            for k_i, k_det in enumerate(required_raw_dets):
                                if k_i not in sub_set and k_det.kind in ("face", "head"):
                                    excluded_raw_boxes.append(
                                        (
                                            max(0, int(k_det.x)),
                                            max(0, int(k_det.y)),
                                            min(source_width, int(k_det.x + k_det.width)),
                                            min(source_height, int(k_det.y + k_det.height)),
                                        )
                                    )
                            union_b = sub_u
            if union_b is not None:
                if union_b[3] > source_height * 0.72:
                    low_face_frames += 1
                shot_unions.append(union_b)
                shot_prefs.append(((union_b[0] + union_b[2]) / 2.0 + bias_x, (union_b[1] + union_b[3]) / 2.0))
            else:
                shot_unions.append(None)
                shot_prefs.append(None)

            shot_excluded_faces.append(excluded_raw_boxes)
            shot_face_boxes.append(boxes_ui)
            shot_active_indices.append(active_idx)

        # Detect sustained intra-shot speaker switches / true whip cuts (ignore 1-frame detection blips)
        internal_cuts: list[int] = []
        n_shot = len(shot_samples)
        for local_i in range(1, n_shot):
            prev_tids = set(req_tids_per_frame[local_i - 1]) if local_i - 1 < len(req_tids_per_frame) else set()
            curr_tids = set(req_tids_per_frame[local_i]) if local_i < len(req_tids_per_frame) else set()
            u_prev = shot_unions[local_i - 1]
            u_curr = shot_unions[local_i]
            if u_prev is None or u_curr is None:
                continue
            cx_prev = 0.5 * (u_prev[0] + u_prev[2])
            cx_curr = 0.5 * (u_curr[0] + u_curr[2])
            dt_step = shot_samples[local_i].t_rel - shot_samples[local_i - 1].t_rel
            speaker_switch_jump = prev_tids and curr_tids and prev_tids != curr_tids and abs(cx_curr - cx_prev) >= crop_width * 0.42
            instant_whip_jump = dt_step <= 0.35 and abs(cx_curr - cx_prev) >= crop_width * 0.58
            if speaker_switch_jump or instant_whip_jump:
                # Confirm the jump doesn't immediately snap back on the very next frame (anti-chatter)
                persists = True
                if local_i + 1 < n_shot and shot_unions[local_i + 1] is not None:
                    u_nxt = shot_unions[local_i + 1]
                    assert u_nxt is not None
                    cx_nxt = 0.5 * (u_nxt[0] + u_nxt[2])
                    if abs(cx_nxt - cx_prev) < abs(cx_nxt - cx_curr) * 0.85:
                        persists = False
                if persists:
                    internal_cuts.append(local_i)

        # Zero-phase temporal [0.2, 0.6, 0.2] smoothing on preferred focal centers within continuous spans
        if len(shot_prefs) >= 3:
            cut_set = set(internal_cuts)
            smoothed_prefs: list[tuple[float, float] | None] = list(shot_prefs)
            for local_i in range(1, len(shot_prefs) - 1):
                if local_i in cut_set or (local_i + 1) in cut_set:
                    continue
                p_prev = shot_prefs[local_i - 1]
                p_curr = shot_prefs[local_i]
                p_next = shot_prefs[local_i + 1]
                if p_prev is not None and p_curr is not None and p_next is not None:
                    smoothed_prefs[local_i] = (
                        0.2 * p_prev[0] + 0.6 * p_curr[0] + 0.2 * p_next[0],
                        0.2 * p_prev[1] + 0.6 * p_curr[1] + 0.2 * p_next[1],
                    )
            shot_prefs = smoothed_prefs

        protecting_multiple = any(len(req) >= 2 for req in req_tids_per_frame)
        shot_mode = (
            "active_speaker" if (shot_has_faces and switches > 0)
            else "group_center" if (shot_has_faces and protecting_multiple)
            else "face" if shot_has_faces
            else "person" if shot_has_person
            else "motion" if shot_has_motion
            else "visual_saliency" if shot_has_visual
            else "center_fallback"
        )
        effective_limits = (
            MotionLimits(
                speed_weight=26.0,
                accel_weight=9.0,
                max_speed_ratio=1.10,
                max_accel_ratio=3.8,
                brief_gap_max_s=2.0,
                deadzone_px=38.0,
            )
            if (not shot_has_faces and (shot_has_visual or shot_has_motion) and not character_focus and not active_rule)
            else shot_motion_limits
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
            limits=effective_limits,
            allow_padded_fallback=allow_padded_fallback,
            internal_cut_indices=internal_cuts,
            excluded_face_boxes=shot_excluded_faces,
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
        elif total_visual_hits > 0:
            tracking_mode = "visual_saliency"
            fallback_reason = fallback_reason or "No faces detected — framing around best salient visuals."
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
    sample_rate_fps: float = 3.0,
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
    sample_rate_fps: float = 3.0,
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
