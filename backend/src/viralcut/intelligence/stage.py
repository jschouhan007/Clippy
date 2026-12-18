"""Pipeline stages for candidate generation and ranking.

Two resumable stages sit between transcription and (future) edit planning:

* :class:`CandidateStage` (``candidates``) — segment → generate windows →
  deterministic rule-score, persisted to SQLite.
* :class:`RankStage` (``rank``) — optional LLM merge + diversity/overlap filter →
  final top-N, persisted to SQLite.

Both use :class:`~viralcut.workers.queue.StageQueue` for resumable skip-if-done
semantics and :class:`~viralcut.core.cache.StageCache` for JSON artifacts, exactly
like the ingest/transcription stages. They are fully functional offline: with no
LLM configured (or ``local_only=True``) the ranking falls back to deterministic
rules and reports that path.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import ViralCutError
from viralcut.core.logging import get_logger
from viralcut.core.schemas import CandidateClip, Transcript
from viralcut.intelligence.candidates import CandidateConfig, generate_candidates, windows_to_clips
from viralcut.intelligence.diversity import DiversityConfig, select_diverse
from viralcut.ingest.stage import IngestResult, IngestStage
from viralcut.intelligence.llm import LLMRouter
from viralcut.intelligence.scoring import CandidateScorer, ScoringPath
from viralcut.intelligence.scoring_rules import RuleScorer
from viralcut.intelligence.segmenter import SegmentationConfig, segment_transcript
from viralcut.projects.db import init_db, save_candidates, session_scope
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext, PipelineStage

__all__ = [
    "CandidateResult",
    "CandidateStage",
    "RankResult",
    "RankStage",
    "build_audio_energy_candidates",
]

_logger = get_logger("intelligence.stage")


class CandidateResult(BaseModel):
    """Outcome of the candidate stage (rule-scored candidate windows)."""

    model_config = ConfigDict(extra="forbid")

    candidates: list[CandidateClip] = Field(default_factory=list)
    unit_count: int = 0
    word_count: int = 0
    skipped: bool = False

    @property
    def count(self) -> int:
        return len(self.candidates)


class RankResult(BaseModel):
    """Outcome of the ranking stage (final diverse top-N)."""

    model_config = ConfigDict(extra="forbid")

    candidates: list[CandidateClip] = Field(default_factory=list)
    scoring_path: str = ScoringPath.RULES.value
    llm_used: bool = False
    llm_reason: str | None = None
    llm_coverage: int = 0
    skipped: bool = False

    @property
    def count(self) -> int:
        return len(self.candidates)


def build_audio_energy_candidates(
    audio_path: Any,
    media_duration: float,
    *,
    count: int = 5,
    target_duration: float | None = None,
    strict_under_1min: bool = False,
) -> list[CandidateClip]:
    """Generate non-STT highlight candidates directly from duration & WAV RMS energy peaks."""
    import wave
    import numpy as np
    from pathlib import Path

    dur = max(3.0, float(media_duration or 30.0))
    win_len = float(target_duration or 38.0)
    if strict_under_1min:
        win_len = min(win_len, 55.0)
    win_len = max(8.0, min(dur, win_len))
    max_n = max(1, min(int(count), max(1, int(dur // max(8.0, win_len * 0.55)))))

    # Compute per-second RMS curve if WAV exists (<30ms in RAM), else uniform scoring
    rms_sec: np.ndarray | None = None
    try:
        ap = Path(audio_path) if audio_path else None
        if ap is not None and ap.is_file():
            with wave.open(str(ap), "rb") as wf:
                sr = max(1, wf.getframerate())
                ch = max(1, wf.getnchannels())
                raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
            if raw.size > 0:
                if ch > 1:
                    raw = raw.reshape(-1, ch).mean(axis=1)
                n_sec = max(1, int(raw.size // sr))
                trimmed = raw[: n_sec * sr].reshape(n_sec, sr)
                rms_sec = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    except Exception:
        rms_sec = None

    # Slide across the timeline and greedily pick non-overlapping highest-energy windows
    step = max(2.0, win_len * 0.35)
    windows: list[tuple[float, float, float]] = []
    pos = 0.0
    while pos + min(win_len, dur) <= dur + 0.25:
        s = round(max(0.0, pos), 3)
        e = round(min(dur, s + win_len), 3)
        if e - s >= min(8.0, dur * 0.5):
            if rms_sec is not None and rms_sec.size > 0:
                i0 = max(0, min(int(s), rms_sec.size - 1))
                i1 = max(i0 + 1, min(int(e) + 1, rms_sec.size))
                energy = float(np.mean(rms_sec[i0:i1]))
            else:
                energy = 1.0 - abs((s + e) * 0.5 - dur * 0.4) / max(1.0, dur)
            windows.append((energy, s, e))
        if e >= dur:
            break
        pos += step
    if not windows:
        windows.append((1.0, 0.0, round(min(dur, win_len), 3)))

    windows.sort(key=lambda w: w[0], reverse=True)
    max_e = max((w[0] for w in windows), default=1.0) or 1.0
    chosen: list[tuple[float, float, float]] = []
    for energy, s, e in windows:
        overlap = any(max(0.0, min(e, cs_e) - max(s, cs_s)) > 0.25 * (e - s) for _, cs_s, cs_e in chosen)
        if not overlap:
            chosen.append((energy, s, e))
        if len(chosen) >= max_n:
            break
    chosen.sort(key=lambda w: w[1])

    out: list[CandidateClip] = []
    for idx, (energy, s, e) in enumerate(chosen, start=1):
        norm_score = round(min(1.0, max(0.35, energy / max_e)), 3)
        out.append(
            CandidateClip(
                id=f"cand-fast-{idx:02d}",
                start=s,
                end=e,
                text="Visual / Audio energy highlight (captions off — Whisper STT skipped)",
                scores={"total": norm_score, "audio_energy": norm_score},
                rationale="Selected via fast non-STT energy/scene windowing (Captions OFF).",
            )
        )
    return out


def _persist_candidates(
    project_id: str,
    candidates: list[CandidateClip],
    *,
    database_url: str | None,
) -> None:
    """Write candidate clips into SQLite (idempotent, replaces existing rows)."""
    init_db(database_url)
    with session_scope(database_url) as session:
        count = save_candidates(session, project_id, candidates)
    _logger.info("Intelligence: persisted %d candidates for %s", count, project_id)


def _resolve_transcript(
    ctx: PipelineContext,
    *,
    cache: StageCache,
    settings: Settings,
    database_url: str | None,
) -> Transcript:
    """Return the transcript from context artifacts, cache, or SQLite."""
    result = ctx.artifacts.get("transcribe")
    if isinstance(result, TranscriptResult):
        return result.transcript

    # Re-hydrate from the transcription cache artifact if stages run independently.
    transcribe_stage = TranscriptionStage(
        cache=cache, settings=settings, database_url=database_url
    )
    cached = cache.get(transcribe_stage.cache_key(ctx))
    if isinstance(cached, dict) and cached.get("transcript"):
        return TranscriptResult.from_dict(cached).transcript
    raise ViralCutError(
        "No transcript available; run the transcription stage before candidate generation."
    )


class CandidateStage(PipelineStage):
    """Segment a transcript and generate rule-scored candidate windows."""

    name = "candidates"
    version = "1.0.0"

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
        segment_config: SegmentationConfig | None = None,
        candidate_config: CandidateConfig | None = None,
        rule_scorer: RuleScorer | None = None,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url
        self._segment_config = segment_config
        self._candidate_config_override = candidate_config
        self._rule_scorer = rule_scorer

    def _resolve_settings(self, ctx: PipelineContext) -> Settings:
        return self._settings or ctx.settings

    def _cache_for(self, ctx: PipelineContext) -> StageCache:
        return self._cache or ctx.cache

    def _candidate_config(self, ctx: PipelineContext) -> CandidateConfig:
        if self._candidate_config_override is not None:
            return self._candidate_config_override
        settings = self._resolve_settings(ctx)
        strict_short = bool(getattr(settings, "strict_under_1min", False))
        target = settings.target_clip_duration
        if target:
            if strict_short:
                target = min(float(target), 55.0)
            if target <= 35:
                min_dur, max_dur = 15.0, 42.0
            elif target <= 50:
                min_dur, max_dur = 28.0, 58.0
            elif target <= 75:
                min_dur, max_dur = 45.0, 80.0
            elif target <= 100:
                min_dur, max_dur = 70.0, 105.0
            elif target <= 115:
                min_dur, max_dur = 82.0, 120.0
            elif target <= 140:
                min_dur, max_dur = 95.0, 140.0
            else:
                t_cap = min(180.0, float(target))
                min_dur = min(145.0, max(10.0, round(t_cap * 0.72, 2)))
                max_dur = min(180.0, max(t_cap, t_cap + 12.0))
            if strict_short:
                min_dur = min(min_dur, 35.0)
                max_dur = min(max_dur, 58.5)
            return CandidateConfig(
                min_duration=min_dur,
                max_duration=max_dur,
                target_duration=target,
            )
        min_dur = float(settings.clip_min_duration)
        max_dur = float(settings.clip_max_duration)
        if strict_short:
            min_dur = min(min_dur, 35.0)
            max_dur = min(max_dur, 58.5)
        return CandidateConfig(
            min_duration=min_dur,
            max_duration=max_dur,
        )

    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        config = self._candidate_config(ctx)
        segment = self._segment_config or SegmentationConfig()
        settings = self._resolve_settings(ctx)
        return {
            "min_duration": config.min_duration,
            "max_duration": config.resolved_max(),
            "target_duration": config.target_duration,
            "strict_under_1min": bool(getattr(settings, "strict_under_1min", False)),
            "clickbait_hooks": bool(getattr(settings, "clickbait_hooks", False)),
            "lead_padding": config.lead_padding,
            "tail_padding": config.tail_padding,
            "sentence_pause": segment.sentence_pause_seconds,
            "topic_pause": segment.topic_pause_seconds,
            "max_unit_words": segment.max_unit_words,
        }

    def run(self, ctx: PipelineContext) -> CandidateResult:
        """Generate + rule-score candidates; resumable via cache + stage queue."""
        database_url = self._database_url or ctx.database_url
        init_db(database_url)
        cache = self._cache_for(ctx)
        key = self.cache_key(ctx)
        queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=database_url)

        if queue.is_done(self.name, self.version) and cache.exists(key):
            cached = cache.get(key)
            if isinstance(cached, dict):
                _logger.info("Candidates: skipping (already done) for %s", ctx.project_id)
                result = CandidateResult.model_validate(cached)
                result.skipped = True
                ctx.artifacts["candidates"] = result
                return result

        transcript = _resolve_transcript(
            ctx,
            cache=cache,
            settings=self._resolve_settings(ctx),
            database_url=database_url,
        )
        queue.mark_running(self.name, self.version)
        try:
            segmentation = segment_transcript(
                transcript, self._segment_config or SegmentationConfig()
            )
            media_duration = None
            ingest_result = ctx.artifacts.get("ingest")
            if isinstance(ingest_result, IngestResult) and ingest_result.media and ingest_result.media.duration:
                media_duration = float(ingest_result.media.duration)
            else:
                ingest_stage = IngestStage(cache=cache, database_url=database_url)
                cached_ingest = cache.get(ingest_stage.cache_key(ctx))
                if isinstance(cached_ingest, dict) and cached_ingest.get("media"):
                    media_duration = float(IngestResult.from_dict(cached_ingest).media.duration)
            if media_duration is None and transcript.segments:
                media_duration = float(transcript.segments[-1].end)
            effective_hash = f"{ctx.project_id[:12]}_{ctx.source_hash}" if ctx.project_id else ctx.source_hash
            cand_cfg = self._candidate_config(ctx)
            settings_resolved = self._resolve_settings(ctx)
            clickbait_mode = bool(getattr(settings_resolved, "clickbait_hooks", False))
            windows = generate_candidates(
                segmentation,
                source_hash=effective_hash,
                config=cand_cfg,
                media_duration=media_duration,
            )
            dialogue_hooks: list[Any] = []
            if clickbait_mode:
                from viralcut.intelligence.clickbait import generate_clickbait_anchored_windows

                anchored, dialogue_hooks = generate_clickbait_anchored_windows(
                    segmentation,
                    source_hash=effective_hash,
                    config=cand_cfg,
                    media_duration=media_duration,
                )
                seen_word_spans = {(w.first_word, w.last_word) for w in windows}
                for aw in anchored:
                    span_key = (aw.first_word, aw.last_word)
                    if span_key not in seen_word_spans:
                        seen_word_spans.add(span_key)
                        windows.append(aw)
                windows.sort(key=lambda w: (w.start, w.end))

            clips = windows_to_clips(windows)
            if bool(getattr(settings_resolved, "strict_under_1min", False)):
                clips = [
                    c.model_copy(update={"end": round(c.start + 59.0, 3)})
                    if (c.end - c.start) > 59.0
                    else c
                    for c in clips
                ]
            if self._rule_scorer is not None:
                scorer = self._rule_scorer
            elif cand_cfg.target_duration:
                from viralcut.intelligence.scoring_rules import RuleWeights
                t_dur = float(cand_cfg.target_duration)
                scorer = RuleScorer(
                    weights=RuleWeights(
                        ideal_duration=t_dur,
                        duration_sigma=max(20.0, round(t_dur * 0.35, 2)),
                    )
                )
            else:
                scorer = RuleScorer()
            scored = []
            for clip in clips:
                rule = scorer.score(clip)
                sub_scores = dict(rule.sub_scores)
                rationale = rule.rationale
                hook_caption: str | None = None
                retention_highlights: list[str] = []
                if clickbait_mode:
                    from viralcut.intelligence.clickbait import score_clickbait_retention

                    cb = score_clickbait_retention(
                        clip.text or "",
                        clip_start=clip.start,
                        clip_end=clip.end,
                        dialogue_hooks=dialogue_hooks,
                    )
                    sub_scores["clickbait_hook"] = cb.clickbait_hook
                    sub_scores["retention_arc"] = cb.retention_arc
                    sub_scores["dialogue_punch"] = cb.dialogue_punch
                    sub_scores["combined"] = round(
                        max(0.0, min(1.0, 0.58 * float(sub_scores.get("combined", 0.0)) + 0.42 * cb.combined_bonus)),
                        4,
                    )
                    hook_caption = cb.hook_caption or None
                    retention_highlights = cb.retention_highlights
                    if cb.reasons:
                        rationale = f"{rationale} | retention hooks: {'; '.join(cb.reasons)}"
                scored.append(
                    clip.model_copy(
                        update={
                            "scores": sub_scores,
                            "rationale": rationale,
                            "hook_caption": hook_caption,
                            "retention_highlights": retention_highlights,
                        }
                    )
                )
            result = CandidateResult(
                candidates=scored,
                unit_count=segmentation.unit_count,
                word_count=segmentation.word_count,
            )
            cache.set(key, result.model_dump(mode="json"))
            _persist_candidates(ctx.project_id, scored, database_url=database_url)
        except Exception as exc:
            queue.mark_failed(self.name, self.version, str(exc))
            raise
        queue.mark_done(self.name, self.version)
        ctx.artifacts["candidates"] = result
        _logger.info(
            "Candidates: %d windows from %d units (%d words)",
            result.count,
            result.unit_count,
            result.word_count,
        )
        return result


class RankStage(PipelineStage):
    """Merge optional LLM judgement, apply diversity, persist the final top-N."""

    name = "rank"
    version = "1.0.0"

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
        scorer: CandidateScorer | None = None,
        router: LLMRouter | None = None,
        diversity_config: DiversityConfig | None = None,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url
        self._scorer = scorer
        self._router = router
        self._diversity_config_override = diversity_config

    def _resolve_settings(self, ctx: PipelineContext) -> Settings:
        return self._settings or ctx.settings

    def _cache_for(self, ctx: PipelineContext) -> StageCache:
        return self._cache or ctx.cache

    def _diversity_config(self, ctx: PipelineContext) -> DiversityConfig:
        if self._diversity_config_override is not None:
            return self._diversity_config_override
        settings = self._resolve_settings(ctx)
        return DiversityConfig(
            top_n=settings.clip_count,
            max_overlap_ratio=settings.clip_max_overlap_ratio,
            similarity_threshold=settings.clip_similarity_threshold,
        )

    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        diversity = self._diversity_config(ctx)
        settings = self._resolve_settings(ctx)
        active_model = (
            settings.openrouter_model
            if settings.llm_provider == "openrouter"
            else (settings.llm_model or "")
        )
        database_url = ctx.database_url or settings.resolved_database_url()
        analytics_sig: dict[str, Any] = {}
        try:
            from viralcut.projects.db import get_analytics_summary, session_scope

            with session_scope(database_url) as session:
                summary = get_analytics_summary(session)
            total = int(summary.get("total_records", 0) or 0)
            if total >= 2 and summary.get("preferred_duration"):
                analytics_sig = {
                    "total": total,
                    "preferred_duration": summary.get("preferred_duration"),
                }
        except Exception as exc:
            _logger.debug("Analytics cache key signature skipped for %s: %s", ctx.project_id, exc)
        return {
            "top_n": diversity.top_n,
            "max_overlap_ratio": diversity.max_overlap_ratio,
            "similarity_threshold": diversity.similarity_threshold,
            "provider": settings.llm_provider,
            "model": active_model,
            "local_only": settings.local_only,
            "llm_weight": settings.llm_weight,
            "visual_ranking_weight": float(getattr(settings, "visual_ranking_weight", 0.0) or 0.0),
            "target_clip_duration": settings.target_clip_duration,
            "strict_under_1min": bool(getattr(settings, "strict_under_1min", False)),
            "clickbait_hooks": bool(getattr(settings, "clickbait_hooks", False)),
            "analytics_feedback": analytics_sig,
        }

    def _resolve_candidates(self, ctx: PipelineContext) -> CandidateResult:
        existing = ctx.artifacts.get("candidates")
        if isinstance(existing, CandidateResult):
            return existing

        candidate_stage = CandidateStage(
            cache=self._cache_for(ctx),
            settings=self._resolve_settings(ctx),
            database_url=self._database_url or ctx.database_url,
        )
        cached = self._cache_for(ctx).get(candidate_stage.cache_key(ctx))
        if isinstance(cached, dict) and cached.get("candidates") is not None:
            return CandidateResult.model_validate(cached)
        raise ViralCutError(
            "No candidates available; run the candidate stage before ranking."
        )

    def _resolve_scorer(self, ctx: PipelineContext) -> CandidateScorer:
        if self._scorer is not None:
            return self._scorer
        settings = self._resolve_settings(ctx)
        router = self._router or LLMRouter.from_settings(settings)
        target = getattr(settings, "target_clip_duration", None)
        if target:
            from viralcut.intelligence.scoring_rules import RuleWeights

            t_dur = min(180.0, float(target))
            rule_scorer = RuleScorer(
                weights=RuleWeights(
                    ideal_duration=t_dur,
                    duration_sigma=max(20.0, round(t_dur * 0.35, 2)),
                )
            )
        else:
            rule_scorer = RuleScorer()
        return CandidateScorer(
            router=router,
            rule_scorer=rule_scorer,
            cache=self._cache_for(ctx),
            llm_weight=settings.llm_weight,
        )

    def run(self, ctx: PipelineContext) -> RankResult:
        """Rank candidates; resumable via cache + stage queue."""
        database_url = self._database_url or ctx.database_url
        init_db(database_url)
        cache = self._cache_for(ctx)
        key = self.cache_key(ctx)
        queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=database_url)

        if queue.is_done(self.name, self.version) and cache.exists(key):
            cached = cache.get(key)
            if isinstance(cached, dict):
                _logger.info("Rank: skipping (already done) for %s", ctx.project_id)
                result = RankResult.model_validate(cached)
                result.skipped = True
                ctx.artifacts["rank"] = result
                return result

        candidate_result = self._resolve_candidates(ctx)
        scorer = self._resolve_scorer(ctx)
        queue.mark_running(self.name, self.version)
        try:
            settings = self._resolve_settings(ctx)
            visual_art = ctx.artifacts.get("visual_analysis")
            effective_hash = f"{ctx.project_id[:12]}_{ctx.source_hash}" if ctx.project_id else ctx.source_hash
            outcome = scorer.score(
                candidate_result.candidates,
                source_hash=effective_hash,
                visual_analysis=visual_art,
                visual_weight=float(getattr(settings, "visual_ranking_weight", 0.0) or 0.0),
            )

            # Analytics feedback loop: if historical analytics show a strong winning duration
            # preference, apply a small bounded affinity adjustment without overpowering core signals.
            adjusted_candidates = list(outcome.candidates)
            if bool(getattr(self._resolve_settings(ctx), "clickbait_hooks", False)):
                from viralcut.intelligence.clickbait import score_clickbait_retention

                boosted: list[CandidateClip] = []
                for cand in adjusted_candidates:
                    new_scores = dict(cand.scores)
                    if "clickbait_hook" in new_scores and "retention_arc" in new_scores and cand.hook_caption:
                        cb_bonus = (
                            0.50 * float(new_scores.get("clickbait_hook", 0.0))
                            + 0.30 * float(new_scores.get("retention_arc", 0.0))
                            + 0.20 * float(new_scores.get("dialogue_punch", 0.0))
                        )
                        hook_caption = cand.hook_caption
                        highlights = list(cand.retention_highlights)
                        reasons_note = ""
                    else:
                        cb = score_clickbait_retention(
                            cand.text or "",
                            clip_start=cand.start,
                            clip_end=cand.end,
                        )
                        new_scores["clickbait_hook"] = cb.clickbait_hook
                        new_scores["retention_arc"] = cb.retention_arc
                        new_scores["dialogue_punch"] = cb.dialogue_punch
                        cb_bonus = cb.combined_bonus
                        hook_caption = cb.hook_caption or cand.hook_caption
                        highlights = cb.retention_highlights or list(cand.retention_highlights)
                        reasons_note = f" | retention hooks: {'; '.join(cb.reasons)}" if cb.reasons else ""

                    base_final = float(new_scores.get("final", new_scores.get("combined", 0.0)))
                    new_scores["final"] = round(max(0.0, min(1.0, 0.58 * base_final + 0.42 * cb_bonus)), 4)
                    rationale = cand.rationale or ""
                    if reasons_note and "retention hooks:" not in rationale:
                        rationale = f"{rationale}{reasons_note}".strip()
                    boosted.append(
                        cand.model_copy(
                            update={
                                "scores": new_scores,
                                "rationale": rationale or None,
                                "hook_caption": hook_caption,
                                "retention_highlights": highlights,
                            }
                        )
                    )
                adjusted_candidates = boosted
            try:
                from viralcut.projects.db import get_analytics_summary

                with session_scope(database_url) as session:
                    summary = get_analytics_summary(session)
                pref_dur = summary.get("preferred_duration")
                if summary.get("total_records", 0) >= 2 and pref_dur:
                    tuned: list[CandidateClip] = []
                    for cand in adjusted_candidates:
                        dur = max(1.0, cand.end - cand.start)
                        diff = abs(dur - float(pref_dur))
                        # +/- 0.05 bounded boost when clip duration matches winning videos
                        boost = max(-0.03, 0.05 * (1.0 - min(1.0, diff / 30.0)))
                        new_scores = dict(cand.scores)
                        new_scores["analytics_boost"] = round(boost, 4)
                        new_scores["final"] = round(max(0.0, min(1.0, new_scores.get("final", 0.0) + boost)), 4)
                        tuned.append(cand.model_copy(update={"scores": new_scores}))
                    adjusted_candidates = tuned
            except Exception as exc:
                _logger.warning("Analytics feedback boost failed/skipped for %s: %s", ctx.project_id, exc)

            diversity = self._diversity_config(ctx)
            selection = select_diverse(adjusted_candidates, diversity)
            result = RankResult(
                candidates=selection.selected,
                scoring_path=outcome.path.value,
                llm_used=outcome.llm_used,
                llm_reason=outcome.llm_reason,
                llm_coverage=outcome.llm_coverage,
            )
            cache.set(key, result.model_dump(mode="json"))
            _persist_candidates(ctx.project_id, result.candidates, database_url=database_url)
        except Exception as exc:
            queue.mark_failed(self.name, self.version, str(exc))
            raise
        queue.mark_done(self.name, self.version)
        ctx.artifacts["rank"] = result
        _logger.info(
            "Rank: selected %d/%d clips via %s",
            result.count,
            len(candidate_result.candidates),
            result.scoring_path,
        )
        return result
