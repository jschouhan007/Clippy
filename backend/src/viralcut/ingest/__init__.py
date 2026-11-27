"""Ingest stage: ffprobe metadata, audio extraction and normalization.

Exposes the probe/audio helpers plus the resumable :class:`IngestStage`.
"""

from __future__ import annotations

from viralcut.ingest.audio import AUDIO_SAMPLE_RATE, extract_audio
from viralcut.ingest.downloader import (
    DownloadedVideo,
    DownloaderError,
    download_video,
    validate_video_url,
)
from viralcut.ingest.probe import ProbeError, parse_probe_json, probe_media
from viralcut.ingest.proxy import generate_proxy_video
from viralcut.ingest.stage import IngestResult, IngestStage

__all__ = [
    "AUDIO_SAMPLE_RATE",
    "DownloadedVideo",
    "DownloaderError",
    "IngestResult",
    "IngestStage",
    "ProbeError",
    "download_video",
    "extract_audio",
    "generate_proxy_video",
    "parse_probe_json",
    "probe_media",
    "validate_video_url",
]
