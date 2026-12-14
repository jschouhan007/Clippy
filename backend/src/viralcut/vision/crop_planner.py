"""Shot-level crop geometry, whole-head protection, constrained QP smoothing, and validation.

Pure math/geometry module (no video I/O) implementing:
1. Whole-head box expansion (+20% side, +30% top, +20% bottom) clipped cleanly
   to source frame bounds, logging any already-clipped subjects.
2. Exact feasible origin intervals [x_min, x_max], [y_min, y_max] aligned to the
   renderer's usable pixel step (even integers for yuv420p).
3. Shot-level camera planning:
   - Stationary shortcut when a single crop origin covers the whole shot;
   - Exact box-constrained convex QP solver (composition error + PTS-normalized
     velocity^2 + acceleration^2) in pure NumPy via Primal-Dual Active-Set +
     FISTA fallback;
   - Motion limit & containment checks triggering padded fallback when needed.
4. Post-rounding integer containment validation matching FFmpeg's crop filter.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from viralcut.core.logging import get_logger
from viralcut.core.schemas import CropBox, CropKeyframe

__all__ = [
    "MotionLimits",
    "ProtectedBox",
    "ShotCropSolution",
    "align_down",
    "align_up",
    "choose_best_complete_face_subset",
    "clamp_aligned",
    "compute_feasible_interval_for_union",
    "evaluate_piecewise_crop_at",
    "expand_face_to_protected_head",
    "plan_shot_crop",
    "refine_interval_avoiding_half_cuts",
    "solve_constrained_camera_path",
    "union_protected_boxes",
    "validate_shot_crop_containment",
]

_logger = get_logger("vision.crop_planner")


def align_up(value: float, align: int = 2) -> int:
    """Round ``value`` UP to a multiple of ``align``."""
    step = max(1, int(align))
    c = int(math.ceil(value - 1e-9))
    rem = c % step
    return c if rem == 0 else c + (step - rem)


def align_down(value: float, align: int = 2) -> int:
    """Round ``value`` DOWN to a multiple of ``align``."""
    step = max(1, int(align))
    f = int(math.floor(value + 1e-9))
    return f - (f % step)


def clamp_aligned(value: float, lb: int, ub: int, align: int = 2) -> int:
    """Snap ``value`` to the nearest ``align``-aligned integer within ``[lb, ub]``."""
    step = max(1, int(align))
    if lb >= ub:
        return lb
    snapped = int(round(value / step)) * step
    if snapped < lb:
        cand = align_up(lb, step)
        return cand if cand <= ub else lb
    if snapped > ub:
        cand = align_down(ub, step)
        return cand if cand >= lb else ub
    return snapped


@dataclass(frozen=True)
class ProtectedBox:
    """Protected head/subject region in exact source pixel coordinates."""

    x: int
    y: int
    width: int
    height: int
    track_id: int | None = None
    kind: str = "head"
    partially_clipped: bool = False
    clipped_edges: tuple[str, ...] = ()

    @property
    def left(self) -> int:
        return self.x

    @property
    def top(self) -> int:
        return self.y

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0

    @property
    def area(self) -> int:
        return max(0, self.width) * max(0, self.height)

    def as_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "track_id": self.track_id,
            "kind": self.kind,
            "partially_clipped": self.partially_clipped,
            "clipped_edges": list(self.clipped_edges),
        }


def expand_face_to_protected_head(
    x: int,
    y: int,
    width: int,
    height: int,
    source_width: int,
    source_height: int,
    *,
    kind: str = "face",
    margin_side: float = 0.20,
    margin_top: float = 0.30,
    margin_bottom: float = 0.20,
    track_id: int | None = None,
) -> ProtectedBox:
    """Expand a face/person box to protect the full head (hair, ears, forehead, chin).

    Default margins for face detections: +20% face width left & right, +30% face
    height above, +20% below. Upper-body/person detections derive the top-center
    head sub-box. Result is clipped to ``[0, source_width] x [0, source_height]``
    and marks ``partially_clipped=True`` if already extending outside the source.
    """
    w = max(1, int(width))
    h = max(1, int(height))

    if kind == "head":
        raw_l = x - w * 0.05
        raw_r = x + w * 1.05
        raw_t = y - h * 0.08
        raw_b = y + h * 1.05
    elif kind in ("person", "upper_body"):
        # Derive expected head region in upper-center of body box
        head_h = h * (0.42 if kind == "person" else 0.60)
        head_w = w * 0.65
        cx = x + w / 2.0
        raw_l = cx - head_w / 2.0
        raw_r = cx + head_w / 2.0
        raw_t = y - head_h * 0.12
        raw_b = y + head_h * 0.95
    elif kind in ("motion", "visual"):
        raw_l = x - w * 0.05
        raw_r = x + w * 1.05
        raw_t = y - h * 0.05
        raw_b = y + h * 1.05
    else:
        raw_l = x - w * margin_side
        raw_r = x + w * (1.0 + margin_side)
        raw_t = y - h * margin_top
        raw_b = y + h * (1.0 + margin_bottom)

    edges: list[str] = []
    # Only flag already-outside when the raw *unpadded* or minimally padded box crosses source edges
    if x < 0 or raw_l < 0:
        if x <= 0:
            edges.append("left")
    if y < 0 or raw_t < 0:
        if y <= 0:
            edges.append("top")
    if x + w > source_width or raw_r > source_width:
        if x + w >= source_width:
            edges.append("right")
    if y + h > source_height or raw_b > source_height:
        if y + h >= source_height:
            edges.append("bottom")

    clipped_l = max(0, int(math.floor(raw_l)))
    clipped_t = max(0, int(math.floor(raw_t)))
    clipped_r = min(source_width, int(math.ceil(raw_r)))
    clipped_b = min(source_height, int(math.ceil(raw_b)))

    final_w = max(1, clipped_r - clipped_l)
    final_h = max(1, clipped_b - clipped_t)

    return ProtectedBox(
        x=clipped_l,
        y=clipped_t,
        width=final_w,
        height=final_h,
        track_id=track_id,
        kind="head" if kind in ("face", "head", "upper_body") else kind,
        partially_clipped=bool(edges),
        clipped_edges=tuple(edges),
    )


def union_protected_boxes(boxes: Sequence[ProtectedBox]) -> tuple[int, int, int, int] | None:
    """Return enclosing ``(L, T, R, B)`` of all protected boxes, or ``None`` if empty."""
    if not boxes:
        return None
    left = min(b.left for b in boxes)
    top = min(b.top for b in boxes)
    right = max(b.right for b in boxes)
    bottom = max(b.bottom for b in boxes)
    return (left, top, right, bottom)


def compute_feasible_interval_for_union(
    union_box: tuple[int, int, int, int],
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    *,
    align: int = 2,
) -> tuple[int, int, int, int] | None:
    """Compute aligned feasible crop origin bounds ``(x_min, x_max, y_min, y_max)``.

    Lower bounds are rounded UP and upper bounds DOWN to ``align`` multiples
    the renderer actually uses. Returns ``None`` if either interval is empty
    (i.e. protected heads exceed ``crop_width`` or ``crop_height``).
    """
    left, top, right, bottom = union_box
    max_x_limit = max(0, source_width - crop_width)
    max_y_limit = max(0, source_height - crop_height)

    raw_x_min = max(0.0, float(right - crop_width))
    raw_x_max = min(float(max_x_limit), float(left))
    raw_y_min = max(0.0, float(bottom - crop_height))
    raw_y_max = min(float(max_y_limit), float(top))

    x_min = min(max_x_limit, align_up(raw_x_min, align)) if max_x_limit >= align else 0
    x_max = align_down(raw_x_max, align) if max_x_limit >= align else max_x_limit

    y_min = min(max_y_limit, align_up(raw_y_min, align)) if max_y_limit >= align else 0
    y_max = align_down(raw_y_max, align) if max_y_limit >= align else max_y_limit

    # Strict post-alignment containment guard
    while x_min <= x_max and (x_min > left or x_min + crop_width < right):
        x_min += max(1, align)
    while x_max >= x_min and (x_max > left or x_max + crop_width < right):
        x_max -= max(1, align)
    while y_min <= y_max and (y_min > top or y_min + crop_height < bottom):
        y_min += max(1, align)
    while y_max >= y_min and (y_max > top or y_max + crop_height < bottom):
        y_max -= max(1, align)

    if x_min > x_max or y_min > y_max:
        return None
    return (x_min, x_max, y_min, y_max)


def refine_interval_avoiding_half_cuts(
    base_interval: tuple[int, int, int, int],
    excluded_raw_boxes: Sequence[tuple[int, int, int, int]],
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    *,
    preferred_x: float | None = None,
    edge_tol: int = 0,
    align: int = 2,
) -> tuple[tuple[int, int, int, int], bool, float]:
    """Narrow ``base_interval`` so none of ``excluded_raw_boxes`` are sliced half in-frame.

    A face box ``(gx0, gy0, gx1, gy1)`` in ``excluded_raw_boxes`` is kept completely
    outside ``[cx, cx + crop_width]`` whenever horizontally disjoint sub-intervals inside
    ``[x_min, x_max]`` exist. Returns ``(refined_interval, zero_half_cuts, worst_overlap_ratio)``.
    """
    x_min, x_max, y_min, y_max = base_interval
    if not excluded_raw_boxes:
        return base_interval, True, 0.0

    # Consider only excluded faces that vertically overlap the crop's possible Y band
    cy_lo = y_min
    cy_hi = y_max + crop_height
    relevant: list[tuple[int, int, int, int]] = [
        (int(gx0), int(gy0), int(gx1), int(gy1))
        for gx0, gy0, gx1, gy1 in excluded_raw_boxes
        if gx1 > gx0 and gy1 > gy0 and gy1 > cy_lo and gy0 < cy_hi
    ]
    if not relevant:
        return base_interval, True, 0.0

    step = max(1, int(align))
    tol = max(0, int(edge_tol))
    segments: list[tuple[int, int]] = [(x_min, x_max)]

    for gx0, _gy0, gx1, _gy1 in relevant:
        safe_left_max = align_down(float(gx0 - crop_width + tol), step)
        safe_right_min = align_up(float(gx1 - tol), step)
        next_segments: list[tuple[int, int]] = []
        for s0, s1 in segments:
            if s0 <= safe_left_max:
                hi = min(s1, safe_left_max)
                if s0 <= hi:
                    next_segments.append((s0, hi))
            if safe_right_min <= s1:
                lo = max(s0, safe_right_min)
                if lo <= s1:
                    next_segments.append((lo, s1))
        segments = next_segments
        if not segments:
            break

    px_ref = float(preferred_x) if preferred_x is not None else 0.5 * (x_min + x_max)
    if segments:
        best_seg = min(
            segments,
            key=lambda seg: (
                0.0 if seg[0] <= px_ref <= seg[1] else min(abs(px_ref - seg[0]), abs(px_ref - seg[1])),
                -(seg[1] - seg[0]),
            ),
        )
        return (best_seg[0], best_seg[1], y_min, y_max), True, 0.0

    # No zero-overlap x exists within [x_min, x_max]: minimize worst partial-face overlap ratio.
    cand_xs: set[int] = {x_min, x_max}
    px_clamped = clamp_aligned(px_ref, x_min, x_max, step)
    cand_xs.add(px_clamped)
    for gx0, _gy0, gx1, _gy1 in relevant:
        for edge_val in (gx0 - crop_width + tol, gx1 - tol):
            if x_min <= edge_val <= x_max:
                cand_xs.add(clamp_aligned(float(edge_val), x_min, x_max, step))
    span = max(0, x_max - x_min)
    if span > step * 4:
        for k in range(1, 16):
            cand_xs.add(clamp_aligned(x_min + (span * k) / 16.0, x_min, x_max, step))

    def _worst_frac(cx: int) -> float:
        worst = 0.0
        for gx0, _gy0, gx1, _gy1 in relevant:
            gw = max(1, gx1 - gx0)
            ov = max(0, min(cx + crop_width, gx1) - max(cx, gx0))
            if 0 < ov < gw:
                worst = max(worst, ov / float(gw))
            elif ov >= gw:
                # Fully visible inside crop without being in selected subset -> treat as edge bleed if near edge
                margin = min(gx0 - cx, (cx + crop_width) - gx1)
                if margin < 0:
                    worst = max(worst, abs(margin) / float(gw))
        return worst

    best_x = min(sorted(cand_xs), key=lambda cx: (_worst_frac(cx), abs(cx - px_ref)))
    worst_f = _worst_frac(best_x)
    return (best_x, best_x, y_min, y_max), (worst_f <= 0.02), worst_f


def choose_best_complete_face_subset(
    face_items: Sequence[tuple[tuple[int, int, int, int], float]],
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    *,
    priority_indices: Sequence[int] = (),
    preferred_x: float | None = None,
    align: int = 2,
    allow_snug_margin: bool = True,
) -> tuple[list[int], tuple[int, int, int, int] | None, tuple[int, int, int, int] | None, bool, float]:
    """Select the largest complete-face subset fitting in crop without cutting faces in half.

    ``face_items`` holds ``((rx, ry, rw, rh), score)`` for detected foreground faces.
    Guarantees at least 1 complete face whenever physically smaller than ``crop_width x crop_height``,
    avoids slicing unselected faces across crop edges, and prefers ``priority_indices`` (e.g. active
    speaker or selected character) when present.

    Returns ``(chosen_indices, union_box, refined_interval, zero_half_cuts, worst_half_cut_frac)``.
    """
    n_total = len(face_items)
    if n_total == 0:
        return [], None, None, True, 0.0

    # Order indices by prominence if >8 detections so combinatorial search stays bounded (<= 256 subsets)
    prio_set = {int(i) for i in priority_indices if 0 <= int(i) < n_total}
    all_raw: list[tuple[int, int, int, int]] = []
    for (rx, ry, rw, rh), _sc in face_items:
        x0 = max(0, int(rx))
        y0 = max(0, int(ry))
        x1 = min(source_width, int(rx + max(1, rw)))
        y1 = min(source_height, int(ry + max(1, rh)))
        all_raw.append((x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)))

    if n_total > 8:
        ranked = sorted(
            range(n_total),
            key=lambda i: (1 if i in prio_set else 0, face_items[i][1]),
            reverse=True,
        )[:8]
        cand_indices = sorted(ranked)
    else:
        cand_indices = list(range(n_total))

    # Build ProtectedBoxes under standard margin vs snug margin (for tight multi-face pairs)
    std_pboxes = [
        expand_face_to_protected_head(
            x, y, max(1, w), max(1, h),
            source_width, source_height,
            kind="face", margin_side=0.24, margin_top=0.34, margin_bottom=0.20,
        )
        for (x, y, w, h), _ in face_items
    ]
    snug_pboxes = (
        [
            expand_face_to_protected_head(
                x, y, max(1, w), max(1, h),
                source_width, source_height,
                kind="face", margin_side=0.09, margin_top=0.18, margin_bottom=0.10,
            )
            for (x, y, w, h), _ in face_items
        ]
        if allow_snug_margin
        else std_pboxes
    )

    best_key: tuple[Any, ...] | None = None
    best_result: tuple[list[int], tuple[int, int, int, int] | None, tuple[int, int, int, int] | None, bool, float] = (
        [], None, None, True, 0.0
    )

    from itertools import combinations

    m = len(cand_indices)
    margin_tiers = ((1, std_pboxes), (0, snug_pboxes)) if allow_snug_margin else ((1, std_pboxes),)

    for size in range(m, 0, -1):
        for subset in combinations(cand_indices, size):
            subset_set = set(subset)
            excluded_boxes = [all_raw[i] for i in range(n_total) if i not in subset_set]
            for margin_tier, pbox_pool in margin_tiers:
                sub_pboxes = [pbox_pool[i] for i in subset]
                u_box = union_protected_boxes(sub_pboxes)
                if u_box is None:
                    continue
                base_iv = compute_feasible_interval_for_union(
                    u_box, source_width, source_height, crop_width, crop_height, align=align
                )
                if base_iv is None:
                    continue

                u_cx = 0.5 * (u_box[0] + u_box[2])
                target_px = float(preferred_x) if preferred_x is not None else (u_cx - crop_width / 2.0)
                ref_iv, zero_hc, worst_hc = refine_interval_avoiding_half_cuts(
                    base_iv,
                    excluded_boxes,
                    source_width,
                    source_height,
                    crop_width,
                    crop_height,
                    preferred_x=target_px,
                    edge_tol=0,
                    align=align,
                )
                ref_cx_origin = 0.5 * (ref_iv[0] + ref_iv[1])
                has_prio = 1 if (not prio_set or prio_set.issubset(subset_set)) else 0
                prio_hits = len(prio_set & subset_set)
                total_score = sum(float(face_items[i][1]) for i in subset)
                clean_cut = 1 if (zero_hc or worst_hc <= 0.04) else 0
                dist_pen = -abs(ref_cx_origin - target_px) if preferred_x is not None else -abs(ref_cx_origin - (u_cx - crop_width / 2.0))
                cand_key = (
                    clean_cut,
                    has_prio,
                    prio_hits,
                    -round(worst_hc, 3) if not clean_cut else 0.0,
                    size,
                    margin_tier,
                    round(total_score, 4),
                    round(dist_pen, 2),
                )
                if best_key is None or cand_key > best_key:
                    best_key = cand_key
                    best_result = (list(subset), u_box, ref_iv, zero_hc, worst_hc)
                # Only short-circuit snug margin check when standard margin achieved zero half-cuts
                if zero_hc:
                    break

    return best_result


@dataclass(frozen=True)
class MotionLimits:
    """Tuning knobs for shot-level constrained QP smoothing & fallback thresholds."""

    speed_weight: float = 16.0
    accel_weight: float = 5.5
    max_speed_ratio: float = 1.60  # max speed in crop_widths / second
    max_accel_ratio: float = 5.5   # max accel in crop_widths / s^2
    brief_gap_max_s: float = 1.50  # gaps <= this hold/bridge surrounding composition
    min_subject_presence_ratio: float = 0.22
    alignment: int = 2
    deadzone_px: float = 28.0      # suppress sub-deadband box jitter when anchor stays valid


def _apply_hysteresis_deadband(
    pref: np.ndarray,
    lb: np.ndarray,
    ub: np.ndarray,
    deadzone_px: float,
) -> np.ndarray:
    """Suppress frame-to-frame box tremor via 3-tap median + virtual tripod deadband."""
    n = int(pref.size)
    if n < 3 or deadzone_px <= 0.0:
        return np.clip(pref, lb, ub)

    clipped = np.clip(pref, lb, ub)
    smoothed = clipped.copy()
    for i in range(1, n - 1):
        smoothed[i] = float(np.median(clipped[i - 1 : i + 2]))
    smoothed = np.clip(smoothed, lb, ub)

    anchor = float(np.clip(np.median(smoothed[: min(5, n)]), lb[0], ub[0]))
    out = np.empty_like(smoothed)
    for i in range(n):
        lo_i = float(lb[i])
        hi_i = float(ub[i])
        if lo_i <= anchor <= hi_i and abs(smoothed[i] - anchor) <= deadzone_px:
            out[i] = anchor
        else:
            anchor = float(min(hi_i, max(lo_i, smoothed[i])))
            out[i] = anchor
    return out


def solve_constrained_camera_path(
    times: Sequence[float],
    preferred: Sequence[float],
    lb: Sequence[int],
    ub: Sequence[int],
    weights: Sequence[float],
    *,
    speed_weight: float = 16.0,
    accel_weight: float = 5.5,
    align: int = 2,
    deadzone_px: float = 28.0,
) -> tuple[np.ndarray, bool]:
    """Solve box-constrained convex QP for smooth camera trajectory within [lb, ub].

    Objective:
        sum(w_i * dt_i * (x_i - pref_i)^2)
      + speed_weight * sum(((x_{i+1} - x_i) / dt_i)^2 * dt_i)
      + accel_weight * sum((a_i)^2 * dt_mid_i)

    subject to: lb_i <= x_i <= ub_i for every i.

    Returns ``(aligned_integer_path, is_stationary)``.
    """
    n = len(times)
    if n == 0:
        return np.zeros(0, dtype=np.int64), True

    lb_arr = np.asarray(lb, dtype=np.float64)
    ub_arr = np.asarray(ub, dtype=np.float64)
    pref_arr = np.asarray(preferred, dtype=np.float64)
    w_arr = np.maximum(np.asarray(weights, dtype=np.float64), 1e-4)

    # Zero-motion shortcut: if a single origin satisfies every frame, hold dead still!
    common_lb = float(np.max(lb_arr))
    common_ub = float(np.min(ub_arr))
    if common_lb <= common_ub + 1e-9:
        c_lb = int(math.ceil(common_lb - 1e-9))
        c_ub = int(math.floor(common_ub + 1e-9))
        # Ensure at least one aligned candidate exists inside [common_lb, common_ub]
        aligned_c_lb = align_up(c_lb, align)
        aligned_c_ub = align_down(c_ub, align)
        if aligned_c_lb <= aligned_c_ub:
            # Weighted average preferred position across valid observations
            total_w = float(np.sum(w_arr))
            target = float(np.sum(w_arr * pref_arr) / total_w) if total_w > 0 else float(np.median(pref_arr))
            best = clamp_aligned(target, aligned_c_lb, aligned_c_ub, align)
            return np.full(n, best, dtype=np.int64), True
        elif c_lb <= c_ub:
            best = int(round((c_lb + c_ub) / 2.0))
            return np.full(n, best, dtype=np.int64), True

    if n == 1:
        val = clamp_aligned(float(pref_arr[0]), int(lb_arr[0]), int(ub_arr[0]), align)
        return np.asarray([val], dtype=np.int64), True

    t_arr = np.asarray(times, dtype=np.float64)
    dts = np.maximum(0.02, np.diff(t_arr))

    # Time quadrature weights per sample so smoothness stays invariant across sample rates
    q_w = np.zeros(n, dtype=np.float64)
    q_w[0] = 0.5 * dts[0]
    if n > 2:
        q_w[1:-1] = 0.5 * (dts[:-1] + dts[1:])
    q_w[-1] = 0.5 * dts[-1]
    diag_w = w_arr * np.maximum(0.02, q_w) + 1e-3

    H = np.diag(diag_w)
    stabilized_pref = _apply_hysteresis_deadband(pref_arr, lb_arr, ub_arr, deadzone_px)
    g = diag_w * stabilized_pref

    # First-derivative term: speed_weight * sum((x_{i+1}-x_i)^2 / dt_i)
    if speed_weight > 0.0:
        for i in range(n - 1):
            c = speed_weight / dts[i]
            H[i, i] += c
            H[i + 1, i + 1] += c
            H[i, i + 1] -= c
            H[i + 1, i] -= c

    # Second-derivative (acceleration) term: accel_weight * sum(a_i^2 * dt_mid)
    if accel_weight > 0.0 and n >= 3:
        for i in range(1, n - 1):
            dt_l = dts[i - 1]
            dt_r = dts[i]
            dt_m = 0.5 * (dt_l + dt_r)
            c_l = 1.0 / (dt_l * dt_m)
            c_m = -(1.0 / dt_l + 1.0 / dt_r) / dt_m
            c_r = 1.0 / (dt_r * dt_m)
            scale = accel_weight * dt_m
            row = np.array([c_l, c_m, c_r], dtype=np.float64)
            outer = scale * np.outer(row, row)
            H[i - 1 : i + 2, i - 1 : i + 2] += outer

    # Unconstrained warm start clipped into box
    try:
        x = np.clip(np.linalg.solve(H, g), lb_arr, ub_arr)
    except np.linalg.LinAlgError:
        x = np.clip(pref_arr.copy(), lb_arr, ub_arr)

    # Primal-Dual Active Set (converges in ~3-10 exact Newton steps for convex box QP)
    seen_masks: set[bytes] = set()
    converged = False
    for _ in range(30):
        grad = H @ x - g
        active_lo = (x <= lb_arr + 1e-7) & (grad >= -1e-7)
        active_hi = (x >= ub_arr - 1e-7) & (grad <= 1e-7)
        # Never simultaneously activate lo and hi if lb < ub
        both = active_lo & active_hi
        if np.any(both):
            active_hi[both & (grad >= 0)] = False
            active_lo[both & (grad < 0)] = False

        mask_key = active_lo.tobytes() + active_hi.tobytes()
        if mask_key in seen_masks:
            break
        seen_masks.add(mask_key)

        free = ~(active_lo | active_hi)
        x_next = x.copy()
        x_next[active_lo] = lb_arr[active_lo]
        x_next[active_hi] = ub_arr[active_hi]

        if np.any(free):
            H_ff = H[np.ix_(free, free)]
            rhs = g[free]
            if np.any(~free):
                rhs = rhs - H[np.ix_(free, ~free)] @ x_next[~free]
            try:
                x_next[free] = np.linalg.solve(H_ff, rhs)
            except np.linalg.LinAlgError:
                break

        # Check primal feasibility of free variables
        viol_lo = x_next < lb_arr - 1e-6
        viol_hi = x_next > ub_arr + 1e-6
        if not np.any(viol_lo) and not np.any(viol_hi):
            x = np.clip(x_next, lb_arr, ub_arr)
            # Re-verify dual sign stability
            grad_check = H @ x - g
            lo_ok = np.all(grad_check[active_lo] >= -1e-5) if np.any(active_lo) else True
            hi_ok = np.all(grad_check[active_hi] <= 1e-5) if np.any(active_hi) else True
            if lo_ok and hi_ok:
                converged = True
                break
        else:
            x = np.clip(x_next, lb_arr, ub_arr)

    if not converged:
        # FISTA (Nesterov Accelerated Projected Gradient) backup guaranteed monotonic & box-feasible
        try:
            eig_max = float(np.max(np.linalg.eigvalsh(H)))
        except np.linalg.LinAlgError:
            eig_max = float(np.linalg.norm(H, ord=2))
        step_size = 1.0 / max(eig_max, 1e-6)
        y_k = x.copy()
        t_k = 1.0
        for _ in range(250):
            grad_y = H @ y_k - g
            x_new = np.clip(y_k - step_size * grad_y, lb_arr, ub_arr)
            t_new = 0.5 * (1.0 + math.sqrt(1.0 + 4.0 * t_k * t_k))
            y_k = x_new + ((t_k - 1.0) / t_new) * (x_new - x)
            if np.max(np.abs(x_new - x)) < 1e-4:
                x = x_new
                break
            x = x_new
            t_k = t_new

    out = np.array(
        [clamp_aligned(float(x[i]), int(lb_arr[i]), int(ub_arr[i]), align) for i in range(n)],
        dtype=np.int64,
    )
    is_stat = bool(np.all(out == out[0]))
    return out, is_stat


def evaluate_piecewise_crop_at(
    keyframes: Sequence[CropKeyframe],
    t: float,
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    *,
    align: int = 2,
    cut_threshold: int = 180,
) -> tuple[int, int]:
    """Evaluate exact renderer integer crop origin ``(x, y)`` at timestamp ``t``.

    Mirrors ``build_dynamic_crop_filter`` piecewise segments AND conservatively
    applies FFmpeg's ``yuv420p`` chroma even-alignment truncation so validation
    catches any 1px rounding leak before rendering.
    """
    max_x = max(0, source_width - crop_width)
    max_y = max(0, source_height - crop_height)
    if not keyframes:
        return min(max_x, align_down((source_width - crop_width) / 2.0, align)), 0
    if len(keyframes) == 1:
        x = align_down(keyframes[0].crop_x, align) if keyframes[0].crop_x % align != 0 else keyframes[0].crop_x
        y = align_down(keyframes[0].crop_y, align) if keyframes[0].crop_y % align != 0 else keyframes[0].crop_y
        return max(0, min(max_x, x)), max(0, min(max_y, y))

    kfs = sorted(keyframes, key=lambda k: k.t)
    dense_mode = len(kfs) >= 3

    def _eval_axis(attr: str) -> float:
        if t <= kfs[0].t:
            return float(getattr(kfs[0], attr))
        for i in range(len(kfs) - 1):
            t0, t1 = kfs[i].t, kfs[i + 1].t
            v0, v1 = float(getattr(kfs[i], attr)), float(getattr(kfs[i + 1], attr))
            if t <= t1:
                dt = t1 - t0
                is_cut = (
                    getattr(kfs[i + 1], "is_cut", False)
                    or (getattr(kfs[i], "is_cut", False) and dt <= 0.05)
                    or (abs(v1 - v0) > cut_threshold and dt <= 0.35)
                )
                if dt <= 0 or v0 == v1 or is_cut:
                    return v0
                # Dense solver path interpolates smoothly over intervals <= 1.50s
                pan_dur = dt if (dense_mode and dt <= 1.50) else (min(dt, 0.55) if dense_mode else min(dt, 0.20))
                if pan_dur < dt - 0.05:
                    if t <= t0 + pan_dur:
                        return v0 + (v1 - v0) * ((t - t0) / pan_dur)
                    return v1
                return v0 + (v1 - v0) * ((t - t0) / dt)
        return float(getattr(kfs[-1], attr))

    rx_raw = _eval_axis("crop_x")
    ry_raw = _eval_axis("crop_y") if any(k.crop_y != 0 for k in kfs) else 0.0

    # FFmpeg crop evaluates int() / even chroma snap -> test worst-case integer rounding!
    rx_int = max(0, min(max_x, int(round(rx_raw))))
    ry_int = max(0, min(max_y, int(round(ry_raw))))
    return rx_int, ry_int


def validate_shot_crop_containment(
    keyframes: Sequence[CropKeyframe],
    sample_times: Sequence[float],
    protected_unions: Sequence[tuple[int, int, int, int] | None],
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    *,
    align: int = 2,
) -> tuple[bool, str | None, list[int]]:
    """Validate that rendered crop rectangles fully contain every protected head union.

    Checks both FFmpeg exact integer evaluation AND even-aligned worst-case
    truncation at every frame containing protected subjects.
    """
    failing: list[int] = []
    first_reason: str | None = None

    for idx, (t, union_box) in enumerate(zip(sample_times, protected_unions, strict=False)):
        if union_box is None:
            continue
        left, top, right, bottom = union_box
        rx, ry = evaluate_piecewise_crop_at(
            keyframes, t, source_width, source_height, crop_width, crop_height, align=align
        )
        # Also verify conservative even-floor snap (how yuv420p behaves without exact=1)
        candidates = [(rx, ry)]
        if align > 1:
            rx_even = align_down(rx, align)
            ry_even = align_down(ry, align)
            if (rx_even, ry_even) != (rx, ry):
                candidates.append((rx_even, ry_even))

        ok = True
        for cx, cy in candidates:
            if cx > left or cx + crop_width < right or cy > top or cy + crop_height < bottom:
                ok = False
                if first_reason is None:
                    first_reason = (
                        f"Post-rounding crop [{cx}:{cx + crop_width}, {cy}:{cy + crop_height}] "
                        f"failed to contain protected union [{left}:{right}, {top}:{bottom}] at t={t:.2f}s"
                    )
                break
        if not ok:
            failing.append(idx)

    return len(failing) == 0, first_reason, failing


@dataclass
class ShotCropSolution:
    """Solved framing plan for a single contiguous shot."""

    shot_id: int
    scene_id: int
    start_t: float
    end_t: float
    layout: str  # "crop" | "padded"
    tracking_mode: str
    fallback_reason: str | None
    crop_box: CropBox
    keyframes: list[CropKeyframe] = field(default_factory=list)
    validation_passed: bool = True
    is_stationary: bool = True
    max_speed_px_s: float = 0.0
    max_accel_px_s2: float = 0.0
    clipped_subject_logged: bool = False


def plan_shot_crop(
    *,
    shot_id: int,
    scene_id: int,
    start_t: float,
    end_t: float,
    sample_times: Sequence[float],
    protected_unions: Sequence[tuple[int, int, int, int] | None],
    preferred_centers: Sequence[tuple[float, float] | None],
    source_width: int,
    source_height: int,
    crop_width: int,
    crop_height: int,
    tracking_mode_if_crop: str = "face",
    clipped_subject_logged: bool = False,
    limits: MotionLimits | None = None,
    simplify_for_render: bool = True,
    allow_padded_fallback: bool = True,
    internal_cut_indices: Sequence[int] | None = None,
    excluded_face_boxes: Sequence[Sequence[tuple[int, int, int, int]]] | None = None,
) -> ShotCropSolution:
    """Solve crop-or-padded layout for one shot given per-frame protected head unions."""
    cfg = limits or MotionLimits()
    n = len(sample_times)

    # Split into crisp sub-segments when intra-shot active speaker switches require an instant cut
    if internal_cut_indices and n >= 3:
        cuts = sorted({idx for idx in internal_cut_indices if 0 < idx < n})
        if cuts:
            boundaries = [0, *cuts, n]
            sub_sols: list[ShotCropSolution] = []
            for seg_i, (a, b) in enumerate(zip(boundaries[:-1], boundaries[1:])):
                seg_t0 = sample_times[a] if seg_i > 0 else start_t
                seg_t1 = sample_times[b] if b < n else end_t
                sub = plan_shot_crop(
                    shot_id=shot_id if seg_i == 0 else (shot_id * 100 + seg_i),
                    scene_id=scene_id,
                    start_t=seg_t0,
                    end_t=seg_t1,
                    sample_times=sample_times[a:b],
                    protected_unions=protected_unions[a:b],
                    preferred_centers=preferred_centers[a:b],
                    source_width=source_width,
                    source_height=source_height,
                    crop_width=crop_width,
                    crop_height=crop_height,
                    tracking_mode_if_crop=tracking_mode_if_crop,
                    clipped_subject_logged=clipped_subject_logged,
                    limits=cfg,
                    simplify_for_render=simplify_for_render,
                    allow_padded_fallback=allow_padded_fallback,
                    internal_cut_indices=None,
                    excluded_face_boxes=excluded_face_boxes[a:b] if excluded_face_boxes is not None else None,
                )
                if sub.layout == "padded" and allow_padded_fallback:
                    return ShotCropSolution(
                        shot_id=shot_id,
                        scene_id=scene_id,
                        start_t=start_t,
                        end_t=end_t,
                        layout="padded",
                        tracking_mode=sub.tracking_mode,
                        fallback_reason=sub.fallback_reason,
                        crop_box=CropBox(x=0, y=0, width=source_width, height=source_height),
                        keyframes=[],
                        clipped_subject_logged=clipped_subject_logged,
                    )
                sub_sols.append(sub)

            stitched_kfs: list[CropKeyframe] = []
            for seg_i, sub in enumerate(sub_sols):
                if not sub.keyframes:
                    continue
                if stitched_kfs:
                    prev_kf = stitched_kfs[-1]
                    first_new = sub.keyframes[0]
                    hold_t = round(max(prev_kf.t + 0.001, first_new.t - 0.004), 4)
                    snap_t = round(max(hold_t + 0.001, first_new.t - 0.002), 4)
                    if snap_t < first_new.t:
                        if hold_t > prev_kf.t:
                            stitched_kfs.append(
                                CropKeyframe(
                                    t=hold_t,
                                    crop_x=prev_kf.crop_x,
                                    crop_y=prev_kf.crop_y,
                                    focal_x=prev_kf.focal_x,
                                    face_detected=prev_kf.face_detected,
                                    is_cut=False,
                                )
                            )
                        stitched_kfs.append(
                            CropKeyframe(
                                t=snap_t,
                                crop_x=first_new.crop_x,
                                crop_y=first_new.crop_y,
                                focal_x=first_new.focal_x,
                                face_detected=first_new.face_detected,
                                is_cut=True,
                            )
                        )
                        stitched_kfs.append(first_new.model_copy(update={"is_cut": False}))
                        stitched_kfs.extend(sub.keyframes[1:])
                    else:
                        stitched_kfs.append(first_new.model_copy(update={"is_cut": True}))
                        stitched_kfs.extend(sub.keyframes[1:])
                else:
                    stitched_kfs.extend(sub.keyframes)

            passed, val_reason, _ = validate_shot_crop_containment(
                stitched_kfs,
                sample_times,
                protected_unions,
                source_width,
                source_height,
                crop_width,
                crop_height,
                align=cfg.alignment,
            )
            if not passed and allow_padded_fallback:
                return ShotCropSolution(
                    shot_id=shot_id,
                    scene_id=scene_id,
                    start_t=start_t,
                    end_t=end_t,
                    layout="padded",
                    tracking_mode="padded_validation_failed",
                    fallback_reason=val_reason,
                    crop_box=CropBox(x=0, y=0, width=source_width, height=source_height),
                    keyframes=[],
                    validation_passed=False,
                    clipped_subject_logged=clipped_subject_logged,
                )
            longest_sub = max(sub_sols, key=lambda s: max(0.0, s.end_t - s.start_t))
            rep = longest_sub.crop_box
            return ShotCropSolution(
                shot_id=shot_id,
                scene_id=scene_id,
                start_t=start_t,
                end_t=end_t,
                layout="crop",
                tracking_mode=tracking_mode_if_crop,
                fallback_reason=None,
                crop_box=rep,
                keyframes=stitched_kfs,
                validation_passed=passed,
                is_stationary=all(s.is_stationary for s in sub_sols) and len(sub_sols) == 1,
                max_speed_px_s=max((s.max_speed_px_s for s in sub_sols), default=0.0),
                max_accel_px_s2=max((s.max_accel_px_s2 for s in sub_sols), default=0.0),
                clipped_subject_logged=clipped_subject_logged,
            )
    default_x = clamp_aligned((source_width - crop_width) / 2.0, 0, max(0, source_width - crop_width), cfg.alignment)
    default_y = clamp_aligned((source_height - crop_height) / 2.0, 0, max(0, source_height - crop_height), cfg.alignment)
    full_box = CropBox(x=0, y=0, width=source_width, height=source_height)
    default_crop = CropBox(x=default_x, y=default_y, width=crop_width, height=crop_height)

    def _center_crop_fallback(mode: str, reason: str | None = None) -> ShotCropSolution:
        t0 = round(float(start_t), 4)
        t1 = round(max(float(start_t) + 0.04, float(end_t)), 4)
        cx_mid = float(default_x + crop_width / 2.0)
        return ShotCropSolution(
            shot_id=shot_id,
            scene_id=scene_id,
            start_t=start_t,
            end_t=end_t,
            layout="crop",
            tracking_mode=mode,
            fallback_reason=reason,
            crop_box=default_crop,
            keyframes=[
                CropKeyframe(t=t0, crop_x=default_x, crop_y=default_y, focal_x=cx_mid, face_detected=False, is_cut=(shot_id > 0)),
                CropKeyframe(t=t1, crop_x=default_x, crop_y=default_y, focal_x=cx_mid, face_detected=False, is_cut=False),
            ],
            clipped_subject_logged=clipped_subject_logged,
        )

    if n == 0:
        if not allow_padded_fallback:
            return _center_crop_fallback("center_fallback")
        return ShotCropSolution(
            shot_id=shot_id,
            scene_id=scene_id,
            start_t=start_t,
            end_t=end_t,
            layout="padded",
            tracking_mode="padded_uncertain",
            fallback_reason=f"Shot {shot_id}: no decoded frames — using padded layout.",
            crop_box=full_box,
            keyframes=[],
            clipped_subject_logged=clipped_subject_logged,
        )

    valid_indices = [i for i, u in enumerate(protected_unions) if u is not None]
    presence_ratio = len(valid_indices) / max(1, n)

    if not valid_indices:
        if not allow_padded_fallback:
            return _center_crop_fallback("center_fallback")
        return ShotCropSolution(
            shot_id=shot_id,
            scene_id=scene_id,
            start_t=start_t,
            end_t=end_t,
            layout="padded",
            tracking_mode="padded_uncertain",
            fallback_reason=(
                f"Shot {shot_id}: sustained subject uncertainty ({len(valid_indices)}/{n} frames) — "
                "using full-frame padded layout."
            ),
            crop_box=full_box,
            keyframes=[],
            clipped_subject_logged=clipped_subject_logged,
        )

    if allow_padded_fallback and presence_ratio < cfg.min_subject_presence_ratio:
        return ShotCropSolution(
            shot_id=shot_id,
            scene_id=scene_id,
            start_t=start_t,
            end_t=end_t,
            layout="padded",
            tracking_mode="padded_uncertain",
            fallback_reason=(
                f"Shot {shot_id}: sustained subject uncertainty ({len(valid_indices)}/{n} frames) — "
                "using full-frame padded layout."
            ),
            crop_box=full_box,
            keyframes=[],
            clipped_subject_logged=clipped_subject_logged,
        )

    # Check gap durations for sustained missing subjects (> brief_gap_max_s)
    max_gap = 0.0
    if valid_indices:
        max_gap = max(max_gap, sample_times[valid_indices[0]] - sample_times[0])
        max_gap = max(max_gap, sample_times[-1] - sample_times[valid_indices[-1]])
        for a, b in zip(valid_indices[:-1], valid_indices[1:]):
            if b > a + 1:
                max_gap = max(max_gap, sample_times[b] - sample_times[a])
    # Only reject via sustained gap when subjects vanish across the majority of the shot (>3.5s)
    if allow_padded_fallback and max_gap > max(cfg.brief_gap_max_s * 3.0, 3.5) and presence_ratio < 0.35:
        return ShotCropSolution(
            shot_id=shot_id,
            scene_id=scene_id,
            start_t=start_t,
            end_t=end_t,
            layout="padded",
            tracking_mode="padded_uncertain",
            fallback_reason=(
                f"Shot {shot_id}: sustained {max_gap:.2f}s gap without reliable subject — "
                "using padded layout."
            ),
            crop_box=full_box,
            keyframes=[],
            clipped_subject_logged=clipped_subject_logged,
        )

    # Build per-frame feasible origin bounds; brief gaps inherit intersected/nearest neighbor composition
    max_x_lim = align_down(max(0, source_width - crop_width), cfg.alignment)
    max_y_lim = align_down(max(0, source_height - crop_height), cfg.alignment)

    raw_intervals: list[tuple[int, int, int, int] | None] = []
    for idx_u, u in enumerate(protected_unions):
        if u is None:
            raw_intervals.append(None)
        else:
            bounds = compute_feasible_interval_for_union(
                u, source_width, source_height, crop_width, crop_height, align=cfg.alignment
            )
            if bounds is not None and excluded_face_boxes is not None and idx_u < len(excluded_face_boxes):
                excl = excluded_face_boxes[idx_u]
                if excl:
                    pc_u = preferred_centers[idx_u] if idx_u < len(preferred_centers) else None
                    pref_origin_x = (pc_u[0] - crop_width / 2.0) if pc_u is not None else None
                    bounds, _, _ = refine_interval_avoiding_half_cuts(
                        bounds,
                        excl,
                        source_width,
                        source_height,
                        crop_width,
                        crop_height,
                        preferred_x=pref_origin_x,
                        edge_tol=0,
                        align=cfg.alignment,
                    )
            if bounds is None:
                if not allow_padded_fallback:
                    u_cx = (u[0] + u[2]) / 2.0
                    u_ty = u[1] - max((u[3] - u[1]) * 0.45, crop_height * 0.14)
                    fb_x = clamp_aligned(u_cx - crop_width / 2.0, 0, max_x_lim, cfg.alignment)
                    fb_y = clamp_aligned(u_ty, 0, max_y_lim, cfg.alignment) if crop_height < source_height else 0
                    bounds = (fb_x, fb_x, fb_y, fb_y)
                else:
                    return ShotCropSolution(
                        shot_id=shot_id,
                        scene_id=scene_id,
                        start_t=start_t,
                        end_t=end_t,
                        layout="padded",
                        tracking_mode="padded_infeasible",
                        fallback_reason=(
                            f"Shot {shot_id}: protected heads span {u[2] - u[0]}x{u[3] - u[1]}px, "
                            f"exceeding {crop_width}x{crop_height} crop — using padded layout."
                        ),
                        crop_box=full_box,
                        keyframes=[],
                        clipped_subject_logged=clipped_subject_logged,
                    )
            raw_intervals.append(bounds)

    # Fill brief missing-subject gaps cleanly using surrounding intervals & preferences
    lb_x: list[int] = []
    ub_x: list[int] = []
    lb_y: list[int] = []
    ub_y: list[int] = []
    pref_x: list[float] = []
    pref_y: list[float] = []
    comp_weights: list[float] = []

    for i in range(n):
        iv = raw_intervals[i]
        pc = preferred_centers[i]
        if iv is not None:
            x0, x1, y0, y1 = iv
            lb_x.append(x0)
            ub_x.append(x1)
            lb_y.append(y0)
            ub_y.append(y1)
            if pc is not None:
                px = pc[0] - crop_width / 2.0
                # Comfortable headroom above head (~18% below top edge or ~35% focus vertically)
                u = protected_unions[i]
                assert u is not None
                head_h = u[3] - u[1]
                py = u[1] - max(head_h * 0.45, crop_height * 0.14)
            else:
                px = (x0 + x1) / 2.0
                py = (y0 + y1) / 2.0
            pref_x.append(max(float(x0), min(float(x1), px)))
            pref_y.append(max(float(y0), min(float(y1), py)))
            comp_weights.append(1.0)
        else:
            # Find nearest valid left & right frames to bridge brief gap seamlessly
            prev_i = max((j for j in valid_indices if j < i), default=None)
            next_i = min((j for j in valid_indices if j > i), default=None)
            anchor_i = prev_i if prev_i is not None else next_i
            if prev_i is not None and next_i is not None:
                dt_gap = sample_times[next_i] - sample_times[prev_i]
                alpha = (sample_times[i] - sample_times[prev_i]) / max(1e-6, dt_gap)
                p_iv = raw_intervals[prev_i]
                n_iv = raw_intervals[next_i]
                assert p_iv is not None and n_iv is not None
                pc_p = preferred_centers[prev_i]
                pc_n = preferred_centers[next_i]
                p_px = (pc_p[0] - crop_width / 2.0) if pc_p else (p_iv[0] + p_iv[1]) / 2.0
                n_px = (pc_n[0] - crop_width / 2.0) if pc_n else (n_iv[0] + n_iv[1]) / 2.0
                lb_x.append(0)
                ub_x.append(max_x_lim)
                lb_y.append(0)
                ub_y.append(max_y_lim)
                pref_x.append((1.0 - alpha) * p_px + alpha * n_px)
                p_py = (p_iv[2] + p_iv[3]) / 2.0
                n_py = (n_iv[2] + n_iv[3]) / 2.0
                pref_y.append((1.0 - alpha) * p_py + alpha * n_py)
            else:
                assert anchor_i is not None
                a_iv = raw_intervals[anchor_i]
                assert a_iv is not None
                lb_x.append(a_iv[0])
                ub_x.append(a_iv[1])
                lb_y.append(a_iv[2])
                ub_y.append(a_iv[3])
                pc_a = preferred_centers[anchor_i]
                pref_x.append((pc_a[0] - crop_width / 2.0) if pc_a else (a_iv[0] + a_iv[1]) / 2.0)
                pref_y.append((a_iv[2] + a_iv[3]) / 2.0)
            comp_weights.append(0.15)

    sol_x, stat_x = solve_constrained_camera_path(
        sample_times,
        pref_x,
        lb_x,
        ub_x,
        comp_weights,
        speed_weight=cfg.speed_weight,
        accel_weight=cfg.accel_weight,
        align=cfg.alignment,
        deadzone_px=cfg.deadzone_px,
    )
    sol_y, stat_y = solve_constrained_camera_path(
        sample_times,
        pref_y,
        lb_y,
        ub_y,
        comp_weights,
        speed_weight=cfg.speed_weight,
        accel_weight=cfg.accel_weight,
        align=cfg.alignment,
        deadzone_px=cfg.deadzone_px,
    )

    # Check velocity & acceleration limits against abrupt jumps
    max_speed = 0.0
    max_accel = 0.0
    if n >= 2:
        t_arr = np.asarray(sample_times, dtype=np.float64)
        dts = np.maximum(0.03, np.diff(t_arr))
        vx = np.diff(sol_x.astype(np.float64)) / dts
        vy = np.diff(sol_y.astype(np.float64)) / dts
        speeds = np.hypot(vx, vy)
        max_speed = float(np.max(speeds)) if speeds.size else 0.0
        if n >= 3:
            dt_m = np.maximum(0.03, 0.5 * (dts[:-1] + dts[1:]))
            ax = np.diff(vx) / dt_m
            ay = np.diff(vy) / dt_m
            accels = np.hypot(ax, ay)
            max_accel = float(np.max(accels)) if accels.size else 0.0

    speed_limit = max(260.0, crop_width * cfg.max_speed_ratio)
    accel_limit = max(900.0, crop_width * cfg.max_accel_ratio)
    if (not (stat_x and stat_y)) and (max_speed > speed_limit or max_accel > accel_limit):
        # Retry once with heavier smoothness penalty before triggering padded fallback
        sol_x2, stat_x2 = solve_constrained_camera_path(
            sample_times,
            pref_x,
            lb_x,
            ub_x,
            comp_weights,
            speed_weight=cfg.speed_weight * 3.5,
            accel_weight=cfg.accel_weight * 3.5,
            align=cfg.alignment,
            deadzone_px=cfg.deadzone_px * 1.25,
        )
        sol_y2, stat_y2 = solve_constrained_camera_path(
            sample_times,
            pref_y,
            lb_y,
            ub_y,
            comp_weights,
            speed_weight=cfg.speed_weight * 3.5,
            accel_weight=cfg.accel_weight * 3.5,
            align=cfg.alignment,
            deadzone_px=cfg.deadzone_px * 1.25,
        )
        dts = np.maximum(0.03, np.diff(np.asarray(sample_times, dtype=np.float64)))
        speeds2 = np.hypot(np.diff(sol_x2.astype(np.float64)) / dts, np.diff(sol_y2.astype(np.float64)) / dts)
        max_speed = float(np.max(speeds2)) if speeds2.size else 0.0
        if allow_padded_fallback and max_speed > speed_limit * 1.50:
            return ShotCropSolution(
                shot_id=shot_id,
                scene_id=scene_id,
                start_t=start_t,
                end_t=end_t,
                layout="padded",
                tracking_mode="padded_motion_limit",
                fallback_reason=(
                    f"Shot {shot_id}: required pan speed ({max_speed:.0f} px/s) exceeds smooth motion limit "
                    f"({speed_limit:.0f} px/s) — using padded layout."
                ),
                crop_box=full_box,
                keyframes=[],
                max_speed_px_s=max_speed,
                max_accel_px_s2=max_accel,
                clipped_subject_logged=clipped_subject_logged,
            )
        sol_x, sol_y, stat_x, stat_y = sol_x2, sol_y2, stat_x2, stat_y2

    # Build shot keyframes
    keyframes: list[CropKeyframe] = []
    for i in range(n):
        cx = int(sol_x[i])
        cy = int(sol_y[i]) if crop_height < source_height else 0
        keyframes.append(
            CropKeyframe(
                t=round(float(sample_times[i]), 4),
                crop_x=cx,
                crop_y=cy,
                focal_x=float(cx + crop_width / 2.0),
                face_detected=protected_unions[i] is not None,
                is_cut=(i == 0 and shot_id > 0),
            )
        )

    # Collapse interior stationary frames ONLY if valid (keeps exact cut keyframe at i==0)
    if stat_x and stat_y and len(keyframes) > 2:
        keyframes = [
            keyframes[0],
            keyframes[-1],
        ]

    # Validate final integer rectangle after renderer rounding & simplification
    passed, val_reason, fail_idxs = validate_shot_crop_containment(
        keyframes,
        sample_times,
        protected_unions,
        source_width,
        source_height,
        crop_width,
        crop_height,
        align=cfg.alignment,
    )
    if not passed and allow_padded_fallback:
        _logger.warning("Shot %d validation failed (%s); falling back to padded layout", shot_id, val_reason)
        return ShotCropSolution(
            shot_id=shot_id,
            scene_id=scene_id,
            start_t=start_t,
            end_t=end_t,
            layout="padded",
            tracking_mode="padded_validation_failed",
            fallback_reason=val_reason or f"Shot {shot_id}: post-rounding containment check failed ({len(fail_idxs)} frames).",
            crop_box=full_box,
            keyframes=[],
            validation_passed=False,
            max_speed_px_s=max_speed,
            max_accel_px_s2=max_accel,
            clipped_subject_logged=clipped_subject_logged,
        )

    med_x = int(sol_x[len(sol_x) // 2]) if len(sol_x) else default_crop.x
    med_y = int(sol_y[len(sol_y) // 2]) if (len(sol_y) and crop_height < source_height) else 0
    rep_box = CropBox(x=med_x, y=med_y, width=crop_width, height=crop_height)

    return ShotCropSolution(
        shot_id=shot_id,
        scene_id=scene_id,
        start_t=start_t,
        end_t=end_t,
        layout="crop",
        tracking_mode=tracking_mode_if_crop,
        fallback_reason=(
            "Subject already partially clipped at original frame edge; preserved full in-frame portion."
            if clipped_subject_logged
            else None
        ),
        crop_box=rep_box,
        keyframes=keyframes,
        validation_passed=passed,
        is_stationary=(stat_x and stat_y),
        max_speed_px_s=max_speed,
        max_accel_px_s2=max_accel,
        clipped_subject_logged=clipped_subject_logged,
    )
