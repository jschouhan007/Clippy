"""Ingest pipeline stage: probe → extract audio → persist.

The stage is fully resumable. Its progress/state is tracked in SQLite via
:class:`~viralcut.workers.queue.StageQueue` and its output is cached as a JSON
artifact via :class:`~viralcut.core.cache.StageCache` keyed by
``(source_hash, stage_name, stage_version, params_hash)``. On a repeat run with
the same source and parameters the stage short-circuits and returns the cached
result.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.logging import get_logger
from viralcut.core.paths import sanitize_name
from viralcut.core.schemas import MediaInfo
from viralcut.ingest.audio import extract_audio
from viralcut.ingest.probe import probe_media
from viralcut.projects.db import init_db, session_scope, update_project_media
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext, PipelineStage

__all__ = ["IngestResult", "IngestStage"]

_logger = get_logger("ingest.stage")


class IngestResult:
    """Outcome of the ingest stage (media metadata + extracted audio path)."""

    def __init__(self, media: MediaInfo, audio_path: Path, *, skipped: bool = False) -> None:
        self.media = media
        self.audio_path = audio_path
        self.skipped = skipped

    def as_dict(self) -> dict[str, Any]:
        return {
            "media": self.media.model_dump(mode="json"),
            "audio_path": str(self.audio_path),
            "skipped": self.skipped,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IngestResult:
        return cls(
            media=MediaInfo.model_validate(data["media"]),
            audio_path=Path(data["audio_path"]),
            skipped=bool(data.get("skipped", True)),
        )


def _persist_media(
    project_id: str,
    media: MediaInfo,
    audio_path: Path,
    *,
    database_url: str | None,
    source_hash: str,
) -> None:
    """Write media metadata + audio path into SQLite (parent rows ensured)."""
    init_db(database_url)
    with session_scope(database_url) as session:
        updated = update_project_media(
            session,
            project_id,
            media,
            source_hash=source_hash,
            audio_path=str(audio_path),
            extra={
                "audio_format": "pcm_s16le",
                "audio_sample_rate": 16000,
                "audio_channels": 1,
            },
        )
        if updated is None:
            _logger.warning("Ingest: project %s not found; SQLite not updated", project_id)


class IngestStage(PipelineStage):
    """Probe a source and extract normalized audio for transcription."""

    name = "ingest"
    version = "1.0.0"

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url

    # -- helpers --------------------------------------------------------
    def _resolve_settings(self, ctx: PipelineContext) -> Settings:
        return self._settings or ctx.settings

    def _cache_for(self, ctx: PipelineContext) -> StageCache:
        return self._cache or ctx.cache

    def _audio_path(self, ctx: PipelineContext) -> Path:
        settings = self._resolve_settings(ctx)
        cache_dir = settings.resolved_cache_dir() / "audio"
        safe_hash = sanitize_name(ctx.source_hash, fallback="source")
        return cache_dir / safe_hash / "audio.wav"

    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        return {"audio_format": "pcm_s16le", "sample_rate": 16000, "channels": 1}

    def run(self, ctx: PipelineContext) -> IngestResult:
        """Run ingest for ``ctx``; resumable via cache + stage queue."""
        database_url = self._database_url or ctx.database_url
        init_db(database_url)
        cache = self._cache_for(ctx)
        key = self.cache_key(ctx)
        queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=database_url)

        if queue.is_done(self.name, self.version) and cache.exists(key):
            cached = cache.get(key)
            if (
                isinstance(cached, dict)
                and cached.get("media")
                and cached.get("audio_path")
                and Path(str(cached["audio_path"])).is_file()
            ):
                _logger.info("Ingest: skipping (already done) for %s", ctx.source_path.name)
                result = IngestResult.from_dict(cached)
                result.skipped = True
                ctx.artifacts["ingest"] = result
                return result

        queue.mark_running(self.name, self.version)
        try:
            media = probe_media(ctx.source_path)
            audio_path = extract_audio(
                ctx.source_path, self._audio_path(ctx), has_audio=media.has_audio
            )
            result = IngestResult(media=media, audio_path=audio_path)
            cache.set(key, result.as_dict())
            _persist_media(
                ctx.project_id,
                media,
                audio_path,
                database_url=database_url,
                source_hash=ctx.source_hash,
            )
        except Exception as exc:
            queue.mark_failed(self.name, self.version, str(exc))
            raise
        queue.mark_done(self.name, self.version)
        ctx.artifacts["ingest"] = result
        _logger.info(
            "Ingest: probed %s (%.2fs, %sx%s) -> audio %s",
            ctx.source_path.name,
            media.duration,
            media.width,
            media.height,
            audio_path,
        )
        return result
