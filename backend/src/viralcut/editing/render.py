"""FFmpeg render engine for vertical 9:16 clips with burned-in captions.

Each :class:`ClipRenderRequest` is rendered with the resolved ``ffmpeg`` binary
(via :func:`viralcut.core.ffmpeg.run_ffmpeg`) using an accurate seek, a
scale/crop-or-pad chain to an exact ``1080x1920``, normalised frame rate, H.264
(``libx264``/``yuv420p``), AAC audio and ``+faststart``. Captions are burned in
through libass using a generated ``.ass`` file whose path is escaped for the
filtergraph (see :func:`viralcut.editing.captions.escape_ffmpeg_filter_path`).

Design notes:

* Seek uses ``-ss`` (input, fast) plus a bounded ``-t`` output duration, which is
  the portable equivalent of ``-ss``/``-to`` and works identically on every build.
* Rendering writes to a ``*.part`` sibling then atomically renames, so a failed
  or interrupted render never leaves a truncated file in the final location.
* Output paths are deterministic and never overwrite the source media.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from viralcut.core.exceptions import RenderError
from viralcut.core.ffmpeg import (
    detect_hw_decoder,
    detect_hw_encoder,
    get_hw_decoder_args,
    get_hw_encoder_args,
    run_ffmpeg,
)
from viralcut.core.resources import (
    get_ffmpeg_gpu_filter_threads,
    get_ffmpeg_thread_cap,
    low_priority_worker_context,
)
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.logging import get_logger
from viralcut.core.paths import sanitize_name
from viralcut.core.schemas import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    CropBox,
    CropKeyframe,
    CropStrategy,
    ShotFramingPlan,
)
from viralcut.editing.captions import escape_ffmpeg_filter_path
from viralcut.editing.fx_render import build_ffmpeg_complex
from viralcut.editing.punch_in import PunchInConfig, build_punch_in_crop_filter
from viralcut.fx.audio_bus import LOUDNESS_TARGET
from viralcut.fx.contracts import FxScene

__all__ = [
    "ClipRenderRequest",
    "ClipRenderResult",
    "HookOverlayConfig",
    "PLATFORM_DIMENSIONS",
    "PLATFORM_SPECS",
    "PunchInConfig",
    "RenderConfig",
    "VISUAL_EFFECTS",
    "WatermarkConfig",
    "build_hook_overlay_filter",
    "build_punch_in_crop_filter",
    "build_dynamic_crop_filter",
    "build_video_filter",
    "build_watermark_filter",
    "compute_output_paths",
    "extract_thumbnail",
    "render_clip",
    "resolve_platform_dimensions",
]

_logger = get_logger("editing.render")

VISUAL_EFFECTS: dict[str, str] = {
    "none": "",
    "cinematic": "eq=contrast=1.12:brightness=0.01:saturation=1.1,colorbalance=rs=0.04:gs=0.01:bs=-0.04:rm=0.04:gm=0.01:bm=-0.03",
    "vibrant": "eq=contrast=1.1:saturation=1.35:brightness=0.02",
    "warm_vintage": "colorbalance=rs=0.08:gs=0.04:bs=-0.06:rh=0.05:gh=0.02:bh=-0.05,eq=saturation=1.05",
    "cinematic_vignette": "eq=contrast=1.1:saturation=1.2,unsharp=3:3:0.5:3:3:0.0,vignette=angle=PI/5",
    "vignette": "vignette=angle=PI/5",
    "sharpen": "unsharp=5:5:0.8:5:5:0.0",
    "cool_blue": "colorbalance=rs=-0.05:gs=0.0:bs=0.1:rh=-0.03:gh=0.0:bh=0.08,eq=contrast=1.1:saturation=1.15",
    "noir": "hue=s=0,eq=contrast=1.25:brightness=-0.02",
    "neon_punch": "eq=contrast=1.18:saturation=1.42:brightness=0.01,colorbalance=rs=0.05:gs=-0.04:bs=0.10:rh=-0.04:gh=0.02:bh=0.10",
    "teal_orange": "eq=contrast=1.14:saturation=1.18,colorbalance=rs=-0.07:gs=0.02:bs=0.09:rh=0.09:gh=0.02:bh=-0.07",
    "golden_hour": "eq=contrast=1.08:brightness=0.03:saturation=1.22,colorbalance=rs=0.10:gs=0.05:bs=-0.08:rh=0.08:gh=0.04:bh=-0.06",
    "dreamy_soft": "eq=contrast=1.04:brightness=0.03:saturation=1.12,unsharp=3:3:-0.4:3:3:0.0,vignette=angle=PI/6",
    "high_contrast": "eq=contrast=1.24:saturation=1.12,unsharp=5:5:0.7:5:5:0.0",
    "kodak_film": "eq=contrast=1.08:brightness=0.02:saturation=0.92,colorbalance=rs=0.06:gs=0.02:bs=-0.04:rm=0.04:gm=0.01:bm=-0.03,vignette=angle=PI/5",
}

#: Output dimensions for each supported social platform.
PLATFORM_DIMENSIONS: dict[str, tuple[int, int]] = {
    "tiktok": (1080, 1920),          # 9:16
    "youtube_shorts": (1080, 1920),  # 9:16
    "instagram_reels": (1080, 1920), # 9:16
    "instagram_post": (1080, 1080),  # 1:1
    "instagram_story": (1080, 1920), # 9:16
    "linkedin": (1080, 1080),        # 1:1
    "twitter": (1280, 720),          # 16:9
    "youtube": (1920, 1080),         # 16:9
    "square": (1080, 1080),          # 1:1
    "landscape": (1920, 1080),       # 16:9
}

PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "tiktok": {"width": 1080, "height": 1920, "aspect_ratio": "9:16", "label": "TikTok (9:16)"},
    "youtube_shorts": {"width": 1080, "height": 1920, "aspect_ratio": "9:16", "label": "YouTube Shorts (9:16)"},
    "instagram_reels": {"width": 1080, "height": 1920, "aspect_ratio": "9:16", "label": "Instagram Reels (9:16)"},
    "instagram_post": {"width": 1080, "height": 1080, "aspect_ratio": "1:1", "label": "Instagram Feed (1:1)"},
    "instagram_story": {"width": 1080, "height": 1920, "aspect_ratio": "9:16", "label": "Instagram Story (9:16)"},
    "linkedin": {"width": 1080, "height": 1080, "aspect_ratio": "1:1", "label": "LinkedIn (1:1)"},
    "twitter": {"width": 1280, "height": 720, "aspect_ratio": "16:9", "label": "Twitter / X (16:9)"},
    "youtube": {"width": 1920, "height": 1080, "aspect_ratio": "16:9", "label": "YouTube (16:9)"},
    "square": {"width": 1080, "height": 1080, "aspect_ratio": "1:1", "label": "Square (1:1)"},
    "landscape": {"width": 1920, "height": 1080, "aspect_ratio": "16:9", "label": "Landscape (16:9)"},
}


def resolve_platform_dimensions(platform: str | None) -> tuple[int, int, str]:
    """Return ``(width, height, aspect_ratio)`` for a platform slug."""
    spec = PLATFORM_SPECS.get((platform or "tiktok").lower(), PLATFORM_SPECS["tiktok"])
    return int(spec["width"]), int(spec["height"]), str(spec["aspect_ratio"])


@dataclass(frozen=True)
class WatermarkConfig:
    """Configuration for custom logo watermark overlay."""

    logo_path: Path
    position: str = "top-right"  # top-left, top-right, bottom-left, bottom-right, center
    opacity: float = 0.75
    scale: float = 0.14  # fraction of output video width


def build_watermark_filter(
    config: WatermarkConfig,
    width: int = 1080,
    height: int = 1920,
) -> str:
    """Return an FFmpeg ``movie=...overlay=...`` filter expression (Windows-escaped)."""
    escaped = escape_ffmpeg_filter_path(config.logo_path)
    wm_w = max(24, int(round(width * max(0.05, min(0.5, float(config.scale))))))
    if wm_w % 2:
        wm_w += 1
    alpha = max(0.05, min(1.0, float(config.opacity)))
    margin = max(20, int(round(min(width, height) * 0.03)))
    pos_coords = {
        "top-left": f"{margin}:{margin}",
        "top-right": f"W-w-{margin}:{margin}",
        "bottom-left": f"{margin}:H-h-{margin}",
        "bottom-right": f"W-w-{margin}:H-h-{margin}",
        "center": "(W-w)/2:(H-h)/2",
    }
    xy = pos_coords.get(config.position, pos_coords["top-right"])
    return (
        f"movie={escaped},scale={wm_w}:-1,format=rgba,colorchannelmixer=aa={alpha:.2f}[wm];"
        f"[in][wm]overlay={xy}"
    )


@dataclass(frozen=True)
class HookOverlayConfig:
    """Configuration for burning a hook/headline text into the opening seconds."""

    text: str = ""
    duration: float = 3.0
    font_size: int = 48
    font_color: str = "white"
    bg_color: str = "black@0.65"
    position: str = "top"  # top, center, bottom
    margin: int = 140
    animation: str = "fade"  # fade, none


def _escape_drawtext(text: str) -> str:
    """Escape a string for FFmpeg's single-quoted ``drawtext=text='...'`` filter."""
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\u2019")
        .replace("%", "%%")
        .replace("\n", " ")
    )


