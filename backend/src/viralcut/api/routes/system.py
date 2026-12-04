"""System status, diagnostics, provider status, and style preset endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from viralcut import __version__
from viralcut.api.deps import (
    get_current_settings,
    get_current_user,
    require_admin,
    require_subscribed_user,
)
from viralcut.core.config import Settings
from viralcut.core.doctor import detect_all, platform_summary
from viralcut.core.ffmpeg import detect_hw_encoder
from viralcut.editing.presets import (
    StylePreset,
    delete_user_preset,
    get_all_presets,
    save_user_preset,
)
from viralcut.editing.render import PLATFORM_SPECS
from viralcut.editing.translator import get_translation_capabilities
from viralcut.fx.music_gen import BUILTIN_MUSIC_TRACKS, get_music_track_path, list_music_tracks

router = APIRouter(tags=["system"])


@router.get("/diagnostics", dependencies=[Depends(require_admin)])
def get_diagnostics(settings: Settings = Depends(get_current_settings)) -> dict[str, Any]:
    """Return tool resolution, platform info, and runtime directories."""
    tools = detect_all()
    summary = platform_summary()
    directories = {
        "app_data": str(settings.resolved_app_data_dir()),
        "cache": str(settings.resolved_cache_dir()),
        "temp": str(settings.resolved_temp_dir()),
        "log": str(settings.resolved_log_dir()),
        "projects": str(settings.resolved_projects_dir()),
        "exports": str(settings.resolved_exports_dir()),
        "database": settings.resolved_database_url(),
    }
    hw_encoder = "libx264"
    try:
        hw_encoder = detect_hw_encoder()
    except Exception:
        pass
    return {
        "version": __version__,
        "platform": summary,
        "tools": [t.as_dict() for t in tools],
        "directories": directories,
        "local_only": settings.local_only,
        "hw_encoder": hw_encoder,
        "gpu_accelerated": hw_encoder != "libx264",
    }


@router.get("/providers/status", dependencies=[Depends(get_current_user)])
def get_provider_status(settings: Settings = Depends(get_current_settings)) -> dict[str, Any]:
    """Return configured AI providers, GPU encoder, local mode status, and usage guardrails."""
    has_remote = bool(settings.llm_api_key) or bool(settings.openrouter_api_key)
    hw_encoder = "libx264"
    try:
        hw_encoder = detect_hw_encoder()
    except Exception:
        pass
    return {
        "local_only": settings.local_only,
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model or "none",
        "has_api_key": bool(settings.llm_api_key),
        "openrouter_model": settings.openrouter_model,
        "has_openrouter_key": bool(settings.openrouter_api_key),
        "whisper_provider": settings.whisper_provider,
        "whisper_model": settings.whisper_model_size,
        "whisper_device": settings.whisper_device,
        "active_tier": "local" if settings.local_only or not has_remote else "hosted",
        "hw_encoder": hw_encoder,
        "gpu_accelerated": hw_encoder != "libx264",
    }


@router.get("/platforms")
def list_export_platforms() -> dict[str, Any]:
    """Return supported multi-platform export dimensions & aspect ratios."""
    return PLATFORM_SPECS


@router.get("/translation/status", dependencies=[Depends(get_current_user)])
def translation_status(settings: Settings = Depends(get_current_settings)) -> dict[str, Any]:
    """Return supported subtitle translation languages and installed local engines."""
    return get_translation_capabilities(settings).as_dict()


@router.get("/audio/library", dependencies=[Depends(get_current_user)])
def get_audio_library(settings: Settings = Depends(get_current_settings)) -> dict[str, Any]:
    """List bundled procedural royalty-free music tracks & SFX (zero-cost local)."""
    tracks = list_music_tracks(settings.resolved_cache_dir())
    return {"tracks": tracks}


@router.get("/audio/library/{track_id}", dependencies=[Depends(get_current_user)])
def stream_audio_library_track(
    track_id: str,
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Stream a bundled music track WAV for in-browser preview."""
    if track_id not in BUILTIN_MUSIC_TRACKS:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown track '{track_id}'.")
    path = get_music_track_path(settings.resolved_cache_dir(), track_id)
    if not path or not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Track audio unavailable.")
    return FileResponse(path=str(path), media_type="audio/wav", filename=f"{track_id}.wav")


# ---------------------------------------------------------------------------
# Style Presets CRUD
# ---------------------------------------------------------------------------
class PresetCreateRequest(BaseModel):
    """Request body for creating/updating a style preset."""

    id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=128)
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
    caption_font_size: int | None = Field(default=None, ge=24, le=120)


@router.get("/presets", dependencies=[Depends(require_subscribed_user)])
def list_presets(settings: Settings = Depends(get_current_settings)) -> dict[str, Any]:
    """Return all available style presets (builtins + user-created)."""
    presets = get_all_presets(settings.resolved_app_data_dir())
    return {preset_id: preset.to_dict() for preset_id, preset in presets.items()}


@router.get("/presets/{preset_id}", dependencies=[Depends(require_subscribed_user)])
def get_preset(
    preset_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Get a single style preset by id."""
    presets = get_all_presets(settings.resolved_app_data_dir())
    if preset_id not in presets:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Preset '{preset_id}' not found.",
        )
    return presets[preset_id].to_dict()


@router.post("/presets", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_subscribed_user)])
def create_preset(
    payload: PresetCreateRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Create or update a user style preset."""
    preset = StylePreset(
        id=payload.id,
        name=payload.name,
        caption_style=payload.caption_style,
        visual_effect=payload.visual_effect,
        platform=payload.platform,
        fx_style=payload.fx_style,
        burn_captions=payload.burn_captions,
        punch_in=payload.punch_in,
        tighten_silence=payload.tighten_silence,
        pad_colour=payload.pad_colour,
        music_path=payload.music_path,
        watermark_path=payload.watermark_path,
        watermark_position=payload.watermark_position,
        watermark_opacity=payload.watermark_opacity,
        watermark_scale=payload.watermark_scale,
        caption_font_size=payload.caption_font_size,
        builtin=False,
    )
    save_user_preset(settings.resolved_app_data_dir(), preset)
    return preset.to_dict()


@router.delete("/presets/{preset_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_subscribed_user)])
def remove_preset(
    preset_id: str,
    settings: Settings = Depends(get_current_settings),
) -> None:
    """Delete a user-created preset. Builtin presets cannot be deleted."""
    from viralcut.editing.presets import BUILTIN_PRESETS

    if preset_id in BUILTIN_PRESETS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot delete builtin preset '{preset_id}'.",
        )
    if not delete_user_preset(settings.resolved_app_data_dir(), preset_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User preset '{preset_id}' not found.",
        )
