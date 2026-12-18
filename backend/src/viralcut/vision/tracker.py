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

import math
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
    "detect_best_visual_region",
    "detect_faces_multi",
    "detect_upper_bodies",
    "interpolate_track_gaps",
    "map_box_to_source",
    "normalize_frame_orientation",
    "summarize_smart_framing",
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
_CUDA_YUNET_LOCK = threading.Lock()
_CUDA_YUNET_INSTANCE: Any = None
_YUNET_INPUT_SIZE = 640
_YUNET_GRIDS: tuple[tuple[int, int, Any, Any], ...] | None = None


def _get_yunet_grids() -> tuple[tuple[int, int, Any, Any], ...]:
    """Precompute anchor-free YuNet grid coordinates for strides (8, 16, 32) on 640x640."""
    global _YUNET_GRIDS
    if _YUNET_GRIDS is None:
        grids: list[tuple[int, int, Any, Any]] = []
        for idx_s, stride in enumerate((8, 16, 32)):
            cols = _YUNET_INPUT_SIZE // stride
            gy, gx = np.meshgrid(np.arange(cols), np.arange(cols), indexing="ij")
            grids.append((idx_s, stride, gx.reshape(-1), gy.reshape(-1)))
        _YUNET_GRIDS = tuple(grids)
    return _YUNET_GRIDS


class _CudaOnnxYuNet:
    """CUDA ONNX Runtime YuNet wrapper matching ``cv2.FaceDetectorYN.detect`` output format."""

    def __init__(self, session: Any, *, score_threshold: float, nms_threshold: float = 0.30, top_k: int = 24) -> None:
        self._session = session
        self._input_name = session.get_inputs()[0].name
        self._score_threshold = float(score_threshold)
        self._nms_threshold = float(nms_threshold)
        self._top_k = int(top_k)

    def setInputSize(self, _size: tuple[int, int]) -> None:  # noqa: N802
        return None

    def detect(self, bgr: Any) -> tuple[int, Any]:
        if bgr is None or getattr(bgr, "size", 0) == 0:
            return 1, None
        import cv2

        h, w = bgr.shape[:2]
        scale = min(_YUNET_INPUT_SIZE / float(max(1, w)), _YUNET_INPUT_SIZE / float(max(1, h)))
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        resized = bgr if (nw == w and nh == h) else cv2.resize(bgr, (nw, nh))
        pad = np.zeros((_YUNET_INPUT_SIZE, _YUNET_INPUT_SIZE, 3), dtype=np.float32)
        pad[:nh, :nw] = resized
        inp = np.ascontiguousarray(pad.transpose(2, 0, 1)[None, ...], dtype=np.float32)

        outs = self._session.run(None, {self._input_name: inp})
        rows_all: list[list[float]] = []
        thresh = self._score_threshold
        for idx_s, stride, gx, gy in _get_yunet_grids():
            cls = outs[idx_s][0].reshape(-1)
            obj = outs[idx_s + 3][0].reshape(-1)
            bbox = outs[idx_s + 6][0]
            kps = outs[idx_s + 9][0]
            scores = np.sqrt(np.clip(cls, 0.0, 1.0) * np.clip(obj, 0.0, 1.0))
            mask = scores >= thresh
            if not np.any(mask):
                continue
            gx_m = gx[mask]
            gy_m = gy[mask]
            bb_m = bbox[mask]
            kp_m = kps[mask]
            sc_m = scores[mask]
            cx = (gx_m + bb_m[:, 0]) * stride / scale
            cy = (gy_m + bb_m[:, 1]) * stride / scale
            bw = np.exp(bb_m[:, 2]) * stride / scale
            bh = np.exp(bb_m[:, 3]) * stride / scale
            x1 = cx - bw * 0.5
            y1 = cy - bh * 0.5
            for k in range(len(cx)):
                pts: list[float] = []
                gxk = float(gx_m[k])
                gyk = float(gy_m[k])
                for j in range(5):
                    pts.append((gxk + float(kp_m[k, 2 * j])) * stride / scale)
                    pts.append((gyk + float(kp_m[k, 2 * j + 1])) * stride / scale)
                rows_all.append([float(x1[k]), float(y1[k]), float(bw[k]), float(bh[k]), *pts, float(sc_m[k])])

        if not rows_all:
            return 1, None
        keep = cv2.dnn.NMSBoxes(
            [[r[0], r[1], r[2], r[3]] for r in rows_all],
            [r[14] for r in rows_all],
            thresh,
            self._nms_threshold,
            top_k=self._top_k,
        )
        if keep is None or len(keep) == 0:
            return 1, None
        kept_rows = np.asarray([rows_all[int(i)] for i in np.asarray(keep).reshape(-1)], dtype=np.float32)
        return 1, kept_rows


