"""Offline recurring-character discovery, thumbnailing, and appearance matching.

Zero-cost & 100% local (OpenCV + NumPy): scans evenly spaced frames across the
main source video, detects faces, clusters appearances using an HSV + upper-collar
+ spatial-grid descriptor, saves per-character thumbnails in cache, and produces
an engine-independent ``list[CharacterProfile]``.
"""

from __future__ import annotations

import math
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from viralcut.core.cache import CacheKey, StageCache
from viralcut.core.logging import get_logger
from viralcut.core.paths import sanitize_name
from viralcut.core.resources import (
    apply_opencv_thread_cap,
    downsample_and_gray_igpu,
    low_priority_worker_context,
)
from viralcut.core.schemas import CharacterAppearance, CharacterProfile
from viralcut.vision.tracker import (
    detect_best_visual_region,
    detect_faces_multi,
    detect_upper_bodies,
    normalize_frame_orientation,
    summarize_smart_framing,
)

__all__ = [
    "analyze_frame_smart_framing",
    "character_thumbnail_path",
    "compute_face_descriptor",
    "descriptor_similarity",
    "detect_faces_at_timestamp",
    "filter_candidates_by_characters",
    "pick_character_at_frame",
    "scan_video_characters",
]

_logger = get_logger("vision.character_scanner")


def character_thumbnail_path(cache_dir: str | Path, project_id: str, character_id: str) -> Path:
    """Return canonical cache path for a discovered character's thumbnail JPEG."""
    safe_proj = sanitize_name(project_id, fallback="project")
    safe_char = sanitize_name(character_id, fallback="char")
    return Path(cache_dir) / "characters" / safe_proj / f"{safe_char}.jpg"


def compute_face_descriptor(
    frame_bgr: Any,
    x: int,
    y: int,
    width: int,
    height: int,
) -> list[float]:
    """Compute a compact 144-D normalized appearance descriptor (face + upper collar).

    Combines:
    - 16x8 HSV Hue-Saturation histogram (128 floats, L2-normalized) over the
      face and upper-shoulder region so people wearing distinct outfits remain
      distinguishable across hard scene cuts.
    - 4x4 downsampled grayscale spatial grid (16 floats, L2-normalized).
    """
    import cv2
    import numpy as np

    apply_opencv_thread_cap()

    if frame_bgr is None or frame_bgr.size == 0 or width <= 0 or height <= 0:
        return []

    fh, fw = frame_bgr.shape[:2]
    fx0 = max(0, min(fw - 1, int(x)))
    fy0 = max(0, min(fh - 1, int(y)))
    fx1 = max(fx0 + 1, min(fw, int(x + width)))
    fy1 = max(fy0 + 1, min(fh, int(y + height)))

    face_crop = frame_bgr[fy0:fy1, fx0:fx1]
    if face_crop.size == 0:
        return []

    # Expand down + slightly sideways to include upper collar/shirt when visible
    cx0 = max(0, int(round(fx0 - width * 0.25)))
    cx1 = min(fw, int(round(fx1 + width * 0.25)))
    cy0 = max(0, int(round(fy0 - height * 0.15)))
    cy1 = min(fh, int(round(fy1 + height * 0.90)))
    person_crop = frame_bgr[cy0:cy1, cx0:cx1]
    if person_crop.size == 0:
        person_crop = face_crop

    hsv = cv2.cvtColor(person_crop, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256]).astype(np.float32).flatten()
    h_norm = float(np.linalg.norm(hist))
    if h_norm > 1e-6:
        hist = hist / h_norm

    gray = cv2.cvtColor(face_crop, cv2.COLOR_BGR2GRAY)
    grid = cv2.resize(gray, (4, 4), interpolation=cv2.INTER_AREA).astype(np.float32).flatten()
    grid = grid - float(np.mean(grid))
    g_norm = float(np.linalg.norm(grid))
    if g_norm > 1e-6:
        grid = grid / g_norm

    # Weight color/outfit histogram at 0.75 and face structure at 0.25
    vec = np.concatenate([hist * 0.75, grid * 0.25])
    v_norm = float(np.linalg.norm(vec))
    if v_norm > 1e-6:
        vec = vec / v_norm
    return [round(float(v), 5) for v in vec.tolist()]


