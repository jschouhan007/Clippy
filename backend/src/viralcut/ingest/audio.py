"""Audio extraction / normalization for the ingest stage.

Extracts a normalized **mono 16 kHz 16-bit PCM WAV** from a source so every
downstream speech stage (faster-whisper) receives a single, consistent format.
The source media is only ever *read*; the extracted audio is written to the
caller-provided target path (typically under the app cache/temp dir).

Failures are surfaced as domain errors: a source without an audio track raises
:class:`~viralcut.core.exceptions.NoAudioTrackError` and an ffmpeg failure
raises :class:`~viralcut.core.exceptions.AudioExtractionError`.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from viralcut.core.exceptions import AudioExtractionError, NoAudioTrackError
from viralcut.core.ffmpeg import FFmpegExecutionError, run_ffmpeg
from viralcut.core.resources import get_ffmpeg_thread_cap

__all__ = [
    "AUDIO_CHANNELS",
    "AUDIO_SAMPLE_RATE",
    "TARGET_AUDIO_FORMAT",
    "extract_audio",
]

#: Target sample rate expected by faster-whisper.
AUDIO_SAMPLE_RATE = 16000
#: Mono output for ASR (fewer channels => faster + deterministic).
AUDIO_CHANNELS = 1
#: Human-readable description of the analysis audio format.
TARGET_AUDIO_FORMAT = "pcm_s16le / 16kHz / mono WAV"


def build_extract_args(source: str | Path, target: str | Path) -> list[str]:
    """Return the ffmpeg argument vector for normalized audio extraction."""
    return [
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-threads",
        str(get_ffmpeg_thread_cap()),
        "-i",
        str(source),
        "-vn",  # drop any video stream
        "-ac",
        str(AUDIO_CHANNELS),
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-acodec",
        "pcm_s16le",
        "-f",
        "wav",
        str(target),
    ]


def extract_audio(
    source: str | Path,
    target: str | Path,
    *,
    has_audio: bool = True,
) -> Path:
    """Extract normalized mono 16 kHz PCM WAV audio from ``source`` into ``target``.

    ``has_audio`` lets callers short-circuit with a clear domain error when the
    probe already reported the absence of an audio track. Returns the absolute
    target path. Never modifies the source file.
    """
    source_path = Path(source)
    target_path = Path(target)

    if source_path.exists() and not source_path.is_file():
        raise AudioExtractionError(f"Source media is not a file: {source_path}")
    if not has_audio:
        raise NoAudioTrackError(
            f"Source '{source_path.name}' has no audio track; cannot transcribe."
        )
    if not source_path.is_file():
        raise AudioExtractionError(f"Source media not found: {source_path}")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    args = build_extract_args(source_path, target_path)
    try:
        run_ffmpeg(args)
    except FFmpegExecutionError as exc:
        # ffmpeg error text mentioning no audio stream => domain-level error.
        stderr = (exc.stderr or "").lower()
        if "does not contain any stream" in stderr or "matches no streams" in stderr:
            raise NoAudioTrackError(
                f"Source '{source_path.name}' has no extractable audio track."
            ) from exc
        raise AudioExtractionError(
            f"ffmpeg failed to extract audio from '{source_path.name}': {exc.stderr or exc}"
        ) from exc

    if not target_path.is_file() or target_path.stat().st_size == 0:
        raise AudioExtractionError(
            f"ffmpeg reported success but produced no audio at '{target_path}'."
        )
    return target_path.resolve()


def has_audio_stream(source: str | Path) -> bool:
    """Return whether ``source`` has an audio stream (best-effort ffprobe)."""
    from viralcut.core.ffmpeg import run_ffprobe

    args = [
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=index",
        "-of",
        "csv=p=0",
        str(source),
    ]
    try:
        completed = run_ffprobe(args)
    except FFmpegExecutionError:
        return False
    return bool((completed.stdout or "").strip())


def copy_source(source: str | Path, target: str | Path) -> Path:
    """Copy ``source`` to ``target`` without altering the original.

    Provided for callers that need a local working copy; the ingest stage does
    not require it by default (it reads the source in place). Never touches the
    original bytes.
    """
    source_path = Path(source)
    target_path = Path(target)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_path, target_path)
    return target_path.resolve()
