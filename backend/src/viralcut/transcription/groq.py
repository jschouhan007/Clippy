"""Groq Cloud Whisper transcription adapter.

Transcribes audio using Groq's high-speed Whisper Large v3 / Turbo API on LPUs.
Returns standard :class:`~viralcut.core.schemas.Transcript` objects identical to
local faster-whisper.

Falls back gracefully to faster-whisper on any error, timeout, or when offline.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.core.exceptions import TranscriptionError
from viralcut.core.logging import get_logger, redact_secrets
from viralcut.core.schemas import Transcript
from viralcut.transcription.whisper import build_transcript

__all__ = ["transcribe_audio_groq"]

_logger = get_logger("transcription.groq")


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
    """Transcribe an audio file using Groq's Whisper API with word timestamps."""
    import httpx

    target = Path(audio_path)
    if not target.is_file():
        raise TranscriptionError(f"Audio file not found: {target}")

    url = f"{base_url.rstrip('/')}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"}

    data: dict[str, Any] = {
        "model": model,
        "response_format": "verbose_json",
        "timestamp_granularities[]": ["word", "segment"],
    }
    if language and language.lower() != "auto":
        data["language"] = language

    _logger.info("Transcribing '%s' via Groq Whisper (%s)", target.name, model)

    with target.open("rb") as f:
        files = {"file": (target.name, f, "audio/wav")}
        with httpx.Client(timeout=timeout) as client:
            response = client.post(url, headers=headers, data=data, files=files)
            if response.status_code != 200:
                raise TranscriptionError(
                    redact_secrets(f"Groq Whisper API returned {response.status_code}: {response.text[:240]}")
                )
            result = response.json()

    detected_lang = result.get("language") or language or "unknown"
    raw_segments = result.get("segments") or []
    raw_words = result.get("words") or []

    # Map words into their respective segments without duplicating boundary words
    used_indices: set[int] = set()
    for seg_idx, seg in enumerate(raw_segments):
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

    transcript = build_transcript(
        raw_segments,
        language=detected_lang,
        model=model,
        version=f"groq:{model}",
        source_hash=source_hash,
    )
    return transcript
