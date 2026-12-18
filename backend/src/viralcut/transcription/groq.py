"""Groq Cloud Whisper transcription adapter (strict English & Hindi).

Transcribes audio using Groq's high-speed Whisper Large v3 / Turbo API on LPUs.
Returns standard :class:`~viralcut.core.schemas.Transcript` objects identical to
local faster-whisper. Steers Hindi audio cleanly into Devanagari script and prevents
Urdu/Perso-Arabic script drift.

Falls back gracefully to faster-whisper on any error, timeout, or when offline.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.core.exceptions import TranscriptionError
from viralcut.core.languages import contains_devanagari, normalize_language_code
from viralcut.core.logging import get_logger, redact_secrets
from viralcut.core.schemas import Transcript
from viralcut.transcription.whisper import build_transcript

__all__ = ["transcribe_audio_groq"]

_logger = get_logger("transcription.groq")

_HINDI_DEVANAGARI_PROMPT = (
    "यह वीडियो हिन्दी संवाद में है। कृपया शुद्ध देवनागरी लिपि में स्पष्ट शब्द लिखें।"
)


def _contains_arabic_script(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


def _map_groq_words(raw_segments: list[dict[str, Any]], raw_words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    used_indices: set[int] = set()
    out_segments: list[dict[str, Any]] = []
    for seg_idx, raw_seg in enumerate(raw_segments):
        seg = dict(raw_seg)
        s_start = float(seg.get("start", 0.0))
        s_end = float(seg.get("end", s_start))
        is_last = seg_idx == len(raw_segments) - 1
        seg_words = []
        for w_idx, w in enumerate(raw_words):
            if w_idx in used_indices:
                continue
            w_start = float(w.get("start", 0.0))
            w_end = float(w.get("end", w_start))
            if w_start >= s_start - 0.2 and (w_end <= s_end + 0.25 or is_last):
                used_indices.add(w_idx)
                seg_words.append(w)
        seg["words"] = seg_words
        out_segments.append(seg)
    return out_segments


def transcribe_audio_groq(
    audio_path: str | Path,
    *,
    api_key: str,
    base_url: str = "https://api.groq.com/openai/v1",
    model: str = "whisper-large-v3-turbo",
    language: str | None = None,
    source_hash: str | None = None,
    timeout: float = 60.0,
) -> Transcript:
    """Transcribe an audio file using Groq's Whisper API with word timestamps (EN / HI)."""
    import httpx

    target = Path(audio_path)
    if not target.is_file():
        raise TranscriptionError(f"Audio file not found: {target}")

    norm_req = normalize_language_code(language, allow_auto=True, default="auto")
    forced_lang = None if norm_req == "auto" else norm_req

    url = f"{base_url.rstrip('/')}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}

    def _call_groq(lang_override: str | None) -> dict[str, Any]:
        data: dict[str, Any] = {
            "model": model,
            "response_format": "verbose_json",
            "timestamp_granularities[]": ["word", "segment"],
            "temperature": "0",
        }
        if lang_override:
            data["language"] = lang_override
            if lang_override == "hi":
                data["prompt"] = _HINDI_DEVANAGARI_PROMPT

        with target.open("rb") as f:
            files = {"file": (target.name, f, "audio/wav")}
            with httpx.Client(timeout=timeout) as client:
                response = client.post(url, headers=headers, data=data, files=files)
                if response.status_code != 200:
                    raise TranscriptionError(
                        redact_secrets(f"Groq Whisper API returned {response.status_code}: {response.text[:240]}")
                    )
                return response.json()

    _logger.info(
        "Transcribing '%s' via Groq Whisper (%s, lang=%s)",
        target.name,
        model,
        forced_lang or "auto(en/hi)",
    )
    result = _call_groq(forced_lang)

    raw_detected = str(result.get("language") or "").strip().lower()
    raw_text = str(result.get("text") or "")
    # If auto-detect classified spoken Hindi as Urdu ("ur") or emitted Perso-Arabic
    # characters, re-transcribe explicitly as Hindi ("hi") to emit Devanagari script.
    if forced_lang is None and (
        raw_detected in {"ur", "urd", "urdu", "hi", "hin", "hindi"}
        and (_contains_arabic_script(raw_text) or raw_detected in {"ur", "urd", "urdu"})
    ):
        _logger.info("Detected Hindi/Urdu script in auto mode; re-transcribing explicitly as Hindi Devanagari")
        result = _call_groq("hi")
        raw_detected = "hi"
        raw_text = str(result.get("text") or "")

    detected_norm = normalize_language_code(
        raw_detected or forced_lang,
        allow_auto=False,
        default="hi" if contains_devanagari(raw_text) else "en",
    )
    if detected_norm not in {"en", "hi"}:
        detected_norm = "hi" if contains_devanagari(raw_text) else "en"

    raw_segments = _map_groq_words(
        result.get("segments") or [],
        result.get("words") or [],
    )

    return build_transcript(
        raw_segments,
        language=detected_norm,
        model=model,
        version=f"groq:{model}",
        source_hash=source_hash,
    )
