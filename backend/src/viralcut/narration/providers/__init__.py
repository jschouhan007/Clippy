"""Modular TTS provider adapters (Fish Audio S3 Pro Free, HeyGen OpenRouter Free, Kokoro, Windows)."""

from viralcut.narration.providers.base import (
    ProviderAudioResult,
    TTSProviderAdapter,
    normalize_provider_audio_to_wav,
    resolve_provider_voice,
    split_text_on_boundaries,
)
from viralcut.narration.providers.fish_audio import FishAudioTTSProvider
from viralcut.narration.providers.heygen_openrouter import HeyGenOpenRouterTTSProvider
from viralcut.narration.providers.kokoro_local import KokoroLocalTTSProvider
from viralcut.narration.providers.windows_local import WindowsLocalTTSProvider

__all__ = [
    "FishAudioTTSProvider",
    "HeyGenOpenRouterTTSProvider",
    "KokoroLocalTTSProvider",
    "ProviderAudioResult",
    "TTSProviderAdapter",
    "WindowsLocalTTSProvider",
    "normalize_provider_audio_to_wav",
    "resolve_provider_voice",
    "split_text_on_boundaries",
]
