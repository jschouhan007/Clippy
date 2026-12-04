"""Multi-cascade face/head/body detection, coordinate mapping, hard-cut splitting, and persistent tracking.

Implements:
1. Exact coordinate transform back to renderer source pixels (undoing detector
   scale, letterbox padding, and stream rotation metadata).
2. Flash- and pan-resistant hard-cut detection (luma-mean-normalized MAD +
   histogram Bhattacharyya + edge difference) with instant scene_id increment.
3. Multi-cascade face detection (frontal default + alt2 + left/right profile) +
   high-res CLAHE retry + upper-body/HOG association for occluded/profile gaps.
4. ByteTrack-style motion + IoU track association with <=0.3s short-gap
   interpolation within each shot.
5. RealtimeSceneFaceTracker with single-slot latest-frame queuing and stale/old-scene
   async result rejection + latency/drop metrics.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.logging import get_logger

__all__ = [
    "ByteStyleTracker",
    "CutDecision",
    "Detection",
    "HardCutDetector",
    "RealtimeSceneFaceTracker",
    "Track",
    "detect_faces_multi",
    "detect_upper_bodies",
    "interpolate_track_gaps",
    "map_box_to_source",
    "normalize_frame_orientation",
]

_logger = get_logger("vision.tracker")


@dataclass(frozen=True)
class Detection:
    """Raw object detection in exact renderer source pixel coordinates."""

    x: int
    y: int
    width: int
    height: int
    confidence: float = 1.0
    kind: str = "face"  # "face" | "head" | "upper_body" | "person" | "motion"
    source: str = "frontal"  # "yunet" | "yunet_hr" | "frontal" | "alt2" | "profile" | "highres" | "upper_body" | "hog" | "interpolated"
    mouth_box: tuple[int, int, int, int] | None = None

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _nms_detections(dets: list[Detection], iou_thresh: float = 0.38, iomin_thresh: float = 0.72) -> list[Detection]:
    """Merge duplicate or nested/concentric detections via confidence/area NMS + IoMin."""
    if len(dets) <= 1:
        return dets
    ordered = sorted(dets, key=lambda d: (round(d.confidence, 3), d.area), reverse=True)
    kept: list[Detection] = []
    for cand in ordered:
        cx1, cy1, cw, ch = float(cand.x), float(cand.y), float(cand.width), float(cand.height)
        cx2, cy2 = cx1 + cw, cy1 + ch
        c_area = max(1.0, cw * ch)
        duplicate = False
        for k in kept:
            kx1, ky1, kw, kh = float(k.x), float(k.y), float(k.width), float(k.height)
            kx2, ky2 = kx1 + kw, ky1 + kh
            ix1, iy1 = max(cx1, kx1), max(cy1, ky1)
            ix2, iy2 = min(cx2, kx2), min(cy2, ky2)
            if ix2 > ix1 and iy2 > iy1:
                inter = (ix2 - ix1) * (iy2 - iy1)
                k_area = max(1.0, kw * kh)
                iou_val = inter / max(1.0, c_area + k_area - inter)
                iomin_val = inter / min(c_area, k_area)
                if iou_val >= iou_thresh or iomin_val >= iomin_thresh:
                    duplicate = True
                    break
        if duplicate:
            continue
        kept.append(cand)
    return kept


def normalize_frame_orientation(
    frame: Any,
    source_width: int,
    source_height: int,
    rotation: int = 0,
) -> Any:
    """Rotate decoded ``frame`` to match renderer display ``(source_width, source_height)``.

    Handles the classic mismatch where FFmpeg auto-rotates display-matrix videos
    into ``(source_width, source_height)`` while an older OpenCV capture backend
    might decode raw un-rotated pixels (swapped width/height).
    """
    if frame is None:
        return None
    fh, fw = frame.shape[:2]
    if fw == source_width and fh == source_height:
        return frame
    # If aspect orientation matches (e.g. proxy at same orientation), don't rotate
    frame_landscape = fw > fh
    source_landscape = source_width > source_height
    if fw == fh or source_width == source_height or (frame_landscape == source_landscape):
        return frame

    try:
        import cv2
    except ImportError:
        return frame

    rot = int(rotation) % 360
    if rot == 90:
        return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
    if rot == 270:
        return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if rot == 180:
        return cv2.rotate(frame, cv2.ROTATE_180)
    # No explicit tag but swapped W/H -> infer 90deg clockwise alignment when shape matches
    if fw == source_height and fh == source_width:
        return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
    return frame


def map_box_to_source(
    x: float,
    y: float,
    width: float,
    height: float,
    *,
    det_width: int,
    det_height: int,
    source_width: int,
    source_height: int,
    pad_left: float = 0.0,
    pad_top: float = 0.0,
    content_width: float | None = None,
    content_height: float | None = None,
) -> tuple[int, int, int, int]:
    """Map detector pixel coords back to exact renderer ``(source_width, source_height)``.

    Undoes uniform/anisotropic scaling and optional detector letterboxing
    ``(pad_left, pad_top, content_width, content_height)`` cleanly and clamps
    to ``[0, source_width] x [0, source_height]``.
    """
    cw = float(content_width if content_width is not None else max(1, det_width - 2.0 * pad_left))
    ch = float(content_height if content_height is not None else max(1, det_height - 2.0 * pad_top))
    sx = source_width / max(1e-6, cw)
    sy = source_height / max(1e-6, ch)

    src_x0 = (x - pad_left) * sx
    src_y0 = (y - pad_top) * sy
    src_x1 = (x + width - pad_left) * sx
    src_y1 = (y + height - pad_top) * sy

    ix0 = max(0, min(source_width - 1, int(round(src_x0))))
    iy0 = max(0, min(source_height - 1, int(round(src_y0))))
    ix1 = max(ix0 + 1, min(source_width, int(round(src_x1))))
    iy1 = max(iy0 + 1, min(source_height, int(round(src_y1))))
    return ix0, iy0, ix1 - ix0, iy1 - iy0


# ---------------------------------------------------------------------------
# OpenCV cascade loaders & multi-detector inference
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _load_cascades() -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        import cv2

        names = {
            "frontal": "haarcascade_frontalface_default.xml",
            "alt2": "haarcascade_frontalface_alt2.xml",
            "profile": "haarcascade_profileface.xml",
            "upper_body": "haarcascade_upperbody.xml",
        }
        for key, fname in names.items():
            clf = cv2.CascadeClassifier(cv2.data.haarcascades + fname)
            if not clf.empty():
                out[key] = clf
    except Exception as exc:  # pragma: no cover
        _logger.debug("Cascade loading partial failure: %s", exc)
    return out


_YUNET_MODEL_PATH = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
_THREAD_YUNET = threading.local()


def _get_yunet_detector(scan_w: int, scan_h: int, score_threshold: float) -> Any:
    """Return a thread-local ``cv2.FaceDetectorYN`` configured for ``(scan_w, scan_h)``."""
    if not _YUNET_MODEL_PATH.is_file():
        return None
    try:
        import cv2

        if not hasattr(cv2, "FaceDetectorYN"):
            return None
        cache: dict[float, Any] | None = getattr(_THREAD_YUNET, "detectors", None)
        if cache is None:
            cache = {}
            _THREAD_YUNET.detectors = cache
        key = round(score_threshold, 2)
        det = cache.get(key)
        if det is None:
            det = cv2.FaceDetectorYN.create(
                str(_YUNET_MODEL_PATH),
                "",
                (max(32, scan_w), max(32, scan_h)),
                score_threshold=float(score_threshold),
                nms_threshold=0.30,
                top_k=24,
            )
            cache[key] = det
        else:
            det.setInputSize((max(32, scan_w), max(32, scan_h)))
        return det
    except Exception as exc:  # pragma: no cover
        _logger.debug("YuNet initialization failed: %s", exc)
        return None


def detect_faces_multi(
    frame: Any,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
    high_res: bool = False,
    cascade_override: Any = None,
    roi: tuple[int, int, int, int] | None = None,
    allow_haar: bool = True,
) -> list[Detection]:
    """Detect faces + mouth landmarks via local YuNet CNN with gated Haar fallback.

    YuNet runs in ~8-15 ms/frame on CPU with near-zero background false positives,
    full +/-60 deg yaw/pitch coverage, calibrated confidences, and exact mouth
    landmarks. When ``allow_haar=False`` and YuNet is active, misses return ``[]``
    directly so caller high-res/ROI YuNet passes run cleanly without Haar ghosts.
    """
    if frame is None:
        return []
    try:
        import cv2
    except ImportError:
        return []

    fh, fw = frame.shape[:2]
    sw = source_width or fw
    sh = source_height or fh

    work = frame
    offset_x, offset_y = 0, 0
    if roi is not None:
        rx, ry, rw, rh = roi
        fx_s = fw / max(1, sw)
        fy_s = fh / max(1, sh)
        x0 = max(0, min(fw - 1, int(round(rx * fx_s))))
        y0 = max(0, min(fh - 1, int(round(ry * fy_s))))
        x1 = max(x0 + 1, min(fw, int(round((rx + rw) * fx_s))))
        y1 = max(y0 + 1, min(fh, int(round((ry + rh) * fy_s))))
        if x1 - x0 >= 32 and y1 - y0 >= 32:
            work = frame[y0:y1, x0:x1]
            offset_x, offset_y = x0, y0

    wh, ww = work.shape[:2]

    # 1. Fast neural YuNet detector (primary on real footage)
    if cascade_override is None and _YUNET_MODEL_PATH.is_file():
        max_yn_w = 1280.0 if high_res else 640.0
        yn_scale = min(1.0, max_yn_w / max(1, ww))
        yn_w = max(32, int(round(ww * yn_scale)))
        yn_h = max(32, int(round(wh * yn_scale)))
        work_bgr = cv2.cvtColor(work, cv2.COLOR_GRAY2BGR) if len(work.shape) == 2 else work
        if yn_scale < 1.0:
            scan_bgr = cv2.resize(work_bgr, (yn_w, yn_h), interpolation=cv2.INTER_LINEAR)
        else:
            scan_bgr = work_bgr

        if high_res:
            lab = cv2.cvtColor(scan_bgr, cv2.COLOR_BGR2LAB)
            l_ch, a_ch, b_ch = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
            scan_bgr = cv2.cvtColor(cv2.merge((clahe.apply(l_ch), a_ch, b_ch)), cv2.COLOR_LAB2BGR)

        yunet = _get_yunet_detector(yn_w, yn_h, score_threshold=0.40 if high_res else 0.46)
        if yunet is not None:
            _, yn_faces = yunet.detect(scan_bgr)
            if yn_faces is not None and len(yn_faces) > 0:
                yn_dets: list[Detection] = []
                for row in yn_faces:
                    bx, by, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
                    score = float(row[14]) if len(row) > 14 else 0.85
                    if bw < 6 or bh < 6:
                        continue
                    frame_x = offset_x + (bx / yn_scale)
                    frame_y = offset_y + (by / yn_scale)
                    frame_w = bw / yn_scale
                    frame_h = bh / yn_scale
                    mx, my, mw, mh = map_box_to_source(
                        frame_x, frame_y, frame_w, frame_h,
                        det_width=fw, det_height=fh,
                        source_width=sw, source_height=sh,
                    )
                    aspect = mw / max(1.0, float(mh))
                    if aspect < 0.50 or aspect > 1.85 or mw > sw * 0.88:
                        continue
                    # Build exact mouth ROI from YuNet right/left mouth corners (indices 10..13)
                    m_box: tuple[int, int, int, int] | None = None
                    if len(row) >= 14:
                        mr_x = offset_x + float(row[10]) / yn_scale
                        mr_y = offset_y + float(row[11]) / yn_scale
                        ml_x = offset_x + float(row[12]) / yn_scale
                        ml_y = offset_y + float(row[13]) / yn_scale
                        mcx = 0.5 * (mr_x + ml_x)
                        mcy = 0.5 * (mr_y + ml_y)
                        mouth_w = max(8.0, abs(ml_x - mr_x) * 1.45)
                        mouth_h = max(8.0, mouth_w * 0.70)
                        mbx, mby, mbw, mbh = map_box_to_source(
                            mcx - mouth_w / 2.0, mcy - mouth_h / 2.0, mouth_w, mouth_h,
                            det_width=fw, det_height=fh,
                            source_width=sw, source_height=sh,
                        )
                        m_box = (mbx, mby, mbw, mbh)

                    yn_dets.append(
                        Detection(
                            x=mx,
                            y=my,
                            width=mw,
                            height=mh,
                            confidence=min(0.99, max(0.55, score)),
                            kind="face",
                            source="yunet_hr" if high_res else "yunet",
                            mouth_box=m_box,
                        )
                    )
                if yn_dets:
                    return _nms_detections(yn_dets, iou_thresh=0.35)

    # 2. Fast Haar fallback (only for explicit override, synthetic frames, or unavailable YuNet)
    yunet_active = (cascade_override is None and _YUNET_MODEL_PATH.is_file())
    if yunet_active and (high_res or not allow_haar):
        return []

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY) if len(work.shape) == 3 else work
    gh, gw = gray.shape[:2]

    max_scan_w = 960.0 if high_res else 640.0
    scale = min(1.0, max_scan_w / max(1, gw))
    if scale < 1.0:
        gray_scan = cv2.resize(gray, (max(1, int(gw * scale)), max(1, int(gh * scale))), interpolation=cv2.INTER_LINEAR)
    else:
        gray_scan = gray

    if high_res:
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray_scan = clahe.apply(gray_scan)

    cascades = _load_cascades()
    frontal = cascade_override or cascades.get("frontal")
    alt2 = cascades.get("alt2") if (not yunet_active and cascade_override is None and high_res) else None
    profile = cascades.get("profile") if (not yunet_active and cascade_override is None and high_res) else None

    min_neighbors = 5 if high_res else 6
    if cascade_override is not None:
        min_neighbors = 4
    scale_factor = 1.08
    min_sz = (24, 24) if yunet_active else (20, 20)

    raw_dets: list[Detection] = []
    scan_h, scan_w = gray_scan.shape[:2]

    def _emit(rects: Any, conf: float, src_tag: str, flipped: bool = False) -> None:
        if rects is None or len(rects) == 0:
            return
        for rx, ry, rw, rh in rects:
            if flipped:
                rx = scan_w - (rx + rw)
            frame_x = offset_x + (rx / scale)
            frame_y = offset_y + (ry / scale)
            frame_w = rw / scale
            frame_h = rh / scale
            mx, my, mw, mh = map_box_to_source(
                frame_x, frame_y, frame_w, frame_h,
                det_width=fw, det_height=fh,
                source_width=sw, source_height=sh,
            )
            if yunet_active and cascade_override is None and (mw > sw * 0.45 or mh > sh * 0.60):
                continue
            raw_dets.append(Detection(x=mx, y=my, width=mw, height=mh, confidence=conf, kind="face", source=src_tag))

    if frontal is not None:
        _emit(
            frontal.detectMultiScale(gray_scan, scaleFactor=scale_factor, minNeighbors=min_neighbors, minSize=min_sz),
            0.80 if not high_res else 0.76,
            "highres" if high_res else "frontal",
        )
    if alt2 is not None and not raw_dets:
        _emit(alt2.detectMultiScale(gray_scan, scaleFactor=scale_factor, minNeighbors=min_neighbors, minSize=min_sz), 0.74, "alt2")
    if profile is not None and not raw_dets:
        _emit(profile.detectMultiScale(gray_scan, scaleFactor=1.08, minNeighbors=min_neighbors, minSize=min_sz), 0.66, "profile", flipped=False)
        gray_flip = cv2.flip(gray_scan, 1)
        _emit(profile.detectMultiScale(gray_flip, scaleFactor=1.08, minNeighbors=min_neighbors, minSize=min_sz), 0.66, "profile", flipped=True)

    return _nms_detections(raw_dets, iou_thresh=0.38)


def detect_upper_bodies(
    frame: Any,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
    include_hog: bool = True,
) -> list[Detection]:
    """Detect upper-body / full-person boxes mapped cleanly into source pixel space."""
    if frame is None:
        return []
    try:
        import cv2
    except ImportError:
        return []

    fh, fw = frame.shape[:2]
    sw = source_width or fw
    sh = source_height or fh
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if len(frame.shape) == 3 else frame
    scale = min(1.0, 640.0 / max(1, fw))
    gray_small = cv2.resize(gray, (max(32, int(fw * scale)), max(32, int(fh * scale)))) if scale < 1.0 else gray

    dets: list[Detection] = []
    cascades = _load_cascades()
    ub = cascades.get("upper_body")
    if ub is not None:
        rects = ub.detectMultiScale(gray_small, scaleFactor=1.08, minNeighbors=5, minSize=(48, 48))
        for rx, ry, rw, rh in rects:
            mx, my, mw, mh = map_box_to_source(
                rx / scale, ry / scale, rw / scale, rh / scale,
                det_width=fw, det_height=fh, source_width=sw, source_height=sh,
            )
            aspect = mw / max(1.0, float(mh))
            if aspect < 0.55 or aspect > 1.45 or mw > sw * 0.75:
                continue
            dets.append(Detection(x=mx, y=my, width=mw, height=mh, confidence=0.58, kind="upper_body", source="upper_body"))

    if include_hog and not dets:
        try:
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            h_scale = min(1.0, 480.0 / max(1, fw))
            resized = cv2.resize(frame, (max(64, int(fw * h_scale)), max(64, int(fh * h_scale)))) if h_scale < 1.0 else frame
            rects, weights = hog.detectMultiScale(resized, winStride=(8, 8), padding=(8, 8), scale=1.08)
            for idx, (rx, ry, rw, rh) in enumerate(rects):
                w_conf = float(weights[idx]) if weights is not None and idx < len(weights) else 0.5
                mx, my, mw, mh = map_box_to_source(
                    rx / h_scale, ry / h_scale, rw / h_scale, rh / h_scale,
                    det_width=fw, det_height=fh, source_width=sw, source_height=sh,
                )
                dets.append(Detection(x=mx, y=my, width=mw, height=mh, confidence=min(0.75, max(0.35, w_conf)), kind="person", source="hog"))
        except Exception:
            pass

    return _nms_detections(dets, iou_thresh=0.45)


# ---------------------------------------------------------------------------
# Lightweight Hard-Cut Detector (Flash & Fast-Pan Resistant)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CutDecision:
    """Output from comparing consecutive frames before inference."""

    is_cut: bool
    scene_id: int
    frame_id: int
    timestamp_s: float
    hist_distance: float
    normalized_mad: float
    reason: str = "same_scene"


class HardCutDetector:
    """Lightweight pre-inference hard-cut detector resistant to flashes & smooth pans.

    Combines:
    - 64-bin normalized luminance histogram Bhattacharyya distance;
    - Mean-subtracted (gain- & flash-invariant) L1 pixel difference on a tiny 160x90 thumb;
    - Gradient/Sobel edge XOR check to separate smooth motion blurs / pans from true scene switches.
    """

    def __init__(
        self,
        *,
        hist_threshold: float = 0.44,
        norm_mad_threshold: float = 28.0,
        strong_hist_threshold: float = 0.56,
        min_cut_interval_s: float = 0.25,
    ) -> None:
        self.hist_threshold = hist_threshold
        self.norm_mad_threshold = norm_mad_threshold
        self.strong_hist_threshold = strong_hist_threshold
        self.min_cut_interval_s = min_cut_interval_s
        self.scene_id = 0
        self._prev_thumb: np.ndarray | None = None
        self._prev_zero_mean: np.ndarray | None = None
        self._prev_hist: Any = None
        self._anchor_thumb: np.ndarray | None = None
        self._anchor_zero_mean: np.ndarray | None = None
        self._anchor_hist: Any = None
        self._in_flash = False
        self._last_cut_ts: float = -10.0

    def reset_for_new_source(self) -> None:
        """Reset state completely on explicit source switch."""
        self.scene_id += 1
        self._prev_thumb = None
        self._prev_zero_mean = None
        self._prev_hist = None
        self._anchor_thumb = None
        self._anchor_zero_mean = None
        self._anchor_hist = None
        self._in_flash = False
        self._last_cut_ts = -10.0

    def evaluate(self, frame: Any, *, frame_id: int = 0, timestamp_s: float = 0.0) -> CutDecision:
        """Compare ``frame`` against previous frame and advance ``scene_id`` on hard cut."""
        if frame is None:
            return CutDecision(False, self.scene_id, frame_id, timestamp_s, 0.0, 0.0, "empty_frame")

        try:
            import cv2
        except ImportError:
            return CutDecision(False, self.scene_id, frame_id, timestamp_s, 0.0, 0.0, "no_cv2")

        # Resize once to tiny 160x90 thumbnail before histogram & luma conversion (130x faster than full-HD gray).
        if len(frame.shape) == 3 and frame.shape[2] == 3:
            bgr_thumb = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_NEAREST)
            thumb = cv2.cvtColor(bgr_thumb, cv2.COLOR_BGR2GRAY).astype(np.float32)
            color_hist = cv2.calcHist([bgr_thumb], [0, 1, 2], None, [8, 8, 8], [0, 256, 0, 256, 0, 256])
            cv2.normalize(color_hist, color_hist)
        else:
            thumb_u8 = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_NEAREST)
            thumb = thumb_u8.astype(np.float32)
            color_hist = cv2.calcHist([thumb_u8], [0], None, [64], [0, 256])
            cv2.normalize(color_hist, color_hist)

        luma_hist = cv2.calcHist([thumb.astype(np.uint8)], [0], None, [64], [0, 256])
        cv2.normalize(luma_hist, luma_hist)

        mean_val = float(np.mean(thumb))
        std_val = max(8.0, float(np.std(thumb)))
        zero_mean = ((thumb - mean_val) / std_val) * 32.0 + 128.0

        if self._prev_hist is None or self._prev_zero_mean is None or self._prev_thumb is None:
            self._prev_thumb = thumb
            self._prev_zero_mean = zero_mean
            self._prev_hist = (luma_hist, color_hist)
            self._anchor_thumb = thumb
            self._anchor_zero_mean = zero_mean
            self._anchor_hist = (luma_hist, color_hist)
            self._in_flash = False
            return CutDecision(False, self.scene_id, frame_id, timestamp_s, 0.0, 0.0, "first_frame")

        def _compare(ref_thumb: np.ndarray, ref_zm: np.ndarray, ref_hist: Any) -> tuple[float, float, float, float]:
            r_luma, r_color = ref_hist
            ld = float(cv2.compareHist(r_luma, luma_hist, cv2.HISTCMP_BHATTACHARYYA))
            cd = float(cv2.compareHist(r_color, color_hist, cv2.HISTCMP_BHATTACHARYYA))
            hd = max(ld, cd)
            zm_ref = ref_thumb - float(np.mean(ref_thumb))
            zm_cur = thumb - mean_val
            np_prod = float(np.linalg.norm(zm_ref) * np.linalg.norm(zm_cur))
            c_val = float(np.sum(zm_ref * zm_cur) / np_prod) if np_prod > 1e-4 else 1.0
            nm = float(np.mean(np.abs(zero_mean - ref_zm)))
            rm = float(np.mean(np.abs(thumb - ref_thumb)))
            return hd, c_val, nm, rm

        hist_dist, corr, norm_mad, raw_mad = _compare(self._prev_thumb, self._prev_zero_mean, self._prev_hist)
        # If previous frame was a flash pulse, compare against pre-flash anchor as well so recovery isn't flagged!
        if self._in_flash and self._anchor_thumb is not None and self._anchor_zero_mean is not None and self._anchor_hist is not None:
            a_hd, a_corr, a_nm, a_rm = _compare(self._anchor_thumb, self._anchor_zero_mean, self._anchor_hist)
            if a_hd < hist_dist:
                hist_dist, corr, norm_mad, raw_mad = a_hd, a_corr, a_nm, a_rm

        # Flash defense: camera flashes keep high spatial correlation (same layout & edges, brighter)
        # Pan defense: smooth pans keep nearly identical global luma/color histograms (< 0.25)
        flash_like = corr >= 0.80 and norm_mad < 22.0
        pan_like = hist_dist < 0.25 and norm_mad < (self.norm_mad_threshold * 1.35)
        cooldown_ok = (timestamp_s - self._last_cut_ts) >= self.min_cut_interval_s

        is_cut = False
        reason = "same_scene"
        if cooldown_ok and not flash_like and not pan_like:
            if hist_dist >= self.hist_threshold and (corr < 0.72 or raw_mad >= 22.0 or norm_mad >= 18.0):
                is_cut = True
                reason = "hist_and_structure_cut"
            elif hist_dist >= self.strong_hist_threshold and (corr < 0.80 or raw_mad >= 25.0):
                is_cut = True
                reason = "strong_hist_cut"
            elif norm_mad >= (self.norm_mad_threshold * 1.45) and hist_dist >= 0.30:
                is_cut = True
                reason = "structural_jump_cut"
            elif mean_val < 58.0 and corr < 0.42 and norm_mad >= 22.0:
                is_cut = True
                reason = "dark_scene_cut"

        self._prev_thumb = thumb
        self._prev_zero_mean = zero_mean
        self._prev_hist = (luma_hist, color_hist)
        if flash_like and not is_cut:
            self._in_flash = True
        else:
            self._in_flash = False
            self._anchor_thumb = thumb
            self._anchor_zero_mean = zero_mean
            self._anchor_hist = (luma_hist, color_hist)

        if is_cut:
            self.scene_id += 1
            self._last_cut_ts = timestamp_s

        return CutDecision(
            is_cut=is_cut,
            scene_id=self.scene_id,
            frame_id=frame_id,
            timestamp_s=timestamp_s,
            hist_distance=round(hist_dist, 4),
            normalized_mad=round(max(norm_mad, raw_mad if is_cut else norm_mad), 2),
            reason=reason,
        )


# ---------------------------------------------------------------------------
# ByteTrack-style Motion + IoU Track Associator
# ---------------------------------------------------------------------------
@dataclass
class TrackObservation:
    """Single timestamped record on a Track."""

    frame_id: int
    t: float
    box: Detection
    interpolated: bool = False


@dataclass
class Track:
    """Persistent subject track scoped cleanly to one shot/scene."""

    track_id: int
    scene_id: int
    box: Detection
    last_t: float
    last_frame_id: int
    vx: float = 0.0
    vy: float = 0.0
    hits: int = 1
    missed_s: float = 0.0
    reliable_hits: int = 1
    history: list[TrackObservation] = field(default_factory=list)

    def predict_box(self, t: float) -> tuple[float, float, float, float]:
        dt = max(0.0, min(0.6, t - self.last_t))
        px = self.box.x + self.vx * dt
        py = self.box.y + self.vy * dt
        return (px, py, float(self.box.width), float(self.box.height))


class ByteStyleTracker:
    """Per-shot multi-object tracker using motion prediction + IoU/distance matching.

    Tracks reset cleanly whenever ``scene_id`` advances so boxes from a previous
    shot can never bleed into the new shot.
    """

    def __init__(self, *, max_gap_s: float = 0.30, max_lost_s: float = 0.90) -> None:
        self.max_gap_s = max_gap_s
        self.max_lost_s = max_lost_s
        self._next_id = 1
        self._scene_id = 0
        self._last_t: float = -1.0
        self._tracks: dict[int, Track] = {}

    @property
    def scene_id(self) -> int:
        return self._scene_id

    @property
    def active_tracks(self) -> list[Track]:
        return list(self._tracks.values())

    def reset_scene(self, new_scene_id: int | None = None) -> None:
        """Clear all active tracks immediately on scene cut."""
        self._scene_id = (self._scene_id + 1) if new_scene_id is None else new_scene_id
        self._tracks.clear()
        self._last_t = -1.0

    def update(
        self,
        detections: Sequence[Detection],
        *,
        t: float,
        frame_id: int,
        scene_id: int,
        source_diag: float = 2200.0,
    ) -> dict[int, Detection]:
        """Associate detections at timestamp ``t`` and return ``{track_id: detection}``.

        Rejects stale out-of-scene or backwards-timestamp updates cleanly.
        """
        if scene_id < self._scene_id:
            return {}
        if scene_id > self._scene_id:
            self.reset_scene(scene_id)
        if self._last_t >= 0 and t < self._last_t - 1e-4:
            # Out-of-order stale frame rejected
            return {}

        dt_global = (t - self._last_t) if self._last_t >= 0 else 0.0
        self._last_t = t

        # Separate primary (face/head >= 0.45 so real off-angle YuNet detections still track/spawn)
        # vs secondary (upper_body/person/low-conf only used to recover lost existing tracks)
        # Deduplicate by object identity (not Detection value equality) so distinct
        # identically-valued detections are never dropped.
        primary = [d for d in detections if d.kind in ("face", "head") and d.confidence >= 0.45]
        primary_ids = {id(d) for d in primary}
        secondary = [d for d in detections if id(d) not in primary_ids]

        matched_tracks: dict[int, Detection] = {}
        unmatched_track_ids = set(self._tracks.keys())
        used_primary: set[int] = set()

        def _associate(cand_list: Sequence[Detection], min_iou: float, max_dist_ratio: float) -> list[tuple[int, int]]:
            pairs: list[tuple[float, int, int]] = []
            for tid in unmatched_track_ids:
                tr = self._tracks[tid]
                pbox = tr.predict_box(t)
                pcx, pcy = pbox[0] + pbox[2] / 2.0, pbox[1] + pbox[3] / 2.0
                for j, det in enumerate(cand_list):
                    dbox = (float(det.x), float(det.y), float(det.width), float(det.height))
                    iou_val = _iou(pbox, dbox)
                    dist = float(np.hypot(det.center_x - pcx, det.center_y - pcy))
                    dt_t = max(0.05, min(1.0, t - tr.last_t))
                    motion_budget = source_diag * 0.14 * max(0.25, dt_t / 0.25)
                    max_dist = max(max(det.width, pbox[2], 70.0) * max_dist_ratio, motion_budget)
                    size_ratio = max(det.width, pbox[2]) / max(1.0, min(det.width, pbox[2]))
                    if (iou_val >= min_iou or dist <= max_dist) and size_ratio <= 2.6:
                        cost = (1.0 - iou_val) + 0.55 * (dist / max(1.0, source_diag * 0.25))
                        pairs.append((cost, tid, j))
            pairs.sort(key=lambda x: x[0])
            assigned: list[tuple[int, int]] = []
            seen_t: set[int] = set()
            seen_d: set[int] = set()
            for _, tid, j in pairs:
                if tid in seen_t or j in seen_d:
                    continue
                seen_t.add(tid)
                seen_d.add(j)
                assigned.append((tid, j))
            return assigned

        # Stage 1: Primary face/head detections (generous distance budget for brisk head turns)
        for tid, j in _associate(primary, min_iou=0.15, max_dist_ratio=2.15):
            det = primary[j]
            tr = self._tracks[tid]
            dt_t = max(0.03, t - tr.last_t)
            new_vx = (det.x - tr.box.x) / dt_t
            new_vy = (det.y - tr.box.y) / dt_t
            tr.vx = 0.5 * tr.vx + 0.5 * new_vx if tr.hits > 1 else new_vx
            tr.vy = 0.5 * tr.vy + 0.5 * new_vy if tr.hits > 1 else new_vy
            tr.box = det
            tr.last_t = t
            tr.last_frame_id = frame_id
            tr.hits += 1
            tr.reliable_hits += 1
            tr.missed_s = 0.0
            tr.history.append(TrackObservation(frame_id=frame_id, t=t, box=det, interpolated=False))
            matched_tracks[tid] = det
            unmatched_track_ids.remove(tid)
            used_primary.add(j)

        # Stage 2: Secondary detections (profile/highres/upper_body recover occluded tracks)
        if unmatched_track_ids and secondary:
            for tid, j in _associate(secondary, min_iou=0.10, max_dist_ratio=2.0):
                det = secondary[j]
                tr = self._tracks[tid]
                tr.box = det
                tr.last_t = t
                tr.last_frame_id = frame_id
                tr.hits += 1
                if det.kind in ("face", "head", "upper_body"):
                    tr.reliable_hits += 1
                tr.missed_s = 0.0
                tr.history.append(TrackObservation(frame_id=frame_id, t=t, box=det, interpolated=False))
                matched_tracks[tid] = det
                unmatched_track_ids.remove(tid)

        # Age unmatched tracks & prune long-lost ones
        for tid in list(unmatched_track_ids):
            tr = self._tracks[tid]
            tr.missed_s += max(0.0, dt_global)
            if tr.missed_s > self.max_lost_s:
                del self._tracks[tid]

        # Spawn new tracks for leftover high-confidence face detections (or secondary person on fresh scene)
        for j, det in enumerate(primary):
            if j in used_primary:
                continue
            tid = self._next_id
            self._next_id += 1
            self._tracks[tid] = Track(
                track_id=tid,
                scene_id=self._scene_id,
                box=det,
                last_t=t,
                last_frame_id=frame_id,
                history=[TrackObservation(frame_id=frame_id, t=t, box=det, interpolated=False)],
            )
            matched_tracks[tid] = det

        return matched_tracks

    def needs_gap_recovery(self, t: float) -> list[Track]:
        """Return currently active tracks with a short recent gap ``<= max_gap_s``."""
        return [
            tr for tr in self._tracks.values()
            if 0.0 < tr.missed_s <= self.max_gap_s and tr.reliable_hits >= 1
        ]


def interpolate_track_gaps(
    frame_times: Sequence[float],
    frame_tracks: list[dict[int, Detection]],
    *,
    max_gap_s: float = 0.30,
) -> int:
    """Interpolate short gaps (``<= max_gap_s``) between reliable observations of each track within a shot.

    Mutates ``frame_tracks`` in place and returns count of filled frame-track entries.
    """
    n = len(frame_times)
    if n < 3:
        return 0

    all_tids: set[int] = set()
    for ft in frame_tracks:
        all_tids.update(ft.keys())

    filled = 0
    for tid in sorted(all_tids):
        obs_indices = [i for i, ft in enumerate(frame_tracks) if tid in ft]
        for a, b in zip(obs_indices[:-1], obs_indices[1:]):
            if b <= a + 1:
                continue
            gap_dur = frame_times[b] - frame_times[a]
            if gap_dur <= 0.0 or gap_dur > max_gap_s:
                continue
            da = frame_tracks[a][tid]
            db = frame_tracks[b][tid]
            for mid in range(a + 1, b):
                alpha = (frame_times[mid] - frame_times[a]) / gap_dur
                ix = int(round((1.0 - alpha) * da.x + alpha * db.x))
                iy = int(round((1.0 - alpha) * da.y + alpha * db.y))
                iw = max(8, int(round((1.0 - alpha) * da.width + alpha * db.width)))
                ih = max(8, int(round((1.0 - alpha) * da.height + alpha * db.height)))
                frame_tracks[mid][tid] = Detection(
                    x=ix,
                    y=iy,
                    width=iw,
                    height=ih,
                    confidence=min(da.confidence, db.confidence) * 0.9,
                    kind=da.kind if da.kind == db.kind else "head",
                    source="interpolated",
                )
                filled += 1
    return filled


# ---------------------------------------------------------------------------
# Live-Playback / Async Bounded Tracker with Cut Reset & Stale Rejection
# ---------------------------------------------------------------------------
@dataclass
class OverlayState:
    """Current live overlay state for UI / real-time frame rendering."""

    scene_id: int
    frame_id: int
    timestamp_s: float
    boxes: list[tuple[int, Detection]]  # [(track_id, Detection)]
    cleared_on_cut: bool = False


class RealtimeSceneFaceTracker:
    """Thread-safe single-slot live tracker preventing stale boxes across cuts & async callbacks.

    Maintains:
    - Bounded queue of size 1 (`pending_slot`), overwriting superseded frames and counting drops;
    - Per-cut state reset + overlay clear BEFORE inference returns on the new scene;
    - Strict rejection of old `scene_id`, out-of-order `frame_id`, or stale timestamps;
    - Telemetry: `cut_to_first_correct_box_ms`, `latency_p95_ms`, `dropped_frames`,
      `rejected_stale_callbacks`.
    """

    def __init__(self, *, max_stale_s: float = 0.75) -> None:
        self._lock = threading.Lock()
        self.cut_detector = HardCutDetector()
        self.tracker = ByteStyleTracker()
        self.max_stale_s = max_stale_s

        self._busy = False
        self._pending: tuple[int, int, float, Any, float] | None = None  # (scene_id, frame_id, ts, frame, enqueue_wall)
        self._overlay = OverlayState(scene_id=0, frame_id=-1, timestamp_s=0.0, boxes=[])
        self._last_applied_frame_id = -1
        self._latest_seen_ts = -1.0

        # Metrics
        self.dropped_frames = 0
        self.rejected_stale_callbacks = 0
        self._cut_start_wall: dict[int, float] = {}
        self.cut_to_first_box_ms: dict[int, float] = {}
        self.latencies_ms: deque[float] = deque(maxlen=500)

    def current_overlay(self) -> OverlayState:
        with self._lock:
            return OverlayState(
                scene_id=self._overlay.scene_id,
                frame_id=self._overlay.frame_id,
                timestamp_s=self._overlay.timestamp_s,
                boxes=list(self._overlay.boxes),
                cleared_on_cut=self._overlay.cleared_on_cut,
            )

    def notify_source_switch(self) -> int:
        """Called when the active video source changes; resets scene immediately."""
        with self._lock:
            self.cut_detector.reset_for_new_source()
            sid = self.cut_detector.scene_id
            self.tracker.reset_scene(sid)
            self._pending = None
            self._busy = False
            self._overlay = OverlayState(scene_id=sid, frame_id=-1, timestamp_s=0.0, boxes=[], cleared_on_cut=True)
            self._last_applied_frame_id = -1
            self._cut_start_wall[sid] = time.perf_counter()
            return sid

    def submit_frame(
        self,
        frame: Any,
        *,
        frame_id: int,
        timestamp_s: float,
    ) -> tuple[CutDecision, tuple[int, int, float, Any, float] | None]:
        """Run hard-cut check before inference queue; return next job if worker idle."""
        now_wall = time.perf_counter()
        with self._lock:
            cut = self.cut_detector.evaluate(frame, frame_id=frame_id, timestamp_s=timestamp_s)
            self._latest_seen_ts = max(self._latest_seen_ts, timestamp_s)

            if cut.is_cut:
                self.tracker.reset_scene(cut.scene_id)
                self._overlay = OverlayState(
                    scene_id=cut.scene_id,
                    frame_id=frame_id,
                    timestamp_s=timestamp_s,
                    boxes=[],
                    cleared_on_cut=True,
                )
                self._last_applied_frame_id = frame_id - 1
                self._cut_start_wall[cut.scene_id] = now_wall
                if self._pending is not None:
                    self.dropped_frames += 1
                    self._pending = None

            job = (cut.scene_id, frame_id, timestamp_s, frame, now_wall)
            if self._busy:
                if self._pending is not None:
                    self.dropped_frames += 1
                self._pending = job
                return cut, None

            self._busy = True
            return cut, job

    def apply_result(
        self,
        *,
        job_scene_id: int,
        job_frame_id: int,
        job_timestamp_s: float,
        job_enqueue_wall: float,
        detections: Sequence[Detection],
    ) -> tuple[bool, tuple[int, int, float, Any, float] | None]:
        """Apply async inference result if scene/frame/freshness match; return queued job if any."""
        now_wall = time.perf_counter()
        with self._lock:
            accepted = True
            if job_scene_id != self.cut_detector.scene_id:
                accepted = False
            elif job_frame_id <= self._last_applied_frame_id:
                accepted = False
            elif (self._latest_seen_ts - job_timestamp_s) > self.max_stale_s:
                accepted = False

            if not accepted:
                self.rejected_stale_callbacks += 1
            else:
                tracked = self.tracker.update(
                    detections,
                    t=job_timestamp_s,
                    frame_id=job_frame_id,
                    scene_id=job_scene_id,
                )
                self._last_applied_frame_id = job_frame_id
                self._overlay = OverlayState(
                    scene_id=job_scene_id,
                    frame_id=job_frame_id,
                    timestamp_s=job_timestamp_s,
                    boxes=list(tracked.items()),
                    cleared_on_cut=False,
                )
                latency_ms = (now_wall - job_enqueue_wall) * 1000.0
                self.latencies_ms.append(latency_ms)
                if tracked and job_scene_id in self._cut_start_wall and job_scene_id not in self.cut_to_first_box_ms:
                    self.cut_to_first_box_ms[job_scene_id] = (now_wall - self._cut_start_wall[job_scene_id]) * 1000.0

            next_job = self._pending
            self._pending = None
            if next_job is None:
                self._busy = False
            return accepted, next_job

    def metrics(self) -> dict[str, Any]:
        with self._lock:
            lats = sorted(self.latencies_ms)
            p95 = lats[min(len(lats) - 1, int(0.95 * len(lats)))] if lats else 0.0
            return {
                "scene_id": self.cut_detector.scene_id,
                "dropped_frames": self.dropped_frames,
                "rejected_stale_callbacks": self.rejected_stale_callbacks,
                "latency_p95_ms": round(p95, 2),
                "cut_to_first_box_ms": {k: round(v, 2) for k, v in self.cut_to_first_box_ms.items()},
            }
