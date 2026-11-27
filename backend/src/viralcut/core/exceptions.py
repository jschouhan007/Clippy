"""Domain exceptions shared across pipeline stages.

These describe *expected* pipeline failures (missing audio, unsupported media,
configuration problems) separately from programming errors so the orchestrator
can report them cleanly to the user and the stage queue can mark a stage failed
with a meaningful message.
"""

from __future__ import annotations

__all__ = [
    "AudioExtractionError",
    "EditPlanError",
    "IngestError",
    "NoAudioTrackError",
    "QAError",
    "RenderError",
    "TranscriptionError",
    "ViralCutError",
]


class ViralCutError(Exception):
    """Base class for all ViralCut domain errors."""


class IngestError(ViralCutError):
    """Raised when media ingestion (probing / audio extraction) fails."""


class NoAudioTrackError(IngestError):
    """Raised when a source has no usable audio track to transcribe."""


class AudioExtractionError(IngestError):
    """Raised when ffmpeg fails to extract audio from a source."""


class TranscriptionError(ViralCutError):
    """Raised when speech-to-text transcription fails."""


class EditPlanError(ViralCutError):
    """Raised when an edit plan cannot be built or fails validation."""


class RenderError(ViralCutError):
    """Raised when FFmpeg rendering of a clip fails."""


class QAError(ViralCutError):
    """Raised when the QA stage cannot complete (not for a failed check)."""
