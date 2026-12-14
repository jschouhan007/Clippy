"""Scoring orchestration: merge deterministic rules with optional LLM judgement.

Wraps :mod:`viralcut.intelligence.scoring_rules` and
:mod:`viralcut.intelligence.llm` into one deterministic-friendly entry point:

1. Every candidate is always scored by the rule scorer (the offline baseline).
2. When an LLM is *available* (configured, and not blocked by ``local_only``) its
   per-index judgement is merged in as an accelerator. The judge may only map
   candidate indices → scores/labels — it never supplies timing or code.
3. LLM responses are cached via :class:`~viralcut.core.cache.StageCache`, keyed by
   ``(prompt version, candidate-set hash, provider, model)`` so reruns are cheap
   and deterministic (zero further calls when the candidate set is unchanged).

If the LLM is unavailable or returns anything invalid, the rule scores stand
alone and the outcome reports the reason (``path="rules"``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
import re
from typing import Any

from viralcut.core.cache import CacheKey, StageCache
from viralcut.core.logging import get_logger
from viralcut.core.schemas import CandidateClip
from viralcut.intelligence.llm import (
    PROMPT_VERSION,
    CandidateExcerpt,
    LLMJudgement,
    LLMRouter,
    candidate_set_hash,
)
from viralcut.intelligence.scoring_rules import RuleScore, RuleScorer

__all__ = [
    "DEFAULT_LLM_WEIGHT",
    "CandidateScorer",
    "ScoringOutcome",
    "ScoringPath",
]

_logger = get_logger("intelligence.scoring")

#: Default blend weight for the LLM signal when merged with rule scores.
DEFAULT_LLM_WEIGHT = 0.45


class ScoringPath(StrEnum):
    """Which scoring path produced the final ranking."""

    RULES = "rules"
    LLM = "llm"


@dataclass
class ScoringOutcome:
    """Result of scoring a candidate set."""

    candidates: list[CandidateClip]
    path: ScoringPath
    llm_used: bool
    llm_reason: str | None = None
    llm_coverage: int = 0
    rule_scores: dict[str, RuleScore] = field(default_factory=dict)
    visual_status: str = "not_available"

    def sorted_candidates(self) -> list[CandidateClip]:
        """Return candidates ordered by their final score (descending, stable)."""
        return sorted(
            self.candidates,
            key=lambda candidate: candidate.scores.get("final", 0.0),
            reverse=True,
        )


class CandidateScorer:
    """Combine rule sub-scores with optional LLM judgement into a final score."""

    def __init__(
        self,
        *,
        router: LLMRouter | None = None,
        rule_scorer: RuleScorer | None = None,
        cache: StageCache | None = None,
        cache_namespace: str = "llm_judge",
        prompt_version: str = PROMPT_VERSION,
        llm_weight: float = DEFAULT_LLM_WEIGHT,
    ) -> None:
        self._router = router
        self._rule_scorer = rule_scorer or RuleScorer()
        self._cache = cache
        self._cache_namespace = cache_namespace
        self._prompt_version = prompt_version
        self._llm_weight = max(0.0, min(1.0, llm_weight))

    # -- cache ----------------------------------------------------------
    def _llm_cache_key(self, candidate_hash: str) -> CacheKey:
        router = self._router
        return CacheKey.from_params(
            source_hash=candidate_hash,
            stage_name=self._cache_namespace,
            stage_version=self._prompt_version,
            params={
                "provider": router.provider if router else "none",
                "model": (router.model or "") if router else "",
            },
        )

    def _load_cached_judgement(self, candidate_hash: str) -> LLMJudgement | None:
        if self._cache is None:
            return None
        cached = self._cache.get(self._llm_cache_key(candidate_hash))
        if not isinstance(cached, dict):
            return None
        try:
            return LLMJudgement.model_validate(cached)
        except Exception:
            return None

    def _store_judgement(self, candidate_hash: str, judgement: LLMJudgement) -> None:
        if self._cache is None:
            return
        self._cache.set(self._llm_cache_key(candidate_hash), judgement.model_dump(mode="json"))

    # -- scoring --------------------------------------------------------
    def score(
        self,
        candidates: Sequence[CandidateClip],
        *,
        source_hash: str = "",
        visual_analysis: Any = None,
        visual_weight: float = 0.0,
    ) -> ScoringOutcome:
        """Score ``candidates``; deterministic given the same inputs + LLM cache."""
        ordered = list(candidates)
        rule_scores: dict[str, RuleScore] = {}
        for candidate in ordered:
            rule_scores[candidate.id] = self._rule_scorer.score(candidate)

        judgement, reason = self._obtain_judgement(ordered, source_hash)
        llm_used = judgement is not None and len(judgement.scores) > 0
        path = ScoringPath.LLM if llm_used else ScoringPath.RULES
        by_index = judgement.by_index() if judgement is not None else {}

        vis_frames = []
        vis_status = "not_available"
        if visual_analysis is not None:
            vis_status = str(getattr(visual_analysis, "status", "not_available") or "not_available")
            if vis_status == "completed":
                vis_frames = [
                    f for f in (getattr(visual_analysis, "frames", None) or []) if getattr(f, "t_sec", None) is not None
                ]
        eff_vis_weight = max(0.0, min(0.35, float(visual_weight or 0.0)))

        merged: list[CandidateClip] = []
        coverage = 0
        for index, candidate in enumerate(ordered):
            rule = rule_scores[candidate.id]
            scores = dict(rule.sub_scores)
            scores["rule"] = rule.combined
            rationale = rule.rationale
            judgement_item = by_index.get(index)
            if judgement_item is not None:
                coverage += 1
                blended = (
                    (1.0 - self._llm_weight) * rule.combined
                    + self._llm_weight * judgement_item.score
                )
                scores["llm_score"] = judgement_item.score
                if judgement_item.hook_quality is not None:
                    scores["llm_hook"] = judgement_item.hook_quality
                if judgement_item.clarity is not None:
                    scores["llm_clarity"] = judgement_item.clarity
                if judgement_item.emotion is not None:
                    scores["llm_emotion"] = judgement_item.emotion
                if judgement_item.value is not None:
                    scores["llm_value"] = judgement_item.value
                scores["final"] = _clamp(blended)
                label = judgement_item.label or "llm"
                note = judgement_item.reason or ""
                rationale = f"{rule.rationale} | llm({label}): {note}".strip()
            else:
                scores["final"] = _clamp(rule.combined)

            if vis_frames:
                vis_score, evidence = _score_visual_alignment(candidate, vis_frames)
                scores["visual_relevance"] = vis_score
                if eff_vis_weight > 0.0:
                    scores["final"] = _clamp(
                        (1.0 - eff_vis_weight) * scores["final"] + eff_vis_weight * vis_score
                    )
                if evidence:
                    rationale = f"{rationale} | visual: {evidence}".strip()

            merged.append(
                candidate.model_copy(
                    update={
                        "scores": scores,
                        "rationale": rationale,
                    }
                )
            )

        if llm_used and coverage < len(ordered):
            _logger.info(
                "LLM judgement covered %d/%d candidates; rest use rule scores",
                coverage,
                len(ordered),
            )
        if not llm_used and reason:
            _logger.info("Scoring used deterministic rules only: %s", reason)

        return ScoringOutcome(
            candidates=merged,
            path=path,
            llm_used=llm_used,
            llm_reason=reason,
            llm_coverage=coverage,
            rule_scores=rule_scores,
            visual_status=vis_status,
        )

    def _obtain_judgement(
        self,
        candidates: list[CandidateClip],
        source_hash: str,
    ) -> tuple[LLMJudgement | None, str | None]:
        """Return ``(judgement, reason)``; reason is set when falling back."""
        router = self._router
        if router is None:
            return None, "no llm router configured"
        reason = router.unavailability_reason()
        if reason is not None:
            return None, reason

        excerpts = [
            CandidateExcerpt(index=index, text=candidate.text or "")
            for index, candidate in enumerate(candidates)
        ]
        candidate_hash = candidate_set_hash(excerpts)

        cached = self._load_cached_judgement(candidate_hash)
        if cached is not None:
            _logger.info("LLM judgement: using cached response")
            return cached, None

        judgement = router.judge(candidates)
        if judgement is None:
            return None, "llm call failed or returned invalid output"
        self._store_judgement(candidate_hash, judgement)
        return judgement, None


def _score_visual_alignment(candidate: CandidateClip, frames: list[Any]) -> tuple[float, str]:
    """Compare candidate transcript window against local-timestamped visual observations."""
    matching = [
        f for f in frames if (candidate.start - 1.2) <= float(f.t_sec) <= (candidate.end + 1.2)
    ]
    if not matching:
        return 0.5, ""

    cand_tokens = {
        w.lower()
        for w in re.findall(r"[a-zA-Z0-9]{4,}", candidate.text or "")
    }
    vis_tokens: set[str] = set()
    snippets: list[str] = []
    for f in matching:
        for obj in (getattr(f, "salient_objects", None) or []):
            vis_tokens.update(w.lower() for w in re.findall(r"[a-zA-Z0-9]{4,}", str(obj)))
        for obs in (getattr(f, "observations", None) or []):
            desc = str(getattr(obs, "description", "") or "")
            vis_tokens.update(w.lower() for w in re.findall(r"[a-zA-Z0-9]{4,}", desc))
            if desc and len(snippets) < 2:
                snippets.append(f"@{float(f.t_sec):.1f}s {desc[:80]}")

    overlap = len(cand_tokens & vis_tokens) if (cand_tokens and vis_tokens) else 0
    base = 0.55 + min(0.20, 0.06 * len(matching)) + min(0.25, 0.08 * overlap)
    return round(_clamp(base), 4), "; ".join(snippets)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))
