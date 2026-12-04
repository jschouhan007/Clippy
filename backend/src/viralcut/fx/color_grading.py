"""Skin-safe color grading, presets, curves, temperature, LUTs, and keyframed color filters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.editing.captions import escape_ffmpeg_filter_path
from viralcut.fx.keyframes import KeyframeTrack, compile_ffmpeg_expr

__all__ = [
    "COLOR_LOOKS",
    "build_color_grade_filters",
]

#: Curated FFmpeg color presets designed to preserve natural skin tones.
COLOR_LOOKS: dict[str, str] = {
    "none": "",
    "cinematic": "eq=contrast=1.10:brightness=0.01:saturation=1.08,colorbalance=rs=0.04:gs=0.01:bs=-0.04:rh=0.03:gh=0.01:bh=-0.03",
    "teal_orange": "eq=contrast=1.12:saturation=1.14,colorbalance=rs=-0.06:gs=0.02:bs=0.08:rh=0.07:gh=0.02:bh=-0.06",
    "vintage": "eq=contrast=1.04:brightness=0.02:saturation=0.88,colorbalance=rs=0.08:gs=0.04:bs=-0.06:rh=0.05:gh=0.02:bh=-0.05",
    "noir_bw": "hue=s=0,eq=contrast=1.24:brightness=-0.02,vignette=angle=PI/5",
    "warm_sunset": "colortemperature=temperature=7800:mix=0.45,eq=contrast=1.07:saturation=1.16",
    "cool_cyber": "colortemperature=temperature=5200:mix=0.45,eq=contrast=1.12:saturation=1.18,colorbalance=rs=-0.04:bs=0.08",
    "vibrant": "eq=contrast=1.09:saturation=1.28:brightness=0.02",
    "high_contrast": "eq=contrast=1.22:saturation=1.10,unsharp=5:5:0.65:5:5:0.0",
    "kodak_film": "eq=contrast=1.08:brightness=0.02:saturation=0.92,colorbalance=rs=0.06:gs=0.02:bs=-0.04,vignette=angle=PI/5",
    "dreamy_soft": "eq=contrast=1.03:brightness=0.03:saturation=1.10,unsharp=3:3:-0.35:3:3:0.0,vignette=angle=PI/6",
    "neon_punch": "eq=contrast=1.16:saturation=1.35:brightness=0.01,colorbalance=rs=0.04:gs=-0.03:bs=0.08:rh=-0.03:gh=0.02:bh=0.08",
    "golden_hour": "eq=contrast=1.07:brightness=0.02:saturation=1.18,colorbalance=rs=0.09:gs=0.04:bs=-0.07",
    "moody_dark": "eq=contrast=1.16:brightness=-0.05:saturation=0.90,vignette=angle=PI/4.5",
    "pastel_clean": "eq=contrast=0.95:brightness=0.04:saturation=0.92,curves=all='0/0.04 0.5/0.54 1/0.96'",
}


def build_color_grade_filters(
    *,
    look: str | None = None,
    brightness: float = 0.0,
    contrast: float = 1.0,
    saturation: float = 1.0,
    exposure: float = 0.0,
    temperature: float = 6500.0,
    tint: float = 0.0,
    highlights: float = 0.0,
    shadows: float = 0.0,
    hue_deg: float = 0.0,
    vignette_strength: float = 0.0,
    lut_path: str | Path | None = None,
    keyframe_tracks: list[KeyframeTrack] | None = None,
) -> list[str]:
    """Compile parameterized + keyframed color adjustments into FFmpeg filters."""
    filters: list[str] = []

    look_key = (look or "none").strip().lower()
    if look_key in COLOR_LOOKS and COLOR_LOOKS[look_key]:
        filters.append(COLOR_LOOKS[look_key])

    # Optional .cube / .3dl LUT file when present on disk
    if lut_path:
        lp = Path(lut_path)
        if lp.is_file() and lp.suffix.lower() in (".cube", ".3dl"):
            filters.append(f"lut3d=file={escape_ffmpeg_filter_path(lp)}")

    track_by_prop: dict[str, KeyframeTrack] = {
        t.property: t for t in (keyframe_tracks or ()) if t.enabled and t.keyframes
    }

    eff_bright = max(-0.5, min(0.5, float(brightness) + float(exposure) * 0.25))
    eff_contrast = max(0.5, min(2.0, float(contrast)))
    eff_sat = max(0.0, min(2.5, float(saturation)))

    eq_parts: list[str] = []
    if "brightness" in track_by_prop:
        eq_parts.append(f"brightness='{compile_ffmpeg_expr(track_by_prop['brightness'], default=eff_bright)}'")
    elif abs(eff_bright) > 1e-3:
        eq_parts.append(f"brightness={eff_bright:.3f}")

    if "contrast" in track_by_prop:
        eq_parts.append(f"contrast='{compile_ffmpeg_expr(track_by_prop['contrast'], default=eff_contrast)}'")
    elif abs(eff_contrast - 1.0) > 1e-3:
        eq_parts.append(f"contrast={eff_contrast:.3f}")

    if "saturation" in track_by_prop:
        eq_parts.append(f"saturation='{compile_ffmpeg_expr(track_by_prop['saturation'], default=eff_sat)}'")
    elif abs(eff_sat - 1.0) > 1e-3:
        eq_parts.append(f"saturation={eff_sat:.3f}")

    if eq_parts:
        eq_str = "eq=" + ":".join(eq_parts)
        if any(k in track_by_prop for k in ("brightness", "contrast", "saturation")):
            eq_str += ":eval=frame"
        filters.append(eq_str)

    temp = max(2000.0, min(14000.0, float(temperature)))
    if abs(temp - 6500.0) > 120.0:
        filters.append(f"colortemperature=temperature={temp:.0f}:mix=0.6")

    if abs(tint) > 0.01:
        t_val = max(-0.3, min(0.3, float(tint)))
        filters.append(f"colorbalance=gm={t_val:.3f}:rm={-t_val*0.5:.3f}:bm={t_val*0.3:.3f}")

    if abs(highlights) > 0.02 or abs(shadows) > 0.02:
        sh_y = max(0.05, min(0.45, 0.25 + float(shadows) * 0.12))
        hi_y = max(0.55, min(0.95, 0.75 + float(highlights) * 0.12))
        filters.append(f"curves=all='0/0 0.25/{sh_y:.3f} 0.75/{hi_y:.3f} 1/1'")

    if abs(hue_deg) > 1.0:
        filters.append(f"hue=h={float(hue_deg):.2f}")

    if vignette_strength > 0.01:
        vig = max(0.05, min(1.0, float(vignette_strength)))
        angle = 1.5708 / (1.0 + vig * 2.8)  # tighter angle = stronger vignette
        filters.append(f"vignette=angle={angle:.4f}")

    return filters