def _resolve_system_fontfile() -> Path | None:
    """Return a system TTF font if available so FFmpeg drawtext avoids fontconfig lookup."""
    for candidate in (
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/segoeuib.ttf"),
        Path("C:/Windows/Fonts/calibrib.ttf"),
        Path("C:/Windows/Fonts/impact.ttf"),
        Path("C:/Windows/Fonts/verdanab.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ):
        if candidate.is_file():
            return candidate
    return None


def build_hook_overlay_filter(
    config: HookOverlayConfig,
    width: int = 1080,
) -> str:
    """Build an FFmpeg drawtext filter showing hook text for ``duration`` seconds."""
    if not config.text or not config.text.strip():
        return ""

    # Soft-wrap long hook text to ~24 chars per line for 9:16 readability
    words = config.text.strip().split()
    lines: list[str] = []
    cur: list[str] = []
    max_chars = 24 if width <= 1080 else 38
    for w in words:
        if cur and sum(len(x) + 1 for x in cur) + len(w) > max_chars:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    wrapped = " | ".join(lines[:2]) if len(lines) > 2 else " ".join(lines)
    escaped = _escape_drawtext(wrapped)

    pos_map = {
        "top": f"y={config.margin}",
        "center": "y=(h-th)/2",
        "bottom": f"y=h-th-{config.margin}",
    }
    y_expr = pos_map.get(config.position, pos_map["top"])

    font_opt = ""
    fontfile = _resolve_system_fontfile()
    if fontfile is not None:
        font_opt = f":fontfile={escape_ffmpeg_filter_path(fontfile)}"

    alpha_opt = ""
    if config.animation == "fade":
        d = max(0.5, float(config.duration))
        alpha_opt = f":alpha='if(lt(t\\,0.25)\\,t/0.25\\,if(gt(t\\,{d - 0.25:.2f})\\,max(0\\,({d:.2f}-t)/0.25)\\,1))'"

    box_opt = f":box=1:boxcolor={config.bg_color}:boxborderw=14" if config.bg_color else ""
    scaled_font = max(30, int(round(config.font_size * (width / 1080.0))))

    return (
        f"drawtext=text='{escaped}'{font_opt}"
        f":fontsize={scaled_font}"
        f":fontcolor={config.font_color}"
        f":borderw=3:bordercolor=black{box_opt}"
        f":x=(w-tw)/2:{y_expr}{alpha_opt}"
        f":enable='between(t\\,0\\,{config.duration:.2f})'"
    )

Runner = Callable[..., Any]

#: Re-encode the video whenever we trim/scale; force a sane default output rate.
_DEFAULT_FPS = 30.0


@dataclass(frozen=True)
class RenderConfig:
    """Encoder, layout and audio-bus settings for rendering."""

    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    fps: float = _DEFAULT_FPS
    crf: int = 17
    preset: str = "medium"
    audio_bitrate: str = "192k"
    audio_channels: int = 2
    video_codec: str = "h264"
    quality_level: str = "high"
    prefer_cpu_quality: bool = False
    preserve_source_fps: bool = True
    source_is_hdr: bool = False
    thumbnail: bool = True
    thumbnail_offset: float = 1.0
    burn_captions: bool = True
    #: Pad colour for letter/pillar-boxing (``pad`` strategy).
    pad_colour: str = "black"
    punch_in: bool = False
    punch_in_config: PunchInConfig | None = None
    visual_effect: str = "none"
    timeout: float | None = None
    #: Optional CC0/self-generated music bed ("None" => no music).
    music_path: Path | None = None
    #: Optional directory of CC0/self-generated SFX samples (``<name>.wav``...).
    sfx_dir: Path | None = None
    #: ``(integrated LUFS, true peak dBTP)`` delivery target.
    loudness_target: tuple[float, float] | None = None
    #: Resolved FX scene applied on top of the base crop/scale chain.
    fx_scene: FxScene | None = None
    #: Apply local FFmpeg speech noise reduction (highpass + afftdn) before loudness norm.
    speech_cleanup: bool = False
    #: Optional logo watermark config or direct parameters.
    watermark: WatermarkConfig | None = None
    watermark_path: Path | None = None
    watermark_position: str = "top-right"
    watermark_opacity: float = 0.75
    watermark_scale: float = 0.14
    #: Platform slug ("tiktok", "instagram_post", "youtube", "twitter", etc.).
    platform: str = "tiktok"
    #: Optional brand accent hex colour (e.g. "#6366f1").
    brand_color: str | None = None
    #: Optional opening / closing branding bumper text.
    intro_text: str | None = None
    outro_text: str | None = None
    #: Optional hard ceiling for rendered clip duration (e.g. 59.2s for <1m mode).
    max_duration: float | None = None
    #: Offload video decoding to GPU (e.g. D3D11VA on Windows AMD Radeon).
    hwaccel: bool = True
    #: Cap FFmpeg CPU filter/fallback threads (None => auto safe budget).
    ffmpeg_threads: int | None = None
    #: Use SIMD-fast bicubic scale flags instead of lanczos+accurate_rnd+full_chroma_int.
    fast_scale: bool = False

    @property
    def scale_flags(self) -> str:
        return "bicubic" if self.fast_scale else "lanczos+accurate_rnd+full_chroma_int"

    def resolved_watermark(self) -> WatermarkConfig | None:
        if self.watermark is not None:
            norm_pos = str(self.watermark.position or "top-right").strip().lower().replace("_", "-")
            return WatermarkConfig(
                logo_path=self.watermark.logo_path,
                position=norm_pos,
                opacity=self.watermark.opacity,
                scale=self.watermark.scale,
            )
        if self.watermark_path is not None and Path(self.watermark_path).is_file():
            norm_pos = str(self.watermark_position or "top-right").strip().lower().replace("_", "-")
            return WatermarkConfig(
                logo_path=Path(self.watermark_path),
                position=norm_pos,
                opacity=self.watermark_opacity,
                scale=self.watermark_scale,
            )
        return None

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise RenderError("Render target dimensions must be positive.")
        if self.width % 2 or self.height % 2:
            raise RenderError("Render target dimensions must be even for yuv420p.")
        target = self.loudness_target
        if target is not None:
            if len(target) != 2:
                raise RenderError("loudness_target must be (LUFS, dBTP) pair.")
            if target[0] >= 0.0 or target[1] > 0.0:
                raise RenderError(
                    "loudness_target must be negative LUFS and non-positive dBTP."
                )

    @property
    def resolved_loudness_target(self) -> tuple[float, float]:
        """Return the effective delivery target (default -14 LUFS / -1 dBTP)."""
        return self.loudness_target or LOUDNESS_TARGET


@dataclass(frozen=True)
class ClipRenderRequest:
    """Everything needed to render one clip."""

    clip_id: str
    index: int
    source_path: Path
    in_point: float
    out_point: float
    crop_strategy: CropStrategy = CropStrategy.CENTER
    crop_box: CropBox | None = None
    crop_keyframes: list[CropKeyframe] | None = None
    punch_in_config: PunchInConfig | None = None
    caption_ass_path: Path | None = None
    output_path: Path | None = None
    thumbnail_path: Path | None = None
    has_audio: bool = True
    visual_effect: str = "none"
    #: Resolved FX scene (enables the filter_complex render path when present).
    fx_scene: FxScene | None = None
    #: FFmpeg ``select`` expression from the tightener (clip-local, E clock).
    select_expression: str | None = None
    #: Exact frame-aligned tightener keep intervals ``[(start, end), ...]``.
    keep_ranges: list[tuple[float, float]] | None = None
    #: Optional burned drawtext hook overlay config for the opening seconds.
    hook_overlay: HookOverlayConfig | None = None
    #: Framing composition mode ("single_speaker", "interview_split", "blurred_fit", "shot_mixed", "center").
    framing_mode: str = "single_speaker"
    #: Per-shot layout/crop plans inside this clip (used when shots mix crop & padded layouts).
    shot_plans: list[ShotFramingPlan] | None = None
    #: Unified manual/AI timeline effects, keyframes, profiles & beat markers.
    timeline_plan: Any | None = None
    #: Cache directory for cached procedural overlay assets.
    cache_dir: Path | None = None
    #: Stream-copy fast path when source matches target geometry/codec and zero FX/captions are active.
    lossless_stream_copy: bool = False

    @property
    def duration(self) -> float:
        return max(0.0, self.out_point - self.in_point)

    @property
    def tightened(self) -> bool:
        """Return whether a tightener trim is in force."""
        return bool(self.keep_ranges) or bool(
            self.select_expression and self.select_expression.strip() not in {"", "1"}
        )


@dataclass
class ClipRenderResult:
    """Outcome of rendering one clip."""

    clip_id: str
    output_path: Path
    duration: float
    has_audio: bool
    command: list[str] = field(default_factory=list)
    thumbnail_path: Path | None = None
    skipped: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "clip_id": self.clip_id,
            "output_path": str(self.output_path),
            "duration": self.duration,
            "has_audio": self.has_audio,
            "thumbnail_path": str(self.thumbnail_path) if self.thumbnail_path else None,
            "command": self.command,
            "skipped": self.skipped,
        }


def compute_output_paths(
    exports_dir: Path,
    project_id: str,
    index: int,
    clip_id: str,
) -> tuple[Path, Path]:
    """Return deterministic ``(video_path, thumbnail_path)`` for a clip.

    Paths live under ``<exports_dir>/<safe_project_id>/`` and include a short hash
    of the clip id so re-runs are idempotent and never collide with the source.
    """
    safe_project = sanitize_name(project_id, fallback="project")
    directory = Path(exports_dir) / safe_project
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"clip_{index + 1:02d}_{short_hash(hash_dict({'id': clip_id}), length=8)}"
    return directory / f"{stem}.mp4", directory / f"{stem}.jpg"


def _rdp_simplify_indices(points: list[tuple[float, float, float]], eps: float) -> list[int]:
    """Return sorted kept indices using Ramer-Douglas-Peucker in (x, y) space."""
    n = len(points)
    if n <= 2:
        return list(range(n))
    keep = [False] * n
    keep[0] = True
    keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i0, i1 = stack.pop()
        if i1 <= i0 + 1:
            continue
        t0, x0, y0 = points[i0]
        t1, x1, y1 = points[i1]
        dt = max(1e-6, t1 - t0)
        max_err = -1.0
        max_idx = -1
        for k in range(i0 + 1, i1):
            tk, xk, yk = points[k]
            alpha = (tk - t0) / dt
            px = x0 + alpha * (x1 - x0)
            py = y0 + alpha * (y1 - y0)
            err = max(abs(xk - px), abs(yk - py))
            if err > max_err:
                max_err = err
                max_idx = k
        if max_err > eps and max_idx >= 0:
            keep[max_idx] = True
            stack.append((i0, max_idx))
            stack.append((max_idx, i1))
    return [i for i, k in enumerate(keep) if k]


def _simplify_keyframes(keyframes: list[CropKeyframe], max_kfs: int = 140) -> list[CropKeyframe]:
    """Preserve cuts, flat holds, and trajectory corners via RDP simplification."""
    if len(keyframes) <= 2:
        return keyframes

    dedup: list[CropKeyframe] = [keyframes[0]]
    for i in range(1, len(keyframes) - 1):
        cur = keyframes[i]
        nxt = keyframes[i + 1]
        if (
            not cur.is_cut
            and not nxt.is_cut
            and cur.crop_x == dedup[-1].crop_x
            and cur.crop_y == dedup[-1].crop_y
            and cur.crop_x == nxt.crop_x
            and cur.crop_y == nxt.crop_y
        ):
            continue
        dedup.append(cur)
    dedup.append(keyframes[-1])

    if len(dedup) <= max_kfs:
        return dedup

    # Split cleanly at hard cuts so RDP never smooths across a scene cut boundary
    cut_threshold = 180
    segment_starts: list[int] = [0]
    for i in range(1, len(dedup)):
        dt = dedup[i].t - dedup[i - 1].t
        is_cut_edge = (
            getattr(dedup[i], "is_cut", False)
            or (getattr(dedup[i - 1], "is_cut", False) and dt <= 0.05)
            or (abs(dedup[i].crop_x - dedup[i - 1].crop_x) > cut_threshold and dt <= 0.35)
        )
        if is_cut_edge:
            segment_starts.append(i)
    segment_starts.append(len(dedup))

    # Run RDP inside each continuous segment, escalating epsilon only if needed to stay <= max_kfs
    kept: list[CropKeyframe] = dedup
    for eps in (3.5, 6.0, 10.0, 16.0):
        indices: set[int] = set()
        for a, b in zip(segment_starts[:-1], segment_starts[1:]):
            seg = [(dedup[k].t, float(dedup[k].crop_x), float(dedup[k].crop_y)) for k in range(a, b)]
            for rel_i in _rdp_simplify_indices(seg, eps):
                indices.add(a + rel_i)
            if a > 0:
                indices.add(a - 1)
                indices.add(a)
        cand = [dedup[i] for i in sorted(indices)]
        kept = cand
        if len(cand) <= max_kfs:
            return cand

    # Uniform safety downsample preserving cuts if still > max_kfs on extremely long clips
    must = {0, len(kept) - 1}
    for i in range(1, len(kept)):
        if getattr(kept[i], "is_cut", False):
            must.add(i - 1)
            must.add(i)
    if len(must) >= max_kfs:
        s_must = sorted(must)
        step = len(s_must) / (max_kfs - 1)
        idx_list = [s_must[int(round(j * step))] for j in range(max_kfs - 1)] + [s_must[-1]]
        return [kept[i] for i in sorted(set(idx_list))]
    avail = [i for i in range(len(kept)) if i not in must]
    quota = max_kfs - len(must)
    if avail and quota > 0:
        step = len(avail) / quota
        for j in range(quota):
            must.add(avail[min(int(round(j * step)), len(avail) - 1)])
    return [kept[i] for i in sorted(must)]


def _balanced_if_tree(branches: list[tuple[float | None, str]]) -> str:
    """Arrange monotonic time branches into a balanced O(log N) FFmpeg ``if`` tree.

    FFmpeg's expression evaluator rejects right-nested chains deeper than ~95 levels;
    a balanced tree keeps nesting <= ~9 levels even for 200+ keyframes while remaining
    semantically identical to sequential ``if(lte(t, t_i), ...)`` evaluation.
    """
    if len(branches) == 1:
        return branches[0][1]
    mid = len(branches) // 2
    t_split = branches[mid - 1][0]
    if t_split is None:  # pragma: no cover - invariant: only tail element has None
        return branches[mid][1]
    left = _balanced_if_tree(branches[:mid])
    right = _balanced_if_tree(branches[mid:])
    if left == right:
        return left
    return f"if(lte(t\\,{t_split:.3f})\\,{left}\\,{right})"


def _build_piecewise_expr(
    kfs: list[CropKeyframe],
    attr: str,
    *,
    cut_threshold: int = 180,
) -> str:
    dense_mode = len(kfs) >= 3
    v_first = int(getattr(kfs[0], attr))
    branches: list[tuple[float | None, str]] = [(round(kfs[0].t, 3), str(v_first))]
    for i in range(len(kfs) - 1):
        t0 = kfs[i].t
        t1 = kfs[i + 1].t
        v0 = int(getattr(kfs[i], attr))
        v1 = int(getattr(kfs[i + 1], attr))
        dt = t1 - t0
        is_cut = (
            getattr(kfs[i + 1], "is_cut", False)
            or (getattr(kfs[i], "is_cut", False) and dt <= 0.05)
            or (abs(v1 - v0) > cut_threshold and dt <= 0.35)
        )

        if dt <= 0 or v0 == v1:
            segment_expr = str(v0)
        elif is_cut:
            segment_expr = str(v0)
        else:
            # Continuous glide over intervals up to 1.50s for RDP-simplified trajectories;
            # smooth 0.55s glide on dense gaps or 0.20s responsive glide for sparse 2-keyframe pairs.
            pan_dur = dt if (dense_mode and dt <= 1.50) else (min(dt, 0.55) if dense_mode else min(dt, 0.20))
            dv = v1 - v0
            if pan_dur < dt - 0.05:
                t_end = t0 + pan_dur
                segment_expr = f"if(lte(t\\,{t_end:.3f})\\,{v0}+({dv}*(t-{t0:.3f})/{pan_dur:.3f})\\,{v1})"
            else:
                segment_expr = f"{v0}+({dv}*(t-{t0:.3f})/{dt:.3f})"

        t1_r = round(t1, 3)
        prev_t = branches[-1][0]
        if prev_t is None or t1_r > prev_t:
            branches.append((t1_r, segment_expr))

    branches.append((None, str(int(getattr(kfs[-1], attr)))))
    return _balanced_if_tree(branches)


def build_dynamic_crop_filter(
    keyframes: list[CropKeyframe],
    crop_width: int,
    crop_height: int,
    target_width: int,
    target_height: int,
    max_keyframes: int = 140,
    scale_flags: str = "lanczos+accurate_rnd+full_chroma_int",
) -> str:
    """Build a fast, accurate time-varying FFmpeg crop expression from face-tracking keyframes.

    Between keyframes:
    * Shot cuts / speaker switches jump instantly to the new face without slow sliding.
    * Subject movement transitions rapidly (<= 0.20s pan) to center the face immediately.
    * Steady frames hold focal position with zero jitter.
    """
    if not keyframes or len(keyframes) < 2:
        x = keyframes[0].crop_x if keyframes else (crop_width // 2)
        y = keyframes[0].crop_y if keyframes else 0
        return (
            f"crop={crop_width}:{crop_height}:{x}:{y},"
            f"scale={target_width}:{target_height}:flags={scale_flags},setsar=1"
        )

    kfs = sorted(keyframes, key=lambda k: k.t)
    kfs = _simplify_keyframes(kfs, max_kfs=max_keyframes)

    full_x = _build_piecewise_expr(kfs, "crop_x")
    safe_x = f"min(in_w-out_w\\,max(0\\,{full_x}))"

    # Keep literal ':0' when all keyframes share crop_y==0 (e.g. 16:9->9:16),
    # and dynamically interpolate y when cropping 16:9->16:9 or portrait->16:9.
    if any(kf.crop_y != 0 for kf in kfs):
        full_y = _build_piecewise_expr(kfs, "crop_y")
        y_arg = f"'min(in_h-out_h\\,max(0\\,{full_y}))'"
    else:
        y_arg = "0"

    return (
        f"crop={crop_width}:{crop_height}:'{safe_x}':{y_arg},"
        f"scale={target_width}:{target_height}:flags={scale_flags},setsar=1"
    )


def _post_framing_filters(
    config: RenderConfig,
    *,
    punch_in_config: PunchInConfig | None = None,
    visual_effect: str | None = None,
) -> list[str]:
    """Return shared punch-in zoom and visual colour-grade filter fragments."""
    frags: list[str] = []
    if punch_in_config is not None or config.punch_in:
        p_cfg = punch_in_config or config.punch_in_config or PunchInConfig()
        frags.append(build_punch_in_crop_filter(p_cfg, config.width, config.height))
    eff = visual_effect or config.visual_effect or "none"
    if eff in VISUAL_EFFECTS and VISUAL_EFFECTS[eff]:
        frags.append(VISUAL_EFFECTS[eff])
    return frags


def build_video_filter(
    config: RenderConfig,
    strategy: CropStrategy,
    *,
    crop_box: CropBox | None = None,
    crop_keyframes: list[CropKeyframe] | None = None,
    caption_path: Path | None = None,
    punch_in_config: PunchInConfig | None = None,
    visual_effect: str | None = None,
    hook_overlay: HookOverlayConfig | None = None,
) -> str:
    """Build the ``-vf`` filter chain (scale/crop-or-pad [+ punch-in zoom] [+ visual effect] [+ hook overlay] [+ caption burn])."""
    width = config.width
    height = config.height
    sflags = config.scale_flags
    if strategy == CropStrategy.PAD:
        base = (
            "setpts=PTS-STARTPTS,"
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags={sflags},"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={config.pad_colour},"
            "setsar=1"
        )
    elif (
        strategy == CropStrategy.SMART_FACE
        and crop_keyframes is not None
        and len(crop_keyframes) > 1
        and crop_box is not None
    ):
        # Dynamic face-tracking: normalize PTS then apply time-varying crop expression
        base = "setpts=PTS-STARTPTS," + build_dynamic_crop_filter(
            keyframes=crop_keyframes,
            crop_width=crop_box.width,
            crop_height=crop_box.height,
            target_width=width,
            target_height=height,
            scale_flags=sflags,
        )
    elif crop_box is not None and (
        strategy in (CropStrategy.SMART_FACE, CropStrategy.CENTER)
        or crop_box.x > 0
        or crop_box.y > 0
    ):
        base = (
            "setpts=PTS-STARTPTS,"
            f"crop={crop_box.width}:{crop_box.height}:{crop_box.x}:{crop_box.y},"
            f"scale={width}:{height}:flags={sflags},"
            "setsar=1"
        )
    else:
        base = (
            "setpts=PTS-STARTPTS,"
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags={sflags},"
            f"crop={width}:{height},"
            "setsar=1"
        )

    # HDR-to-SDR perceptual tone-mapping when source uses PQ/HLG/BT.2020
    if getattr(config, "source_is_hdr", False):
        base = (
            "zscale=t=linear:npl=100,format=gbrpf32le,"
            "zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p,"
            + base
        )

    for frag in _post_framing_filters(
        config, punch_in_config=punch_in_config, visual_effect=visual_effect
    ):
        base = f"{base},{frag}"

    # Hook text overlay (burned before captions so captions appear on top)
    if hook_overlay is not None:
        hook_filter = build_hook_overlay_filter(hook_overlay, config.width)
        if hook_filter:
            base = f"{base},{hook_filter}"

    if caption_path is not None:
        escaped = escape_ffmpeg_filter_path(caption_path)
        base = f"{base},ass={escaped}"
    return base


def _build_command(
    request: ClipRenderRequest,
    config: RenderConfig,
    *,
    output_path: Path,
    ffmpeg_path: str,
) -> list[str]:
    """Assemble the full ``ffmpeg`` argument list for a clip.

    Two paths exist:

    * **legacy** (``request.fx_scene is None``): the single ``-vf`` chain, exactly
      as before Phase 3;
    * **FX** (``request.fx_scene`` set, or a tightener ``select`` expression):
      one ``-filter_complex`` graph from
      :func:`viralcut.editing.fx_render.build_ffmpeg_complex` covering spatial
      effects, time-warp, captions (F clock), music/SFX/bleep mixing and
      loudness normalisation.

    Both paths keep ``-ss``/``-t`` so the source is never read past the clip.
    """
    caption = (
        request.caption_ass_path
        if (config.burn_captions and request.caption_ass_path is not None)
        else None
    )

    if request.out_point <= request.in_point:  # pragma: no cover - defensive
        raise RenderError(f"Clip {request.clip_id!r} has a non-positive duration.")

    scene = request.fx_scene
    wm = config.resolved_watermark()
    has_mixed_shots = bool(
        request.shot_plans
        and len(request.shot_plans) >= 2
        and any(s.layout == "padded" for s in request.shot_plans)
        and any(s.layout == "crop" for s in request.shot_plans)
    )
    needs_complex = (
        scene is not None
        or request.timeline_plan is not None
        or request.tightened
        or wm is not None
        or request.framing_mode in ("blurred_fit", "interview_split", "shot_mixed")
        or has_mixed_shots
        or config.speech_cleanup
    )
    if (
        request.lossless_stream_copy
        and not needs_complex
        and caption is None
        and request.hook_overlay is None
        and not config.punch_in
        and request.punch_in_config is None
        and (request.visual_effect in (None, "none"))
        and (config.visual_effect in (None, "none"))
    ):
        copy_dur = (
            min(request.duration, float(config.max_duration))
            if config.max_duration is not None
            else request.duration
        )
        return [
            ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{request.in_point:.3f}",
            "-t",
            f"{copy_dur:.3f}",
            "-i",
            str(request.source_path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "copy",
            "-c:a",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(output_path),
        ]

    if not needs_complex:
        video_filter = build_video_filter(
            config,
            request.crop_strategy,
            crop_box=request.crop_box,
            crop_keyframes=request.crop_keyframes,
            caption_path=caption,
            punch_in_config=request.punch_in_config,
            visual_effect=request.visual_effect,
            hook_overlay=request.hook_overlay,
        )
        simple_dur = (
            min(request.duration, float(config.max_duration))
            if config.max_duration is not None
            else request.duration
        )
        encoder = detect_hw_encoder(getattr(config, "video_codec", "h264"))
        use_gpu_enc = (
            encoder in ("h264_amf", "hevc_amf", "h264_nvenc", "hevc_nvenc", "h264_qsv")
            and not bool(getattr(config, "prefer_cpu_quality", False))
        )
        use_gpu_dec = bool(getattr(config, "hwaccel", True)) and not getattr(config, "source_is_hdr", False)
        hw_dec_args = get_hw_decoder_args(enabled=use_gpu_dec)
        thread_cap = (
            get_ffmpeg_gpu_filter_threads(config.ffmpeg_threads)
            if (use_gpu_enc and hw_dec_args)
            else get_ffmpeg_thread_cap(config.ffmpeg_threads)
        )

        # Offload heavy target scaling onto D3D11 GPU when no CPU post-filters follow scaling
        hw_scale_init: list[str] = []
        drop_pix_fmt = False
        can_d3d11_scale = (
            use_gpu_enc
            and encoder == "h264_amf"
            and use_gpu_dec
            and detect_hw_decoder() == "d3d11va"
            and caption is None
            and request.hook_overlay is None
            and not config.punch_in
            and request.punch_in_config is None
            and (request.visual_effect in (None, "none"))
            and (config.visual_effect in (None, "none"))
            and request.crop_strategy in (CropStrategy.CENTER, CropStrategy.SMART_FACE)
        )
        scale_marker = f",scale={config.width}:{config.height}:"
        if can_d3d11_scale and scale_marker in video_filter and video_filter.endswith(",setsar=1"):
            prefix_filter = video_filter[: video_filter.index(scale_marker)]
            if "force_original_aspect_ratio" not in video_filter[video_filter.index(scale_marker) :]:
                video_filter = (
                    f"{prefix_filter},setsar=1,hwupload,"
                    f"scale_d3d11=width={config.width}:height={config.height}:format=nv12"
                )
                hw_scale_init = ["-init_hw_device", "d3d11va=hw", "-filter_hw_device", "hw"]
                drop_pix_fmt = True

        encode_args = _encode_args(config, with_audio=request.has_audio)
        if drop_pix_fmt:
            encode_args = [
                arg
                for i, arg in enumerate(encode_args)
                if arg != "-pix_fmt" and (i == 0 or encode_args[i - 1] != "-pix_fmt")
            ]

        args: list[str] = [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            str(thread_cap),
            "-filter_threads",
            str(thread_cap),
            *hw_scale_init,
            *hw_dec_args,
            # Accurate seek: -ss before -i is fast and decodes precisely.
            "-ss",
            f"{request.in_point:.3f}",
            "-accurate_seek",
            "-i",
            str(request.source_path),
            "-t",
            f"{simple_dur:.3f}",
            "-map",
            "0:v:0",
            # Optional audio map so no-audio inputs render cleanly.
            "-map",
            "0:a:0?",
            "-vf",
            video_filter,
            *encode_args,
            "-f",
            "mp4",
            str(output_path),
        ]
        return [ffmpeg_path, *args]

    return _build_fx_command(
        request,
        config,
        scene=scene,
        caption_path=caption,
        output_path=output_path,
        ffmpeg_path=ffmpeg_path,
    )


def _encode_args(
    config: RenderConfig,
    *,
    with_audio: bool,
    use_simple_af: bool = True,
) -> list[str]:
    """Return the shared encoder arguments for both render paths.

    Automatically uses GPU-accelerated encoding (NVENC/QSV/AMF) when available,
    falling back to libx264 on CPU. Audio is normalized to -14 LUFS for
    consistent loudness across clips.

    When ``use_simple_af`` is ``False`` the ``-af loudnorm`` simple filter is
    omitted — this is required when the audio stream is already produced by a
    ``-filter_complex`` graph (FFmpeg forbids mixing simple and complex filters
    on the same stream).
    """
    encoder = detect_hw_encoder(getattr(config, "video_codec", "h264"))
    args: list[str] = []
    if config.fps and config.fps > 0 and not getattr(config, "preserve_source_fps", False):
        args += ["-r", f"{config.fps:g}"]
    args += get_hw_encoder_args(
        encoder,
        config.crf,
        config.preset,
        video_codec=getattr(config, "video_codec", "h264"),
        prefer_cpu_quality=bool(getattr(config, "prefer_cpu_quality", False)),
    )
    args += [
        "-colorspace", "bt709",
        "-color_trc", "bt709",
        "-color_primaries", "bt709",
        "-color_range", "tv",
        "-metadata:s:v:0", "rotate=0",
    ]
    if with_audio:
        args += [
            "-c:a",
            "aac",
            "-b:a",
            config.audio_bitrate,
            "-ac",
            str(config.audio_channels),
        ]
        # Loudness normalization via simple -af only when NOT using
        # filter_complex (the FX path already includes loudnorm).
        if use_simple_af:
            if config.speech_cleanup:
                args += ["-af", "asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo,aresample=48000,dcshift=0.0001,highpass=f=80,afftdn=nf=-25,loudnorm=I=-14:LRA=11:TP=-1.5"]
            else:
                args += ["-af", "asetpts=PTS-STARTPTS,aformat=channel_layouts=stereo,aresample=48000,dcshift=0.0001,highpass=f=5,loudnorm=I=-14:LRA=11:TP=-1.5"]
    else:
        args.append("-an")
    args += ["-movflags", "+faststart", "-shortest"]
    return args


def _build_fx_command(
    request: ClipRenderRequest,
    config: RenderConfig,
    *,
    scene: FxScene | None,
    caption_path: Path | None,
    output_path: Path,
    ffmpeg_path: str,
) -> list[str]:
    """Build the ``-filter_complex`` command used by the Phase 3 FX / Watermark / Split path."""
    base_scene = scene or FxScene(
        scene_id=f"{request.clip_id}.fx",
        width=config.width,
        height=config.height,
        duration_e=request.duration,
        duration_f=request.duration,
    )
    resolved_scene = base_scene.model_copy(
        update={"width": config.width, "height": config.height}
    )
    # Do not apply punch_in/visual_effect inside base_filter because post_filters
    # already appends _post_framing_filters once in build_ffmpeg_complex.
    base_filter = build_video_filter(
        config,
        request.crop_strategy,
        crop_box=request.crop_box,
        crop_keyframes=request.crop_keyframes,
        caption_path=None,
        punch_in_config=None,
        visual_effect=None,
        hook_overlay=None,
    )
    hook_filter = (
        build_hook_overlay_filter(request.hook_overlay, config.width)
        if request.hook_overlay is not None
        else ""
    )
    post_filters = _post_framing_filters(
        config, punch_in_config=request.punch_in_config, visual_effect=request.visual_effect
    )
    wm = config.resolved_watermark()
    graph = build_ffmpeg_complex(
        resolved_scene,
        has_audio=request.has_audio,
        base_video_filter=base_filter,
        post_video_filters=post_filters,
        caption_path=caption_path,
        music_path=config.music_path,
        sfx_dir=config.sfx_dir,
        loudness_target=config.resolved_loudness_target,
        select_expression=request.select_expression,
        keep_ranges=request.keep_ranges,
        target_fps=config.fps,
        speech_cleanup=config.speech_cleanup,
        watermark_path=wm.logo_path if wm else None,
        watermark_position=wm.position if wm else "top-right",
        watermark_opacity=wm.opacity if wm else 0.75,
        watermark_scale=wm.scale if wm else 0.14,
        hook_overlay_filter=hook_filter or None,
        framing_mode=request.framing_mode,
        shot_plans=request.shot_plans,
        timeline_plan=request.timeline_plan,
        cache_dir=request.cache_dir,
    )

    has_warp = bool(graph.has_warp) or (resolved_scene.warp is not None and not resolved_scene.warp.is_identity())
    has_tighten = bool(request.keep_ranges or (request.select_expression and request.select_expression.strip() not in {"", "1"}))
    eff_f_dur = graph.duration_f if graph.duration_f > 0 else resolved_scene.duration_f
    if has_warp:
        # Warped scenes (slow-mo/freezes/ramps/boomerang) can exceed request.duration; cap cleanly above effective F duration
        freeze_pad = 0.06 * len(getattr(resolved_scene.warp, "freezes", []) or ())
        out_cap = max(request.duration, eff_f_dur) + freeze_pad + 0.35
    elif has_tighten:
        # Tightener concat already ends at kept sum; cap cleanly above trimmed duration
        out_cap = max(0.25, eff_f_dur + 0.10)
    else:
        # Unwarped/untightened complex renders end at exact clip duration
        out_cap = request.duration
    if config.max_duration is not None:
        out_cap = min(out_cap, float(config.max_duration))

    encoder = detect_hw_encoder(getattr(config, "video_codec", "h264"))
    use_gpu_enc = (
        encoder in ("h264_amf", "hevc_amf", "h264_nvenc", "hevc_nvenc", "h264_qsv")
        and not bool(getattr(config, "prefer_cpu_quality", False))
    )
    hw_dec_args = get_hw_decoder_args(
        enabled=bool(getattr(config, "hwaccel", True)) and not getattr(config, "source_is_hdr", False)
    )
    thread_cap = (
        get_ffmpeg_gpu_filter_threads(config.ffmpeg_threads)
        if (use_gpu_enc and hw_dec_args)
        else get_ffmpeg_thread_cap(config.ffmpeg_threads)
    )
    args: list[str] = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        str(thread_cap),
        "-filter_threads",
        str(thread_cap),
        "-filter_complex_threads",
        str(thread_cap),
        *hw_dec_args,
        "-ss",
        f"{request.in_point:.3f}",
        "-accurate_seek",
        "-t",
        f"{request.duration:.3f}",
        "-i",
        str(request.source_path),
        *graph.extra_inputs,
        "-filter_complex",
        graph.filter_complex,
        "-map",
        f"[{graph.video_label}]",
    ]
    if graph.audio_label is not None:
        args += ["-map", f"[{graph.audio_label}]"]
    if abs(out_cap - request.duration) >= 0.002:
        args += ["-t", f"{out_cap:.3f}"]
    args += _encode_args(
        config,
        with_audio=graph.audio_label is not None,
        # The complex filtergraph already includes loudnorm; adding a
        # simple -af would conflict ("cannot mix simple and complex").
        use_simple_af=False,
    )
    args += ["-f", "mp4", str(output_path)]
    return [ffmpeg_path, *args]


def render_clip(
    request: ClipRenderRequest,
    *,
    config: RenderConfig | None = None,
    run: Runner | None = None,
) -> ClipRenderResult:
    """Render a single clip to ``request.output_path`` atomically.

    Renders to a ``*.part`` sibling and renames into place on success so a
    truncated file can never appear in the final location. Raises
    :class:`RenderError` (with the ffmpeg stderr tail attached) on failure.
    """
    resolved = config or RenderConfig()
    if request.output_path is None:
        raise RenderError(f"Clip {request.clip_id!r} has no output path set.")
    runner = run or run_ffmpeg
    ffmpeg_path = _resolve_ffmpeg_path()

    output_path = Path(request.output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = output_path.with_name(f"{output_path.stem}.part{output_path.suffix}")

    command = _build_command(
        request, resolved, output_path=part_path, ffmpeg_path=ffmpeg_path
    )
    _logger.info(
        "Render: clip %s [%.2f-%.2f] (%s) -> %s",
        request.clip_id,
        request.in_point,
        request.out_point,
        request.crop_strategy.value,
        output_path.name,
    )

    try:
        with low_priority_worker_context(low_priority=True):
            runner(command[1:], timeout=resolved.timeout)
    except Exception as exc:  # surface a clean domain error or retry on CPU fallback
        if part_path.exists():
            part_path.unlink(missing_ok=True)
        # If GPU decode/encode failed on an unusual stream, fall back cleanly to capped CPU render
        if resolved.hwaccel or not resolved.prefer_cpu_quality:
            _logger.warning(
                "GPU-assisted render failed for clip %s (%s); retrying with CPU-capped fallback",
                request.clip_id,
                exc,
            )
            cpu_cfg = replace(resolved, hwaccel=False, prefer_cpu_quality=True)
            cpu_cmd = _build_command(
                request, cpu_cfg, output_path=part_path, ffmpeg_path=ffmpeg_path
            )
            try:
                with low_priority_worker_context(low_priority=True):
                    runner(cpu_cmd[1:], timeout=cpu_cfg.timeout)
                command = cpu_cmd
            except Exception as cpu_exc:
                if part_path.exists():
                    part_path.unlink(missing_ok=True)
                stderr = getattr(cpu_exc, "stderr", None)
                message = f"Failed to render clip {request.clip_id!r}: {cpu_exc}"
                if stderr:
                    message = f"{message}\nffmpeg stderr tail:\n{stderr}"
                raise RenderError(message) from cpu_exc
        else:
            stderr = getattr(exc, "stderr", None)
            message = f"Failed to render clip {request.clip_id!r}: {exc}"
            if stderr:
                message = f"{message}\nffmpeg stderr tail:\n{stderr}"
            raise RenderError(message) from exc

    if not part_path.is_file() or part_path.stat().st_size == 0:
        part_path.unlink(missing_ok=True)
        raise RenderError(f"Clip {request.clip_id!r} produced no output file.")

    # Atomic move into the final location (same directory => same volume).
    os.replace(part_path, output_path)

    thumbnail_path: Path | None = None
    if resolved.thumbnail and request.thumbnail_path is not None:
        thumbnail_path = extract_thumbnail(
            output_path, Path(request.thumbnail_path), resolved, run=runner
        )

    effective_dur = request.duration
    if request.fx_scene is not None and (
        request.keep_ranges
        or (request.fx_scene.warp is not None and not request.fx_scene.warp.is_identity())
    ):
        effective_dur = float(request.fx_scene.duration_f)

    _logger.info("Render: clip %s done -> %s", request.clip_id, output_path)
    return ClipRenderResult(
        clip_id=request.clip_id,
        output_path=output_path,
        duration=effective_dur,
        has_audio=request.has_audio,
        command=command,
        thumbnail_path=thumbnail_path,
    )


def extract_thumbnail(
    clip_path: Path,
    thumbnail_path: Path,
    config: RenderConfig,
    *,
    run: Runner | None = None,
) -> Path:
    """Extract a representative frame from the rendered clip as a JPG.

    Uses ``thumbnail_offset`` seconds into the clip (default ~1s, or the frame at
    0 for very short clips). Failures to produce a thumbnail are non-fatal: the
    clip render itself still succeeds and the caller records the path only when
    the file exists.
    """
    runner = run or run_ffmpeg
    thumbnail_path = Path(thumbnail_path)
    thumbnail_path.parent.mkdir(parents=True, exist_ok=True)

    # Seek to the representative-frame offset (clamped to non-negative).
    offset = max(0.0, config.thumbnail_offset)

    args = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{offset:.3f}",
        "-i",
        str(clip_path),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(thumbnail_path),
    ]
    try:
        runner(args, timeout=config.timeout)
    except Exception as exc:
        if offset > 0:
            # Fall back to frame at 0.0 for short clips (< 1s)
            fallback_args = [
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                "0.000",
                "-i",
                str(clip_path),
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(thumbnail_path),
            ]
            try:
                runner(fallback_args, timeout=config.timeout)
            except Exception as exc2:
                _logger.warning("Thumbnail extraction failed for %s: %s", clip_path.name, exc2)
        else:
            _logger.warning("Thumbnail extraction failed for %s: %s", clip_path.name, exc)
    return thumbnail_path


def _resolve_ffmpeg_path() -> str:
    """Return the absolute path of the resolved ffmpeg binary."""
    from viralcut.core.ffmpeg import resolve_ffmpeg

    return str(resolve_ffmpeg().path)