def _get_cuda_yunet_session() -> Any:
    global _CUDA_YUNET_INSTANCE
    if _CUDA_YUNET_INSTANCE is False:
        return None
    if _CUDA_YUNET_INSTANCE is not None:
        return _CUDA_YUNET_INSTANCE
    with _CUDA_YUNET_LOCK:
        if _CUDA_YUNET_INSTANCE is False:
            return None
        if _CUDA_YUNET_INSTANCE is not None:
            return _CUDA_YUNET_INSTANCE
        try:
            from viralcut.core.resources import get_onnx_execution_providers, has_cuda_gpu

            if not has_cuda_gpu():
                _CUDA_YUNET_INSTANCE = False
                return None
            import onnxruntime as ort

            _CUDA_YUNET_INSTANCE = ort.InferenceSession(
                str(_YUNET_MODEL_PATH),
                providers=get_onnx_execution_providers(),
            )
            _logger.info("YuNet face detector offloaded to CUDA ONNX GPU")
            return _CUDA_YUNET_INSTANCE
        except Exception as exc:
            _logger.debug("CUDA YuNet init failed, using OpenCV CPU fallback: %s", exc)
            _CUDA_YUNET_INSTANCE = False
            return None


def _get_yunet_detector(scan_w: int, scan_h: int, score_threshold: float) -> Any:
    """Return a CUDA-ONNX or thread-local OpenCV ``FaceDetectorYN`` for ``(scan_w, scan_h)``."""
    if not _YUNET_MODEL_PATH.is_file():
        return None
    cuda_sess = _get_cuda_yunet_session()
    if cuda_sess is not None:
        return _CudaOnnxYuNet(cuda_sess, score_threshold=score_threshold)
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
                backend_id=cv2.dnn.DNN_BACKEND_OPENCV,
                target_id=cv2.dnn.DNN_TARGET_CPU,
            )
            cache[key] = det
        else:
            det.setInputSize((max(32, scan_w), max(32, scan_h)))
        return det
    except Exception as exc:  # pragma: no cover
        _logger.debug("YuNet initialization failed: %s", exc)
        return None


def _run_yunet_scan(
    bgr: Any,
    *,
    score_threshold: float,
    fw: int,
    fh: int,
    sw: int,
    sh: int,
    offset_x: int,
    offset_y: int,
    yn_scale: float,
    src_tag: str,
    pad_x: float = 0.0,
    pad_y: float = 0.0,
) -> list[Detection]:
    """Run YuNet on ``bgr`` and map coordinates cleanly back to ``(sw, sh)``."""
    bh_in, bw_in = bgr.shape[:2]
    yunet = _get_yunet_detector(bw_in, bh_in, score_threshold=score_threshold)
    if yunet is None:
        return []
    _, yn_faces = yunet.detect(bgr)
    if yn_faces is None or len(yn_faces) == 0:
        return []

    dets: list[Detection] = []
    for row in yn_faces:
        bx, by, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
        score = float(row[14]) if len(row) > 14 else 0.85
        if bw < 6 or bh < 6:
            continue
        frame_x = offset_x + ((bx - pad_x) / yn_scale)
        frame_y = offset_y + ((by - pad_y) / yn_scale)
        frame_w = bw / yn_scale
        frame_h = bh / yn_scale
        mx, my, mw, mh = map_box_to_source(
            frame_x, frame_y, frame_w, frame_h,
            det_width=fw, det_height=fh,
            source_width=sw, source_height=sh,
        )
        aspect = mw / max(1.0, float(mh))
        if aspect < 0.48 or aspect > 1.90 or mw > sw * 0.90:
            continue
        m_box: tuple[int, int, int, int] | None = None
        if len(row) >= 14:
            mr_x = offset_x + (float(row[10]) - pad_x) / yn_scale
            mr_y = offset_y + (float(row[11]) - pad_y) / yn_scale
            ml_x = offset_x + (float(row[12]) - pad_x) / yn_scale
            ml_y = offset_y + (float(row[13]) - pad_y) / yn_scale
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

        dets.append(
            Detection(
                x=mx,
                y=my,
                width=mw,
                height=mh,
                confidence=min(0.99, max(0.32, score)),
                kind="face",
                source=src_tag,
                mouth_box=m_box,
            )
        )
    return dets


