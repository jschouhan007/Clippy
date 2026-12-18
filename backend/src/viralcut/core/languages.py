"""Strict English (en) & Hindi (hi) language registry and normalization helpers.

Kept dependency-free under :mod:`viralcut.core` so transcription, translation,
captions, scriptwriting, and TTS modules share one source of truth without
circular imports.
"""

from __future__ import annotations

__all__ = [
    "ALLOWED_SOURCE_LANGUAGES",
    "SUPPORTED_LANGUAGES",
    "contains_devanagari",
    "normalize_language_code",
]

# Strictly restricted to English and Hindi across STT, TTS, translation & captions.
SUPPORTED_LANGUAGES: dict[str, dict[str, str]] = {
    "en": {"name": "English", "font_hint": "Arial"},
    "hi": {"name": "Hindi (हिन्दी)", "font_hint": "Nirmala UI"},
}

ALLOWED_SOURCE_LANGUAGES: frozenset[str] = frozenset({"auto", "en", "hi"})

_LANGUAGE_ALIASES: dict[str, str] = {
    "en": "en",
    "eng": "en",
    "english": "en",
    "hi": "hi",
    "hin": "hi",
    "hindi": "hi",
    "हिन्दी": "hi",
    "हिंदी": "hi",
    "hinglish": "hi",
    # Whisper frequently labels Hindi speech phonetically as Urdu ("ur");
    # normalize it to Hindi (Devanagari) under strict EN/HI mode.
    "ur": "hi",
    "urd": "hi",
    "urdu": "hi",
}

_LANG_NAME_TO_CODE: dict[str, str] = {
    info["name"].lower(): code for code, info in SUPPORTED_LANGUAGES.items()
}


def contains_devanagari(text: str | None) -> bool:
    """Return True if ``text`` contains any Unicode Devanagari character."""
    if not text:
        return False
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def normalize_language_code(
    raw: str | None, *, allow_auto: bool = False, default: str = "en"
) -> str:
    """Normalize a language string into strict ``'en'`` or ``'hi'`` (or ``'auto'`` if permitted)."""
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return "auto" if allow_auto else default
    if allow_auto and cleaned in {"auto", "unknown"}:
        return "auto"
    if cleaned in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[cleaned]
    if cleaned in _LANG_NAME_TO_CODE:
        return _LANG_NAME_TO_CODE[cleaned]
    base = cleaned.split("-")[0].split("_")[0]
    if base in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[base]
    return base if not allow_auto else (base if base in SUPPORTED_LANGUAGES else "auto")
