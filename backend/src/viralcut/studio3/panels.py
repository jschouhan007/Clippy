"""Studio 3 Panel Processor: Memory-bounded strip stitching, gutter slicing, CV quality & manual edits.

Implements Section 4 of the Studio 3 spec + user quality filters:
- Stitches consecutive webtoon strip slices BEFORE cutting at gutters so panels are
  never split across raw image page breaks.
- Detects white, black, and smooth gradient gutters.
- Rejects blank/solid spacers and tiny half-cut fragments locally before Vision API calls.
- Detects faces (reusing ``viralcut.vision.tracker.detect_faces_multi``) and salient
  visual regions so 9:16 framing never crops off character faces.
- Provides optional (checkbox) local upscaling & speech-bubble text inpainting while
  leaving ``raw/`` originals untouched.
- Implements manual crop, split, and merge operations on the panel list.
"""

from __future__ import annotations

import os
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from viralcut.core.config import Settings, get_settings
from viralcut.core.hashing import hash_bytes
from viralcut.core.logging import get_logger
from viralcut.core.resources import apply_opencv_thread_cap, get_cpu_thread_budget, low_priority_worker_context
from viralcut.studio3.schemas import PanelRecord, Studio3Job, TrashedPanelRecord
from viralcut.studio3.storage import (
    get_studio3_job_dirs,
    is_studio3_cancelled,
    load_studio3_job,
    save_studio3_job,
    update_studio3_job_status,
)
from viralcut.vision.tracker import detect_best_visual_region, detect_faces_multi

__all__ = [
    "PanelProcessCancelledError",
    "PanelProcessError",
    "apply_bubble_removal_mask",
    "auto_frame_panels",
    "evaluate_and_save_panel",
    "flag_duplicate_and_promo_panels",
    "manual_crop_panel",
    "manual_delete_panel",
    "manual_merge_panels",
    "manual_purge_trash",
    "manual_restore_panel",
    "manual_split_panel",
    "process_and_slice_panels",
]

_logger = get_logger("studio3.panels")

_MAX_CARRY_HEIGHT = 8200
_MIN_GUTTER_ROWS = 16
_MIN_PANEL_HEIGHT = 140


class PanelProcessError(RuntimeError):
    """Raised when panel slicing or manual image editing fails."""


class PanelProcessCancelledError(PanelProcessError):
    """Raised when user cancels active panel processing."""


def _find_gutter_bands(
    img_bgr: np.ndarray,
    *,
    min_run: int = _MIN_GUTTER_ROWS,
) -> list[tuple[int, int]]:
    """Detect horizontal gutter bands across white, black, or gradient backgrounds."""
    h, w = img_bgr.shape[:2]
    if h < min_run:
        return []

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    # Ignore outermost 3% left/right edge pixels to avoid thin 1-2px reader borders
    margin = max(2, int(w * 0.03))
    inner = gray[:, margin : max(margin + 4, w - margin)]

    row_std = np.std(inner, axis=1)
    row_mean = np.mean(inner, axis=1)
    # Row-to-row mean delta lets smooth vertical gradients still register as gutters
    row_delta = np.zeros_like(row_mean)
    if h > 1:
        row_delta[1:] = np.abs(np.diff(row_mean))

    is_gutter = (row_std <= 7.5) & (row_delta <= 4.5)

    bands: list[tuple[int, int]] = []
    start: int | None = None
    for y in range(h):
        if is_gutter[y]:
            if start is None:
                start = y
        else:
            if start is not None and (y - start) >= min_run:
                bands.append((start, y))
            start = None
    if start is not None and (h - start) >= min_run:
        bands.append((start, h))
    return bands


def _trim_vertical_gutters(img_bgr: np.ndarray, pad: int = 8) -> np.ndarray:
    """Trim excess solid/gradient top & bottom gutter padding while keeping small margin."""
    h, w = img_bgr.shape[:2]
    if h <= 40:
        return img_bgr
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    margin = max(2, int(w * 0.03))
    inner = gray[:, margin : max(margin + 4, w - margin)]
    row_std = np.std(inner, axis=1)
    row_mean = np.mean(inner, axis=1)
    row_delta = np.zeros_like(row_mean)
    row_delta[1:] = np.abs(np.diff(row_mean))

    non_gutter = np.where((row_std > 8.5) | (row_delta > 5.0))[0]
    if non_gutter.size == 0:
        return img_bgr[:0, :]  # Pure blank spacer

    top = max(0, int(non_gutter[0]) - pad)
    bot = min(h, int(non_gutter[-1]) + 1 + pad)
    return img_bgr[top:bot, :]


def _trim_horizontal_borders(img_bgr: np.ndarray, pad: int = 2) -> np.ndarray:
    """Trim solid white/black scanner margins from left & right edges without cutting artwork."""
    h, w = img_bgr.shape[:2]
    if w < 260 or h < 40:
        return img_bgr
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    margin_y = max(2, int(h * 0.03))
    inner = gray[margin_y : max(margin_y + 4, h - margin_y), :]
    col_std = np.std(inner, axis=0)
    col_mean = np.mean(inner, axis=0)
    col_delta = np.zeros_like(col_mean)
    if w > 1:
        col_delta[1:] = np.abs(np.diff(col_mean))

    active_cols = np.where((col_std > 7.5) | (col_delta > 4.5))[0]
    if active_cols.size == 0:
        return img_bgr
    max_trim = int(w * 0.14)
    left = min(max_trim, max(0, int(active_cols[0]) - pad))
    right = max(w - max_trim, min(w, int(active_cols[-1]) + 1 + pad))
    if right - left < max(200, int(w * 0.65)):
        return img_bgr
    if left == 0 and right == w:
        return img_bgr
    return img_bgr[:, left:right]


