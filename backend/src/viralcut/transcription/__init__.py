"""Transcription stage: faster-whisper ASR with word timestamps and VAD.

Exposes the whisper wrapper helpers plus the resumable
:class:`~viralcut.transcription.stage.TranscriptionStage`.
"""

from __future__ import annotations

from viralcut.transcription.groq import transcribe_audio_groq
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.transcription.whisper import (
    WhisperConfig,
    build_transcript,
    load_whisper_model,
    transcribe_audio,
)

__all__ = [
    "TranscriptResult",
    "TranscriptionStage",
    "WhisperConfig",
    "build_transcript",
    "load_whisper_model",
    "transcribe_audio",
    "transcribe_audio_groq",
]
