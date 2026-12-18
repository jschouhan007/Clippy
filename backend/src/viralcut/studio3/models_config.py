"""Centralized model & engine routing configuration for Studio 3.

All API keys and model identifiers resolve strictly from ``Settings`` /
environment variables (never hardcoded) and respect ``local_only`` and
``allow_paid_models`` locks.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Any

from viralcut.core.config import Settings, get_settings

__all__ = [
    "STORYTELLING_PRESETS",
    "Studio3TaskModels",
    "get_studio3_capabilities",
    "resolve_studio3_models",
]


STORYTELLING_PRESETS: list[dict[str, str]] = [
    {
        "id": "recap_narrator",
        "name": "Recap Narrator",
        "feel": "Third-person, fast-paced: 'This guy was the weakest hunter until...'",
    },
    {
        "id": "pov",
        "name": "POV",
        "feel": "Second-person immersion: 'You wake up inside the body of...'",
    },
    {
        "id": "villain",
        "name": "Villain / Anti-Hero",
        "feel": "Dark, cold, calculated confidence",
    },
    {
        "id": "hype",
        "name": "Hype",
        "feel": "Power-up reveals, aura farming, and revenge moments",
    },
    {
        "id": "emotional",
        "name": "Emotional",
        "feel": "Slow, soft delivery with heavier atmospheric music",
    },
    {
        "id": "comedy",
        "name": "Comedy",
        "feel": "Casual, witty, and sarcastic commentary",
    },
    {
        "id": "mystery",
        "name": "Mystery",
        "feel": "Questions first, clues layered, answers saved for the twist",
    },
]


@dataclass(frozen=True)
class Studio3TaskModels:
    """Resolved non-secret model identifiers per Studio 3 pipeline task."""

    ocr_engine: str
    panel_vision_provider: str
    panel_vision_model: str
    story_script_provider: str
    story_script_model: str
    tts_primary: str
    tts_secondary: str
    tts_local_fallback: bool
    word_timing_engine: str
    local_only: bool


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def resolve_studio3_models(settings: Settings | None = None) -> Studio3TaskModels:
    """Resolve active non-secret model routing per task from ``Settings``."""
    cfg = settings or get_settings()

    if cfg.local_only:
        vision_provider = "local_ocr_only"
        vision_model = "rapidocr-onnxruntime"
    else:
        vision_provider = cfg.visual_provider or "openrouter_nemotron"
        vision_model = cfg.visual_model or cfg.openrouter_model

    if cfg.local_only:
        script_provider = "deterministic_local"
        script_model = "template-grounded"
    elif cfg.llm_provider != "none":
        script_provider = cfg.llm_provider
        script_model = (
            cfg.llm_model
            or (cfg.groq_model if cfg.llm_provider == "groq" else cfg.openrouter_model)
            or "default"
        )
    elif cfg.resolved_groq_api_key():
        script_provider = "groq"
        script_model = cfg.groq_model
    elif cfg.resolved_openrouter_api_key():
        script_provider = "openrouter"
        script_model = cfg.openrouter_model
    else:
        script_provider = "deterministic_local"
        script_model = "template-grounded"

    ocr_engine = (
        "rapidocr_onnxruntime"
        if _has_module("rapidocr_onnxruntime")
        else ("paddleocr" if _has_module("paddleocr") else "uninstalled")
    )

    word_timing = (
        "groq_whisper"
        if (not cfg.local_only and cfg.whisper_provider == "groq" and cfg.resolved_groq_api_key())
        else ("faster_whisper" if _has_module("faster_whisper") else "estimated")
    )

    return Studio3TaskModels(
        ocr_engine=ocr_engine,
        panel_vision_provider=vision_provider,
        panel_vision_model=vision_model,
        story_script_provider=script_provider,
        story_script_model=script_model,
        tts_primary=cfg.tts_primary,
        tts_secondary=cfg.tts_secondary,
        tts_local_fallback=bool(cfg.tts_local_fallback),
        word_timing_engine=word_timing,
        local_only=bool(cfg.local_only),
    )


def get_studio3_capabilities(settings: Settings | None = None) -> dict[str, Any]:
    """Return safe UI capability summary for Studio 3 without exposing secrets."""
    cfg = settings or get_settings()
    routed = resolve_studio3_models(cfg)
    from viralcut.narration.tts import list_narrator_voices

    return {
        "presets": STORYTELLING_PRESETS,
        "models": {
            "ocr": routed.ocr_engine,
            "panel_vision": f"{routed.panel_vision_provider}:{routed.panel_vision_model}",
            "story_script": f"{routed.story_script_provider}:{routed.story_script_model}",
            "tts_primary": routed.tts_primary,
            "tts_secondary": routed.tts_secondary,
            "word_timing": routed.word_timing_engine,
            "local_only": routed.local_only,
        },
        "dependencies": {
            "pillow": _has_module("PIL"),
            "bs4": _has_module("bs4"),
            "playwright": _has_module("playwright"),
            "pypdf": _has_module("pypdf") or _has_module("fitz"),
            "rapidocr": _has_module("rapidocr_onnxruntime"),
            "faster_whisper": _has_module("faster_whisper"),
            "kokoro_onnx": _has_module("kokoro_onnx"),
        },
        "voices": [v.model_dump(mode="json") for v in list_narrator_voices()],
    }