def _split_tall_chunk_for_shorts(
    img_bgr: np.ndarray,
    *,
    max_aspect: float = 1.88,
    ideal_aspect: float = 1.778,
) -> list[np.ndarray]:
    """Subdivide an ultra-tall strip into balanced ~9:16 Shorts chunks at quiet, face-safe rows."""
    h, w = img_bgr.shape[:2]
    max_h = max(320, int(round(w * max_aspect)))
    if w <= 0 or h <= max_h:
        return [img_bgr]

    ideal_h = max(280, int(round(w * ideal_aspect)))
    min_step = max(220, int(round(w * 1.05)))
    min_tail = max(180, int(round(w * 0.72)))

    # Downsample horizontally once for fast per-row edge energy & variance lookup
    small_w = min(w, 320)
    scale = small_w / float(w)
    small_h = max(2, int(round(h * scale)))
    small_gray = cv2.cvtColor(
        cv2.resize(img_bgr, (small_w, small_h), interpolation=cv2.INTER_AREA),
        cv2.COLOR_BGR2GRAY,
    )
    edges = cv2.Canny(small_gray, 60, 160).astype(np.float32) / 255.0
    row_edge_small = np.mean(edges, axis=1)
    row_std_small = np.std(small_gray.astype(np.float32), axis=1) / 64.0
    row_score_full = np.interp(
        np.arange(h, dtype=np.float32),
        np.linspace(0, h - 1, small_h, dtype=np.float32),
        row_edge_small + 0.35 * row_std_small,
    )

    # Heavily penalize rows overlapping any detected character face so cuts never bisect faces
    face_penalty = np.zeros(h, dtype=np.float32)
    try:
        face_scale = min(1.0, 512.0 / float(max(h, w)))
        face_img = (
            cv2.resize(
                img_bgr,
                (max(1, int(round(w * face_scale))), max(1, int(round(h * face_scale)))),
                interpolation=cv2.INTER_AREA,
            )
            if face_scale < 1.0
            else img_bgr
        )
        dets = detect_faces_multi(face_img, min_neighbors=4, allow_highres_retry=False)
        inv = 1.0 / face_scale
        for d in dets[:16]:
            fy0 = max(0, int(round((d.y - d.height * 0.12) * inv)))
            fy1 = min(h, int(round((d.y + d.height * 1.12) * inv)))
            face_penalty[fy0:fy1] += 1000.0
    except Exception:
        pass

    chunks: list[np.ndarray] = []
    cursor = 0
    while (h - cursor) > max_h:
        lo = cursor + min_step
        hi = min(h - min_tail, cursor + max_h)
        if lo >= hi:
            # Tail barely exceeds max_h -> split evenly down the middle of remaining range
            mid_cut = cursor + (h - cursor) // 2
            chunks.append(img_bgr[cursor:mid_cut, :])
            cursor = mid_cut
            break

        ideal_y = min(hi, max(lo, cursor + ideal_h))
        cand_rows = np.arange(lo, hi + 1, dtype=np.float32)
        dist_pen = 0.08 * np.abs(cand_rows - float(ideal_y)) / float(max(1, w))
        scores = row_score_full[lo : hi + 1] + face_penalty[lo : hi + 1] + dist_pen
        best_y = lo + int(np.argmin(scores))
        chunks.append(img_bgr[cursor:best_y, :])
        cursor = best_y

    if cursor < h:
        tail = img_bgr[cursor:, :]
        if tail.shape[0] >= _MIN_PANEL_HEIGHT or not chunks:
            chunks.append(tail)
        else:
            chunks[-1] = np.vstack([chunks[-1], tail])
    return chunks


def _compute_panel_metrics(img_bgr: np.ndarray) -> dict[str, Any]:
    """Run fast downsampled CV face, detail, blank, and half-cut border checks on a panel."""
    h, w = img_bgr.shape[:2]
    max_side = max(h, w)
    cv_scale = 1.0
    small_bgr = img_bgr
    if max_side > 512:
        cv_scale = 512.0 / float(max_side)
        small_bgr = cv2.resize(
            img_bgr,
            (max(1, int(round(w * cv_scale))), max(1, int(round(h * cv_scale)))),
            interpolation=cv2.INTER_AREA,
        )
    sh, sw = small_bgr.shape[:2]

    gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY)
    luma_std = float(np.std(gray))

    edges = cv2.Canny(gray, 70, 170)
    edge_density = float(np.count_nonzero(edges)) / float(max(1, sh * sw))
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

    hsv = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2HSV)
    mean_sat = float(np.mean(hsv[:, :, 1])) / 255.0

    is_blank = (luma_std < 7.5 and edge_density < 0.008) or h < _MIN_PANEL_HEIGHT

    # Half-cut fragment heuristic: thin sliver with dense inked art flush against top/bottom cut
    edge_rows = min(3, sh)
    top_edge_busy = float(np.count_nonzero(edges[:edge_rows, :])) / float(max(1, edge_rows * sw))
    bot_edge_busy = float(np.count_nonzero(edges[max(0, sh - edge_rows) :, :])) / float(max(1, edge_rows * sw))
    is_half_cut = bool(
        h < 230
        and (h / float(max(1, w))) < 0.30
        and (top_edge_busy > 0.10 or bot_edge_busy > 0.10)
    )

    face_boxes: list[dict[str, int]] = []
    focal_x = 0.5
    focal_y = 0.45

    if not is_blank:
        try:
            dets = detect_faces_multi(small_bgr, min_neighbors=4, allow_highres_retry=False)
        except Exception:
            dets = []

        inv_scale = 1.0 / cv_scale
        if dets:
            for d in dets[:6]:
                face_boxes.append(
                    {
                        "x": int(round(d.x * inv_scale)),
                        "y": int(round(d.y * inv_scale)),
                        "width": int(round(d.width * inv_scale)),
                        "height": int(round(d.height * inv_scale)),
                    }
                )
            total_area = sum(max(1, d.area) for d in dets[:4])
            focal_x = sum(d.center_x * max(1, d.area) for d in dets[:4]) / float(max(1, total_area)) / float(max(1, sw))
            focal_y = sum(d.center_y * max(1, d.area) for d in dets[:4]) / float(max(1, total_area)) / float(max(1, sh))
        else:
            try:
                bx, by, bw, bh = detect_best_visual_region(small_bgr)
                if bw > 0 and bh > 0:
                    focal_x = (bx + bw * 0.5) / float(max(1, sw))
                    focal_y = (by + bh * 0.5) / float(max(1, sh))
            except Exception:
                pass

    focal_x = max(0.08, min(0.92, float(focal_x)))
    focal_y = max(0.08, min(0.92, float(focal_y)))

    # 0..10 graphic & scene richness score
    detail_pts = min(4.8, (edge_density / 0.11) * 4.8)
    sharp_pts = min(1.8, (lap_var / 1400.0) * 1.8)
    color_pts = min(1.4, mean_sat * 2.5)
    face_pts = 2.0 if face_boxes else 0.0
    visual_score = round(max(0.0, min(10.0, detail_pts + sharp_pts + color_pts + face_pts)), 2)

    return {
        "is_blank": is_blank,
        "is_half_cut": is_half_cut,
        "face_boxes": face_boxes,
        "focal_x": round(focal_x, 4),
        "focal_y": round(focal_y, 4),
        "visual_score": visual_score,
        "has_faces": bool(face_boxes),
    }


