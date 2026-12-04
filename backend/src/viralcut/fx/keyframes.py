"""Deterministic keyframe animation engine shared between preview & FFmpeg export.

Supports multi-keyframe tracks for spatial, color, mask, volume, and effect
properties using linear, ease-in, ease-out, ease-in-out, hold, smoothstep, and
custom cubic Bézier interpolation, plus loop/pingpong playback and FFmpeg
filter expression compilation.
"""

from __future__ import annotations

import math
from typing import Literal, Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

EasingType = Literal[
    "linear",
    "ease_in",
    "ease_out",
    "ease_in_out",
    "hold",
    "smooth",
    "cubic_bezier",
]

LoopMode = Literal["none", "loop", "pingpong"]

AnimatableProperty = Literal[
    "position_x",
    "position_y",
    "scale",
    "rotation",
    "opacity",
    "anchor_x",
    "anchor_y",
    "crop_zoom",
    "mask_x",
    "mask_y",
    "mask_size",
    "blur",
    "glow",
    "brightness",
    "contrast",
    "saturation",
    "volume",
    "speed",
    "effect_intensity",
]


class Keyframe(BaseModel):
    """Single keyframe point at clip-local timestamp ``t`` (seconds)."""

    model_config = ConfigDict(extra="forbid")

    t: float = Field(..., ge=0.0)
    value: float
    easing: EasingType = "ease_in_out"
    bezier: tuple[float, float, float, float] = (0.42, 0.0, 0.58, 1.0)


