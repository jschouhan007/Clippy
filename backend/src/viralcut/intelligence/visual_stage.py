"""Resumable Visual Analysis Pipeline Stage (privacy-gated Nemotron via OpenRouter)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.hashing import hash_payload
from viralcut.core.logging import get_logger
from viralcut.ingest.stage import IngestResult
from viralcut.intelligence.providers.openrouter_vision import OpenRouterNemotronVisionClient
from viralcut.intelligence.visual_analysis import (
    PRIVACY_POLICY_VERSION,
    VISUAL_ANALYSIS_VERSION,
    VISUAL_PROMPT_VERSION,
    ProjectVisualConsent,
    VisualAnalysisArtifact,
    evaluate_visual_privacy_gate,
    extract_safe_visual_frames,
    transcript_excerpt_for_visual,
)
from viralcut.projects.db import get_project, init_db, session_scope
from viralcut.transcription.stage import TranscriptResult
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext, PipelineStage

__all__ = ["VisualAnalysisStage"]

_logger = get_logger("intelligence.visual_stage")


def _transcript_fingerprint(ctx: PipelineContext) -> str:
    trans_res = ctx.artifacts.get("transcribe")
    if isinstance(trans_res, TranscriptResult) and trans_res.transcript.segments:
        return hash_payload(
            [{"s": round(s.start, 2), "t": s.text.strip()} for s in trans_res.transcript.segments[:80]]
        )
    return "no-transcript"


def _load_project_consent(project_id: str, *, database_url: str | None) -> ProjectVisualConsent | None:
    try:
        init_db(database_url)
        with session_scope(database_url) as session:
            proj = get_project(session, project_id)
            if proj and isinstance(proj.settings_json, dict):
                raw = proj.settings_json.get("cloud_visual_consent")
                if isinstance(raw, dict):
                    return ProjectVisualConsent.model_validate(raw)
    except Exception:
        pass
    return None


def _persist_visual_status(
    project_id: str,
    artifact: VisualAnalysisArtifact,
    *,
    database_url: str | None,
) -> None:
    try:
        init_db(database_url)
        with session_scope(database_url) as session:
            proj = get_project(session, project_id)
            if proj is not None:
                settings_json = dict(proj.settings_json or {})
                settings_json["visual_analysis_status"] = {
                    "status": artifact.status,
                    "skip_reason": artifact.skip_reason,
                    "provider": artifact.provider,
                    "model": artifact.model,
                    "frames_sent": artifact.frames_sent,
                    "frames_skipped_privacy": artifact.frames_skipped_privacy,
                    "batches_completed": artifact.batches_completed,
                    "batches_total": artifact.batches_total,
                    "summary": artifact.summary,
                    "source_hash": artifact.source_hash,
                }
                proj.settings_json = settings_json
    except Exception as exc:
        _logger.debug("Could not persist visual analysis status for %s: %s", project_id, exc)


class VisualAnalysisStage(PipelineStage):
    """Extract privacy-filtered non-face frames and query Nemotron VL when consented."""

    name = "visual_analysis"
    version = VISUAL_ANALYSIS_VERSION

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
        vision_client: Any = None,
        face_detector_fn: Any = None,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url
        self._vision_client = vision_client
        self._face_detector_fn = face_detector_fn

    def _resolve_settings(self, ctx: PipelineContext) -> Settings:
        return self._settings or ctx.settings

    def _cache_for(self, ctx: PipelineContext) -> StageCache:
        return self._cache or ctx.cache

    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        settings = self._resolve_settings(ctx)
        db_url = self._database_url or ctx.database_url
        consent = ctx.artifacts.get("visual_consent") or _load_project_consent(ctx.project_id, database_url=db_url)
        consent_hash = ""
        approved = False
        if isinstance(consent, ProjectVisualConsent):
            consent_hash = consent.approved_for_source_hash
            approved = consent.approved and consent.acknowledged_disclosure
        elif isinstance(consent, dict):
            consent_hash = str(consent.get("approved_for_source_hash") or "")
            approved = bool(consent.get("approved") and consent.get("acknowledged_disclosure"))

        return {
            "source_hash": ctx.source_hash,
            "transcript_hash": _transcript_fingerprint(ctx),
            "provider": settings.visual_provider,
            "model": settings.visual_model,
            "prompt_version": VISUAL_PROMPT_VERSION,
            "analysis_version": VISUAL_ANALYSIS_VERSION,
            "privacy_policy": PRIVACY_POLICY_VERSION,
            "cloud_visual_enabled": bool(not settings.local_only and settings.cloud_visual_enabled),
            "max_frames": int(settings.visual_max_frames_per_request),
            "batch_size": int(getattr(settings, "visual_batch_size", 4) or 4),
            "max_edge": int(settings.visual_max_image_edge),
            "consent_approved": approved,
            "consent_source_hash": consent_hash,
        }

    def run(self, ctx: PipelineContext) -> VisualAnalysisArtifact:
        settings = self._resolve_settings(ctx)
        cache = self._cache_for(ctx)
        database_url = self._database_url or ctx.database_url
        init_db(database_url)
        key = self.cache_key(ctx)
        queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=database_url)

        consent = ctx.artifacts.get("visual_consent") or _load_project_consent(ctx.project_id, database_url=database_url)
        allowed, deny_reason = evaluate_visual_privacy_gate(
            settings,
            consent=consent,
            source_hash=ctx.source_hash,
        )

        # Fail-closed short circuit before cache lookup if privacy/consent is denied
        if not allowed:
            skipped = VisualAnalysisArtifact(
                status="skipped",
                skip_reason=deny_reason,
                provider=settings.visual_provider,
                model=settings.visual_model,
                source_hash=ctx.source_hash,
            )
            ctx.artifacts["visual_analysis"] = skipped
            _persist_visual_status(ctx.project_id, skipped, database_url=database_url)
            _logger.info("Visual stage skipped (%s): %s", ctx.project_id, deny_reason)
            return skipped

        if queue.is_done(self.name, self.version) and cache.exists(key):
            cached = cache.get(key)
            if isinstance(cached, dict):
                try:
                    artifact = VisualAnalysisArtifact.model_validate(cached)
                    ctx.artifacts["visual_analysis"] = artifact
                    _persist_visual_status(ctx.project_id, artifact, database_url=database_url)
                    return artifact
                except Exception:
                    pass

        queue.mark_running(self.name, self.version)
        try:
            rotation = 0
            ingest = ctx.artifacts.get("ingest")
            if isinstance(ingest, IngestResult):
                rotation = int(ingest.media.rotation or 0)

            sampling = extract_safe_visual_frames(
                ctx.source_path,
                max_frames=settings.visual_max_frames_per_request,
                max_edge=settings.visual_max_image_edge,
                rotation=rotation,
                face_detector_fn=self._face_detector_fn,
            )
            total_privacy_skipped = sampling.skipped_face_frames + sampling.skipped_uncertain_frames

            if not sampling.frames:
                artifact = VisualAnalysisArtifact(
                    status="skipped",
                    skip_reason=(
                        f"All {sampling.candidate_frames_checked} sampled frames were skipped by local face/privacy gate "
                        f"({sampling.skipped_face_frames} face, {sampling.skipped_uncertain_frames} uncertain)."
                    ),
                    provider=settings.visual_provider,
                    model=settings.visual_model,
                    source_hash=ctx.source_hash,
                    frames_sent=0,
                    frames_skipped_privacy=total_privacy_skipped,
                )
                cache.set(key, artifact.model_dump(mode="json"))
                queue.mark_done(self.name, self.version)
                ctx.artifacts["visual_analysis"] = artifact
                _persist_visual_status(ctx.project_id, artifact, database_url=database_url)
                return artifact

            trans_res = ctx.artifacts.get("transcribe")
            excerpt = transcript_excerpt_for_visual(
                trans_res.transcript if isinstance(trans_res, TranscriptResult) else None
            )

            client = self._vision_client or OpenRouterNemotronVisionClient()
            artifact = client.analyze_frames(
                sampling.frames,
                settings=settings,
                source_hash=ctx.source_hash,
                transcript_excerpt=excerpt,
                skipped_privacy_count=total_privacy_skipped,
            )
            cache.set(key, artifact.model_dump(mode="json"))
            queue.mark_done(self.name, self.version)
            ctx.artifacts["visual_analysis"] = artifact
            _persist_visual_status(ctx.project_id, artifact, database_url=database_url)
            return artifact
        except Exception as exc:
            _logger.warning("VisualAnalysisStage failed safely (continuing pipeline locally): %s", exc)
            failed = VisualAnalysisArtifact(
                status="failed",
                skip_reason=f"Cloud visual analysis failed ({exc}); continued with local/text ranking.",
                provider=settings.visual_provider,
                model=settings.visual_model,
                source_hash=ctx.source_hash,
            )
            queue.mark_failed(self.name, self.version, str(exc)[:300])
            ctx.artifacts["visual_analysis"] = failed
            _persist_visual_status(ctx.project_id, failed, database_url=database_url)
            return failed