def _optional_upscale_bgr(img_bgr: np.ndarray) -> np.ndarray:
    """Optional crisp Lanczos upscale for low-res panels (bounded <=1440px wide)."""
    h, w = img_bgr.shape[:2]
    if w >= 960 or w <= 0 or h <= 0:
        return img_bgr
    scale = min(1.75, 1180.0 / float(w))
    new_w = int(round(w * scale))
    new_h = int(round(h * scale))
    up = cv2.resize(img_bgr, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)
    blur = cv2.GaussianBlur(up, (0, 0), sigmaX=1.1)
    return cv2.addWeighted(up, 1.22, blur, -0.22, 0)


def apply_bubble_removal_mask(
    img_bgr: np.ndarray,
    text_polygons: list[list[list[float]]],
) -> np.ndarray:
    """Inpaint inside speech-bubble text bounding polygons without altering artwork outside."""
    h, w = img_bgr.shape[:2]
    if not text_polygons or h < 20 or w < 20:
        return img_bgr

    mask = np.zeros((h, w), dtype=np.uint8)
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)

    for poly in text_polygons:
        if not poly or len(poly) < 3:
            continue
        pts = np.array([[int(round(pt[0])), int(round(pt[1]))] for pt in poly], dtype=np.int32)
        x, y, bw, bh = cv2.boundingRect(pts)
        if bw <= 4 or bh <= 4 or (bw * bh) > (w * h * 0.35):
            continue
        # Pad lightly and verify surrounding region is bubble-like (mostly light or dark uniform fill)
        x0 = max(0, x - 4)
        y0 = max(0, y - 4)
        x1 = min(w, x + bw + 4)
        y1 = min(h, y + bh + 4)
        patch = gray[y0:y1, x0:x1]
        if patch.size == 0:
            continue
        # Only erase crisp dark-on-light or light-on-dark bubble text
        p90 = float(np.percentile(patch, 90))
        p10 = float(np.percentile(patch, 10))
        if (p90 - p10) >= 35.0:
            cv2.fillPoly(mask, [pts], 255)

    if not np.any(mask):
        return img_bgr
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    dilated = cv2.dilate(mask, kernel, iterations=1)
    return cv2.inpaint(img_bgr, dilated, inpaintRadius=4, flags=cv2.INPAINT_TELEA)


def evaluate_and_save_panel(
    img_bgr: np.ndarray,
    *,
    panel_id: str,
    order: int,
    raw_path: str = "",
    panels_dir: Path,
    source_url: str | None = None,
    enable_upscale: bool = False,
    trim_borders: bool = True,
) -> PanelRecord | None:
    """Run local CV metrics, optionally upscale, and write panel JPG + PanelRecord."""
    trimmed = _trim_horizontal_borders(_trim_vertical_gutters(img_bgr)) if trim_borders else img_bgr
    if trimmed.size == 0:
        return None
    h, w = trimmed.shape[:2]
    metrics = _compute_panel_metrics(trimmed)
    if metrics["is_blank"]:
        return None

    out_img = _optional_upscale_bgr(trimmed) if enable_upscale else trimmed
    oh, ow = out_img.shape[:2]

    filename = f"{panel_id}.jpg"
    panel_path = panels_dir / filename
    ok, enc = cv2.imencode(".jpg", out_img, [int(cv2.IMWRITE_JPEG_QUALITY), 93])
    if not ok:
        return None
    jpg_bytes = enc.tobytes()
    panel_path.write_bytes(jpg_bytes)

    is_cut = bool(metrics["is_half_cut"])
    category = (
        "blank_or_half_cut"
        if is_cut
        else ("face_closeup" if metrics["has_faces"] else ("high_graphic" if metrics["visual_score"] >= 6.8 else "dialogue"))
    )

    resolved_raw = (raw_path or "").strip() or str(panel_path)
    return PanelRecord(
        id=panel_id,
        order=order,
        filename=filename,
        raw_path=resolved_raw,
        panel_path=str(panel_path),
        source_url=source_url,
        width=int(ow),
        height=int(oh),
        file_size_bytes=len(jpg_bytes),
        sha256=hash_bytes(jpg_bytes),
        kept=not is_cut,
        is_hero=False,
        is_tall=bool(oh >= ow * 2.15),
        confidence=0.45 if is_cut else 0.85,
        notes="Filtered locally as thin border sliver" if is_cut else "",
        focal_x=float(metrics["focal_x"]),
        focal_y=float(metrics["focal_y"]),
        face_boxes=metrics["face_boxes"],
        visual_score=float(metrics["visual_score"]),
        panel_category=category,  # type: ignore[arg-type]
        has_clear_faces=bool(metrics["has_faces"]),
        is_blank_or_cut=is_cut,
    )


