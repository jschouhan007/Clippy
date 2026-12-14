"""Transcription pipeline stage: audio → transcript → persist.

Depends on the audio produced by :class:`~viralcut.ingest.stage.IngestStage`,
taken from the shared context ``artifacts`` (or re-hydrated from the ingest cache
when the stages run independently). The transcript is cached as a JSON artifact
and written into SQLite. Resumable via :class:`~viralcut.workers.queue.StageQueue`.

A ``model_factory`` may be injected so tests run the full stage without
downloading model weights or performing inference.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import TranscriptionError
from viralcut.core.logging import get_logger
from viralcut.core.schemas import Transcript
from viralcut.ingest.stage import IngestResult, IngestStage
from viralcut.projects.db import init_db, save_transcript, session_scope
from viralcut.transcription.whisper import (
    WhisperConfig,
    WhisperModelFactory,
    transcribe_audio,
)
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext, PipelineStage

__all__ = ["TranscriptResult", "TranscriptionStage"]

_logger = get_logger("transcription.stage")


class TranscriptResult:
    """Outcome of the transcription stage."""

    def __init__(self, transcript: Transcript, *, skipped: bool = False) -> None:
        self.transcript = transcript
        self.skipped = skipped

    @property
    def segment_count(self) -> int:
        return len(self.transcript.segments)

    @property
    def word_count(self) -> int:
        return sum(len(segment.words) for segment in self.transcript.segments)

    def as_dict(self) -> dict[str, Any]:
        return {
            "transcript": self.transcript.model_dump(mode="json"),
            "skipped": self.skipped,
        }

    def to_dict(self) -> dict[str, Any]:
        return self.as_dict()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TranscriptResult:
        return cls(
            transcript=Transcript.model_validate(data["transcript"]),
            skipped=bool(data.get("skipped", True)),
        )


def _persist_transcript(
    project_id: str,
    transcript: Transcript,
    *,
    database_url: str | None,
) -> None:
    """Write transcript segments into SQLite for ``project_id``."""
    if not transcript.segments:
        _logger.info("Transcription: no speech segments to persist for %s", project_id)
        return
    init_db(database_url)
    with session_scope(database_url) as session:
        count = save_transcript(
            session, project_id, transcript.segments, language=transcript.language
        )
    _logger.info("Transcription: persisted %d segments for project %s", count, project_id)


class TranscriptionStage(PipelineStage):
    """Transcribe extracted audio into word-timestamped segments."""

    name = "transcribe"
    version = "1.0.0"

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
        model_factory: WhisperModelFactory | None = None,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url
        self._model_factory = model_factory

    # -- helpers --------------------------------------------------------
    def _resolve_settings(self, ctx: PipelineContext) -> Settings:
        return self._settings or ctx.settings

    def _cache_for(self, ctx: PipelineContext) -> StageCache:
        return self._cache or ctx.cache

    def _config(self, ctx: PipelineContext) -> WhisperConfig:
        return WhisperConfig.from_settings(self._resolve_settings(ctx))

    def _resolve_audio_path(self, ctx: PipelineContext) -> Path:
        ingest = ctx.artifacts.get("ingest")
        if isinstance(ingest, IngestResult):
            return ingest.audio_path

        # Re-hydrate from the ingest cache artifact if stages run independently.
        ingest_stage = IngestStage(
            cache=self._cache_for(ctx),
            settings=self._resolve_settings(ctx),
            database_url=self._database_url or ctx.database_url,
        )
        ingest_key = ingest_stage.cache_key(ctx)
        cached = self._cache_for(ctx).get(ingest_key)
        if isinstance(cached, dict) and cached.get("audio_path"):
            return Path(str(cached["audio_path"]))
        raise TranscriptionError(
            "No ingested audio available; run the ingest stage before transcription."
        )

    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        config = self._config(ctx)
        settings = self._resolve_settings(ctx)
        groq_key = settings.resolved_groq_api_key()
        resolved_provider = (
            "groq"
            if (
                not settings.local_only
                and bool(groq_key)
                and (
                    settings.whisper_provider == "groq"
                    or (
                        settings.whisper_provider == "auto"
                        and ("groq" in (settings.llm_base_url or "").lower() or settings.llm_provider == "groq" or bool(settings.groq_api_key))
                    )
                )
            )
            else "faster-whisper"
        )
        params: dict[str, Any] = {
            "model": config.model_source,
            "language": config.language or "auto",
            "vad_filter": config.vad_filter,
            "word_timestamps": config.word_timestamps,
            "device": config.device,
            "compute_type": config.compute_type,
            "beam_size": config.beam_size,
            "local_files_only": config.local_files_only,
            "whisper_provider": settings.whisper_provider,
            "resolved_whisper_provider": resolved_provider,
            "llm_base_url": settings.llm_base_url or "",
        }
        if resolved_provider == "groq" or settings.groq_whisper_model != "whisper-large-v3-turbo":
            params["groq_whisper_model"] = settings.groq_whisper_model
        return params

    def run(self, ctx: PipelineContext) -> TranscriptResult:
        """Transcribe the ingested audio; resumable via cache + stage queue."""
        database_url = self._database_url or ctx.database_url
        init_db(database_url)
        cache = self._cache_for(ctx)
        key = self.cache_key(ctx)
        queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=database_url)

        if queue.is_done(self.name, self.version) and cache.exists(key):
            cached = cache.get(key)
            if isinstance(cached, dict) and cached.get("transcript"):
                _logger.info("Transcription: skipping (already done) for %s", ctx.project_id)
                result = TranscriptResult.from_dict(cached)
                result.skipped = True
                ctx.artifacts["transcribe"] = result
                return result

        audio_path = self._resolve_audio_path(ctx)
        config = self._config(ctx)
        settings = self._resolve_settings(ctx)

        queue.mark_running(self.name, self.version)
        try:
            transcript: Transcript | None = None
            groq_key = settings.resolved_groq_api_key()
            should_try_groq = (
                not settings.local_only
                and bool(groq_key)
                and self._model_factory is None
                and (
                    settings.whisper_provider == "groq"
                    or (
                        settings.whisper_provider == "auto"
                        and ("groq" in (settings.llm_base_url or "").lower() or settings.llm_provider == "groq" or bool(settings.groq_api_key))
                    )
                )
            )
            if should_try_groq:
                try:
                    from viralcut.transcription.groq import transcribe_audio_groq

                    transcript = transcribe_audio_groq(
                        audio_path,
                        api_key=groq_key,  # type: ignore[arg-type]
                        base_url=settings.groq_base_url or settings.llm_base_url or "https://api.groq.com/openai/v1",
                        model=settings.groq_whisper_model,
                        language=config.language,
                        source_hash=ctx.source_hash,
                    )
                    _logger.info(
                        "Transcription completed via Groq Cloud Whisper (%s)",
                        settings.groq_whisper_model,
                    )
                except Exception as exc:
                    _logger.warning(
                        "Groq Whisper transcription failed; falling back to local faster-whisper: %s",
                        exc,
                    )
                    transcript = None

            if transcript is None:
                transcript = transcribe_audio(
                    audio_path,
                    config,
                    source_hash=ctx.source_hash,
                    model_factory=self._model_factory,
                )
            result = TranscriptResult(transcript=transcript)
            cache.set(key, result.as_dict())
            _persist_transcript(
                ctx.project_id,
                transcript,
                database_url=database_url,
            )
        except Exception as exc:
            queue.mark_failed(self.name, self.version, str(exc))
            raise
        queue.mark_done(self.name, self.version)
        ctx.artifacts["transcribe"] = result
        _logger.info(
            "Transcription: %d segments / %d words (language=%s)",
            result.segment_count,
            result.word_count,
            transcript.language,
        )
        return result