class KeyframeTrack(BaseModel):
    """Ordered animation track driving one property across clip time."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64)
    property: AnimatableProperty
    keyframes: list[Keyframe] = Field(default_factory=list)
    loop_mode: LoopMode = "none"
    enabled: bool = True

    @model_validator(mode="after")
    def _sort_keyframes(self) -> KeyframeTrack:
        if len(self.keyframes) > 1:
            self.keyframes = sorted(self.keyframes, key=lambda k: k.t)
        return self


def _clamp01(u: float) -> float:
    return max(0.0, min(1.0, float(u)))


def _cubic_bezier_sample(x1: float, y1: float, x2: float, y2: float, t: float) -> float:
    """Solve parametric cubic Bézier y(t_x) cleanly via binary search + De Casteljau."""
    target_x = _clamp01(t)
    if target_x <= 0.0:
        return 0.0
    if target_x >= 1.0:
        return 1.0

    def _cx(u: float) -> float:
        inv = 1.0 - u
        return 3.0 * inv * inv * u * x1 + 3.0 * inv * u * u * x2 + u * u * u

    def _cy(u: float) -> float:
        inv = 1.0 - u
        return 3.0 * inv * inv * u * y1 + 3.0 * inv * u * u * y2 + u * u * u

    lo, hi = 0.0, 1.0
    for _ in range(18):
        mid = 0.5 * (lo + hi)
        if _cx(mid) < target_x:
            lo = mid
        else:
            hi = mid
    return _cy(0.5 * (lo + hi))


def apply_easing(
    progress: float,
    easing: EasingType,
    bezier: tuple[float, float, float, float] = (0.42, 0.0, 0.58, 1.0),
) -> float:
    """Apply deterministic easing curve to normalized progress ``[0, 1]``."""
    u = _clamp01(progress)
    if easing == "hold":
        return 0.0 if u < 1.0 else 1.0
    if easing == "linear":
        return u
    if easing == "ease_in":
        return u * u * u
    if easing == "ease_out":
        inv = 1.0 - u
        return 1.0 - inv * inv * inv
    if easing == "smooth":
        return u * u * (3.0 - 2.0 * u)
    if easing == "cubic_bezier":
        return _cubic_bezier_sample(*bezier, u)
    # Default: ease_in_out (cosine S-curve matching FFmpeg expressions)
    return 0.5 * (1.0 - math.cos(math.pi * u))


def _resolve_loop_time(t: float, k0: float, k_end: float, loop_mode: LoopMode) -> float:
    span = k_end - k0
    if span <= 1e-6 or loop_mode == "none":
        return float(t)
    if t <= k0:
        return k0
    rel = t - k0
    if loop_mode == "loop":
        return k0 + (rel % span)
    if loop_mode == "pingpong":
        cycle = rel % (2.0 * span)
        return k0 + (cycle if cycle <= span else (2.0 * span - cycle))
    return float(t)


def evaluate_keyframe_track(track: KeyframeTrack, t: float, default: float = 0.0) -> float:
    """Evaluate a :class:`KeyframeTrack` at clip-local time ``t`` (seconds)."""
    if not track.enabled or not track.keyframes:
        return float(default)
    kfs = track.keyframes
    if len(kfs) == 1:
        return float(kfs[0].value)

    eff_t = _resolve_loop_time(float(t), kfs[0].t, kfs[-1].t, track.loop_mode)
    if eff_t <= kfs[0].t:
        return float(kfs[0].value)
    if eff_t >= kfs[-1].t:
        return float(kfs[-1].value)

    for idx in range(len(kfs) - 1):
        a = kfs[idx]
        b = kfs[idx + 1]
        if a.t <= eff_t <= b.t:
            dt = max(1e-6, b.t - a.t)
            frac = (eff_t - a.t) / dt
            eased = apply_easing(frac, a.easing, a.bezier)
            return float(a.value + (b.value - a.value) * eased)
    return float(kfs[-1].value)


def snap_keyframes_to_markers(
    track: KeyframeTrack,
    markers: Sequence[float],
    *,
    tolerance: float = 0.14,
) -> KeyframeTrack:
    """Snap keyframes within ``tolerance`` seconds of beat/cut ``markers``."""
    if not markers or not track.keyframes:
        return track
    sorted_m = sorted(float(m) for m in markers)
    snapped: list[Keyframe] = []
    for kf in track.keyframes:
        best = min(sorted_m, key=lambda m: abs(m - kf.t))
        new_t = round(best, 4) if abs(best - kf.t) <= tolerance else kf.t
        snapped.append(kf.model_copy(update={"t": max(0.0, new_t)}))
    return track.model_copy(update={"keyframes": sorted(snapped, key=lambda k: k.t)})


def reverse_keyframe_track(track: KeyframeTrack) -> KeyframeTrack:
    """Mirror keyframe values across their existing timestamps."""
    if len(track.keyframes) <= 1:
        return track
    times = [k.t for k in track.keyframes]
    vals = [k.value for k in reversed(track.keyframes)]
    reversed_kfs = [
        k.model_copy(update={"t": t_val, "value": val})
        for k, t_val, val in zip(track.keyframes, times, vals, strict=True)
    ]
    return track.model_copy(update={"keyframes": reversed_kfs})


def duplicate_keyframe(track: KeyframeTrack, index: int, *, offset: float = 0.5) -> KeyframeTrack:
    """Clone keyframe ``index`` at ``t + offset``."""
    if not (0 <= index < len(track.keyframes)):
        return track
    src = track.keyframes[index]
    clone = src.model_copy(update={"t": round(src.t + max(0.05, offset), 4)})
    return track.model_copy(update={"keyframes": [*track.keyframes, clone]})


def keyframe_preset_track(
    preset_name: str,
    *,
    property: AnimatableProperty = "scale",
    start: float = 0.0,
    end: float = 3.0,
    intensity: float = 0.6,
    track_id: str | None = None,
) -> KeyframeTrack:
    """Build deterministic ready-to-use keyframe animation presets."""
    dur = max(0.25, float(end) - float(start))
    s = max(0.0, float(start))
    e = s + dur
    mid = s + dur * 0.5
    strength = _clamp01(intensity)
    tid = track_id or f"preset_{preset_name}_{int(round(s * 100))}"

    if preset_name == "smooth_punch_in":
        peak = round(1.0 + 0.18 * strength, 4)
        return KeyframeTrack(
            id=tid,
            property="crop_zoom" if property == "scale" else property,
            keyframes=[
                Keyframe(t=round(s, 4), value=1.0, easing="ease_out"),
                Keyframe(t=round(s + min(0.32, dur * 0.25), 4), value=peak, easing="hold"),
                Keyframe(t=round(max(s + 0.35, e - min(0.30, dur * 0.25)), 4), value=peak, easing="ease_in_out"),
                Keyframe(t=round(e, 4), value=1.0, easing="linear"),
            ],
        )
    if preset_name == "slow_push_in":
        peak = round(1.0 + 0.16 * strength, 4)
        return KeyframeTrack(
            id=tid,
            property="crop_zoom" if property == "scale" else property,
            keyframes=[
                Keyframe(t=round(s, 4), value=1.0, easing="smooth"),
                Keyframe(t=round(e, 4), value=peak, easing="linear"),
            ],
        )
    if preset_name == "pull_out":
        peak = round(1.0 + 0.16 * strength, 4)
        return KeyframeTrack(
            id=tid,
            property="crop_zoom" if property == "scale" else property,
            keyframes=[
                Keyframe(t=round(s, 4), value=peak, easing="smooth"),
                Keyframe(t=round(e, 4), value=1.0, easing="linear"),
            ],
        )
    if preset_name == "fade_in_out":
        ramp = min(0.4, dur * 0.25)
        return KeyframeTrack(
            id=tid,
            property="opacity",
            keyframes=[
                Keyframe(t=round(s, 4), value=0.0, easing="ease_out"),
                Keyframe(t=round(s + ramp, 4), value=1.0, easing="hold"),
                Keyframe(t=round(e - ramp, 4), value=1.0, easing="ease_in"),
                Keyframe(t=round(e, 4), value=0.0, easing="linear"),
            ],
        )
    if preset_name == "pulse_beat":
        peak = round(1.0 + 0.12 * strength, 4)
        return KeyframeTrack(
            id=tid,
            property=property,
            loop_mode="pingpong",
            keyframes=[
                Keyframe(t=round(s, 4), value=1.0, easing="ease_out"),
                Keyframe(t=round(mid, 4), value=peak, easing="ease_in"),
                Keyframe(t=round(e, 4), value=1.0, easing="linear"),
            ],
        )
    # Default gentle drift
    return KeyframeTrack(
        id=tid,
        property=property,
        keyframes=[
            Keyframe(t=round(s, 4), value=0.0, easing="smooth"),
            Keyframe(t=round(mid, 4), value=round(1.0 * strength, 4), easing="smooth"),
            Keyframe(t=round(e, 4), value=0.0, easing="linear"),
        ],
    )


def _ffmpeg_segment_expr(a: Keyframe, b: Keyframe, time_expr: str = "t") -> str:
    """Compile one keyframe segment [a.t, b.t] into an FFmpeg arithmetic expression."""
    dt = max(1e-6, b.t - a.t)
    dv = b.value - a.value
    if abs(dv) < 1e-6 or a.easing == "hold":
        return f"{a.value:.5f}"

    p = f"clip(({time_expr}-{a.t:.4f})/{dt:.4f}\\,0\\,1)"
    if a.easing == "linear":
        curve = p
    elif a.easing == "ease_in":
        curve = f"pow({p}\\,3)"
    elif a.easing == "ease_out":
        curve = f"(1-pow(1-{p}\\,3))"
    elif a.easing == "smooth":
        curve = f"(pow({p}\\,2)*(3-2*{p}))"
    else:
        # Cosine ease-in-out matches smooth S-curve cleanly in FFmpeg expressions
        curve = f"(0.5*(1-cos(PI*{p})))"
    return f"({a.value:.5f}+({dv:.5f})*{curve})"


def compile_ffmpeg_expr(
    track: KeyframeTrack,
    *,
    default: float = 1.0,
    max_keyframes: int = 24,
) -> str:
    """Compile ``track`` into an FFmpeg piecewise ``if(between(t,...),...)`` expression.

    Supports ``none``, ``loop``, and ``pingpong`` loop modes with escaped commas so
    the expression can be embedded directly inside ``crop``, ``eq``, ``rotate``,
    and ``overlay`` filter arguments.
    """
    if not track.enabled or not track.keyframes:
        return f"{float(default):.5f}"
    kfs = track.keyframes[:max_keyframes]
    if len(kfs) == 1:
        return f"{kfs[0].value:.5f}"

    k0 = kfs[0].t
    k_end = kfs[-1].t
    span = max(1e-5, k_end - k0)
    if track.loop_mode == "loop":
        time_expr = f"({k0:.4f}+mod(max(0\\,t-{k0:.4f})\\,{span:.4f}))"
    elif track.loop_mode == "pingpong":
        two_span = 2.0 * span
        cyc = f"mod(max(0\\,t-{k0:.4f})\\,{two_span:.4f})"
        time_expr = f"({k0:.4f}+if(lte({cyc}\\,{span:.4f})\\,{cyc}\\,{two_span:.4f}-{cyc}))"
    else:
        time_expr = "t"

    expr = f"{kfs[-1].value:.5f}"
    for idx in range(len(kfs) - 2, -1, -1):
        a = kfs[idx]
        b = kfs[idx + 1]
        seg = _ffmpeg_segment_expr(a, b, time_expr=time_expr)
        expr = f"if(between({time_expr}\\,{a.t:.4f}\\,{b.t:.4f})\\,{seg}\\,{expr})"

    if track.loop_mode == "none" and k0 > 0.0:
        expr = f"if(lt(t\\,{k0:.4f})\\,{kfs[0].value:.5f}\\,{expr})"
    return expr


__all__ = [
    "AnimatableProperty",
    "EasingType",
    "Keyframe",
    "KeyframeTrack",
    "LoopMode",
    "apply_easing",
    "compile_ffmpeg_expr",
    "duplicate_keyframe",
    "evaluate_keyframe_track",
    "keyframe_preset_track",
    "reverse_keyframe_track",
    "snap_keyframes_to_markers",
]
