"""FFmpeg visual effects filters & cached OpenCV/NumPy transparent particle assets."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from viralcut.core.ffmpeg import resolve_ffmpeg
from viralcut.core.resources import apply_opencv_thread_cap, subprocess_priority_kwargs
from viralcut.fx.keyframes import KeyframeTrack, compile_ffmpeg_expr

if TYPE_CHECKING:
    import numpy as np

ParticleKind = Literal["dust", "smoke", "rain", "snow", "confetti", "sparkles"]

__all__ = [
    "PARTICLE_KINDS",
    "build_visual_fx_chain",
    "generate_particle_overlay_mov",
]

PARTICLE_KINDS: tuple[ParticleKind, ...] = (
    "dust",
    "smoke",
    "rain",
    "snow",
    "confetti",
    "sparkles",
)


def _enable_expr(start: float | None, end: float | None) -> str:
    if start is None or end is None:
        return ""
    return f":enable='between(t\\,{max(0.0, float(start)):.3f}\\,{max(0.01, float(end)):.3f})'"


def build_visual_fx_chain(
    effect_id: str,
    *,
    intensity: float = 0.6,
    start: float | None = None,
    end: float | None = None,
    width: int = 1080,
    height: int = 1920,
    keyframe_tracks: list[KeyframeTrack] | None = None,
) -> list[str]:
    """Build real FFmpeg single-stream visual effect filters for ``effect_id``.

    Multi-stream effects (particles, glow bloom, background blur) are composed in
    ``build_ffmpeg_complex`` or returned cleanly by helper builders below.
    """
    eid = (effect_id or "").strip().lower()
    s = max(0.05, min(1.0, float(intensity)))
    en = _enable_expr(start, end)
    en_no_colon = en.lstrip(":")
    track_map = {t.property: t for t in (keyframe_tracks or ()) if t.enabled and t.keyframes}

    if eid == "vignette":
        angle = 1.5708 / (1.0 + s * 2.8)
        return [f"vignette=angle={angle:.4f}" + (f":{en_no_colon}" if en_no_colon else "")]

    if eid in ("film_grain", "noise"):
        alls = max(4, int(round(6 + 24 * s)))
        return [f"noise=alls={alls}:allf=t+u" + (f":{en_no_colon}" if en_no_colon else "")]

    if eid in ("chromatic_aberration", "rgb_split"):
        px = max(2, int(round(4 + 14 * s)))
        return [f"rgbashift=rh={px}:bh=-{px}{en}"]

    if eid in ("glitch", "digital_distortion"):
        px = max(3, int(round(5 + 16 * s)))
        alls = max(8, int(round(12 + 24 * s)))
        return [
            f"rgbashift=rh={px}:gh=-{max(1, px//3)}:bh=-{px}{en}",
            f"chromashift=cbh={px//2}:crh=-{px//2}{en}",
            f"noise=alls={alls}:allf=t{en}",
        ]

    if eid == "vhs":
        px = max(2, int(round(3 + 8 * s)))
        return [
            f"chromashift=cbh={px}:crh=-{px}{en}",
            f"eq=contrast={1.06 + 0.08*s:.3f}:saturation={0.85 - 0.1*s:.3f}{en}",
            f"noise=alls={max(6, int(round(14*s)))}:allf=t+u{en}",
            f"drawbox=x=0:y='mod(t*220\\,ih)':w=iw:h=3:color=white@{0.12*s:.2f}:t=fill{en}",
        ]

    if eid == "crt":
        k1 = -round(0.08 + 0.16 * s, 3)
        return [
            f"lenscorrection=k1={k1}:k2=0.02{en}",
            f"vignette=angle={1.5708 / (1.2 + 1.8*s):.4f}" + (f":{en_no_colon}" if en_no_colon else ""),
            f"drawbox=x=0:y='mod(t*400\\,ih)':w=iw:h=4:color=black@{0.22*s:.2f}:t=fill{en}",
        ]

    if eid == "fisheye":
        k1 = round(0.18 + 0.38 * s, 3)
        return [f"lenscorrection=k1={k1}:k2=-0.05{en}"]

    if eid in ("wave_distortion", "ripple"):
        amp = max(2, int(round(4 + 12 * s)))
        return [
            f"crop=w=iw-{amp*2}:h=ih-{amp*2}:x='{amp}+{amp}*sin(t*14)':y='{amp}+{amp}*cos(t*11)',"
            f"scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
        ]

    if eid in ("blur", "directional_blur", "radial_blur"):
        if "blur" in track_map:
            sigma_expr = compile_ffmpeg_expr(track_map["blur"], default=4.0 * s)
            return [f"gblur=sigma='{sigma_expr}'{en}"]
        sigma = round(2.0 + 18.0 * s, 2)
        if eid == "directional_blur":
            return [f"avgblur=sizeX={max(3, int(round(sigma*1.8)))}:sizeY=1{en}"]
        return [f"gblur=sigma={sigma}{en}"]

    if eid == "sharpen":
        amt = round(0.4 + 1.1 * s, 2)
        return [f"unsharp=5:5:{amt:.2f}:5:5:0.0{en}"]

    if eid in ("pixelation", "halftone"):
        blk = max(6, int(round(8 + 26 * s)))
        out = [f"pixelize=w={blk}:h={blk}{en}"]
        if eid == "halftone":
            out.append(f"eq=contrast={1.18 + 0.25*s:.2f}:saturation={0.75:.2f}{en}")
        return out

    if eid in ("screen_flash", "light_leak", "light_streaks", "lens_flare"):
        if start is not None and end is not None:
            dur = max(0.12, float(end) - float(start))
            mid = float(start) + dur * 0.5
            peak = round((0.48 if eid == "screen_flash" else 0.22) * s, 3)
            out = [
                f"eq=brightness='if(between(t\\,{start:.3f}\\,{end:.3f})\\,{peak}*(1-abs(t-{mid:.3f})/{dur*0.5:.3f})\\,0)':eval=frame"
            ]
        else:
            out = [f"eq=brightness={0.14*s:.3f}"]
        if eid in ("light_leak", "lens_flare", "light_streaks"):
            w_shift = round(0.24 * s, 3)
            out.append(f"colorbalance=rs={w_shift}:gs={w_shift*0.5:.3f}:bs=-{w_shift*0.7:.3f}{en}")
        return out

    if eid in ("screen_shake", "camera_shake", "handheld", "impact_shake"):
        amp = max(3, int(round((8 if eid == "handheld" else 16) * s)))
        freq = 12 if eid == "handheld" else 34
        dx = f"{amp}+{amp}*sin(t*{freq})"
        dy = f"{amp}+{amp}*cos(t*{freq*1.23:.1f})"
        if start is not None and end is not None:
            dx = f"if(between(t\\,{start:.3f}\\,{end:.3f})\\,{dx}\\,{amp})"
            dy = f"if(between(t\\,{start:.3f}\\,{end:.3f})\\,{dy}\\,{amp})"
        return [
            f"crop=w=iw-{amp*2}:h=ih-{amp*2}:x='{dx}':y='{dy}',scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
        ]

    if eid == "motion_blur":
        if s < 0.6:
            return ["tmix=frames=3:weights='1 2 1'"]
        return ["tmix=frames=5:weights='1 2 3 2 1'"]

    if eid in ("glow", "bloom"):
        if "glow" in track_map:
            g = compile_ffmpeg_expr(track_map["glow"], default=0.12 * s)
            return [f"eq=brightness='{g}':contrast={1.04 + 0.08*s:.3f}:saturation={1.08 + 0.14*s:.3f}:eval=frame{en}"]
        return [
            f"eq=brightness={0.04 + 0.08*s:.3f}:contrast={1.05 + 0.08*s:.3f}:saturation={1.08 + 0.15*s:.3f}{en}",
            f"unsharp=5:5:-{0.25 + 0.35*s:.2f}:5:5:0.0{en}",
        ]

    return []


def _render_particle_frames(
    kind: ParticleKind,
    width: int,
    height: int,
    fps: int = 12,
    seconds: float = 2.0,
) -> np.ndarray:
    """Generate deterministic RGBA frames ``(N, H, W, 4)`` via NumPy for particle overlays."""
    import cv2
    import numpy as np

    apply_opencv_thread_cap()
    rng = np.random.default_rng(42 + sum(ord(c) for c in kind))
    n_frames = max(12, int(round(fps * seconds)))
    frames = np.zeros((n_frames, height, width, 4), dtype=np.uint8)
    f_idx = np.arange(n_frames, dtype=np.float32)[:, None]

    if kind == "dust":
        count = 55
        xs = rng.uniform(0, width, count).astype(np.float32)
        ys = rng.uniform(0, height, count).astype(np.float32)
        vx = (rng.uniform(-12, 12, count) / fps).astype(np.float32)
        vy = (rng.uniform(-18, -4, count) / fps).astype(np.float32)
        rad = rng.integers(1, 4, count)
        cx_mat = np.mod(xs + vx * f_idx, width).astype(np.int32)
        cy_mat = np.mod(ys + vy * f_idx, height).astype(np.int32)
        for fi in range(n_frames):
            img = frames[fi]
            cxs, cys = cx_mat[fi].tolist(), cy_mat[fi].tolist()
            for j in range(count):
                cv2.circle(img, (cxs[j], cys[j]), int(rad[j]), (255, 245, 220, 140), -1, cv2.LINE_AA)
    elif kind == "snow":
        count = 70
        xs = rng.uniform(0, width, count).astype(np.float32)
        ys = rng.uniform(0, height, count).astype(np.float32)
        vy = (rng.uniform(60, 140, count) / fps).astype(np.float32)
        rad = rng.integers(2, 5, count)
        j_idx = np.arange(count, dtype=np.float32)[None, :]
        cx_mat = np.mod(xs + np.float32(10.0) * np.sin(f_idx * np.float32(0.3) + j_idx), width).astype(np.int32)
        cy_mat = np.mod(ys + vy * f_idx, height).astype(np.int32)
        for fi in range(n_frames):
            img = frames[fi]
            cxs, cys = cx_mat[fi].tolist(), cy_mat[fi].tolist()
            for j in range(count):
                cv2.circle(img, (cxs[j], cys[j]), int(rad[j]), (255, 255, 255, 195), -1, cv2.LINE_AA)
    elif kind == "rain":
        count = 95
        xs = rng.uniform(0, width, count).astype(np.int32).tolist()
        ys = rng.uniform(0, height, count).astype(np.float32)
        vy = (rng.uniform(350, 620, count) / fps).astype(np.float32)
        y0_mat = np.mod(ys + vy * f_idx, height).astype(np.int32)
        for fi in range(n_frames):
            img = frames[fi]
            y0s = y0_mat[fi].tolist()
            for j in range(count):
                x0 = xs[j]
                y0 = y0s[j]
                cv2.line(img, (x0, y0), (x0 - 4, min(height - 1, y0 + 20)), (215, 235, 255, 150), 1, cv2.LINE_AA)
    elif kind == "confetti":
        count = 65
        xs = rng.uniform(0, width, count).astype(np.float32)
        ys = rng.uniform(0, height, count).astype(np.float32)
        vy = (rng.uniform(120, 240, count) / fps).astype(np.float32)
        palette = [(255, 95, 120, 220), (120, 250, 140, 220), (80, 210, 255, 220), (255, 225, 80, 220)]
        j_idx = np.arange(count, dtype=np.float32)[None, :]
        cx_mat = np.mod(xs + np.float32(16.0) * np.sin(f_idx * np.float32(0.4) + j_idx), width).astype(np.int32)
        cy_mat = np.mod(ys + vy * f_idx, height).astype(np.int32)
        for fi in range(n_frames):
            img = frames[fi]
            cxs, cys = cx_mat[fi].tolist(), cy_mat[fi].tolist()
            for j in range(count):
                cx, cy = cxs[j], cys[j]
                cv2.rectangle(img, (cx, cy), (cx + 7, cy + 4), palette[j & 3], -1)
    elif kind == "sparkles":
        count = 40
        xs = rng.uniform(0, width, count).astype(np.int32).tolist()
        ys = rng.uniform(0, height, count).astype(np.int32).tolist()
        phases = rng.uniform(0, 6.28, count).astype(np.float32)
        alpha_mat = np.maximum(30, (225.0 * (0.5 + 0.5 * np.sin(f_idx * np.float32(0.6) + phases))).astype(np.int32))
        for fi in range(n_frames):
            img = frames[fi]
            alphas = alpha_mat[fi].tolist()
            for j in range(count):
                cx, cy, alpha = xs[j], ys[j], alphas[j]
                cv2.line(img, (cx - 6, cy), (cx + 6, cy), (255, 250, 180, alpha), 2, cv2.LINE_AA)
                cv2.line(img, (cx, cy - 6), (cx, cy + 6), (255, 250, 180, alpha), 2, cv2.LINE_AA)
    else:  # smoke / atmospheric haze bands
        b_idx = np.arange(4, dtype=np.float32)[None, :]
        cx_mat = (width // 2 + np.int32(0) + (40.0 * np.sin(f_idx * np.float32(0.25) + b_idx)).astype(np.int32))
        cy_mat = np.mod(height * (0.2 + 0.2 * b_idx) + f_idx * np.float32(6.0), height).astype(np.int32)
        for fi in range(n_frames):
            img = frames[fi]
            for band in range(4):
                cv2.ellipse(
                    img,
                    (int(cx_mat[fi, band]), int(cy_mat[fi, band])),
                    (width // 2, 42),
                    0,
                    0,
                    360,
                    (230, 235, 240, 55),
                    -1,
                )
    return frames


def generate_particle_overlay_mov(
    kind: ParticleKind,
    *,
    cache_dir: Path,
    width: int = 540,
    height: int = 960,
    fps: int = 12,
    seconds: float = 2.0,
) -> Path:
    """Create & cache a looping RGBA PNG-in-MOV overlay file for FFmpeg compositing."""
    import os
    import tempfile
    from viralcut.ingest.probe import probe_media

    assets_dir = Path(cache_dir) / "fx_assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    # Use half-res overlay scaled smoothly by FFmpeg to keep memory/CPU tiny
    ow = max(180, min(540, int(width)))
    oh = max(180, min(960, int(height)))
    out_path = assets_dir / f"particle_{kind}_{ow}x{oh}.mov"
    if out_path.is_file() and out_path.stat().st_size > 1024:
        try:
            info = probe_media(out_path)
            if info.duration > 0 and info.width and info.height:
                return out_path
        except Exception:
            pass
        out_path.unlink(missing_ok=True)

    frames = _render_particle_frames(kind, ow, oh, fps=fps, seconds=seconds)
    ff = str(resolve_ffmpeg().path)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(assets_dir), prefix=f".{out_path.stem}_", suffix=".mov"
    )
    os.close(fd)
    tmp_out = Path(tmp_name)
    cmd = [
        ff,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{ow}x{oh}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-c:v",
        "png",
        "-pix_fmt",
        "rgba",
        str(tmp_out),
    ]
    try:
        subprocess.run(
            cmd,
            input=frames.tobytes(),
            check=True,
            timeout=30,
            **subprocess_priority_kwargs(low_priority=True),
        )
        os.replace(tmp_out, out_path)
    finally:
        tmp_out.unlink(missing_ok=True)
    return out_path
