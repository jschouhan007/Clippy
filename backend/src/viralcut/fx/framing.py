"""Framing policies for reframing wide sources into short-form vertical video.

The FX layer already describes the *what* of an effect; this module describes
*how a frame is composed* when a source cannot simply be centre-cropped:

* :class:`FramingPolicy` - the four supported compositions;
* :func:`choose_framing` - a pure, deterministic policy choice from the observed
  face layout plus the target aspect ratio;
* :func:`blurred_fit_filter` - blurred-background letterbox that keeps the whole
  wide frame visible instead of slicing the sides off;
* :func:`split_layout_filter` - stacked / side-by-side two-speaker composition
  used by interview and podcast footage.

Everything here is *engine-independent FFmpeg recipe data*: the builders return
filter-graph strings (no execution, no file access), and every path-bearing
argument is routed through
:func:`viralcut.editing.captions.escape_ffmpeg_filter_path` so a Windows path
such as ``C:\\Users\\a\\bg image.jpg`` can never break the filtergraph parser.
That import is deliberately lazy so :mod:`viralcut.fx` stays import-light.

The module uses no randomness (the deterministic helpers in
:mod:`viralcut.fx.rng` are not needed), so identical inputs always produce
byte-identical filter strings.

Clean-room note: the *idea* of tiered framing policies (and of validating a
reframe) comes from the SupoClip analysis (:file:`docs/analysis-supoclip.md`);
no SupoClip source, schema or fixture was copied.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only, keeps the import graph light
    from viralcut.core.schemas import Scene
    from viralcut.fx.contracts import FaceSample

__all__ = [
    "FRAMING_VERSION",
    "FramingPolicy",
    "SplitLayout",
    "blurred_fit_filter",
    "choose_framing",
    "escape_filter_path",
    "split_layout_filter",
]

#: Version of the policy-selection / filter-building rules in this module.
FRAMING_VERSION = "1.0.0"

#: Share of samples showing two or more faces before a split layout wins.
_TWO_FACE_RATIO = 0.40
#: Share of samples showing exactly one face that means "single speaker".
_SINGLE_FACE_RATIO = 0.50
#: Any-face share below which we treat the footage as having no usable faces.
_ANY_FACE_RATIO = 0.25
#: A "fast cut" edit needs at least this many scenes ...
_FAST_CUT_MIN_SCENES = 3
#: ... whose mean length is below this many seconds.
_FAST_CUT_SECONDS = 2.0


class FramingPolicy(StrEnum):
    """How a source frame is composed into the target frame.

    * ``SINGLE_SPEAKER`` - pan/zoom a 9:16 window onto one tracked speaker
      (the existing smart face crop).
    * ``BLURRED_FIT`` - keep the whole wide frame, letterboxed over a blurred,
      darkened copy of itself.
    * ``INTERVIEW_SPLIT`` - two speakers, stacked or side by side.
    * ``GAMING_TOP_BOTTOM`` - gameplay on top, facecam on the bottom.
    """

    SINGLE_SPEAKER = "single_speaker"
    BLURRED_FIT = "blurred_fit"
    INTERVIEW_SPLIT = "interview_split"
    GAMING_TOP_BOTTOM = "gaming_top_bottom"


class SplitLayout(StrEnum):
    """Arrangement used by :data:`FramingPolicy.INTERVIEW_SPLIT`."""

    STACKED = "stacked"
    SIDE_BY_SIDE = "side_by_side"


def escape_filter_path(path: Path | str) -> str:
    """Return ``path`` escaped for embedding in an FFmpeg filter argument.

    Thin, lazily-imported wrapper around
    :func:`viralcut.editing.captions.escape_ffmpeg_filter_path` so that this
    module can own its escaping rule without importing the editing layer (and
    therefore FFmpeg/Caption internals) at module import time.
    """
    from viralcut.editing.captions import escape_ffmpeg_filter_path

    return escape_ffmpeg_filter_path(path)


def _label(name: str) -> str:
    """Return ``name`` as a bracketed filter-graph label (``vout`` -> ``[vout]``)."""
    cleaned = str(name).strip()
    while cleaned.startswith("["):
        cleaned = cleaned[1:]
    while cleaned.endswith("]"):
        cleaned = cleaned[:-1]
    if not cleaned:
        raise ValueError("Filter label must not be empty.")
    return f"[{cleaned}]"


def _aspect_value(aspect: float | int | str) -> float:
    """Normalise ``aspect`` to a positive float ratio.

    Accepts a number (``9 / 16``), a ``"W:H"`` string (``"9:16"``) or a fraction
    string (``"9/16"``). Raises :class:`ValueError` for unusable input so a bad
    configuration fails loudly instead of silently picking a policy.
    """
    if isinstance(aspect, str):
        text = aspect.strip()
        for separator in (":", "/"):
            if separator in text:
                left, _, right = text.partition(separator)
                try:
                    numerator = float(left)
                    denominator = float(right)
                except ValueError:
                    raise ValueError(f"Invalid aspect ratio string: {aspect!r}") from None
                if denominator <= 0.0:
                    raise ValueError(f"Invalid aspect ratio string: {aspect!r}")
                return numerator / denominator
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"Invalid aspect ratio string: {aspect!r}") from None
    else:
        value = float(aspect)
    if value <= 0.0:
        raise ValueError(f"Aspect ratio must be positive, got {aspect!r}.")
    return value


def _box_counts(faces: Sequence[Any] | None) -> list[int]:
    """Return the number of face boxes observed in each sample.

    Accepts the FX :class:`~viralcut.fx.contracts.FaceSample` shape (an object
    with ``boxes``), a bare box, or a plain sequence of boxes per sample. Being
    permissive here keeps :func:`choose_framing` usable from the planner, the QA
    layer and tests without a shared concrete type.
    """
    counts: list[int] = []
    if not faces:
        return counts
    for sample in faces:
        boxes = getattr(sample, "boxes", sample)
        if boxes is None:
            counts.append(0)
            continue
        try:
            counts.append(len(boxes))
        except TypeError:
            counts.append(1)  # a bare box, not a container of boxes
    return counts


def _scene_durations(scenes: Sequence[Scene] | None) -> list[float]:
    """Return positive scene durations from ``scenes``."""
    durations: list[float] = []
    for scene in scenes or ():
        try:
            start = float(scene.start)
            end = float(scene.end)
        except (AttributeError, TypeError, ValueError):
            continue
        if end > start:
            durations.append(end - start)
    return durations


def _is_fast_cut(scenes: Sequence[Scene] | None) -> bool:
    """Return whether ``scenes`` look like a fast-cut (gameplay/screencast) edit."""
    durations = _scene_durations(scenes)
    if len(durations) < _FAST_CUT_MIN_SCENES:
        return False
    return (sum(durations) / len(durations)) < _FAST_CUT_SECONDS


def choose_framing(
    scenes: Sequence[Scene] | None,
    faces: Sequence[FaceSample] | None,
    aspect: float | int | str,
) -> FramingPolicy:
    """Pick a :class:`FramingPolicy` from face layout, cut rate and target aspect.

    Deterministic and pure. The rules, in priority order:

    1. two or more faces co-occurring in ``>= 40%`` of samples -> ``INTERVIEW_SPLIT``;
    2. exactly one face in ``>= 50%`` of samples -> ``SINGLE_SPEAKER``;
    3. any face in ``>= 25%`` of samples -> ``SINGLE_SPEAKER``;
    4. no usable faces, a portrait target and a fast-cut edit -> ``GAMING_TOP_BOTTOM``;
    5. otherwise -> ``BLURRED_FIT`` (keep the whole wide frame, blur the rest).

    ``aspect`` is the *target* aspect ratio; ``GAMING_TOP_BOTTOM`` requires a
    portrait target because a top/bottom stack is meaningless otherwise.
    """
    target_aspect = _aspect_value(aspect)
    counts = _box_counts(faces)
    sampled = len(counts)

    if sampled:
        two = sum(1 for count in counts if count >= 2)
        single = sum(1 for count in counts if count == 1)
        if two / sampled >= _TWO_FACE_RATIO:
            return FramingPolicy.INTERVIEW_SPLIT
        if single / sampled >= _SINGLE_FACE_RATIO:
            return FramingPolicy.SINGLE_SPEAKER
        if (two + single) / sampled >= _ANY_FACE_RATIO:
            return FramingPolicy.SINGLE_SPEAKER

    if target_aspect < 1.0 and _is_fast_cut(scenes):
        return FramingPolicy.GAMING_TOP_BOTTOM
    return FramingPolicy.BLURRED_FIT


def blurred_fit_filter(
    target_width: int = 1080,
    target_height: int = 1920,
    *,
    blur_sigma: float = 24.0,
    brightness: float = -0.08,
    background_image: Path | str | None = None,
    input_label: str = "0:v",
    output_label: str = "vout",
    downscale_blur: int = 1,
) -> str:
    """Build a "blurred background + centred fit" filter graph for a wide source.

    The source is scaled to *fit* inside ``target_width`` x ``target_height`` and
    centred over a blurred, slightly darkened backdrop so nothing is cropped
    away. Without ``background_image`` the backdrop is a blurred, cropped copy of
    the source itself (a single ``split``); with one, that still image is used
    instead (``movie=`` source, path-escaped) which is cheaper and fully
    deterministic for branded backdrops.

    When ``downscale_blur > 1`` (e.g. ``4`` in production renders), the backdrop
    is downscaled prior to Gaussian blurring and bilinearly upscaled back, cutting
    CPU blur cost by ~16x while keeping identical visual bokeh and razor-sharp
    ``lanczos`` foreground scaling.

    Returns a ``-filter_complex`` fragment: one or more ``;``-separated chains
    ending in ``[output_label]``. No I/O is performed.
    """
    if target_width <= 0 or target_height <= 0:
        raise ValueError("Target dimensions must be positive.")
    if blur_sigma <= 0:
        raise ValueError(f"blur_sigma must be positive, got {blur_sigma!r}.")
    if not -1.0 <= brightness <= 1.0:
        raise ValueError(f"brightness must be within [-1.0, 1.0], got {brightness!r}.")

    size = f"{target_width}:{target_height}"
    ds = max(1, int(downscale_blur))
    if ds > 1:
        bg_w = max(120, ((target_width // ds) + 1) & ~1)
        bg_h = max(120, ((target_height // ds) + 1) & ~1)
        bg_sigma = max(1.5, float(blur_sigma) / float(ds))
        backdrop = (
            f"scale={bg_w}:{bg_h}:force_original_aspect_ratio=increase:flags=fast_bilinear,"
            f"crop={bg_w}:{bg_h},gblur=sigma={bg_sigma:.1f},eq=brightness={brightness:.2f},"
            f"scale={size}:flags=bilinear"
        )
    else:
        backdrop = (
            f"scale={size}:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int,crop={size},"
            f"gblur=sigma={blur_sigma:.1f},eq=brightness={brightness:.2f}"
        )
    foreground = f"scale={size}:force_original_aspect_ratio=decrease:flags=lanczos+accurate_rnd+full_chroma_int"
    out = _label(output_label)

    if background_image is None:
        chains = [
            f"{_label(input_label)}split=2[fxbg][fxfg]",
            f"[fxbg]{backdrop}[fxbgb]",
            f"[fxfg]{foreground}[fxfgs]",
            f"[fxbgb][fxfgs]overlay=(W-w)/2:(H-h)/2,setsar=1{out}",
        ]
    else:
        escaped = escape_filter_path(background_image)
        chains = [
            f"movie={escaped}:loop=0,{backdrop}[fxbgb]",
            f"{_label(input_label)}{foreground}[fxfgs]",
            f"[fxbgb][fxfgs]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1{out}",
        ]
    return ";".join(chains)


def split_layout_filter(
    target_width: int = 1080,
    target_height: int = 1920,
    *,
    layout: SplitLayout | str = SplitLayout.STACKED,
    gap: int = 0,
    first_label: str = "0:v",
    second_label: str = "1:v",
    divider_image: Path | str | None = None,
    output_label: str = "vout",
) -> str:
    """Build a two-speaker composition for :data:`FramingPolicy.INTERVIEW_SPLIT`.

    ``layout`` is either ``stacked`` (each speaker gets a full-width cell above /
    below the other) or ``side_by_side`` (full-height cells left / right).
    ``gap`` inserts a black band between the cells. An optional
    ``divider_image`` (e.g. a logo or rule) is overlaid on the seam; its path is
    escaped through :func:`escape_filter_path`.

    Returns a ``-filter_complex`` fragment consuming the ``first_label`` and
    ``second_label`` inputs and ending in ``[output_label]``. No I/O is performed.
    """
    if target_width <= 0 or target_height <= 0:
        raise ValueError("Target dimensions must be positive.")
    resolved_layout = SplitLayout(layout)

    out = _label(output_label)
    first_in = _label(first_label)
    second_in = _label(second_label)
    stack_axis = target_height if resolved_layout is SplitLayout.STACKED else target_width
    raw_gap = max(0, min(int(gap), max(0, stack_axis - 4)))
    even_gap = (raw_gap + (raw_gap % 2)) if raw_gap > 0 else 0

    # Each speaker gets one even-aligned cell; the ``gap`` is realised by padding
    # the *first* cell along the stacking axis so the seam becomes a black band.
    # Keeping both cells and the padded first cell even avoids yuv420p chroma failures.
    if resolved_layout is SplitLayout.STACKED:
        cell_w = max(2, target_width - (target_width % 2))
        cell_h = max(2, ((target_height - even_gap) // 2) & ~1)
        first_pad = f",pad={cell_w}:{cell_h + even_gap}:0:0:color=black" if even_gap else ""
    else:
        cell_w = max(2, ((target_width - even_gap) // 2) & ~1)
        cell_h = max(2, target_height - (target_height % 2))
        first_pad = f",pad={cell_w + even_gap}:{cell_h}:0:0:color=black" if even_gap else ""

    cell = f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int,crop={cell_w}:{cell_h}"

    stack = "vstack=inputs=2" if resolved_layout is SplitLayout.STACKED else "hstack=inputs=2"
    base_label = "slbase" if divider_image is not None else out

    chains = [
        f"{first_in}{cell}{first_pad}[sl0]",
        f"{second_in}{cell}[sl1]",
        f"[sl0][sl1]{stack},setsar=1{_label(base_label)}",
    ]
    if divider_image is not None:
        escaped = escape_filter_path(divider_image)
        chains.append(f"movie={escaped}:loop=0[sldiv]")
        chains.append(
            f"{_label(base_label)}[sldiv]overlay=(W-w)/2:(H-h)/2:shortest=1,"
            f"setsar=1{out}"
        )
    return ";".join(chains)
