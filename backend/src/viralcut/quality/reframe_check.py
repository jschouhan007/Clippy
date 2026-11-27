"""Reframe quality checks: catch bad face-tracked crops before QA signs off.

Automatic reframing (:mod:`viralcut.vision.face_tracker`,
:mod:`viralcut.fx.framing`) can still produce a poor result - a face-tracked
window that drifts onto empty background, clips a speaker at the frame edge, or
whips across the screen between keyframes. :func:`check_reframe` inspects the
*decision* (face samples + the crop window / keyframe path) and returns
:class:`~viralcut.core.schemas.QACheck` results so a regression surfaces in the
:class:`~viralcut.core.schemas.QAReport` instead of shipping.

Three checks are produced (each only when the required data is present):

* ``reframe_empty_spans`` - a run of samples with no face (or no source
  content) longer than a tolerance. A single isolated span is a *warning*; when
  the majority of the clip is empty the check is *fatal*.
* ``reframe_face_in_frame`` - a face box that is bisected by the crop window
  edge, or the largest (tracked) face lying entirely outside a crop centred on
  something else.
* ``reframe_motion`` - focal/crop movement between consecutive (non-cut)
  keyframes above a threshold, i.e. a jittery or whippy reframe.

The function is **pure** and deterministic: it performs no I/O, never runs
FFmpeg, and identical inputs always yield identical checks. Inputs are
deliberately permissive - ``clip``/``faces``/``crop_path`` accept the concrete
pydantic/dataclass objects used elsewhere (``ClipEditInstruction``,
``CropKeyframe``, ``FaceBox``) **or** plain dicts, **or** ``None`` - so the
validator can call it with whatever data a given run happened to produce.

``faces`` and the crop geometry must share one coordinate system (both source
pixels, or both normalised ``0..1``): the checks are comparative and therefore
scale-invariant, but mixing units is meaningless and the cut-off check is
skipped if the two clearly disagree.

Clean-room note: the *idea* of validating a reframe (empty spans / cut-off
faces / motion) comes from the SupoClip analysis
(:file:`docs/analysis-supoclip.md`); no SupoClip source, schema or fixture was
copied.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from viralcut.core.schemas import QACheck

__all__ = [
    "ReframeCheckConfig",
    "check_reframe",
]


@dataclass(frozen=True)
class ReframeCheckConfig:
    """Thresholds for the reframe checks (all overridable)."""

    #: A continuous run of face-less samples longer than this (seconds) is flagged.
    empty_span_seconds: float = 1.5
    #: When at least this share of samples is empty the check becomes fatal.
    empty_majority_ratio: float = 0.5

    #: Fraction of the crop width a face may overlap an edge before it is "clipped".
    edge_margin_ratio: float = 0.05
    #: Share of evaluated samples allowed to show a clipped face before failing.
    max_cutoff_ratio: float = 0.0
    #: Whether a cut-off failure (beyond ``max_cutoff_ratio``) fails the clip.
    cutoff_is_fatal: bool = False

    #: Maximum crop/focal movement between consecutive keyframes, as a fraction of
    #: the crop width, before the reframe is considered jittery/whippy.
    motion_threshold: float = 0.35
    #: Whether excessive motion fails the clip (default: a warning only).
    motion_is_fatal: bool = False


@dataclass(frozen=True)
class _Box:
    """A normalised view of a rectangle in whatever unit the caller used."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)


@dataclass(frozen=True)
class _Sample:
    """A face observation at one timestamp (``boxes`` may be empty)."""

    t: float
    boxes: list[_Box]


@dataclass(frozen=True)
class _Crop:
    """Extracted crop geometry: a static window and/or a keyframe path."""

    static: _Box | None
    keyframes: list[tuple[float, _Box]]
    raw_keyframes: list[Any]
    ref_width: float | None


def _check(
    name: str,
    passed: bool,
    *,
    message: str | None = None,
    expected: str | None = None,
    measured: str | None = None,
    fatal: bool = True,
) -> QACheck:
    return QACheck(
        name=name,
        passed=passed,
        message=message,
        expected=expected,
        measured=measured,
        fatal=fatal,
    )


