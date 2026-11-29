"""Reusable style presets for consistent clip rendering.

Presets bundle caption style, visual effect, platform target, FX style,
and branding options into a single named configuration. Six builtin presets
are provided; users can create custom presets saved to the app data directory.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from viralcut.core.logging import get_logger

_logger = get_logger("editing.presets")

__all__ = [
    "BUILTIN_PRESETS",
    "StylePreset",
    "delete_user_preset",
    "get_all_presets",
    "load_user_presets",
    "save_user_preset",
]


@dataclass
class StylePreset:
    """A named bundle of rendering settings for consistent clip output."""

    id: str
    name: str
    caption_style: str = "default"
    visual_effect: str = "none"
    platform: str = "tiktok"
    fx_style: str = "clean"
    burn_captions: bool = True
    punch_in: bool = False
    tighten_silence: bool = False
    pad_colour: str = "black"
    music_path: str | None = None
    watermark_path: str | None = None
    watermark_position: str = "top-right"
    watermark_opacity: float = 0.7
    watermark_scale: float = 0.12
    caption_font_size: int | None = None
    builtin: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StylePreset:
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


BUILTIN_PRESETS: dict[str, StylePreset] = {
    "default": StylePreset(
        id="default",
        name="Default",
        builtin=True,
    ),
    "hormozi": StylePreset(
        id="hormozi",
        name="Hormozi Style",
        caption_style="hormozi",
        visual_effect="cinematic",
        fx_style="punchy",
        burn_captions=True,
        builtin=True,
    ),
    "mrbeast": StylePreset(
        id="mrbeast",
        name="MrBeast Style",
        caption_style="mrbeast",
        visual_effect="vibrant",
        fx_style="chaotic",
        burn_captions=True,
        punch_in=True,
        builtin=True,
    ),
    "minimal": StylePreset(
        id="minimal",
        name="Clean Minimal",
        caption_style="clean_white",
        visual_effect="none",
        fx_style="clean",
        burn_captions=True,
        builtin=True,
    ),
    "cinematic": StylePreset(
        id="cinematic",
        name="Cinematic",
        caption_style="default",
        visual_effect="cinematic_vignette",
        fx_style="cinematic",
        burn_captions=True,
        builtin=True,
    ),
    "podcast": StylePreset(
        id="podcast",
        name="Podcast / Interview",
        caption_style="karaoke_yellow",
        visual_effect="none",
        fx_style="clean",
        burn_captions=True,
        tighten_silence=True,
        builtin=True,
    ),
    "tiktok_viral": StylePreset(
        id="tiktok_viral",
        name="TikTok Viral Pop",
        caption_style="tiktok_pop",
        visual_effect="vibrant",
        platform="tiktok",
        fx_style="punchy",
        burn_captions=True,
        punch_in=True,
        tighten_silence=True,
        builtin=True,
    ),
    "hormozi_box": StylePreset(
        id="hormozi_box",
        name="Hormozi Highlight Box",
        caption_style="hormozi_pill",
        visual_effect="high_contrast",
        platform="tiktok",
        fx_style="punchy",
        burn_captions=True,
        punch_in=True,
        tighten_silence=True,
        builtin=True,
    ),
    "beast_mode": StylePreset(
        id="beast_mode",
        name="Beast High-Energy",
        caption_style="beast_slam",
        visual_effect="neon_punch",
        platform="youtube_shorts",
        fx_style="chaotic",
        burn_captions=True,
        punch_in=True,
        tighten_silence=True,
        builtin=True,
    ),
    "neon_reels": StylePreset(
        id="neon_reels",
        name="Neon Cyber Reels",
        caption_style="neon_cyber",
        visual_effect="neon_punch",
        platform="instagram_reels",
        fx_style="punchy",
        burn_captions=True,
        tighten_silence=True,
        builtin=True,
    ),
    "aesthetic_serif": StylePreset(
        id="aesthetic_serif",
        name="Aesthetic Editorial",
        caption_style="serif_editorial",
        visual_effect="golden_hour",
        platform="instagram_reels",
        fx_style="cinematic",
        burn_captions=True,
        builtin=True,
    ),
    "creator_explainer": StylePreset(
        id="creator_explainer",
        name="Creator Explainer",
        caption_style="creator_mint",
        visual_effect="teal_orange",
        platform="youtube_shorts",
        fx_style="punchy",
        burn_captions=True,
        tighten_silence=True,
        builtin=True,
    ),
    "sleek_frosted": StylePreset(
        id="sleek_frosted",
        name="Glass Dark Mode",
        caption_style="glass_box",
        visual_effect="cool_blue",
        platform="tiktok",
        fx_style="clean",
        burn_captions=True,
        tighten_silence=True,
        builtin=True,
    ),
    "tech_hacker": StylePreset(
        id="tech_hacker",
        name="AI & Tech Shorts",
        caption_style="retro_arcade",
        visual_effect="high_contrast",
        platform="youtube_shorts",
        fx_style="punchy",
        burn_captions=True,
        punch_in=True,
        tighten_silence=True,
        builtin=True,
    ),
}

_USER_PRESETS_FILENAME = "user_presets.json"


def _user_presets_path(app_data_dir: Path) -> Path:
    return app_data_dir / _USER_PRESETS_FILENAME


def load_user_presets(app_data_dir: Path) -> dict[str, StylePreset]:
    """Load user-created presets from the app data directory."""
    path = _user_presets_path(app_data_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {k: StylePreset.from_dict(v) for k, v in data.items()}
    except Exception as exc:
        _logger.warning("Failed to load user presets: %s", exc)
        return {}


def save_user_preset(app_data_dir: Path, preset: StylePreset) -> None:
    """Save or update a user preset to the app data directory."""
    app_data_dir.mkdir(parents=True, exist_ok=True)
    presets = load_user_presets(app_data_dir)
    preset.builtin = False
    presets[preset.id] = preset
    path = _user_presets_path(app_data_dir)
    path.write_text(
        json.dumps({k: v.to_dict() for k, v in presets.items()}, indent=2),
        encoding="utf-8",
    )


def delete_user_preset(app_data_dir: Path, preset_id: str) -> bool:
    """Delete a user preset by id. Returns False if not found."""
    presets = load_user_presets(app_data_dir)
    if preset_id not in presets:
        return False
    del presets[preset_id]
    path = _user_presets_path(app_data_dir)
    path.write_text(
        json.dumps({k: v.to_dict() for k, v in presets.items()}, indent=2),
        encoding="utf-8",
    )
    return True


def get_all_presets(app_data_dir: Path | None = None) -> dict[str, StylePreset]:
    """Return all presets (builtins + user). User presets override builtins."""
    result = dict(BUILTIN_PRESETS)
    if app_data_dir is not None:
        result.update(load_user_presets(app_data_dir))
    return result
