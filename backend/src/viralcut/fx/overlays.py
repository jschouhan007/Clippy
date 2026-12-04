"""Motion graphics, stickers, progress bars, masks, lower-thirds & censor overlays."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from viralcut.fx.keyframes import KeyframeTrack, compile_ffmpeg_expr

__all__ = [
    "build_mask_filter_chains",
    "build_progress_bar_filter",
    "render_motion_graphic_png",
]


def _hex_to_bgra(hex_color: str | None, alpha: int = 235) -> tuple[int, int, int, int]:
    cleaned = (hex_color or "#C1FB79").strip().lstrip("#")
    if len(cleaned) != 6:
        return (121, 251, 193, alpha)
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
        return (b, g, r, alpha)
    except ValueError:
        return (121, 251, 193, alpha)


def render_motion_graphic_png(
    kind: str,
    *,
    text: str = "",
    subtitle: str = "",
    color: str = "#C1FB79",
    cache_dir: Path,
    width: int = 560,
    height: int = 160,
) -> Path:
    """Render a crisp RGBA PNG graphic asset (sticker, arrow, lower-third, CTA, counter, border)."""
    assets_dir = Path(cache_dir) / "fx_assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    sig = hashlib.sha256(f"{kind}|{text}|{subtitle}|{color}|{width}|{height}".encode("utf-8")).hexdigest()[:12]
    out_path = assets_dir / f"gfx_{kind}_{sig}.png"
    if out_path.is_file() and out_path.stat().st_size > 200:
        return out_path

    import cv2
    import numpy as np

    w = max(120, int(width))
    h = max(80, int(height))
    canvas = np.zeros((h, w, 4), dtype=np.uint8)
    accent = _hex_to_bgra(color, 240)
    dark_bg = (16, 20, 22, 215)
    white = (255, 255, 255, 255)

    k = (kind or "badge").strip().lower()
    label = (text or k.upper()).strip()[:48]

    if k in ("lower_third", "social_handle", "title_card"):
        cv2.rectangle(canvas, (10, 14), (w - 10, h - 14), dark_bg, -1)
        cv2.rectangle(canvas, (10, 14), (22, h - 14), accent, -1)
        cv2.putText(canvas, label, (36, int(h * 0.48)), cv2.FONT_HERSHEY_SIMPLEX, 0.85, white, 2, cv2.LINE_AA)
        if subtitle:
            cv2.putText(canvas, subtitle[:56], (36, int(h * 0.78)), cv2.FONT_HERSHEY_SIMPLEX, 0.58, accent, 2, cv2.LINE_AA)
    elif k in ("cta_pill", "stat_counter", "highlight_badge", "comic_impact", "reaction", "sticker"):
        # Pill badge with border
        cv2.rectangle(canvas, (8, 12), (w - 8, h - 12), accent if k in ("cta_pill", "comic_impact") else dark_bg, -1)
        cv2.rectangle(canvas, (8, 12), (w - 8, h - 12), white if k in ("cta_pill", "comic_impact") else accent, 3)
        fg = (12, 15, 16, 255) if k in ("cta_pill", "comic_impact") else white
        cv2.putText(canvas, label, (28, int(h * 0.62)), cv2.FONT_HERSHEY_DUPLEX, 0.95, fg, 2, cv2.LINE_AA)
    elif k == "arrow":
        mid_y = h // 2
        cv2.arrowedLine(canvas, (20, mid_y), (w - 28, mid_y), accent, 10, cv2.LINE_AA, tipLength=0.28)
    elif k == "circle_highlight":
        cv2.ellipse(canvas, (w // 2, h // 2), (w // 2 - 14, h // 2 - 14), 0, 0, 360, accent, 6, cv2.LINE_AA)
    elif k in ("frame_border", "border"):
        cv2.rectangle(canvas, (8, 8), (w - 8, h - 8), accent, 10)
    else:
        cv2.rectangle(canvas, (8, 8), (w - 8, h - 8), dark_bg, -1)
        cv2.putText(canvas, label, (24, int(h * 0.6)), cv2.FONT_HERSHEY_SIMPLEX, 0.85, white, 2, cv2.LINE_AA)

    cv2.imwrite(str(out_path), canvas)
    return out_path


def build_progress_bar_filter(
    clip_duration: float,
    *,
    color: str = "0xC1FB79",
    height_px: int = 10,
    position: str = "bottom",
    opacity: float = 0.92,
) -> str:
    """Build a crisp real-time animated retention progress bar using FFmpeg ``drawbox``."""
    dur = max(0.25, float(clip_duration))
    h = max(4, min(28, int(height_px)))
    y_expr = "ih-h" if position == "bottom" else "0"
    col = color.replace("#", "0x") if color.startswith("#") else color
    return (
        f"drawbox=x=0:y={y_expr}:w='trunc(iw*clip(t/{dur:.4f}\\,0\\,1))':h={h}:"
        f"color={col}@{max(0.2, min(1.0, opacity)):.2f}:t=fill"
    )


def build_mask_filter_chains(
    mask_type: str,
    *,
    in_label: str,
    out_label: str,
    start: float | None = None,
    end: float | None = None,
    size: float = 0.72,
    feather: float = 0.25,
    invert: bool = False,
    width: int = 1080,
    height: int = 1920,
    keyframe_tracks: list[KeyframeTrack] | None = None,
) -> list[str]:
    """Build real spatial/reveal mask filter chains (rectangle, circle, vignette, luma, wipe)."""
    mt = (mask_type or "mask_circle").strip().lower()
    tracks = {t.property: t for t in (keyframe_tracks or ()) if t.enabled and t.keyframes}
    en = f":enable='between(t\\,{max(0.0, float(start)):.3f}\\,{max(0.05, float(end)):.3f})'" if (start is not None and end is not None) else ""
    sz = max(0.15, min(0.98, float(size)))
    soft = max(0.05, min(1.0, float(feather)))

    if mt in ("mask_rectangle", "rectangle_mask"):
        w_ratio = sz
        bw = max(8, int(width * (1.0 - w_ratio) * 0.5))
        bh = max(8, int(height * (1.0 - w_ratio) * 0.5))
        if invert:
            return [
                f"[{in_label}]drawbox=x={bw}:y={bh}:w={width - 2*bw}:h={height - 2*bh}:color=black:t=fill{en}[{out_label}]"
            ]
        return [
            f"[{in_label}]drawbox=x=0:y=0:w=iw:h={bh}:color=black:t=fill{en},"
            f"drawbox=x=0:y={height-bh}:w=iw:h={bh}:color=black:t=fill{en},"
            f"drawbox=x=0:y=0:w={bw}:h=ih:color=black:t=fill{en},"
            f"drawbox=x={width-bw}:y=0:w={bw}:h=ih:color=black:t=fill{en}[{out_label}]"
        ]

    if mt in ("mask_circle", "circle_mask", "mask_gradient", "gradient_mask"):
        angle = round(1.5708 * max(0.25, sz) * (1.0 + soft), 4)
        mode = "backward" if invert else "forward"
        return [f"[{in_label}]vignette=angle={angle}:mode={mode}" + (f":{en.lstrip(':')}" if en else "") + f"[{out_label}]"]

    if mt in ("mask_wipe", "mask_reveal", "animated_mask"):
        s_t = max(0.0, float(start or 0.0))
        e_t = max(s_t + 0.15, float(end or (s_t + 1.0)))
        dur = max(0.12, e_t - s_t)
        prog = f"clip((t-{s_t:.3f})/{dur:.3f}\\,0.02\\,1)"
        if "mask_size" in tracks:
            prog = f"clip({compile_ffmpeg_expr(tracks['mask_size'], default=sz)}\\,0.02\\,1)"
        return [
            f"[{in_label}]crop=w='if(between(t\\,{s_t:.3f}\\,{e_t:.3f})\\,max(2\\,trunc(iw*{prog}/2)*2)\\,iw)':"
            "h=ih:x='(iw-ow)/2':y=0,"
            f"pad={width}:{height}:({width}-iw)/2:0:color=black[{out_label}]"
        ]

    if mt in ("mask_luma", "luma_mask"):
        con = round(1.3 + 0.7 * sz, 2)
        return [f"[{in_label}]eq=contrast={con}:brightness=-0.08{en}[{out_label}]"]

    # Background blur edge vignette / subject spotlight mask
    if mt in ("background_blur", "focus_mask"):
        sigma = max(4.0, round(6.0 + 18.0 * soft, 2))
        bw = max(32, int(width * sz))
        bh = max(32, int(height * sz))
        bx = max(0, (width - bw) // 2)
        by = max(0, (height - bh) // 2)
        return [
            f"[{in_label}]split=2[mb_bg][mb_fg]",
            f"[mb_bg]gblur=sigma={sigma}[mb_blur]",
            f"[mb_fg]crop={bw}:{bh}:{bx}:{by}[mb_focus]",
            f"[mb_blur][mb_focus]overlay={bx}:{by}{en}[{out_label}]",
        ]

    return [f"[{in_label}]null[{out_label}]"]
