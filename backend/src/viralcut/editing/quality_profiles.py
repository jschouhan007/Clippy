"""Quality-preserving export profiles, anti-upscale geometry, FPS & codec settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

QualityLevel = Literal["standard", "high", "maximum"]
ResolutionProfile = Literal["auto_source", "source", "720p", "1080p", "1440p", "4k"]
VideoCodecChoice = Literal["h264", "h265"]

__all__ = [
    "QUALITY_TIERS",
    "QualityLevel",
    "QualityTierSpec",
    "ResolutionProfile",
    "VideoCodecChoice",
    "resolve_export_dimensions",
    "resolve_quality_tier",
    "resolve_target_fps",
]


@dataclass(frozen=True)
class QualityTierSpec:
    """Explicit speed/size/quality encoder configuration."""

    id: QualityLevel
    label: str
    description: str
    crf_h264: int
    crf_h265: int
    cpu_preset: str
    audio_bitrate: str
    prefer_cpu_quality: bool = False


QUALITY_TIERS: dict[QualityLevel, QualityTierSpec] = {
    "standard": QualityTierSpec(
        id="standard",
        label="Standard",
        description="Fast encoding with clean visual fidelity and smaller files.",
        crf_h264=20,
        crf_h265=24,
        cpu_preset="medium",
        audio_bitrate="192k",
        prefer_cpu_quality=False,
    ),
    "high": QualityTierSpec(
        id="high",
        label="High Quality (Recommended)",
        description="Sharp edges, preserved skin texture, high-bitrate 256k audio.",
        crf_h264=17,
        crf_h265=21,
        cpu_preset="slow",
        audio_bitrate="256k",
        prefer_cpu_quality=False,
    ),
    "maximum": QualityTierSpec(
        id="maximum",
        label="Maximum Quality",
        description="Visually near-lossless CRF 15 master export with 320k audio (larger file & slower render).",
        crf_h264=15,
        crf_h265=18,
        cpu_preset="slow",
        audio_bitrate="320k",
        prefer_cpu_quality=True,
    ),
}

_PLATFORM_ASPECT: dict[str, tuple[int, int, str]] = {
    "tiktok": (9, 16, "9:16"),
    "youtube_shorts": (9, 16, "9:16"),
    "instagram_reels": (9, 16, "9:16"),
    "instagram_story": (9, 16, "9:16"),
    "instagram_post": (1, 1, "1:1"),
    "linkedin": (1, 1, "1:1"),
    "square": (1, 1, "1:1"),
    "twitter": (16, 9, "16:9"),
    "youtube": (16, 9, "16:9"),
    "landscape": (16, 9, "16:9"),
}

_RESOLUTION_SHORT_EDGE: dict[str, int] = {
    "720p": 720,
    "1080p": 1080,
    "1440p": 1440,
    "4k": 2160,
}


def resolve_quality_tier(
    quality_level: str | None,
    *,
    video_codec: str = "h264",
) -> QualityTierSpec:
    """Return a validated :class:`QualityTierSpec` defaulting to ``high``."""
    from dataclasses import replace
    from viralcut.core.config import get_settings

    key = (quality_level or "high").strip().lower()
    if key not in QUALITY_TIERS:
        key = "high"
    spec = QUALITY_TIERS[key]  # type: ignore[index]
    if getattr(get_settings(), "fast_cpu_encode", False):
        fast_preset = "fast" if key == "maximum" else "veryfast"
        return replace(spec, cpu_preset=fast_preset)
    return spec


def _even(n: int) -> int:
    v = max(2, int(round(n)))
    return v - (v % 2)


def resolve_export_dimensions(
    platform: str | None,
    *,
    source_width: int | None = None,
    source_height: int | None = None,
    resolution_profile: str | None = "auto_source",
    rotation: int = 0,
    allow_upscale: bool = False,
) -> tuple[int, int, str]:
    """Compute crisp, non-distorted target ``(width, height, aspect_ratio)`` preserving source pixels.

    Rules:
    * Accounts for container ``rotation`` (90/270 swaps display width & height).
    * For ``auto_source`` / ``source``, avoids forcing low-res sources into blurry upscales
      and avoids dropping 1440p/4K native portrait/high-res frames down to 720p.
    * Never stretches aspect ratio; output is always even-dimensioned for YUV 4:2:0.
    """
    aw, ah, ar_label = _PLATFORM_ASPECT.get((platform or "tiktok").lower(), (9, 16, "9:16"))
    prof = (resolution_profile or "auto_source").strip().lower()

    disp_w = int(source_width or 0)
    disp_h = int(source_height or 0)
    if rotation in (90, 270) and disp_w > 0 and disp_h > 0:
        disp_w, disp_h = disp_h, disp_w

    # Fallback when source dimensions are unknown
    if disp_w <= 0 or disp_h <= 0:
        short = _RESOLUTION_SHORT_EDGE.get(prof, 1080)
        if aw < ah:
            return _even(short), _even(int(round(short * ah / aw))), ar_label
        if aw > ah:
            return _even(int(round(short * aw / ah))), _even(short), ar_label
        return _even(short), _even(short), ar_label

    # Native crop pixel budget available before scaling
    src_ar = disp_w / float(disp_h)
    target_ar = aw / float(ah)
    if src_ar >= target_ar:
        # Source is wider than or matches target (e.g. 16:9 -> 9:16 crop uses full disp_h)
        native_crop_h = disp_h
        native_crop_w = int(round(disp_h * target_ar))
    else:
        native_crop_w = disp_w
        native_crop_h = int(round(disp_w / target_ar))

    native_short = min(native_crop_w, native_crop_h)

    if prof == "source":
        # Preserve native pixels closely (snapped cleanly to even bounds, min 480 short edge)
        if aw < ah:
            out_w = _even(max(480, min(2160, native_crop_w if disp_w < disp_h else disp_h * aw // ah)))
            # Use source height directly if portrait or high-res landscape crop allows it
            if disp_w <= disp_h:
                out_w = _even(max(480, min(2160, disp_w)))
            else:
                # For landscape 4K -> 9:16, native crop height is 2160 -> keep crisp 1080 or 1440/2160
                out_w = _even(max(480, min(2160, max(native_crop_w, min(1080, disp_h)))))
                if native_crop_w <= 480 and disp_h >= 720:
                    out_w = _even(min(720, native_crop_w))
            out_h = _even(int(round(out_w * ah / aw)))
            return out_w, out_h, ar_label
        elif aw > ah:
            out_h = _even(max(480, min(2160, disp_h)))
            out_w = _even(int(round(out_h * aw / ah)))
            return out_w, out_h, ar_label
        else:
            side = _even(max(480, min(2160, min(disp_w, disp_h))))
            return side, side, ar_label

    if prof == "auto_source":
        # Smart default:
        # - Portrait/Square native: preserve native tier (720p stays 720p, 1080p stays 1080p, 1440p stays 1440p)
        # - Landscape 1080p/4K -> 9:16: standard sharp 1080x1920 (or 1440x2560 for 4K sources!)
        # - Landscape 720p (disp_h <= 720) -> 720x1280 (avoids 2.7x upscaling blur to 1080p!)
        # - Low-res <= 480p -> 480 short edge (no artificial 4x upscaling blur)
        if aw < ah:
            if disp_w <= disp_h:
                short = disp_w
            else:
                if disp_h >= 2000:
                    short = 1440
                elif disp_h >= 900:
                    short = 1080
                elif disp_h >= 640:
                    short = 720
                else:
                    short = max(480, disp_h)
            out_w = _even(short)
            out_h = _even(int(round(out_w * ah / aw)))
            return out_w, out_h, ar_label
        elif aw > ah:
            short = 2160 if disp_h >= 2000 else (1440 if disp_h >= 1350 else (1080 if disp_h >= 960 else (720 if disp_h >= 640 else max(480, disp_h))))
            out_h = _even(short)
            out_w = _even(int(round(out_h * aw / ah)))
            return out_w, out_h, ar_label
        else:
            side = _even(max(480, min(2160, min(disp_w, disp_h))))
            return side, side, ar_label

    # Explicit target tier requested ("720p", "1080p", "1440p", "4k")
    requested_short = _RESOLUTION_SHORT_EDGE.get(prof, 1080)
    # Guard against excessive blurry upscaling (> 1.5x native source height) unless allow_upscale
    max_source_h_bound = disp_w if (aw < ah and disp_w <= disp_h) else min(disp_w, disp_h)
    if not allow_upscale and requested_short > 1080 and native_short < int(requested_short * 0.65):
        requested_short = max(720, min(requested_short, _even(int(round(max_source_h_bound)))))
    if not allow_upscale and requested_short >= 1080 and min(disp_w, disp_h) <= 720:
        requested_short = 720

    if aw < ah:
        return _even(requested_short), _even(int(round(requested_short * ah / aw))), ar_label
    if aw > ah:
        return _even(int(round(requested_short * aw / ah))), _even(requested_short), ar_label
    return _even(requested_short), _even(requested_short), ar_label


def resolve_target_fps(
    source_fps: float | None,
    *,
    fps_mode: str | None = "source",
    is_vfr: bool = False,
) -> tuple[float | None, bool]:
    """Return ``(target_fps, force_cfr)`` preserving native frame rate by default.

    Returns ``(None, False)`` when passthrough VFR/source timing should be kept, or a
    validated numeric FPS when CFR conversion or an explicit FPS target is requested.
    """
    mode = (fps_mode or "source").strip().lower()
    if mode != "source":
        try:
            explicit = float(mode)
            if 12.0 <= explicit <= 120.0:
                return round(explicit, 3), True
        except ValueError:
            pass

    if source_fps and 10.0 <= float(source_fps) <= 120.0:
        clean = round(float(source_fps), 3)
        # Snap near standard broadcast fractions (23.976, 29.97, 59.94) cleanly without overriding 24/30/60
        for std in (23.976, 24.0, 25.0, 29.97, 30.0, 50.0, 59.94, 60.0):
            if abs(clean - std) < 0.008:
                clean = std
                break
        return clean, is_vfr

    return 30.0, is_vfr
