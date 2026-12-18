"""Skin-safe color grading, presets, curves, temperature, LUTs, and keyframed color filters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.fx.keyframes import KeyframeTrack, compile_ffmpeg_expr

__all__ = [
    "COLOR_LOOKS",
    "COLOR_LOOK_ALIASES",
    "build_color_grade_filters",
    "resolve_color_look_name",
]

#: Aliases unifying Studio 1 (`VISUAL_EFFECTS`), `GRADE_EFFECTS`, and `COLOR_LOOKS`.
COLOR_LOOK_ALIASES: dict[str, str] = {
    "noir": "noir_bw",
    "bw": "noir_bw",
    "warm_vintage": "vintage",
    "cool_blue": "cool_cyber",
    "cinematic_vignette": "kodak_film",
    "f_cinematic": "teal_orange",
    "f_vivid": "vibrant",
    "f_dark_moody": "moody_dark",
    "f_noir": "noir_bw",
    "f_sepia": "sepia",
    "f_cold_blue": "cool_cyber",
    "f_warm_gold": "golden_hour",
    "f_pastel": "pastel_clean",
    "f_cyberpunk": "cyberpunk",
    "f_horror": "horror",
    "f_bleach": "bleach_bypass",
    "f_fade_matte": "fade_matte",
    "f_vhs": "vhs",
    "f_polaroid": "polaroid",
    "f_invert": "invert",
    "f_duotone": "duotone",
    "f_posterize": "posterize",
    "f_sketch": "sketch",
    "f_sharpen_ai": "sharpen",
}

#: Curated FFmpeg color presets designed to preserve natural skin tones and TV/PC luma range.
#: YUV filters (`eq`, `hue`, `unsharp`, `vignette`) and planar-RGB filters (`colorbalance`,
#: `colortemperature`, `curves`) are ordered cleanly to minimize redundant swscale conversions.
COLOR_LOOKS: dict[str, str] = {
    "none": "",
    "cinematic": "eq=contrast=1.10:brightness=0.01:saturation=1.08,colorbalance=rs=0.04:gs=0.01:bs=-0.04:rh=0.03:gh=0.01:bh=-0.03",
    "teal_orange": "eq=contrast=1.12:saturation=1.14,colorbalance=rs=-0.06:gs=0.02:bs=0.08:rh=0.07:gh=0.02:bh=-0.06",
    "vintage": "eq=contrast=1.04:brightness=0.02:saturation=0.88,colorbalance=rs=0.08:gs=0.04:bs=-0.06:rh=0.05:gh=0.02:bh=-0.05",
    "noir_bw": "hue=s=0,eq=contrast=1.24:brightness=-0.02,vignette=angle=PI/5",
    "warm_sunset": "eq=contrast=1.07:saturation=1.16,colortemperature=temperature=7800:mix=0.45",
    "cool_cyber": "eq=contrast=1.12:saturation=1.18,colortemperature=temperature=5200:mix=0.45,colorbalance=rs=-0.04:bs=0.08",
    "vibrant": "eq=contrast=1.09:saturation=1.28:brightness=0.02",
    "high_contrast": "eq=contrast=1.22:saturation=1.10,unsharp=5:5:0.65:5:5:0.0",
    "kodak_film": "eq=contrast=1.08:brightness=0.02:saturation=0.92,vignette=angle=PI/5,colorbalance=rs=0.06:gs=0.02:bs=-0.04",
    "dreamy_soft": "eq=contrast=1.03:brightness=0.03:saturation=1.10,unsharp=3:3:-0.35:3:3:0.0,vignette=angle=PI/6",
    "neon_punch": "eq=contrast=1.16:saturation=1.35:brightness=0.01,colorbalance=rs=0.04:gs=-0.03:bs=0.08:rh=-0.03:gh=0.02:bh=0.08",
    "golden_hour": "eq=contrast=1.07:brightness=0.02:saturation=1.18,colorbalance=rs=0.09:gs=0.04:bs=-0.07",
    "moody_dark": "eq=contrast=1.16:brightness=-0.05:saturation=0.90,vignette=angle=PI/4.5",
    "pastel_clean": "eq=contrast=0.95:brightness=0.04:saturation=0.92,curves=all='0/0.04 0.5/0.54 1/0.96'",
    "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131,vignette=angle=PI/5",
    "cold_blue": "eq=contrast=1.10:saturation=0.86,colorbalance=rs=-0.08:gs=0.0:bs=0.14:rh=-0.04:gh=0.0:bh=0.10",
    "warm_gold": "eq=contrast=1.06:brightness=0.02:saturation=1.16,colorbalance=rs=0.10:gs=0.05:bs=-0.08",
    "pastel": "eq=contrast=0.94:brightness=0.05:saturation=0.95,colorbalance=rs=0.04:gs=0.0:bs=0.04",
    "cyberpunk": "eq=contrast=1.16:saturation=1.42,colorbalance=rs=0.06:gs=-0.06:bs=0.12:rh=-0.06:gh=0.04:bh=0.10",
    "horror": "eq=contrast=1.20:brightness=-0.06:saturation=0.52,colorbalance=rs=0.10:gs=-0.04:bs=-0.04,vignette=angle=PI/4",
    "bleach_bypass": "eq=contrast=1.28:saturation=0.62:brightness=-0.02,unsharp=5:5:0.75:5:5:0.0",
    "fade_matte": "eq=contrast=0.96:saturation=0.88,curves=all='0/0.08 0.5/0.52 1/0.94'",
    "vhs": "chromashift=cbh=3:crh=-3,eq=contrast=1.06:saturation=0.90,noise=alls=8:allf=t",
    "polaroid": "eq=contrast=1.04:saturation=0.92,curves=all='0/0.06 1/0.95',colorbalance=rs=0.06:gs=0.03:bs=-0.04,vignette=angle=PI/5",
    "duotone": "hue=s=0,colorbalance=rs=0.10:gs=-0.04:bs=0.14:rh=0.12:gh=0.04:bh=-0.08,eq=contrast=1.14",
    "posterize": "elbg=l=16,edgedetect=low=0.1:high=0.3:mode=colormix",
    "sketch": "hue=s=0,edgedetect=low=0.08:high=0.25,negate",
    "invert": "negate",
    "cinematic_vignette": "eq=contrast=1.10:saturation=1.18,unsharp=3:3:0.45:3:3:0.0,vignette=angle=PI/5",
    "vignette": "vignette=angle=PI/5",
    "sharpen": "unsharp=5:5:0.8:5:5:0.0",
    "noir": "hue=s=0,eq=contrast=1.24:brightness=-0.02",
    "warm_vintage": "eq=saturation=1.05,colorbalance=rs=0.08:gs=0.04:bs=-0.06:rh=0.05:gh=0.02:bh=-0.05",
}


def resolve_color_look_name(look: str | None) -> str:
    """Resolve an external look/visual-effect slug into a canonical :data:`COLOR_LOOKS` key."""
    raw = (look or "none").strip().lower()
    if raw in COLOR_LOOKS:
        return raw
    return COLOR_LOOK_ALIASES.get(raw, "none")


def _append_enable(filter_chain: str, enable_clause: str) -> str:
    """Attach an FFmpeg timeline ``:enable=...`` expression to every filter atom in ``filter_chain``."""
    if not enable_clause or not filter_chain:
        return filter_chain
    atoms: list[str] = []
    # Split safely on top-level commas outside single-quoted filter args
    buf: list[str] = []
    in_quotes = False
    for ch in filter_chain:
        if ch == "'":
            in_quotes = not in_quotes
        if ch == "," and not in_quotes:
            atoms.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        atoms.append("".join(buf).strip())
    gated: list[str] = []
    for atom in atoms:
        if not atom or atom.startswith("format="):
            continue
        if "enable=" in atom:
            gated.append(atom)
        else:
            gated.append(f"{atom}:{enable_clause}")
    return ",".join(gated)


def build_color_grade_filters(
    *,
    look: str | None = None,
    intensity: float = 1.0,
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
    start: float | None = None,
    end: float | None = None,
    normalize_pix_fmt: bool = True,
) -> list[str]:
    """Compile parameterized + keyframed color adjustments into stable FFmpeg filters."""
    raw_filters: list[str] = []
    strength = max(0.05, min(1.0, float(intensity)))
    enable_clause = ""
    if start is not None and end is not None and float(end) > float(start):
        enable_clause = f"enable='between(t\\,{max(0.0, float(start)):.3f}\\,{float(end):.3f})'"

    look_key = resolve_color_look_name(look)
    if look_key in COLOR_LOOKS and COLOR_LOOKS[look_key]:
        look_chain = COLOR_LOOKS[look_key]
        raw_filters.append(_append_enable(look_chain, enable_clause) if enable_clause else look_chain)

    # Optional .cube / .3dl LUT file when present on disk
    if lut_path:
        lp = Path(lut_path)
        if lp.is_file() and lp.suffix.lower() in (".cube", ".3dl"):
            from viralcut.editing.captions import escape_ffmpeg_filter_path

            lut_f = f"lut3d=file={escape_ffmpeg_filter_path(lp)}"
            raw_filters.append(f"{lut_f}:{enable_clause}" if enable_clause else lut_f)

    track_by_prop: dict[str, KeyframeTrack] = {
        t.property: t for t in (keyframe_tracks or ()) if t.enabled and t.keyframes
    }

    eff_bright = max(-0.5, min(0.5, (float(brightness) + float(exposure) * 0.25) * strength))
    eff_contrast = max(0.5, min(2.0, 1.0 + (float(contrast) - 1.0) * strength))
    eff_sat = max(0.0, min(2.5, 1.0 + (float(saturation) - 1.0) * strength))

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
        elif enable_clause:
            eq_str += f":{enable_clause}"
        raw_filters.append(eq_str)

    temp = max(2000.0, min(14000.0, float(temperature)))
    if abs(temp - 6500.0) > 120.0:
        f_temp = f"colortemperature=temperature={temp:.0f}:mix={0.6 * strength:.2f}"
        raw_filters.append(f"{f_temp}:{enable_clause}" if enable_clause else f_temp)

    if abs(tint) > 0.01:
        t_val = max(-0.3, min(0.3, float(tint) * strength))
        f_tint = f"colorbalance=gm={t_val:.3f}:rm={-t_val*0.5:.3f}:bm={t_val*0.3:.3f}"
        raw_filters.append(f"{f_tint}:{enable_clause}" if enable_clause else f_tint)

    if abs(highlights) > 0.02 or abs(shadows) > 0.02:
        sh_y = max(0.05, min(0.45, 0.25 + float(shadows) * 0.12 * strength))
        hi_y = max(0.55, min(0.95, 0.75 + float(highlights) * 0.12 * strength))
        f_curv = f"curves=all='0/0 0.25/{sh_y:.3f} 0.75/{hi_y:.3f} 1/1'"
        raw_filters.append(f"{f_curv}:{enable_clause}" if enable_clause else f_curv)

    if abs(hue_deg) > 1.0:
        f_hue = f"hue=h={float(hue_deg) * strength:.2f}"
        raw_filters.append(f"{f_hue}:{enable_clause}" if enable_clause else f_hue)

    if vignette_strength > 0.01:
        vig = max(0.05, min(1.0, float(vignette_strength) * strength))
        angle = 1.5708 / (1.0 + vig * 2.8)
        f_vig = f"vignette=angle={angle:.4f}"
        raw_filters.append(f"{f_vig}:{enable_clause}" if enable_clause else f_vig)

    if not raw_filters or not normalize_pix_fmt:
        return raw_filters

    # Lock D3D11VA (`nv12`) / full-range (`yuvj420p`) inputs into deterministic TV-range `yuv420p`
    # before color grading and restore `yuv420p` once cleanly afterward (no range drift / flickering).
    return ["format=yuv420p", *raw_filters, "format=yuv420p"]
