"""Diversity and overlap filtering for the final clip selection.

Given scored candidates, pick a final top-N set that:

* **does not overlap** beyond a configurable fraction of the shorter clip, and
* is **reasonably diverse** — near-duplicate speech (high token overlap) is
  suppressed and the selection is spread across the timeline.

The algorithm is a deterministic greedy selection ordered by final score, so the
same inputs always yield the same output. All thresholds are configurable via
:class:`DiversityConfig` (default top-N is 5, within the requested 3-5 range).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from viralcut.core.schemas import CandidateClip

__all__ = [
    "DiversityConfig",
    "DiversityResult",
    "jaccard_similarity",
    "overlap_ratio",
    "select_diverse",
]

_TOKEN_RE = re.compile(r"[A-Za-z0-9']+")


@dataclass(frozen=True)
class DiversityConfig:
    """Tunable diversity / overlap thresholds."""

    #: Maximum number of clips to select.
    top_n: int = 5
    #: Max allowed temporal overlap, as a fraction of the shorter clip.
    max_overlap_ratio: float = 0.25
    #: Token-set Jaccard similarity above which two clips are near-duplicates.
    similarity_threshold: float = 0.6
    #: Minimum gap (seconds) between selected clip starts (0 disables the gap).
    min_temporal_gap_seconds: float = 0.0
    #: Soft limit on how many clips may share a coarse timeline bin (0 = no cap).
    max_per_time_bin: int = 0
    #: Bin width (seconds) used by ``max_per_time_bin``.
    time_bin_seconds: float = 300.0


@dataclass
class DiversityResult:
    """The selected subset plus rejection diagnostics."""

    selected: list[CandidateClip]
    rejected_ids: list[str]

    @property
    def count(self) -> int:
        return len(self.selected)


def _final_score(candidate: CandidateClip) -> float:
    return float(candidate.scores.get("final", candidate.scores.get("rule", 0.0)))


_STOPWORDS_TOPIC = frozenset({
    "the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "at", "for",
    "with", "is", "are", "was", "were", "be", "been", "being", "it", "this",
    "that", "these", "those", "i", "you", "he", "she", "we", "they", "me",
    "him", "her", "us", "them", "my", "your", "his", "its", "our", "their",
    "as", "by", "from", "up", "down", "out", "over", "do", "does", "did",
    "so", "if", "then", "than", "too", "very", "just", "can", "will", "would",
    "what", "why", "how", "when", "where", "who", "have", "has", "had",
})


def _tokens(text: str | None) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text or "")}


def _topic_tokens(text: str | None) -> set[str]:
    """Content-bearing tokens (stopwords excluded) for topic deduplication."""
    return {t for t in _tokens(text) if t not in _STOPWORDS_TOPIC and len(t) > 2}


def jaccard_similarity(text_a: str | None, text_b: str | None) -> float:
    """Return the token-set Jaccard similarity of two texts (0..1)."""
    tokens_a = _tokens(text_a)
    tokens_b = _tokens(text_b)
    if not tokens_a and not tokens_b:
        return 0.0
    union = tokens_a | tokens_b
    if not union:
        return 0.0
    raw = len(tokens_a & tokens_b) / len(union)
    # Also compute content-word Jaccard to catch paraphrased duplicate topics
    topic_a = _topic_tokens(text_a)
    topic_b = _topic_tokens(text_b)
    if len(topic_a) >= 4 and len(topic_b) >= 4:
        topic_union = topic_a | topic_b
        topic_sim = len(topic_a & topic_b) / len(topic_union) if topic_union else 0.0
        return max(raw, topic_sim)
    return raw


def overlap_ratio(a: CandidateClip, b: CandidateClip) -> float:
    """Return the temporal overlap of two clips as fraction of the shorter one."""
    intersection = min(a.end, b.end) - max(a.start, b.start)
    if intersection <= 0.0:
        return 0.0
    shorter = min(a.end - a.start, b.end - b.start)
    if shorter <= 0.0:
        return 0.0
    return intersection / shorter


def _time_bin(candidate: CandidateClip, bin_seconds: float) -> int:
    if bin_seconds <= 0:
        return 0
    return int(candidate.start // bin_seconds)


def select_diverse(
    candidates: list[CandidateClip],
    config: DiversityConfig | None = None,
) -> DiversityResult:
    """Select a diverse, non-overlapping top-N subset of ``candidates``.

    Deterministic: ties in score are broken by earlier start time then by id.
    """
    resolved = config or DiversityConfig()
    if resolved.top_n <= 0:
        return DiversityResult(selected=[], rejected_ids=[c.id for c in candidates])

    ranked = sorted(
        candidates,
        key=lambda candidate: (-_final_score(candidate), candidate.start, candidate.id),
    )

    selected: list[CandidateClip] = []
    rejected: list[str] = []
    bin_counts: dict[int, int] = {}

    for candidate in ranked:
        if len(selected) >= resolved.top_n:
            rejected.append(candidate.id)
            continue

        conflict = False
        for chosen in selected:
            if overlap_ratio(candidate, chosen) > resolved.max_overlap_ratio:
                conflict = True
                break
            if jaccard_similarity(candidate.text, chosen.text) > resolved.similarity_threshold:
                conflict = True
                break
            if (
                resolved.min_temporal_gap_seconds > 0.0
                and abs(candidate.start - chosen.start) < resolved.min_temporal_gap_seconds
            ):
                conflict = True
                break

        if not conflict and resolved.max_per_time_bin > 0:
            bucket = _time_bin(candidate, resolved.time_bin_seconds)
            if bin_counts.get(bucket, 0) >= resolved.max_per_time_bin:
                conflict = True

        if conflict:
            rejected.append(candidate.id)
            continue

        selected.append(candidate)
        bucket = _time_bin(candidate, resolved.time_bin_seconds)
        bin_counts[bucket] = bin_counts.get(bucket, 0) + 1

    selected.sort(key=lambda candidate: candidate.start)
    return DiversityResult(selected=selected, rejected_ids=rejected)
