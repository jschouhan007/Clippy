"""Dynamic camera punch-in / zoom-in effect for vertical short-form retention.

Inspired by OpenShorts and Ghost-Editor, this module computes subtle push-in camera
movements on key speech beats (e.g. opening hook moments) so vertical clips feel
dynamically edited rather than like a static unmoving crop.

Two builders exist:

* :func:`build_punch_in_crop_filter` - a single punch from a
  :class:`PunchInConfig` (the pre-Phase-3 behaviour);
* :func:`build_multi_punch_crop_filter` - cue-driven, any number of punches on the
  same clip (each with its own zoom/start/duration), which is what the Phase 3 FX
  resolver needs when a clip earns more than one punch.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

__all__ = [
    "PunchInConfig",
    "build_multi_punch_crop_filter",
    "build_punch_in_crop_filter",
]


@dataclass(frozen=True)
class PunchInConfig:
    """Settings for a dynamic camera punch-in push."""

    #: Zoom multiplier (1.08 - 1.15 is the sweet spot).
    zoom: float = 1.10
    #: When the punch-in starts (clip-local seconds).
    start: float = 2.5
    #: Duration of the punch-in push before returning (seconds).
    duration: float = 3.0
    #: Smooth easing transition duration (seconds).
    ease_duration: float = 0.35

    def __post_init__(self) -> None:
        if self.zoom <= 1.0:
            raise ValueError("Punch-in zoom must be strictly greater than 1.0")


def build_punch_in_crop_filter(
    config: PunchInConfig,
    width: int,
    height: int,
) -> str:
    """Build an FFmpeg video filter string that smoothly punches in on the focal area.

    Uses smooth cosine easing over ``config.ease_duration`` seconds at entry and
    exit while cropping toward ``iw/zoom`` and re-scaling back to ``width:height``.
    """
    s = config.start
    e = config.start + config.duration
    z = config.zoom
    ease = max(0.0, min(float(config.ease_duration), config.duration * 0.45))

    if ease <= 0.01:
        w_in = f"iw/{z:.3f}"
        h_in = f"ih/{z:.3f}"
    else:
        ramp_in = f"0.5*(1-cos(PI*clip((t-{s:.2f})/{ease:.2f},0,1)))"
        ramp_out = f"0.5*(1-cos(PI*clip(({e:.2f}-t)/{ease:.2f},0,1)))"
        env = f"min({ramp_in},{ramp_out})"
        # Smoothly blend from full width (iw) to zoomed width (iw/z) & ensure even ints
        w_in = f"trunc((iw-(iw-(iw/{z:.3f}))*{env})/2)*2"
        h_in = f"trunc((ih-(ih-(ih/{z:.3f}))*{env})/2)*2"

    filter_expr = (
        f"crop=w='if(between(t,{s:.2f},{e:.2f}),{w_in},iw)':"
        f"h='if(between(t,{s:.2f},{e:.2f}),{h_in},ih)':"
        f"x='(iw-ow)/2':y='(ih-oh)/2':exact=1,"
        f"scale={width}:{height},"
        "setsar=1"
    )
    return filter_expr


def _zoom_weight(zoom: float, start: float, end: float) -> str:
    """Return an FFmpeg expression that is 1 outside ``[start, end]``.

    Inside the window the crop is scaled by ``1/zoom`` (a smaller crop window),
    expressed as ``iw/zoom`` so it composes with the crop filter directly.
    """
    return f"if(between(t,{start:.3f},{end:.3f}),iw/{zoom:.3f},iw)"


def build_multi_punch_crop_filter(
    punches: Iterable[tuple[float, float, float]],
    width: int,
    height: int,
) -> str:
    """Build one crop filter with any number of punch windows.

    ``punches`` is an iterable of ``(start, end, zoom)`` clip-local triples. The
    narrowest (largest-zoom) active window wins, so overlapping punches compose
    sensibly. An empty iterable degrades to a pass-through ``crop`` that keeps the
    chain valid.
    """
    active: dict[tuple[float, float, float], None] = {}
    for start, end, zoom in punches:
        if end <= start or zoom <= 1.0:
            continue
        active[(round(float(start), 3), round(float(end), 3), round(float(zoom), 3))] = None
    windows: Sequence[tuple[float, float, float]] = sorted(active)

    if not windows:
        return (
            f"crop={width}:{height}:'(iw-{width})/2':'(ih-{height})/2',"
            f"scale={width}:{height},setsar=1"
        )

    parts_w: list[str] = []
    parts_h: list[str] = []
    for start, end, zoom in sorted(windows, key=lambda item: -item[2]):
        parts_w.append((f"between(t,{start:.3f},{end:.3f})", f"iw/{zoom:.3f}"))
        parts_h.append((f"between(t,{start:.3f},{end:.3f})", f"ih/{zoom:.3f}"))

    width_expr = "iw"
    height_expr = "ih"
    for cond, val in reversed(parts_w):
        width_expr = f"if({cond},{val},{width_expr})"
    for cond, val in reversed(parts_h):
        height_expr = f"if({cond},{val},{height_expr})"

    return (
        f"crop=w='{width_expr}':h='{height_expr}':"
        "x='(iw-ow)/2':y='(ih-oh)/2',"
        f"scale={width}:{height},setsar=1"
    )