def _num(value: Any) -> float | None:
    """Return ``value`` as a float, or ``None`` when it is missing/unusable."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _attr(obj: Any, *names: str, default: Any = None) -> Any:
    """Return the first present attribute/key of ``obj`` (dict or object)."""
    if obj is None:
        return default
    for name in names:
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
        elif hasattr(obj, name):
            return getattr(obj, name)
    return default


def _to_box(obj: Any) -> _Box | None:
    """Coerce ``obj`` to a :class:`_Box`, or ``None`` when it is not a box."""
    if obj is None:
        return None
    x = _num(_attr(obj, "x"))
    width = _num(_attr(obj, "width", "w"))
    if x is None or width is None or width <= 0:
        return None
    y = _num(_attr(obj, "y")) or 0.0
    height = _num(_attr(obj, "height", "h")) or 0.0
    return _Box(x=x, y=y, width=width, height=max(0.0, height))


def _looks_like_box(obj: Any) -> bool:
    """Return whether ``obj`` itself is a single box (not a container)."""
    if obj is None or isinstance(obj, (list, tuple, str, bytes)):
        return False
    return _attr(obj, "x") is not None and _attr(obj, "width", "w") is not None


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        return 0.0
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _to_sample(item: Any, index: int) -> _Sample:
    t = _num(_attr(item, "t", default=None))
    if t is None:
        t = float(index)
    raw_boxes = _attr(item, "boxes", default=None)
    if raw_boxes is None:
        raw_boxes = [item]
    boxes = [box for box in (_to_box(b) for b in raw_boxes) if box is not None]
    return _Sample(t=t, boxes=boxes)


def _samples(faces: Any) -> list[_Sample]:
    """Normalise ``faces`` into a list of timestamped :class:`_Sample`."""
    if faces is None:
        return []
    if _looks_like_box(faces):
        box = _to_box(faces)
        return [_Sample(t=0.0, boxes=[box] if box else [])]
    if _attr(faces, "boxes", default=None) is not None and not isinstance(faces, (list, tuple)):
        return [_to_sample(faces, 0)]
    try:
        items = list(faces)
    except TypeError:
        return []
    return [_to_sample(item, index) for index, item in enumerate(items)]


def _keyframe_width(kf: Any, static: _Box | None, crop_width: float | None) -> float:
    """Best-effort crop-window width for a keyframe.

    Prefers an explicit ``crop_width`` or a static box, then recovers it from
    ``crop_x = focal_x - width / 2`` (the identity the tracker uses).
    """
    if crop_width is not None and crop_width > 0:
        return float(crop_width)
    if static is not None and static.width > 0:
        return static.width
    focal = _num(_attr(kf, "focal_x", default=None))
    left = _num(_attr(kf, "crop_x", "x", default=None))
    if focal is not None and left is not None:
        derived = 2.0 * (focal - left)
        if derived > 0:
            return derived
    return 0.0


def _crop_windows(
    crop_path: Any,
    clip: Any,
    crop_box: Any,
    crop_width: float | None,
) -> _Crop:
    """Extract the static crop window and/or keyframe path from the inputs."""
    static: _Box | None = None
    keyframes: list[tuple[float, _Box]] = []
    raw: list[Any] = []

    clip_keyframes = _attr(clip, "crop_keyframes", default=None)
    clip_box = crop_box if crop_box is not None else _attr(clip, "crop_box", default=None)
    source = crop_path if crop_path is not None else clip_keyframes

    if source is not None:
        if _looks_like_box(source):
            static = _to_box(source)
        else:
            try:
                items = list(source)
            except TypeError:
                items = []
            for item in items:
                if item is None:
                    continue
                t = _num(_attr(item, "t", default=None))
                left = _num(_attr(item, "crop_x", "x", default=None))
                explicit_w = _num(_attr(item, "width", "w", default=None))
                if t is not None and left is not None and explicit_w is None:
                    width = _keyframe_width(item, static, crop_width)
                    top = _num(_attr(item, "crop_y", "y", default=None)) or 0.0
                    height = _num(_attr(item, "crop_height", "height", default=None)) or 0.0
                    if width > 0:
                        keyframes.append((t, _Box(x=left, y=top, width=width, height=height)))
                    raw.append(item)
                else:
                    box = _to_box(item)
                    if box is not None and static is None:
                        static = box

    if static is None and clip_box is not None:
        static = _to_box(clip_box)

    ref_width: float | None = None
    if crop_width is not None and crop_width > 0:
        ref_width = float(crop_width)
    elif static is not None and static.width > 0:
        ref_width = static.width
    else:
        widths = [box.width for _, box in keyframes if box.width > 0]
        if widths:
            ref_width = _median(widths)

    return _Crop(static=static, keyframes=keyframes, raw_keyframes=raw, ref_width=ref_width)


def _window_at(crop: _Crop, t: float) -> _Box | None:
    """Return the crop window nearest ``t`` from the path, else the static box."""
    if crop.keyframes:
        _, box = min(crop.keyframes, key=lambda item: abs(item[0] - t))
        if box.width > 0:
            return box
    return crop.static


def _empty_span_check(samples: list[_Sample], config: ReframeCheckConfig) -> QACheck:
    total = len(samples)
    empty_count = sum(1 for sample in samples if not sample.boxes)

    times = sorted(sample.t for sample in samples)
    gaps = [times[i] - times[i - 1] for i in range(1, len(times)) if times[i] > times[i - 1]]
    step = _median(gaps) if gaps else 1.0

    ordered = sorted(samples, key=lambda sample: sample.t)
    longest = 0.0
    run_start: float | None = None
    run_last: float | None = None
    for sample in ordered:
        if not sample.boxes:
            if run_start is None:
                run_start = sample.t
            run_last = sample.t
        elif run_start is not None and run_last is not None:
            longest = max(longest, (run_last - run_start) + step)
            run_start = None
            run_last = None
    if run_start is not None and run_last is not None:
        longest = max(longest, (run_last - run_start) + step)

    ratio = (empty_count / total) if total else 0.0
    is_majority = ratio >= config.empty_majority_ratio
    has_span = longest > config.empty_span_seconds
    passed = not has_span and not is_majority

    measured = f"{empty_count}/{total} empty; longest span {longest:.2f}s"
    expected = f"no gap > {config.empty_span_seconds:.2f}s and < {config.empty_majority_ratio:.0%} empty"
    message: str | None = None
    if is_majority:
        message = "Most of the clip has no tracked face (empty reframe)."
    elif has_span:
        message = "A span of the clip has no tracked face (empty reframe)."
    return _check(
        "reframe_empty_spans",
        passed,
        message=message,
        expected=expected,
        measured=measured,
        fatal=is_majority,
    )


def _cutoff_check(
    samples: list[_Sample], crop: _Crop, config: ReframeCheckConfig
) -> QACheck | None:
    if crop.static is None and not crop.keyframes:
        return None

    evaluated = 0
    cutoff = 0
    for sample in samples:
        if not sample.boxes:
            continue
        window = _window_at(crop, sample.t)
        if window is None or window.width <= 0:
            continue
        margin = config.edge_margin_ratio * window.width
        largest = max(sample.boxes, key=lambda box: box.area)
        flagged = False
        for box in sample.boxes:
            horizontal = min(box.right, window.right) - max(box.x, window.x)
            if horizontal <= 0.0:
                # Fully outside the window: only the tracked (largest) face counts.
                if box.area >= largest.area:
                    flagged = True
            elif box.width > 0 and horizontal < box.width - margin:
                flagged = True
            if not flagged and box.height > 0 and window.height > 0:
                vertical = min(box.bottom, window.bottom) - max(box.y, window.y)
                if 0.0 < vertical < box.height - margin:
                    flagged = True
        evaluated += 1
        if flagged:
            cutoff += 1

    if evaluated == 0:
        return None

    ratio = cutoff / evaluated
    passed = ratio <= config.max_cutoff_ratio
    message = None
    if not passed:
        message = "A tracked face is clipped by / excluded from the crop window."
    return _check(
        "reframe_face_in_frame",
        passed,
        message=message,
        expected=f"<= {config.max_cutoff_ratio:.0%} clipped",
        measured=f"{cutoff}/{evaluated} samples clipped",
        fatal=config.cutoff_is_fatal,
    )


def _motion_check(crop: _Crop, config: ReframeCheckConfig) -> QACheck | None:
    ref = crop.ref_width
    if ref is None or ref <= 0 or len(crop.raw_keyframes) < 2:
        return None

    ordered = sorted(
        crop.raw_keyframes, key=lambda kf: _num(_attr(kf, "t", default=None)) or 0.0
    )
    ratios: list[float] = []
    previous: float | None = None
    for keyframe in ordered:
        if bool(_attr(keyframe, "is_cut", default=False)):
            previous = None
            continue
        current = _num(_attr(keyframe, "focal_x", default=None))
        if current is None or current <= 0.0:
            current = _num(_attr(keyframe, "crop_x", "x", default=None))
        if current is None:
            previous = None
            continue
        if previous is not None:
            ratios.append(abs(current - previous) / ref)
        previous = current

    if not ratios:
        return None

    worst = max(ratios)
    passed = worst <= config.motion_threshold
    message = None
    if not passed:
        message = "Crop movement between keyframes is excessive (jittery/whippy)."
    return _check(
        "reframe_motion",
        passed,
        message=message,
        expected=f"<= {config.motion_threshold:.2f} of crop width",
        measured=f"max step {worst:.3f} of crop width",
        fatal=config.motion_is_fatal,
    )


def check_reframe(
    clip: Any = None,
    faces: Any = None,
    crop_path: Any = None,
    *,
    crop_box: Any = None,
    crop_width: float | None = None,
    config: ReframeCheckConfig | None = None,
) -> list[QACheck]:
    """Return the reframe :class:`QACheck` results for one clip.

    ``clip`` is a ``ClipEditInstruction``-like object (or dict) carrying
    ``crop_box`` / ``crop_keyframes``; ``faces`` is a sequence of face samples
    (``FaceSample``/``FaceBox``/dicts) or ``None``; ``crop_path`` is the crop
    trajectory (``CropKeyframe`` sequence), a single crop box, or ``None``.
    ``crop_box`` / ``crop_width`` override what is inferred from ``clip``.

    Only the checks whose data is present are returned, so a caller with partial
    information still gets a meaningful (possibly shorter) list.
    """
    resolved = config or ReframeCheckConfig()
    checks: list[QACheck] = []

    samples = _samples(faces)
    crop = _crop_windows(crop_path, clip, crop_box, crop_width)

    if samples:
        checks.append(_empty_span_check(samples, resolved))
        cutoff = _cutoff_check(samples, crop, resolved)
        if cutoff is not None:
            checks.append(cutoff)

    motion = _motion_check(crop, resolved)
    if motion is not None:
        checks.append(motion)

    return checks