def detect_faces_multi(
    frame: Any,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
    high_res: bool = False,
    cascade_override: Any = None,
    roi: tuple[int, int, int, int] | None = None,
    allow_haar: bool = True,
    score_threshold: float | None = None,
    use_adapter: bool = True,
) -> list[Detection]:
    """Detect faces + mouth landmarks via multi-scale YuNet, profile Haar, and trained FaceAdapter."""
    if frame is None:
        return []
    fh, fw = frame.shape[:2]
    sw = int(source_width or fw)
    sh = int(source_height or fh)
    base_dets = _detect_faces_multi_base(
        frame,
        source_width=sw,
        source_height=sh,
        high_res=high_res,
        cascade_override=cascade_override,
        roi=roi,
        allow_haar=allow_haar,
        score_threshold=score_threshold,
    )
    if use_adapter and cascade_override is None and roi is None:
        try:
            from viralcut.vision.face_trainer import (
                apply_face_adapter_to_detections,
                get_active_face_adapter,
            )

            adapter = get_active_face_adapter()
            if adapter is not None:
                return apply_face_adapter_to_detections(
                    frame,
                    base_dets,
                    adapter=adapter,
                    source_width=sw,
                    source_height=sh,
                    enable_rescue=(high_res or not base_dets),
                )
        except Exception:
            pass
    return base_dets