def descriptor_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity in [0.0, 1.0] between two L2-normalized descriptors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    import numpy as np

    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    na = float(np.linalg.norm(va))
    nb = float(np.linalg.norm(vb))
    if na <= 1e-8 or nb <= 1e-8:
        return 0.0
    return max(0.0, min(1.0, float(np.dot(va, vb)) / (na * nb)))


def _compact_portrait_crop(
    frame_bgr: Any,
    x: int,
    y: int,
    width: int,
    height: int,
) -> tuple[Any, int, int, int, int]:
    """Slice only the padded portrait region so cluster cache never retains full 1080p/4K frames."""
    fh, fw = frame_bgr.shape[:2]
    pad_w = max(int(width * 0.45), 16)
    pad_top = max(int(height * 0.40), 14)
    pad_bot = max(int(height * 0.55), 18)
    x0 = max(0, int(x - pad_w))
    y0 = max(0, int(y - pad_top))
    x1 = min(fw, int(x + width + pad_w))
    y1 = min(fh, int(y + height + pad_bot))
    crop = frame_bgr[y0:y1, x0:x1].copy()
    return crop, max(0, int(x - x0)), max(0, int(y - y0)), int(width), int(height)


def _save_face_thumbnail(
    frame_bgr: Any,
    x: int,
    y: int,
    width: int,
    height: int,
    out_path: Path,
) -> bool:
    """Write an atomic padded square JPEG portrait crop for UI display."""
    import cv2

    if frame_bgr is None or frame_bgr.size == 0:
        return False
    fh, fw = frame_bgr.shape[:2]
    pad_w = max(int(width * 0.45), 16)
    pad_top = max(int(height * 0.40), 14)
    pad_bot = max(int(height * 0.55), 18)

    x0 = max(0, int(x - pad_w))
    y0 = max(0, int(y - pad_top))
    x1 = min(fw, int(x + width + pad_w))
    y1 = min(fh, int(y + height + pad_bot))
    crop = frame_bgr[y0:y1, x0:x1]
    if crop.size == 0:
        return False

    thumb = cv2.resize(crop, (192, 192), interpolation=cv2.INTER_AREA)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(out_path.parent), prefix=f".{out_path.stem}_", suffix=".jpg")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        ok = cv2.imwrite(str(tmp_path), thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        if not ok:
            return False
        os.replace(tmp_path, out_path)
        return True
    finally:
        tmp_path.unlink(missing_ok=True)


def scan_video_characters(
    source_path: str | Path,
    *,
    project_id: str,
    cache_dir: str | Path,
    stage_cache: StageCache | None = None,
    source_hash: str = "",
    rotation: int = 0,
    max_samples: int = 48,
    max_characters: int = 12,
    force: bool = False,
) -> list[CharacterProfile]:
    """Scan ``source_path`` sequentially across evenly spaced frames and cluster characters.

    Uses ``StageCache`` when provided so repeated calls return immediately.
    """
    import cv2
    import numpy as np

    apply_opencv_thread_cap()

    path = Path(source_path)
    if not path.is_file():
        return []

    cache = stage_cache or StageCache(cache_dir)
    cache_key: CacheKey | None = None
    if source_hash:
        cache_key = CacheKey.from_params(
            source_hash=source_hash,
            stage_name="character_scan",
            stage_version="1.2.0",
            params={"rot": int(rotation) % 360, "samples": int(max_samples)},
        )
        cached = None if force else cache.get(cache_key)
        if isinstance(cached, dict) and isinstance(cached.get("characters"), list):
            profiles = [CharacterProfile.model_validate(item) for item in cached["characters"]]
            # Re-verify thumbnails exist cleanly
            if all(
                character_thumbnail_path(cache_dir, project_id, p.id).is_file()
                for p in profiles
            ):
                return profiles

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return []

    with low_priority_worker_context(low_priority=True):
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            if fps <= 0:
                fps = 30.0
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            duration = total_frames / fps if total_frames > 0 else 0.0
            if duration <= 0:
                return []

            sample_count = max(8, min(int(max_samples), max(8, int(duration * 1.2))))
            step_sec = duration / sample_count
            target_times = [min(max(0.1, i * step_sec + step_sec * 0.35), max(0.1, duration - 0.1)) for i in range(sample_count)]
            # Decode in single sequential grab pass (never random seek bursts)
            frame_targets = sorted({int(round(t * fps)) for t in target_times})

            # Accumulate detections along with descriptors & best portrait snapshot
            clusters: list[dict[str, Any]] = []
            target_idx = 0
            frame_idx = 0
            while cap.isOpened() and target_idx < len(frame_targets):
                grabbed = cap.grab()
                if not grabbed:
                    break
                if frame_idx >= frame_targets[target_idx]:
                    while target_idx < len(frame_targets) and frame_targets[target_idx] <= frame_idx:
                        target_idx += 1
                    ret, raw_frame = cap.retrieve()
                    if not ret or raw_frame is None:
                        frame_idx += 1
                        continue
                    raw_fh, raw_fw = raw_frame.shape[:2]
                    if int(rotation) % 360 in (90, 270):
                        disp_w, disp_h = raw_fh, raw_fw
                    else:
                        disp_w, disp_h = raw_fw, raw_fh
                    frame = normalize_frame_orientation(raw_frame, disp_w, disp_h, rotation)
                    frame, _ = downsample_and_gray_igpu(frame, max_width=1280, with_gray=False)
                    fh, fw = frame.shape[:2]
                    t_sec = round(frame_idx / fps, 3)

                    dets = detect_faces_multi(
                        frame,
                        source_width=fw,
                        source_height=fh,
                        high_res=True,
                        allow_haar=(len(clusters) == 0),
                    )
                    # Keep clear foreground faces (>= 24px min dim)
                    valid_dets = [d for d in dets if d.width >= 24 and d.height >= 24 and d.confidence >= 0.34]
                    # Prevent two distinct people in the same frame from merging into the same cluster
                    used_clusters_this_frame: set[int] = set()
                    for det in sorted(valid_dets, key=lambda d: d.area, reverse=True):
                        desc = compute_face_descriptor(frame, det.x, det.y, det.width, det.height)
                        if not desc:
                            continue
                        x_ratio = max(0.0, min(1.0, (det.x + det.width / 2.0) / max(1, fw)))
                        best_ci = -1
                        best_score = 0.0
                        for ci, cl in enumerate(clusters):
                            if ci in used_clusters_this_frame:
                                continue
                            sim = descriptor_similarity(desc, cl["centroid"])
                            if sim >= 0.79 and sim > best_score:
                                best_score = sim
                                best_ci = ci

                        app = CharacterAppearance(
                            t=t_sec,
                            x=det.x,
                            y=det.y,
                            width=det.width,
                            height=det.height,
                            confidence=round(float(det.confidence), 3),
                        )
                        face_quality = float(det.confidence) * math.sqrt(max(1.0, float(det.area)))
                        if best_ci >= 0:
                            cl = clusters[best_ci]
                            used_clusters_this_frame.add(best_ci)
                            cl["appearances"].append(app)
                            cl["x_ratios"].append(x_ratio)
                            cnt = len(cl["appearances"])
                            old_vec = np.asarray(cl["centroid"], dtype=np.float32)
                            new_vec = np.asarray(desc, dtype=np.float32)
                            blended = (old_vec * (cnt - 1) + new_vec) / float(cnt)
                            bn = float(np.linalg.norm(blended))
                            if bn > 1e-6:
                                blended = blended / bn
                            cl["centroid"] = [round(float(v), 5) for v in blended.tolist()]
                            if face_quality > cl["best_quality"]:
                                cl["best_quality"] = face_quality
                                cl["best_crop"] = _compact_portrait_crop(frame, det.x, det.y, det.width, det.height)
                        else:
                            used_clusters_this_frame.add(len(clusters))
                            clusters.append({
                                "centroid": desc,
                                "appearances": [app],
                                "x_ratios": [x_ratio],
                                "best_quality": face_quality,
                                "best_crop": _compact_portrait_crop(frame, det.x, det.y, det.width, det.height),
                            })
                frame_idx += 1
        finally:
            cap.release()

    if not clusters:
        return []

    # Filter transient noise when multi-sighting characters exist
    multi_seen = [c for c in clusters if len(c["appearances"]) >= 2]
    kept = multi_seen if multi_seen else clusters
    kept.sort(key=lambda c: (len(c["appearances"]), c["best_quality"]), reverse=True)
    kept = kept[:max_characters]

    # Stable spatial order within equally frequent characters -> char_1, char_2...
    profiles: list[CharacterProfile] = []
    for idx, cl in enumerate(kept, start=1):
        char_id = f"char_{idx}"
        apps: list[CharacterAppearance] = cl["appearances"]
        thumb_file = character_thumbnail_path(cache_dir, project_id, char_id)
        crop_frame, cx, cy, cw, ch = cl["best_crop"]
        _save_face_thumbnail(crop_frame, cx, cy, cw, ch, thumb_file)
        avg_x = sum(cl["x_ratios"]) / max(1, len(cl["x_ratios"]))
        profiles.append(
            CharacterProfile(
                id=char_id,
                name=f"Person {idx}",
                thumbnail_url=f"/api/v1/projects/{project_id}/characters/{char_id}/thumbnail",
                appearance_count=len(apps),
                avg_x_ratio=round(avg_x, 4),
                first_seen=apps[0].t,
                last_seen=apps[-1].t,
                sample_times=[a.t for a in apps],
                appearances=apps,
                descriptor=cl["centroid"],
                selected=True,
            )
        )

    if cache_key is not None:
        cache.set(
            cache_key,
            {"characters": [p.model_dump(mode="json") for p in profiles]},
        )
    _logger.info(
        "Character scan [%s]: discovered %d character(s) across %d sampled frames",
        path.name,
        len(profiles),
        sample_count,
    )
    return profiles


def filter_candidates_by_characters(
    candidates: Sequence[Any],
    character_focus: dict[str, Any] | None,
    *,
    pad_seconds: float = 1.5,
) -> list[Any]:
    """Filter candidate clips to those featuring at least one selected character.

    Falls back to returning the original candidate list if ``character_focus``
    has filtering disabled, no selected characters exist, or zero candidates
    match (preventing empty-clip pipeline crashes on un-scannable footage).
    """
    items = list(candidates)
    if not items or not isinstance(character_focus, dict):
        return items
    if not character_focus.get("filter_clips_by_selected", True):
        return items

    selected_ids = {
        str(cid)
        for cid in (character_focus.get("selected_character_ids") or [])
        if cid
    }
    if not selected_ids:
        return items

    selected_times: list[float] = []
    for prof in character_focus.get("characters") or []:
        if not isinstance(prof, dict):
            continue
        cid = str(prof.get("id") or "")
        if cid not in selected_ids:
            continue
        for t_val in prof.get("sample_times") or []:
            try:
                selected_times.append(float(t_val))
            except (TypeError, ValueError):
                continue
        for app in prof.get("appearances") or []:
            if isinstance(app, dict) and "t" in app:
                try:
                    selected_times.append(float(app["t"]))
                except (TypeError, ValueError):
                    continue

    rule_spans: list[tuple[float, float]] = []
    for rule in character_focus.get("timeline_rules") or []:
        if not isinstance(rule, dict):
            continue
        mode = str(rule.get("mode") or "")
        r_cid = str(rule.get("character_id") or "")
        if mode == "focus_character" and r_cid in selected_ids or mode == "group_all":
            try:
                rs = float(rule.get("start", 0.0))
                re_ = float(rule.get("end", 0.0))
                if re_ > rs:
                    rule_spans.append((rs, re_))
            except (TypeError, ValueError):
                continue

    if not selected_times and not rule_spans:
        return items

    matched: list[Any] = []
    for cand in items:
        c_start = float(getattr(cand, "start", 0.0))
        c_end = float(getattr(cand, "end", 0.0))
        has_hit = any(
            (c_start - pad_seconds) <= t_s <= (c_end + pad_seconds)
            for t_s in selected_times
        )
        if not has_hit and rule_spans:
            has_hit = any(
                min(c_end, re_) - max(c_start, rs) > 0.25
                for rs, re_ in rule_spans
            )
        if has_hit:
            matched.append(cand)

    if not matched:
        _logger.warning(
            "Character filter matched 0 of %d candidates for %s; falling back to unfiltered list.",
            len(items),
            sorted(selected_ids),
        )
        return items
    return matched


def _grab_frame_at(
    source_path: str | Path,
    t_sec: float,
    rotation: int = 0,
) -> tuple[Any, int, int] | None:
    """Decode and orient a single frame at ``t_sec`` seconds."""
    import cv2

    path = Path(source_path)
    if not path.is_file():
        return None
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return None
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if fps <= 0:
            fps = 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        max_t = max(0.0, (total_frames / fps) - 0.05) if total_frames > 0 else max(0.0, float(t_sec))
        target_t = max(0.0, min(float(t_sec), max_t)) if total_frames > 0 else max(0.0, float(t_sec))

        cap.set(cv2.CAP_PROP_POS_MSEC, target_t * 1000.0)
        ret, raw_frame = cap.read()
        if not ret or raw_frame is None:
            target_idx = max(0, int(round(target_t * fps)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
            ret, raw_frame = cap.read()
        if not ret or raw_frame is None:
            return None

        raw_fh, raw_fw = raw_frame.shape[:2]
        if int(rotation) % 360 in (90, 270):
            disp_w, disp_h = raw_fh, raw_fw
        else:
            disp_w, disp_h = raw_fw, raw_fh
        frame = normalize_frame_orientation(raw_frame, disp_w, disp_h, rotation)
        fh, fw = frame.shape[:2]
        return frame, fw, fh
    finally:
        cap.release()


def detect_faces_at_timestamp(
    source_path: str | Path,
    *,
    t_sec: float,
    rotation: int = 0,
) -> dict[str, Any]:
    """Detect clickable face boxes on a single timestamp of the source video."""
    grabbed = _grab_frame_at(source_path, t_sec, rotation=rotation)
    if grabbed is None:
        return {"t": round(float(t_sec), 3), "frame_width": 0, "frame_height": 0, "faces": []}
    frame, fw, fh = grabbed
    dets = detect_faces_multi(
        frame,
        source_width=fw,
        source_height=fh,
        high_res=True,
        allow_haar=True,
    )
    faces = []
    for d in sorted(dets, key=lambda item: item.area, reverse=True):
        if d.width < 18 or d.height < 18:
            continue
        faces.append({
            "x": int(d.x),
            "y": int(d.y),
            "width": int(d.width),
            "height": int(d.height),
            "x_ratio": round(d.x / max(1, fw), 5),
            "y_ratio": round(d.y / max(1, fh), 5),
            "w_ratio": round(d.width / max(1, fw), 5),
            "h_ratio": round(d.height / max(1, fh), 5),
            "confidence": round(float(d.confidence), 3),
        })
    return {
        "t": round(float(t_sec), 3),
        "frame_width": int(fw),
        "frame_height": int(fh),
        "faces": faces,
    }


def analyze_frame_smart_framing(
    source_path: str | Path,
    *,
    t_sec: float,
    target_aspect: float = 9.0 / 16.0,
    rotation: int = 0,
) -> dict[str, Any]:
    """Analyze a single frame for complete-face, group-center, or best-visual framing.

    Returns ``{"mode", "x_ratio", "y_ratio", "face_count", "use_blurred_fit"}``.
    """
    grabbed = _grab_frame_at(source_path, t_sec, rotation=rotation)
    if grabbed is None:
        return {
            "mode": "center",
            "x_ratio": 0.5,
            "y_ratio": 0.5,
            "face_count": 0,
            "use_blurred_fit": False,
        }
    frame, fw, fh = grabbed
    dets = detect_faces_multi(
        frame,
        source_width=fw,
        source_height=fh,
        high_res=True,
        allow_haar=True,
    )
    # Multi-frame safety check: if the single target frame blinked/turned, probe +0.35s / -0.35s nearby
    if not dets:
        for alt_t in (float(t_sec) + 0.35, max(0.0, float(t_sec) - 0.35)):
            alt_grab = _grab_frame_at(source_path, alt_t, rotation=rotation)
            if alt_grab is None:
                continue
            af, afw, afh = alt_grab
            alt_dets = detect_faces_multi(af, source_width=afw, source_height=afh, high_res=True, allow_haar=True)
            if alt_dets:
                frame, fw, fh, dets = af, afw, afh, alt_dets
                break
    if not dets:
        dets = detect_upper_bodies(frame, source_width=fw, source_height=fh, include_hog=False)

    crop_h = fh
    crop_w = min(fw, max(16, int(round(crop_h * max(0.25, target_aspect)))))
    fallback_vis = None
    if not dets:
        fallback_vis = detect_best_visual_region(
            frame,
            source_width=fw,
            source_height=fh,
            target_aspect=target_aspect,
        )

    return summarize_smart_framing(
        dets,
        source_width=fw,
        source_height=fh,
        crop_width=crop_w,
        crop_height=crop_h,
        fallback_visual=fallback_vis,
    )


def pick_character_at_frame(
    source_path: str | Path,
    *,
    project_id: str,
    cache_dir: str | Path,
    t_sec: float,
    x_ratio: float,
    y_ratio: float,
    existing_characters: list[CharacterProfile] | None = None,
    name_override: str | None = None,
    rotation: int = 0,
    use_ai_detector: bool = False,
) -> tuple[CharacterProfile | None, list[CharacterProfile], bool]:
    """Select or create a character profile from a manual click ``(x_ratio, y_ratio)`` at ``t_sec``.

    By default ``use_ai_detector=False`` so automatic AI face detection never runs
    while the user is manually picking faces on the video player.
    """
    grabbed = _grab_frame_at(source_path, t_sec, rotation=rotation)
    existing = list(existing_characters or [])
    if grabbed is None:
        return None, existing, False
    frame, fw, fh = grabbed

    rx = max(0.0, min(1.0, float(x_ratio)))
    ry = max(0.0, min(1.0, float(y_ratio)))
    px = int(round(rx * max(1, fw - 1)))
    py = int(round(ry * max(1, fh - 1)))

    chosen_box: tuple[int, int, int, int, float] | None = None
    if use_ai_detector:
        dets = [
            d for d in detect_faces_multi(frame, source_width=fw, source_height=fh, high_res=True, allow_haar=True)
            if d.width >= 20 and d.height >= 20
        ]
        # 1. Exact box containment (with 15% click margin)
        containing: list[Any] = []
        for d in dets:
            mx = d.width * 0.15
            my = d.height * 0.15
            if (d.x - mx) <= px <= (d.x + d.width + mx) and (d.y - my) <= py <= (d.y + d.height + my):
                containing.append(d)
        if containing:
            best = min(
                containing,
                key=lambda d: math.hypot(d.center_x - px, d.center_y - py),
            )
            chosen_box = (int(best.x), int(best.y), int(best.width), int(best.height), float(best.confidence))
        elif dets:
            # 2. Nearest face center within 18% frame diagonal
            max_dist = 0.18 * math.hypot(fw, fh)
            nearest = min(dets, key=lambda d: math.hypot(d.center_x - px, d.center_y - py))
            if math.hypot(nearest.center_x - px, nearest.center_y - py) <= max_dist:
                chosen_box = (int(nearest.x), int(nearest.y), int(nearest.width), int(nearest.height), float(nearest.confidence))

    if chosen_box is None:
        # Direct manual head box centered strictly at the user's click coordinate
        box_sz = max(64, int(round(min(fw, fh) * 0.22)))
        bx = max(0, min(fw - box_sz, px - box_sz // 2))
        by = max(0, min(fh - box_sz, py - box_sz // 2))
        chosen_box = (bx, by, min(box_sz, fw - bx), min(box_sz, fh - by), 0.95)

    bx, by, bw, bh, bconf = chosen_box
    desc = compute_face_descriptor(frame, bx, by, bw, bh)
    t_round = round(max(0.0, float(t_sec)), 3)
    app = CharacterAppearance(
        t=t_round,
        x=bx,
        y=by,
        width=bw,
        height=bh,
        confidence=round(bconf, 3),
    )
    cx_ratio = round(max(0.0, min(1.0, (bx + bw / 2.0) / max(1, fw))), 4)

    # Check if this matches a previously scanned/picked character strongly (unless caller gave a distinct name)
    best_idx = -1
    best_sim = 0.0
    if desc and not (name_override and name_override.strip()):
        for idx, ch in enumerate(existing):
            if ch.descriptor:
                sim = descriptor_similarity(desc, ch.descriptor)
                if sim >= 0.78 and sim > best_sim:
                    best_sim = sim
                    best_idx = idx

    if best_idx >= 0:
        prev = existing[best_idx]
        new_apps = [*prev.appearances, app]
        new_times = sorted({*prev.sample_times, t_round})
        updated_ch = prev.model_copy(
            update={
                "selected": True,
                "appearance_count": max(prev.appearance_count + 1, len(new_apps)),
                "first_seen": min(prev.first_seen, t_round) if prev.appearance_count > 0 else t_round,
                "last_seen": max(prev.last_seen, t_round),
                "sample_times": new_times,
                "appearances": new_apps,
            }
        )
        # Ensure thumbnail exists cleanly
        thumb_file = character_thumbnail_path(cache_dir, project_id, updated_ch.id)
        if not thumb_file.is_file():
            _save_face_thumbnail(frame, bx, by, bw, bh, thumb_file)
        existing[best_idx] = updated_ch
        return updated_ch, existing, True

    # Create a new unique character ID & save JPEG portrait
    used_ids = {c.id for c in existing}
    idx_num = len(existing) + 1
    while f"char_{idx_num}" in used_ids:
        idx_num += 1
    char_id = f"char_{idx_num}"
    thumb_file = character_thumbnail_path(cache_dir, project_id, char_id)
    _save_face_thumbnail(frame, bx, by, bw, bh, thumb_file)

    label = (name_override or "").strip() or f"Person {idx_num}"
    created = CharacterProfile(
        id=char_id,
        name=label,
        thumbnail_url=f"/api/v1/projects/{project_id}/characters/{char_id}/thumbnail",
        appearance_count=1,
        avg_x_ratio=cx_ratio,
        first_seen=t_round,
        last_seen=t_round,
        sample_times=[t_round],
        appearances=[app],
        descriptor=desc,
        selected=True,
    )
    existing.append(created)
    return created, existing, False