def _resize_to_width(img_bgr: np.ndarray, target_w: int) -> np.ndarray:
    h, w = img_bgr.shape[:2]
    if w == target_w or w <= 0 or h <= 0:
        return img_bgr
    scale = float(target_w) / float(w)
    new_h = max(1, int(round(h * scale)))
    interp = cv2.INTER_AREA if target_w < w else cv2.INTER_CUBIC
    return cv2.resize(img_bgr, (target_w, new_h), interpolation=interp)


def _find_emergency_cut_row(img_bgr: np.ndarray) -> int:
    """When a huge strip exceeds max RAM height without a clean gutter, split at lowest-variance row."""
    h, w = img_bgr.shape[:2]
    low = max(1, int(h * 0.65))
    high = max(low + 1, int(h * 0.92))
    gray = cv2.cvtColor(img_bgr[low:high, :], cv2.COLOR_BGR2GRAY).astype(np.float32)
    stds = np.std(gray, axis=1)
    return low + int(np.argmin(stds))


def process_and_slice_panels(
    job_id: str,
    *,
    settings: Settings | None = None,
) -> Studio3Job:
    """Stitch raw strip images in reading order and cut cleanly at panel gutters."""
    cfg = settings or get_settings()
    apply_opencv_thread_cap()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Studio 3 job {job_id!r} not found.")

    # Prefer original untouched files in dirs.raw_dir in reading order (so re-slicing never loses pages)
    url_by_stem: dict[str, str | None] = {}
    for p in job.panels:
        if p.source_url:
            if p.raw_path:
                url_by_stem.setdefault(Path(p.raw_path).stem, p.source_url)
            url_by_stem.setdefault(Path(p.panel_path).stem, p.source_url)

    raw_files = sorted(
        [f for f in dirs.raw_dir.iterdir() if f.is_file()],
        key=lambda x: x.name,
    )
    if raw_files:
        raw_sources: list[tuple[Path, str | None]] = [
            (f, url_by_stem.get(f.stem)) for f in raw_files
        ]
    else:
        raw_sources = []
        seen_raw: set[str] = set()
        for p in job.panels:
            cand = Path(p.panel_path) if p.panel_path and Path(p.panel_path).is_file() else Path(p.raw_path)
            if cand.is_file() and str(cand) not in seen_raw:
                seen_raw.add(str(cand))
                raw_sources.append((cand, p.source_url))

    if not raw_sources:
        raise PanelProcessError("No raw chapter images found to slice.")

    update_studio3_job_status(
        job_id,
        status="processing",
        progress=0.06,
        stage_message=f"Stitching & detecting panel gutters across {len(raw_sources)} strip pages...",
        clear_errors=True,
        settings=cfg,
    )

    with low_priority_worker_context(low_priority=True):
        # Compute median width via zero-decode Pillow header read (~5ms across 172 slices)
        from PIL import Image as _PilImage
        from concurrent.futures import Future, ThreadPoolExecutor

        widths: list[int] = []
        for rp, _ in raw_sources:
            try:
                with _PilImage.open(rp) as pil_im:
                    pw = int(pil_im.size[0])
                    if pw >= 120:
                        widths.append(pw)
            except Exception:
                continue
        if not widths:
            raise PanelProcessError("Could not decode any raw chapter image.")

        widths.sort()
        median_w = widths[len(widths) // 2]
        target_w = max(640, min(1080, median_w))

        # Write new panels cleanly after clearing old sliced files
        for old in dirs.panels_dir.iterdir():
            if old.is_file():
                old.unlink(missing_ok=True)

        pending_futures: list[Future[PanelRecord | None]] = []
        carry_img: np.ndarray | None = None
        carry_src_url: str | None = None
        panel_counter = 1
        enable_upscale = bool(job.settings.enable_upscale)

        with ThreadPoolExecutor(max_workers=1) as cv_pool:
            def _emit_chunk(chunk_bgr: np.ndarray, src_url: str | None) -> None:
                nonlocal panel_counter
                trimmed = _trim_horizontal_borders(_trim_vertical_gutters(chunk_bgr))
                if trimmed.size == 0 or trimmed.shape[0] < _MIN_PANEL_HEIGHT:
                    return
                # Subdivide ultra-tall strips (>2.05x height/width) into face-safe ~9:16 Shorts panels
                sub_chunks = (
                    _split_tall_chunk_for_shorts(trimmed, max_aspect=1.88, ideal_aspect=1.778)
                    if trimmed.shape[0] > int(round(max(1, trimmed.shape[1]) * 2.05))
                    else [trimmed]
                )
                for sub in sub_chunks:
                    pid = f"p{panel_counter:03d}"
                    order_i = panel_counter - 1
                    chunk_copy = sub.copy()
                    fut = cv_pool.submit(
                        evaluate_and_save_panel,
                        chunk_copy,
                        panel_id=pid,
                        order=order_i,
                        raw_path="",
                        panels_dir=dirs.panels_dir,
                        source_url=src_url,
                        enable_upscale=enable_upscale,
                    )
                    pending_futures.append(fut)
                    panel_counter += 1

            total_raw = len(raw_sources)
            for idx, (rp, src_url) in enumerate(raw_sources):
                if is_studio3_cancelled(job_id):
                    raise PanelProcessCancelledError("Panel slicing cancelled by user.")

                img = cv2.imread(str(rp), cv2.IMREAD_COLOR)
                if img is None:
                    continue
                norm = _resize_to_width(img, target_w)
                if carry_img is None:
                    carry_img = norm
                    carry_src_url = src_url
                else:
                    carry_img = np.vstack([carry_img, norm])

                # Emit all panels strictly above the LAST clean gutter so bottom half-panels wait for next strip!
                bands = _find_gutter_bands(carry_img)
                if bands:
                    cut_y = 0
                    for b_idx, (gs, ge) in enumerate(bands):
                        mid = (gs + ge) // 2
                        if mid - cut_y >= _MIN_PANEL_HEIGHT:
                            _emit_chunk(carry_img[cut_y:mid, :], carry_src_url or src_url)
                            cut_y = mid
                        elif b_idx == 0 and cut_y == 0 and mid > 0:
                            cut_y = mid
                    if cut_y > 0:
                        carry_img = carry_img[cut_y:, :]
                        carry_src_url = src_url

                if carry_img is not None and carry_img.shape[0] > _MAX_CARRY_HEIGHT:
                    split_row = _find_emergency_cut_row(carry_img)
                    _emit_chunk(carry_img[:split_row, :], carry_src_url or src_url)
                    carry_img = carry_img[split_row:, :]

                if idx == 0 or idx + 1 == total_raw or (idx + 1) % 12 == 0:
                    pct = 0.10 + (0.78 * (idx + 1) / float(max(1, total_raw)))
                    update_studio3_job_status(
                        job_id,
                        status="processing",
                        progress=pct,
                        stage_message=f"Stitched {idx + 1}/{total_raw} pages → {len(pending_futures)} candidate panels...",
                        settings=cfg,
                    )

            # Flush final carry buffer
            if carry_img is not None and carry_img.shape[0] >= _MIN_PANEL_HEIGHT:
                bands = _find_gutter_bands(carry_img)
                cut_y = 0
                for gs, ge in bands:
                    mid = (gs + ge) // 2
                    if mid - cut_y >= _MIN_PANEL_HEIGHT:
                        _emit_chunk(carry_img[cut_y:mid, :], carry_src_url)
                        cut_y = mid
                if carry_img.shape[0] - cut_y >= _MIN_PANEL_HEIGHT:
                    _emit_chunk(carry_img[cut_y:, :], carry_src_url)

            sliced_records: list[PanelRecord] = []
            for fut in pending_futures:
                rec = fut.result()
                if rec is not None:
                    sliced_records.append(rec)

        if not sliced_records:
            raise PanelProcessError("Slicer did not find any non-blank panels.")

        # Re-normalize order index sequentially
        for i, p in enumerate(sliced_records):
            p.order = i

        flag_duplicate_and_promo_panels(sliced_records)

        latest_job = load_studio3_job(job_id, cfg) or job
        latest_job.panels = sliced_records
        latest_job.panels_sliced = True
        latest_job.status = "done"
        latest_job.progress = 1.0
        kept_ct = sum(1 for p in sliced_records if p.kept)
        latest_job.stage_message = (
            f"Sliced into {len(sliced_records)} panels ({kept_ct} active, {len(sliced_records) - kept_ct} slivers filtered)."
        )
        latest_job.error = None
        return save_studio3_job(latest_job, cfg)


_PROMO_CREDIT_KEYWORDS: tuple[str, ...] = (
    "asurascans",
    "asura scans",
    "reaperscans",
    "flamescans",
    "flame comics",
    "mangadex",
    "join our discord",
    "discord.gg",
    "patreon.com",
    "read at ",
    "read first at",
    "support us on",
    "translated by",
    "typeset by",
    "cleaned by",
    "proofread by",
    "tl:",
    "pr:",
    "rd:",
    "ts:",
    "kofi.com",
    "ko-fi.com",
    "buy me a coffee",
)


def _compute_dhash64(img_bgr: np.ndarray) -> int:
    """Compute a fast 64-bit perceptual difference hash for near-duplicate detection."""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for b in diff.flatten():
        bits = (bits << 1) | int(bool(b))
    return bits


def flag_duplicate_and_promo_panels(panels: list[PanelRecord]) -> int:
    """Detect exact/near-duplicate images and credit/promo banners deterministically."""
    flagged = 0
    seen_hashes: dict[str, int] = {}
    seen_dhashes: list[tuple[int, int]] = []

    for idx, p in enumerate(panels):
        if p.is_strip_capture:
            continue
        p.is_duplicate = False
        p.is_promo_or_credit = False
        p.promo_reason = ""

        # 1. Exact SHA-256 duplicate check
        if p.sha256:
            if p.sha256 in seen_hashes:
                p.is_duplicate = True
                p.promo_reason = f"Duplicate of #{seen_hashes[p.sha256] + 1}"
                flagged += 1
            else:
                seen_hashes[p.sha256] = idx

        # 2. Near-duplicate perceptual dHash check (Hamming distance <= 4)
        if not p.is_duplicate and p.panel_path and Path(p.panel_path).is_file():
            try:
                im = cv2.imread(p.panel_path, cv2.IMREAD_COLOR)
                if im is not None and im.size > 0:
                    dh = _compute_dhash64(im)
                    match_idx: int | None = None
                    for prev_idx, prev_dh in seen_dhashes:
                        if (dh ^ prev_dh).bit_count() <= 4:
                            match_idx = prev_idx
                            break
                    if match_idx is not None:
                        p.is_duplicate = True
                        p.promo_reason = f"Near-duplicate of #{match_idx + 1}"
                        flagged += 1
                    else:
                        seen_dhashes.append((idx, dh))
            except Exception:
                pass

        # 3. OCR credit / promo banner keyword detection
        combined_text = f"{p.ocr_text or ''} {p.ocr_raw_text or ''}".lower()
        if combined_text.strip():
            for kw in _PROMO_CREDIT_KEYWORDS:
                if kw in combined_text:
                    p.is_promo_or_credit = True
                    p.promo_reason = (
                        f"{p.promo_reason} · Credit/promo ({kw})"
                        if p.promo_reason
                        else f"Credit/promo ({kw})"
                    )
                    flagged += 1
                    break

    return flagged


def manual_crop_panel(
    job_id: str,
    panel_id: str,
    *,
    x: int,
    y: int,
    width: int,
    height: int,
    settings: Settings | None = None,
) -> Studio3Job:
    """Crop a single panel cleanly and recompute faces/focal points."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    target_idx = next((i for i, p in enumerate(job.panels) if p.id == panel_id), None)
    if target_idx is None:
        raise PanelProcessError(f"Panel {panel_id!r} not found.")
    panel = job.panels[target_idx]

    img = cv2.imread(panel.panel_path, cv2.IMREAD_COLOR)
    if img is None:
        raise PanelProcessError("Panel image file could not be read.")
    ih, iw = img.shape[:2]

    x0 = max(0, min(iw - 20, int(x)))
    y0 = max(0, min(ih - 20, int(y)))
    x1 = max(x0 + 20, min(iw, x0 + int(width)))
    y1 = max(y0 + 20, min(ih, y0 + int(height)))
    cropped = img[y0:y1, x0:x1]

    new_id = f"p_{uuid.uuid4().hex[:6]}"
    updated_rec = evaluate_and_save_panel(
        cropped,
        panel_id=new_id,
        order=target_idx,
        raw_path="",
        panels_dir=dirs.panels_dir,
        source_url=panel.source_url,
        enable_upscale=bool(job.settings.enable_upscale),
    )
    if updated_rec is None:
        raise PanelProcessError("Crop region was too small or blank.")
    updated_rec.kept = True
    updated_rec.is_hero = panel.is_hero
    job.panels[target_idx] = updated_rec
    for i, p in enumerate(job.panels):
        p.order = i
    return save_studio3_job(job, cfg)


def manual_split_panel(
    job_id: str,
    panel_id: str,
    *,
    split_ratio: float,
    settings: Settings | None = None,
) -> Studio3Job:
    """Split one panel horizontally at ``split_ratio`` (0.1..0.9) into two consecutive panels."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    target_idx = next((i for i, p in enumerate(job.panels) if p.id == panel_id), None)
    if target_idx is None:
        raise PanelProcessError(f"Panel {panel_id!r} not found.")
    panel = job.panels[target_idx]

    img = cv2.imread(panel.panel_path, cv2.IMREAD_COLOR)
    if img is None:
        raise PanelProcessError("Panel image file could not be read.")
    ih, _iw = img.shape[:2]
    ratio = max(0.1, min(0.9, float(split_ratio)))
    split_y = int(round(ih * ratio))
    if split_y < 60 or (ih - split_y) < 60:
        raise PanelProcessError("Split halves must each be at least 60px tall.")

    top_img = img[:split_y, :]
    bot_img = img[split_y:, :]

    rec_a = evaluate_and_save_panel(
        top_img,
        panel_id=f"p_{uuid.uuid4().hex[:6]}",
        order=target_idx,
        raw_path="",
        panels_dir=dirs.panels_dir,
        source_url=panel.source_url,
        enable_upscale=False,
    )
    rec_b = evaluate_and_save_panel(
        bot_img,
        panel_id=f"p_{uuid.uuid4().hex[:6]}",
        order=target_idx + 1,
        raw_path="",
        panels_dir=dirs.panels_dir,
        source_url=panel.source_url,
        enable_upscale=False,
    )
    new_items = [r for r in (rec_a, rec_b) if r is not None]
    if not new_items:
        raise PanelProcessError("Both split halves were blank or invalid.")
    for r in new_items:
        r.kept = True

    job.panels[target_idx : target_idx + 1] = new_items
    for i, p in enumerate(job.panels):
        p.order = i
    return save_studio3_job(job, cfg)


def manual_merge_panels(
    job_id: str,
    panel_ids: list[str],
    *,
    settings: Settings | None = None,
) -> Studio3Job:
    """Vertically merge 2 or more panels into one unified panel at the first panel's position."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    id_set = set(panel_ids)
    selected = [p for p in job.panels if p.id in id_set]
    if len(selected) < 2:
        raise PanelProcessError("Select at least 2 existing panels to merge.")

    imgs: list[np.ndarray] = []
    for p in selected:
        im = cv2.imread(p.panel_path, cv2.IMREAD_COLOR)
        if im is not None:
            imgs.append(im)
    if len(imgs) < 2:
        raise PanelProcessError("Could not read panel images for merge.")

    target_w = max(im.shape[1] for im in imgs)
    aligned = [_resize_to_width(im, target_w) for im in imgs]
    merged = np.vstack(aligned)

    first_idx = next(i for i, p in enumerate(job.panels) if p.id == selected[0].id)
    new_rec = evaluate_and_save_panel(
        merged,
        panel_id=f"p_{uuid.uuid4().hex[:6]}",
        order=first_idx,
        raw_path="",
        panels_dir=dirs.panels_dir,
        source_url=selected[0].source_url,
        enable_upscale=False,
    )
    if new_rec is None:
        raise PanelProcessError("Merged panel could not be saved.")
    new_rec.kept = True
    new_rec.is_hero = any(p.is_hero for p in selected)

    remaining = [p for p in job.panels if p.id not in id_set]
    remaining.insert(min(first_idx, len(remaining)), new_rec)
    for i, p in enumerate(remaining):
        p.order = i
    job.panels = remaining
    return save_studio3_job(job, cfg)


def manual_delete_panel(
    job_id: str,
    panel_id: str,
    *,
    settings: Settings | None = None,
) -> Studio3Job:
    """Move a deleted panel safely into ``panels/.trash/`` and record it in ``job.deleted_panels``."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    target_idx = next((i for i, p in enumerate(job.panels) if p.id == panel_id), None)
    if target_idx is None:
        raise PanelProcessError(f"Panel {panel_id!r} not found.")
    target = job.panels[target_idx]

    panels_root = dirs.panels_dir.resolve()
    trash_dir = (dirs.panels_dir / ".trash").resolve()
    trash_dir.mkdir(parents=True, exist_ok=True)

    archived_panel = target.model_copy(deep=True)
    for field_name in ("panel_path", "cleaned_path"):
        p_str = getattr(archived_panel, field_name)
        if not p_str:
            continue
        try:
            src = Path(p_str).resolve()
            if panels_root in src.parents and src.is_file():
                dst = trash_dir / f"{panel_id}_{field_name}_{uuid.uuid4().hex[:6]}{src.suffix}"
                shutil.move(str(src), str(dst))
                setattr(archived_panel, field_name, str(dst))
        except Exception:
            pass

    job.deleted_panels.append(
        TrashedPanelRecord(panel=archived_panel, original_index=target_idx)
    )
    job.panels = [p for p in job.panels if p.id != panel_id]
    for i, p in enumerate(job.panels):
        p.order = i
    return save_studio3_job(job, cfg)


def manual_restore_panel(
    job_id: str,
    panel_id: str,
    *,
    settings: Settings | None = None,
) -> Studio3Job:
    """Restore a deleted panel from ``job.deleted_panels`` back to its exact ``original_index``."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    trash_idx = next((i for i, t in enumerate(job.deleted_panels) if t.panel.id == panel_id), None)
    if trash_idx is None:
        raise PanelProcessError(f"Deleted panel {panel_id!r} not found in Bin.")

    entry = job.deleted_panels.pop(trash_idx)
    restored = entry.panel.model_copy(deep=True)
    panels_root = dirs.panels_dir.resolve()
    trash_dir = (dirs.panels_dir / ".trash").resolve()

    for field_name in ("panel_path", "cleaned_path"):
        p_str = getattr(restored, field_name)
        if not p_str:
            continue
        try:
            src = Path(p_str).resolve()
            if (trash_dir in src.parents or panels_root in src.parents) and src.is_file():
                base_name = restored.filename if field_name == "panel_path" else f"cleaned_{restored.filename}"
                dst = dirs.panels_dir / base_name
                if dst.exists():
                    dst = dirs.panels_dir / f"{Path(base_name).stem}_{uuid.uuid4().hex[:5]}{Path(base_name).suffix or '.jpg'}"
                shutil.move(str(src), str(dst))
                setattr(restored, field_name, str(dst))
        except Exception:
            pass

    # Prevent duplicate panel ID edge-case while restoring to original_index
    if any(p.id == restored.id for p in job.panels):
        restored.id = f"{restored.id}_{uuid.uuid4().hex[:4]}"

    insert_at = max(0, min(entry.original_index, len(job.panels)))
    job.panels.insert(insert_at, restored)
    for i, p in enumerate(job.panels):
        p.order = i
    return save_studio3_job(job, cfg)


def manual_purge_trash(
    job_id: str,
    panel_id: str | None = None,
    *,
    settings: Settings | None = None,
) -> Studio3Job:
    """Permanently delete one panel from the Trash Bin or empty the entire Bin."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    panels_root = dirs.panels_dir.resolve()
    kept_trash: list[TrashedPanelRecord] = []
    for entry in job.deleted_panels:
        if panel_id is not None and entry.panel.id != panel_id:
            kept_trash.append(entry)
            continue
        for p_str in (entry.panel.panel_path, entry.panel.cleaned_path):
            if not p_str:
                continue
            try:
                src = Path(p_str).resolve()
                if panels_root in src.parents and src.is_file():
                    src.unlink(missing_ok=True)
            except Exception:
                pass

    if panel_id is not None and len(kept_trash) == len(job.deleted_panels):
        raise PanelProcessError(f"Deleted panel {panel_id!r} not found in Bin.")

    job.deleted_panels = kept_trash
    return save_studio3_job(job, cfg)


def _crop_bgr_to_aspect_focal(
    img_bgr: np.ndarray,
    *,
    target_w_over_h: float,
    focal_x: float,
    focal_y: float,
    out_width: int,
    out_height: int,
) -> np.ndarray:
    """Crop ``img_bgr`` edge-to-edge around ``(focal_x, focal_y)`` with ZERO black bars."""
    ih, iw = img_bgr.shape[:2]
    if ih <= 0 or iw <= 0:
        return img_bgr
    cur_ratio = iw / float(ih)
    if cur_ratio > target_w_over_h:
        crop_h = ih
        crop_w = max(40, min(iw, int(round(ih * target_w_over_h))))
        x0 = int(round(focal_x * iw - crop_w * 0.5))
        x0 = max(0, min(iw - crop_w, x0))
        cropped = img_bgr[:, x0 : x0 + crop_w]
    elif cur_ratio < target_w_over_h:
        crop_w = iw
        crop_h = max(40, min(ih, int(round(iw / target_w_over_h))))
        y0 = int(round(focal_y * ih - crop_h * 0.5))
        y0 = max(0, min(ih - crop_h, y0))
        cropped = img_bgr[y0 : y0 + crop_h, :]
    else:
        cropped = img_bgr

    interp = cv2.INTER_LANCZOS4 if out_width > cropped.shape[1] else cv2.INTER_AREA
    return cv2.resize(cropped, (out_width, out_height), interpolation=interp)


def auto_frame_panels(
    job_id: str,
    *,
    aspect_ratio: str | None = None,
    stack_short_panels: bool = True,
    settings: Settings | None = None,
) -> Studio3Job:
    """Auto-crop (and optionally stack short vertical beats) so every panel fills the Shorts frame with zero black sides."""
    cfg = settings or get_settings()
    apply_opencv_thread_cap()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PanelProcessError(f"Job {job_id!r} not found.")

    eff_ratio = aspect_ratio or job.settings.aspect_ratio or "9:16"
    if eff_ratio not in {"9:16", "1:1", "16:9"}:
        eff_ratio = "9:16"

    ratio_map: dict[str, tuple[float, int, int]] = {
        "9:16": (9.0 / 16.0, 720, 1280),
        "1:1": (1.0, 720, 720),
        "16:9": (16.0 / 9.0, 1280, 720),
    }
    target_w_over_h, out_w, out_h = ratio_map[eff_ratio]

    active = [p for p in job.panels if p.kept]
    if not active:
        raise PanelProcessError("No active panels to frame.")

    # Step 1: Load kept panels and subdivide any mega-tall strip cleanly before framing
    raw_items: list[tuple[np.ndarray, PanelRecord, bool]] = []
    for p in active:
        im = cv2.imread(p.panel_path, cv2.IMREAD_COLOR)
        if im is None:
            continue
        im = _trim_horizontal_borders(_trim_vertical_gutters(im))
        if im.size == 0 or im.shape[0] < 40:
            continue
        if eff_ratio == "9:16" and im.shape[0] > int(round(im.shape[1] * 2.05)):
            for sub in _split_tall_chunk_for_shorts(im, max_aspect=1.88, ideal_aspect=1.778):
                raw_items.append((sub, p, True))
        else:
            raw_items.append((im, p, False))

    if not raw_items:
        raise PanelProcessError("Could not decode any kept panel images.")

    # Step 2: Optional 9:16 stacking of consecutive short horizontal strips so they don't over-zoom
    grouped: list[tuple[np.ndarray, PanelRecord, bool, bool]] = []
    idx = 0
    seam_w = 720
    seam_h = 8
    while idx < len(raw_items):
        im, src_rec, was_mod = raw_items[idx]
        if stack_short_panels and eff_ratio == "9:16" and im.shape[0] < int(round(im.shape[1] * 0.88)):
            stack_parts: list[np.ndarray] = [_resize_to_width(im, seam_w)]
            total_h = stack_parts[0].shape[0]
            any_hero = bool(src_rec.is_hero)
            j = idx + 1
            while j < len(raw_items) and len(stack_parts) < 5:
                nxt_im, nxt_rec, _ = raw_items[j]
                if nxt_im.shape[0] >= int(round(nxt_im.shape[1] * 1.15)):
                    break
                nxt_res = _resize_to_width(nxt_im, seam_w)
                if total_h + seam_h + nxt_res.shape[0] > int(round(seam_w * 2.05)):
                    break
                edge_luma = int(np.median(stack_parts[-1][-2:, :]))
                gutter_val = 248 if edge_luma > 180 else (16 if edge_luma < 45 else 24)
                seam = np.full((seam_h, seam_w, 3), gutter_val, dtype=np.uint8)
                stack_parts.append(seam)
                stack_parts.append(nxt_res)
                total_h += seam_h + nxt_res.shape[0]
                any_hero = any_hero or bool(nxt_rec.is_hero)
                j += 1
            if len(stack_parts) >= 3:  # at least 2 panels + seam
                grouped.append((np.vstack(stack_parts), src_rec, any_hero, True))
                idx = j
                continue
        grouped.append((im, src_rec, bool(src_rec.is_hero), was_mod))
        idx += 1

    # Clear stale sliced files & cached thumbnails cleanly before writing framed p001..pN
    for stale in dirs.panels_dir.iterdir():
        if stale.is_file():
            stale.unlink(missing_ok=True)
    thumbs_dir = dirs.panels_dir / ".thumbs"
    if thumbs_dir.is_dir():
        for th in thumbs_dir.iterdir():
            if th.is_file():
                th.unlink(missing_ok=True)

    framed_records: list[PanelRecord] = []
    max_frame_workers = max(1, min(3, get_cpu_thread_budget()))

    def _frame_one(args: tuple[int, tuple[np.ndarray, PanelRecord, bool, bool]]) -> tuple[int, PanelRecord | None]:
        order_i, (im_bgr, src_rec, is_hero_flag, needs_focal_cv) = args
        if needs_focal_cv:
            metrics = _compute_panel_metrics(im_bgr)
            fx = float(metrics["focal_x"])
            fy = float(metrics["focal_y"])
        else:
            fx = float(src_rec.focal_x)
            fy = float(src_rec.focal_y)
        framed_bgr = _crop_bgr_to_aspect_focal(
            im_bgr,
            target_w_over_h=target_w_over_h,
            focal_x=fx,
            focal_y=fy,
            out_width=out_w,
            out_height=out_h,
        )
        pid = f"p{order_i + 1:03d}"
        rec = evaluate_and_save_panel(
            framed_bgr,
            panel_id=pid,
            order=order_i,
            raw_path="",
            panels_dir=dirs.panels_dir,
            source_url=src_rec.source_url,
            enable_upscale=False,
            trim_borders=False,
        )
        if rec is None:
            return order_i, None
        rec.kept = True
        rec.is_hero = is_hero_flag
        return order_i, rec

    with low_priority_worker_context(low_priority=True):
        with ThreadPoolExecutor(max_workers=max_frame_workers) as pool:
            results = list(pool.map(_frame_one, enumerate(grouped)))
    for _, rec in sorted(results, key=lambda x: x[0]):
        if rec is not None:
            framed_records.append(rec)

    if not framed_records:
        raise PanelProcessError("Auto-framing produced zero valid panels.")

    job.panels = framed_records
    job.panels_sliced = True
    job.settings.aspect_ratio = eff_ratio  # type: ignore[assignment]
    job.status = "done"
    job.progress = 1.0
    job.stage_message = f"Auto-framed {len(framed_records)} full-bleed {eff_ratio} panels (0 black bars)."
    job.error = None
    return save_studio3_job(job, cfg)