def _detect_faces_multi_base(
    frame: Any,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
    high_res: bool = False,
    cascade_override: Any = None,
    roi: tuple[int, int, int, int] | None = None,
    allow_haar: bool = True,
    score_threshold: float | None = None,
) -> list[Detection]:
    """Detect faces + mouth landmarks via multi-scale/border-padded YuNet + profile Haar fallback.

    Upgraded recall:
    - Scans normal frames at 800 px (1280 px + CLAHE when ``high_res=True``) so
      medium/smaller co-host faces remain well above YuNet's minimum stride size.
    - When ``high_res=True`` misses upright/unpadded, automatically retries with
      edge border padding (edge-clipped & large close-up faces) and +/-18 deg roll
      rotation before falling back to frontal/alt2/profile Haar when permitted.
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
    yn_dets: list[Detection] = []
    if cascade_override is None and _YUNET_MODEL_PATH.is_file():
        max_yn_w = 880.0 if high_res else 640.0
        yn_scale = min(1.0, max_yn_w / max(1, ww))
        yn_w = max(32, int(round(ww * yn_scale)))
        yn_h = max(32, int(round(wh * yn_scale)))
        work_bgr = cv2.cvtColor(work, cv2.COLOR_GRAY2BGR) if len(work.shape) == 2 else work
        if yn_scale < 1.0:
            scan_bgr = cv2.resize(work_bgr, (yn_w, yn_h), interpolation=cv2.INTER_LINEAR)
        else:
            scan_bgr = work_bgr

        eff_thresh = float(score_threshold) if score_threshold is not None else (0.35 if high_res else 0.38)
        src_tag = "yunet_hr" if high_res else "yunet"
        yn_dets = _run_yunet_scan(
            scan_bgr,
            score_threshold=eff_thresh,
            fw=fw, fh=fh, sw=sw, sh=sh,
            offset_x=offset_x, offset_y=offset_y,
            yn_scale=yn_scale,
            src_tag=src_tag,
        )

        # In high_res mode, ONLY run CLAHE / 0.55x coarse rescue when primary YuNet missed
        # or produced low-confidence (< 0.52) hits — avoids 3x neural cost on clear talking heads.
        primary_conf = max((d.confidence for d in yn_dets), default=0.0)
        if high_res and (not yn_dets or primary_conf < 0.52):
            lab = cv2.cvtColor(scan_bgr, cv2.COLOR_BGR2LAB)
            l_ch, a_ch, b_ch = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            clahe_bgr = cv2.cvtColor(cv2.merge((clahe.apply(l_ch), a_ch, b_ch)), cv2.COLOR_LAB2BGR)
            yn_dets.extend(
                _run_yunet_scan(
                    clahe_bgr,
                    score_threshold=min(eff_thresh, 0.34),
                    fw=fw, fh=fh, sw=sw, sh=sh,
                    offset_x=offset_x, offset_y=offset_y,
                    yn_scale=yn_scale,
                    src_tag="yunet_hr",
                )
            )
            if not yn_dets and yn_w >= 640 and yn_h >= 360:
                c_scale = 0.55
                cw_s = max(64, int(round(yn_w * c_scale)))
                ch_s = max(64, int(round(yn_h * c_scale)))
                coarse_bgr = cv2.resize(scan_bgr, (cw_s, ch_s), interpolation=cv2.INTER_AREA)
                yn_dets.extend(
                    _run_yunet_scan(
                        coarse_bgr,
                        score_threshold=max(eff_thresh, 0.38),
                        fw=fw, fh=fh, sw=sw, sh=sh,
                        offset_x=offset_x, offset_y=offset_y,
                        yn_scale=yn_scale * (cw_s / float(yn_w)),
                        src_tag="yunet_hr",
                    )
                )
            if yn_dets:
                yn_dets = _nms_detections(yn_dets, iou_thresh=0.35)

        # Rescue pass A: border-padded scan catches large foreground close-ups & frame-edge faces
        if high_res and not yn_dets:
            pad_x = max(16, int(round(yn_w * 0.14)))
            pad_y = max(16, int(round(yn_h * 0.14)))
            padded = cv2.copyMakeBorder(scan_bgr, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_REPLICATE)
            yn_dets = _run_yunet_scan(
                padded,
                score_threshold=min(eff_thresh, 0.32),
                fw=fw, fh=fh, sw=sw, sh=sh,
                offset_x=offset_x, offset_y=offset_y,
                yn_scale=yn_scale,
                src_tag="yunet_hr",
                pad_x=float(pad_x),
                pad_y=float(pad_y),
            )

        # Rescue pass B: +/-18 deg head-tilt scan when angled heads miss upright anchors
        if high_res and not yn_dets:
            center_pt = (yn_w / 2.0, yn_h / 2.0)
            for angle in (-18.0, 18.0):
                rot_m = cv2.getRotationMatrix2D(center_pt, angle, 1.0)
                inv_m = cv2.getRotationMatrix2D(center_pt, -angle, 1.0)
                tilted = cv2.warpAffine(scan_bgr, rot_m, (yn_w, yn_h), borderMode=cv2.BORDER_REPLICATE)
                det_t = _get_yunet_detector(yn_w, yn_h, score_threshold=min(eff_thresh, 0.34))
                if det_t is None:
                    continue
                _, tf = det_t.detect(tilted)
                if tf is None or len(tf) == 0:
                    continue
                for row in tf:
                    bx, by, bw, bh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
                    score = float(row[14]) if len(row) > 14 else 0.70
                    if bw < 8 or bh < 8:
                        continue
                    tcx, tcy = bx + bw / 2.0, by + bh / 2.0
                    ucx = float(inv_m[0, 0] * tcx + inv_m[0, 1] * tcy + inv_m[0, 2])
                    ucy = float(inv_m[1, 0] * tcx + inv_m[1, 1] * tcy + inv_m[1, 2])
                    mx, my, mw, mh = map_box_to_source(
                        offset_x + (ucx - bw / 2.0) / yn_scale,
                        offset_y + (ucy - bh / 2.0) / yn_scale,
                        bw / yn_scale,
                        bh / yn_scale,
                        det_width=fw, det_height=fh,
                        source_width=sw, source_height=sh,
                    )
                    if 0.48 <= (mw / max(1.0, float(mh))) <= 1.90 and mw <= sw * 0.88:
                        yn_dets.append(
                            Detection(
                                x=mx, y=my, width=mw, height=mh,
                                confidence=min(0.95, max(0.35, score)),
                                kind="face", source="yunet_hr",
                            )
                        )
                if yn_dets:
                    break

        max_yn_conf = max((d.confidence for d in yn_dets), default=0.0)
        # Stop immediately when YuNet already found confident face(s) instead of stacking 3 slow Haar passes.
        if yn_dets and (not allow_haar or max_yn_conf >= 0.45):
            return _nms_detections(yn_dets, iou_thresh=0.35)

    # 2. Haar frontal / alt2 / side-profile fallback & low-conf complement
    yunet_active = (cascade_override is None and _YUNET_MODEL_PATH.is_file())
    if yunet_active and not allow_haar:
        return _nms_detections(yn_dets, iou_thresh=0.35)

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY) if len(work.shape) == 3 else work
    gh, gw = gray.shape[:2]

    max_scan_w = 560.0 if high_res else 480.0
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
    alt2 = cascades.get("alt2") if (cascade_override is None and high_res) else None
    profile = cascades.get("profile") if (cascade_override is None and high_res) else None

    min_neighbors = (
        4
        if (roi is not None and cascade_override is None)
        else (6 if (yn_dets and cascade_override is None) else (5 if high_res else 6))
    )
    if cascade_override is not None:
        min_neighbors = 4
    scale_factor = 1.12
    min_sz = (20, 20)

    raw_dets: list[Detection] = list(yn_dets)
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
            if yunet_active and cascade_override is None and (mw > sw * 0.65 or mh > sh * 0.72):
                continue
            raw_dets.append(Detection(x=mx, y=my, width=mw, height=mh, confidence=conf, kind="face", source=src_tag))

    haar_before = len(raw_dets)
    if frontal is not None:
        _emit(
            frontal.detectMultiScale(gray_scan, scaleFactor=scale_factor, minNeighbors=min_neighbors, minSize=min_sz),
            0.80 if not high_res else 0.76,
            "highres" if high_res else "frontal",
        )
    if alt2 is not None and len(raw_dets) == haar_before:
        _emit(alt2.detectMultiScale(gray_scan, scaleFactor=scale_factor, minNeighbors=min_neighbors, minSize=min_sz), 0.74, "alt2")
    if profile is not None and len(raw_dets) == haar_before:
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


def detect_best_visual_region(
    frame: Any,
    *,
    prev_gray: Any | None = None,
    source_width: int | None = None,
    source_height: int | None = None,
    target_aspect: float = 9.0 / 16.0,
) -> Detection | None:
    """Locate the highest-interest visual focal region when no faces appear in frame.

    Combines fast spatial edge density (Sobel gradient magnitude), local luminance/color
    contrast saliency, colorfulness, and optional temporal motion energy on a compact grid
    (<2 ms/frame). Returns ``None`` on near-blank/uniform frames so genuine empty-frame
    safeguards still trigger cleanly.
    """
    if frame is None:
        return None
    try:
        import cv2
    except ImportError:
        return None

    fh, fw = frame.shape[:2]
    if fh < 8 or fw < 8:
        return None
    sw = int(source_width or fw)
    sh = int(source_height or fh)

    scan_w = 160
    scan_h = max(48, min(160, int(round(scan_w * fh / max(1, fw)))))
    small_bgr = cv2.resize(frame, (scan_w, scan_h), interpolation=cv2.INTER_AREA)
    gray_f = (
        cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if len(small_bgr.shape) == 3
        else small_bgr.astype(np.float32)
    )

    # 1. Edge / detail density
    gx = cv2.Sobel(gray_f, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray_f, cv2.CV_32F, 0, 1, ksize=3)
    edge_mag = cv2.magnitude(gx, gy)
    edge_blur = cv2.GaussianBlur(edge_mag, (9, 9), 0)
    p95_e = float(np.percentile(edge_blur, 95))
    if p95_e > 1e-3:
        edge_norm = np.clip(edge_blur / p95_e, 0.0, 1.0)
    else:
        edge_norm = np.zeros_like(edge_blur)

    # 2. Local contrast + HSV saturation standout
    blur_l = cv2.GaussianBlur(gray_f, (21, 21), 0)
    local_contrast = np.abs(gray_f - blur_l)
    p95_c = float(np.percentile(local_contrast, 95))
    contrast_norm = np.clip(local_contrast / p95_c, 0.0, 1.0) if p95_c > 1e-3 else np.zeros_like(local_contrast)

    if len(small_bgr.shape) == 3:
        hsv = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
        sat = hsv[:, :, 1] / 255.0
        sat_med = float(np.median(sat))
        sat_sal = np.clip(np.abs(sat - sat_med) * 1.8, 0.0, 1.0)
    else:
        sat_sal = np.zeros_like(edge_norm)

    sal_map = 0.50 * edge_norm + 0.30 * contrast_norm + 0.20 * sat_sal

    # 3. Optional temporal motion signal (boosts real moving action when prev_gray matches)
    if prev_gray is not None:
        try:
            pg = cv2.resize(prev_gray, (scan_w, scan_h), interpolation=cv2.INTER_AREA).astype(np.float32)
            diff = np.abs(gray_f - pg)
            diff_b = cv2.GaussianBlur(diff, (9, 9), 0)
            max_d = float(np.max(diff_b))
            if max_d >= 12.0:
                sal_map = sal_map + 0.45 * np.clip(diff_b / max(24.0, float(np.percentile(diff_b, 97))), 0.0, 1.0)
        except Exception:
            pass

    # Gently down-weight extreme top/bottom letterbox bars & corner edge noise
    wy = np.ones((scan_h, 1), dtype=np.float32)
    margin_y = max(2, int(scan_h * 0.08))
    wy[:margin_y, 0] = 0.35
    wy[scan_h - margin_y :, 0] = 0.35
    sal_map = sal_map * wy

    col_energy = np.mean(sal_map, axis=0)
    row_energy = np.mean(sal_map, axis=1)
    if float(np.std(col_energy)) < 0.025 and float(np.max(col_energy) - np.min(col_energy)) < 0.08:
        return None

    # Find highest-scoring horizontal crop window matching target aspect
    est_crop_frac = min(0.92, max(0.22, (sh * max(0.25, target_aspect)) / float(max(1, sw))))
    win_cols = max(8, min(scan_w - 1, int(round(scan_w * est_crop_frac))))
    csum = np.concatenate([[0.0], np.cumsum(col_energy, dtype=np.float64)])
    window_scores = csum[win_cols:] - csum[:-win_cols]
    if window_scores.size == 0:
        return None

    best_x0 = int(np.argmax(window_scores))
    best_score = float(window_scores[best_x0]) / float(win_cols)
    mean_score = float(np.mean(col_energy))
    # Require noticeable visual focus concentration (avoid panning for uniform backgrounds)
    if best_score < max(0.10, mean_score * 1.12):
        return None

    # Refine focal centroid INSIDE the winning horizontal window so box tracks visual peak cleanly
    sub_col = col_energy[best_x0 : best_x0 + win_cols]
    thresh_c = float(np.max(sub_col)) * 0.55
    active_cols = np.where(sub_col >= thresh_c)[0]
    if active_cols.size > 0:
        lx0 = best_x0 + int(active_cols[0])
        lx1 = best_x0 + int(active_cols[-1]) + 1
    else:
        lx0 = best_x0
        lx1 = best_x0 + win_cols

    # Keep visual subject box reasonably compact so QP solver keeps whole subject framed cleanly
    max_box_cols = max(12, int(win_cols * 0.72))
    if (lx1 - lx0) > max_box_cols:
        cx_sub = best_x0 + float(np.average(np.arange(win_cols), weights=np.maximum(sub_col, 1e-4)))
        lx0 = max(0, int(round(cx_sub - max_box_cols / 2.0)))
        lx1 = min(scan_w, lx0 + max_box_cols)

    # Vertical focus inside the winning slice
    sal_slice = sal_map[:, lx0:lx1]
    row_slice = np.mean(sal_slice, axis=1) if sal_slice.size else row_energy
    thresh_r = float(np.max(row_slice)) * 0.50
    active_rows = np.where(row_slice >= thresh_r)[0]
    if active_rows.size > 0:
        ly0 = int(active_rows[0])
        ly1 = int(active_rows[-1]) + 1
    else:
        ly0 = max(0, int(scan_h * 0.15))
        ly1 = min(scan_h, int(scan_h * 0.85))

    mx, my, mw, mh = map_box_to_source(
        lx0,
        ly0,
        max(4, lx1 - lx0),
        max(4, ly1 - ly0),
        det_width=scan_w,
        det_height=scan_h,
        source_width=sw,
        source_height=sh,
    )
    conf = min(0.88, max(0.45, best_score / max(0.25, mean_score * 2.0)))
    return Detection(x=mx, y=my, width=mw, height=mh, confidence=conf, kind="visual", source="saliency")


def summarize_smart_framing(
    detections: Sequence[Detection],
    *,
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    fallback_visual: Detection | None = None,
) -> dict[str, Any]:
    """Compute complete-face, group-center, or best-visual framing coordinates for one frame.

    Rules:
    - Single face: protect full head (margin left/right/top/bottom) and center smoothly;
      flag ``use_blurred_fit=True`` if a close-up face physically exceeds ``crop_width``.
    - Group of faces (>= 2 foreground faces): frame the exact bounding-box center of those faces,
      flagging ``use_blurred_fit=True`` when the group spans wider than ``crop_width``.
    - No faces: frame around ``fallback_visual`` (motion / visual saliency) or center fallback.
    """
    sw = max(1, int(source_width))
    sh = max(1, int(source_height))
    cw = max(1, min(sw, int(crop_width)))
    ch = max(1, min(sh, int(crop_height)))

    faces = [d for d in detections if d.kind in ("face", "head")]
    if faces:
        max_area = max(d.area for d in faces)
        fg_faces = [d for d in faces if d.area >= max_area * 0.22]
        if not fg_faces:
            fg_faces = [max(faces, key=lambda d: (d.area, d.confidence))]

        if len(fg_faces) == 1:
            d = fg_faces[0]
            pad_w = d.width * 0.26
            pad_top = d.height * 0.36
            pad_bot = d.height * 0.24
            ul = max(0, int(math.floor(d.x - pad_w)))
            ur = min(sw, int(math.ceil(d.x + d.width + pad_w)))
            ut = max(0, int(math.floor(d.y - pad_top)))
            ub = min(sh, int(math.ceil(d.y + d.height + pad_bot)))
            cx = 0.5 * (ul + ur)
            cy = 0.5 * (ut + ub)
            needs_blurred = (d.width * 1.12 > cw) or (d.height * 1.12 > ch)
            return {
                "mode": "face",
                "center_x": cx,
                "center_y": cy,
                "x_ratio": max(0.0, min(1.0, cx / float(sw))),
                "y_ratio": max(0.0, min(1.0, cy / float(sh))),
                "union": (ul, ut, ur, ub),
                "face_count": 1,
                "use_blurred_fit": needs_blurred,
            }

        from viralcut.vision.crop_planner import choose_best_complete_face_subset

        items = [
            ((d.x, d.y, d.width, d.height), float(d.area) * max(0.3, float(d.confidence)))
            for d in fg_faces
        ]
        chosen_idxs, u_box, ref_iv, _zero_hc, _worst_hc = choose_best_complete_face_subset(
            items,
            sw,
            sh,
            cw,
            ch,
        )

        # When < 4 faces are detected, NEVER force wide blurred-fit or cut between far faces:
        # frame the largest complete-face subset (1, 2, or 3 faces) inside cw x ch without slicing any face.
        # For >= 4 faces, crop directly if all 4+ fit inside crop, else preserve wide group with blurred fit.
        if chosen_idxs and u_box is not None and ref_iv is not None and (
            len(fg_faces) < 4 or len(chosen_idxs) == len(fg_faces)
        ):
            rx0, rx1, ry0, ry1 = ref_iv
            u_cx = 0.5 * (u_box[0] + u_box[2])
            u_cy = 0.5 * (u_box[1] + u_box[3])
            best_origin_x = max(float(rx0), min(float(rx1), u_cx - cw * 0.5))
            best_origin_y = max(float(ry0), min(float(ry1), u_cy - ch * 0.5)) if ch < sh else 0.0
            crop_cx = best_origin_x + cw * 0.5
            crop_cy = (best_origin_y + ch * 0.5) if ch < sh else u_cy
            return {
                "mode": "group_center" if len(chosen_idxs) >= 2 else "face",
                "center_x": crop_cx,
                "center_y": crop_cy,
                "x_ratio": max(0.0, min(1.0, crop_cx / float(sw))),
                "y_ratio": max(0.0, min(1.0, crop_cy / float(sh))),
                "union": u_box,
                "face_count": len(chosen_idxs),
                "use_blurred_fit": False,
            }

        # Wide 4+ crowd/panel or ultra-close-up where no single face physically fits inside cw x ch
        ul = max(0, int(math.floor(min(d.x - d.width * 0.22 for d in fg_faces))))
        ur = min(sw, int(math.ceil(max(d.x + d.width * 1.22 for d in fg_faces))))
        ut = max(0, int(math.floor(min(d.y - d.height * 0.32 for d in fg_faces))))
        ub = min(sh, int(math.ceil(max(d.y + d.height * 1.20 for d in fg_faces))))
        group_mid_x = 0.5 * (ul + ur)
        group_mid_y = 0.5 * (ut + ub)
        return {
            "mode": "group_center",
            "center_x": group_mid_x,
            "center_y": group_mid_y,
            "x_ratio": max(0.0, min(1.0, group_mid_x / float(sw))),
            "y_ratio": max(0.0, min(1.0, group_mid_y / float(sh))),
            "union": (ul, ut, ur, ub),
            "face_count": len(fg_faces),
            "use_blurred_fit": True,
        }

    bodies = [d for d in detections if d.kind in ("person", "upper_body")]
    if bodies:
        ul = max(0, min(d.x for d in bodies))
        ur = min(sw, max(d.x + d.width for d in bodies))
        ut = max(0, min(d.y for d in bodies))
        ub = min(sh, max(d.y + d.height for d in bodies))
        cx = 0.5 * (ul + ur)
        cy = 0.5 * (ut + ub)
        return {
            "mode": "person_group" if len(bodies) >= 2 else "person",
            "center_x": cx,
            "center_y": cy,
            "x_ratio": max(0.0, min(1.0, cx / float(sw))),
            "y_ratio": max(0.0, min(1.0, cy / float(sh))),
            "union": (ul, ut, ur, ub),
            "face_count": 0,
            "use_blurred_fit": False,
        }

    if fallback_visual is not None:
        cx = fallback_visual.center_x
        cy = fallback_visual.center_y
        return {
            "mode": "best_visual" if fallback_visual.kind == "visual" else "motion",
            "center_x": cx,
            "center_y": cy,
            "x_ratio": max(0.0, min(1.0, cx / float(sw))),
            "y_ratio": max(0.0, min(1.0, cy / float(sh))),
            "union": (
                fallback_visual.x,
                fallback_visual.y,
                fallback_visual.x + fallback_visual.width,
                fallback_visual.y + fallback_visual.height,
            ),
            "face_count": 0,
            "use_blurred_fit": False,
        }

    return {
        "mode": "center",
        "center_x": sw / 2.0,
        "center_y": sh / 2.0,
        "x_ratio": 0.5,
        "y_ratio": 0.5,
        "union": None,
        "face_count": 0,
        "use_blurred_fit": False,
    }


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
        self._prev_zm_raw: np.ndarray | None = None
        self._prev_zm_norm: float = 0.0
        self._prev_hist: Any = None
        self._anchor_thumb: np.ndarray | None = None
        self._anchor_zero_mean: np.ndarray | None = None
        self._anchor_zm_raw: np.ndarray | None = None
        self._anchor_zm_norm: float = 0.0
        self._anchor_hist: Any = None
        self._in_flash = False
        self._last_cut_ts: float = -10.0

    def reset_for_new_source(self) -> None:
        """Reset state completely on explicit source switch."""
        self.scene_id += 1
        self._prev_thumb = None
        self._prev_zero_mean = None
        self._prev_zm_raw = None
        self._prev_zm_norm = 0.0
        self._prev_hist = None
        self._anchor_thumb = None
        self._anchor_zero_mean = None
        self._anchor_zm_raw = None
        self._anchor_zm_norm = 0.0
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
            thumb_u8 = cv2.cvtColor(bgr_thumb, cv2.COLOR_BGR2GRAY)
            thumb = thumb_u8.astype(np.float32)
            color_hist = cv2.calcHist([bgr_thumb], [0, 1, 2], None, [8, 8, 8], [0, 256, 0, 256, 0, 256])
            cv2.normalize(color_hist, color_hist)
        else:
            thumb_u8 = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_NEAREST)
            thumb = thumb_u8.astype(np.float32)
            color_hist = cv2.calcHist([thumb_u8], [0], None, [64], [0, 256])
            cv2.normalize(color_hist, color_hist)

        luma_hist = cv2.calcHist([thumb_u8], [0], None, [64], [0, 256])
        cv2.normalize(luma_hist, luma_hist)

        mean_val = float(np.mean(thumb))
        std_val = max(8.0, float(np.std(thumb)))
        zm_raw = thumb - np.float32(mean_val)
        zm_norm = float(np.linalg.norm(zm_raw))
        zero_mean = zm_raw * np.float32(32.0 / std_val) + np.float32(128.0)

        if self._prev_hist is None or self._prev_zero_mean is None or self._prev_thumb is None or self._prev_zm_raw is None:
            self._prev_thumb = thumb
            self._prev_zero_mean = zero_mean
            self._prev_zm_raw = zm_raw
            self._prev_zm_norm = zm_norm
            self._prev_hist = (luma_hist, color_hist)
            self._anchor_thumb = thumb
            self._anchor_zero_mean = zero_mean
            self._anchor_zm_raw = zm_raw
            self._anchor_zm_norm = zm_norm
            self._anchor_hist = (luma_hist, color_hist)
            self._in_flash = False
            return CutDecision(False, self.scene_id, frame_id, timestamp_s, 0.0, 0.0, "first_frame")

        def _compare(
            ref_thumb: np.ndarray,
            ref_zm: np.ndarray,
            ref_zm_raw: np.ndarray,
            ref_zm_norm: float,
            ref_hist: Any,
        ) -> tuple[float, float, float, float]:
            r_luma, r_color = ref_hist
            ld = float(cv2.compareHist(r_luma, luma_hist, cv2.HISTCMP_BHATTACHARYYA))
            cd = float(cv2.compareHist(r_color, color_hist, cv2.HISTCMP_BHATTACHARYYA))
            hd = max(ld, cd)
            np_prod = ref_zm_norm * zm_norm
            c_val = float(np.sum(ref_zm_raw * zm_raw) / np_prod) if np_prod > 1e-4 else 1.0
            nm = float(np.mean(np.abs(zero_mean - ref_zm)))
            rm = float(np.mean(np.abs(thumb - ref_thumb)))
            return hd, c_val, nm, rm

        hist_dist, corr, norm_mad, raw_mad = _compare(
            self._prev_thumb, self._prev_zero_mean, self._prev_zm_raw, self._prev_zm_norm, self._prev_hist
        )
        # If previous frame was a flash pulse, compare against pre-flash anchor as well so recovery isn't flagged!
        if (
            self._in_flash
            and self._anchor_thumb is not None
            and self._anchor_zero_mean is not None
            and self._anchor_zm_raw is not None
            and self._anchor_hist is not None
        ):
            a_hd, a_corr, a_nm, a_rm = _compare(
                self._anchor_thumb, self._anchor_zero_mean, self._anchor_zm_raw, self._anchor_zm_norm, self._anchor_hist
            )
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
        self._prev_zm_raw = zm_raw
        self._prev_zm_norm = zm_norm
        self._prev_hist = (luma_hist, color_hist)
        if flash_like and not is_cut:
            self._in_flash = True
        else:
            self._in_flash = False
            self._anchor_thumb = thumb
            self._anchor_zero_mean = zero_mean
            self._anchor_zm_raw = zm_raw
            self._anchor_zm_norm = zm_norm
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

    def __init__(self, *, max_gap_s: float = 0.85, max_lost_s: float = 1.45) -> None:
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
        primary = [d for d in detections if d.kind in ("face", "head") and d.confidence >= 0.36]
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
            for tid, j in _associate(secondary, min_iou=0.08, max_dist_ratio=2.3):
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
