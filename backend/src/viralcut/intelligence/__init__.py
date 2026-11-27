"""Intelligence layer: segmentation, candidate generation, scoring, diversity.

Pipeline flow (fully offline by default)::

    Transcript -> segment_transcript -> generate_candidates
               -> RuleScorer (+ optional LLMRouter judgement via CandidateScorer)
               -> select_diverse -> final top-N CandidateClips

The LLM (see :mod:`viralcut.intelligence.llm`) is an optional accelerator only;
the deterministic rule scorer is the guaranteed final fallback.
"""

from __future__ import annotations

from viralcut.intelligence.candidates import (
    CandidateConfig,
    CandidateWindow,
    generate_candidates,
    snap_to_words,
    windows_to_clips,
)
from viralcut.intelligence.diversity import (
    DiversityConfig,
    DiversityResult,
    select_diverse,
)
from viralcut.intelligence.llm import LLMJudgement, LLMRouter
from viralcut.intelligence.metadata import SocialMetadata, generate_social_metadata
from viralcut.intelligence.scoring import (
    CandidateScorer,
    ScoringOutcome,
    ScoringPath,
)
from viralcut.intelligence.scoring_rules import RuleScorer, RuleWeights
from viralcut.intelligence.segmenter import (
    SegmentationConfig,
    SegmentationResult,
    segment_transcript,
)
from viralcut.intelligence.stage import CandidateStage, RankStage

__all__ = [
    "CandidateConfig",
    "CandidateScorer",
    "CandidateStage",
    "CandidateWindow",
    "DiversityConfig",
    "DiversityResult",
    "LLMJudgement",
    "LLMRouter",
    "RankStage",
    "RuleScorer",
    "RuleWeights",
    "ScoringOutcome",
    "ScoringPath",
    "SegmentationConfig",
    "SegmentationResult",
    "SocialMetadata",
    "generate_social_metadata",
    "generate_candidates",
    "segment_transcript",
    "select_diverse",
    "snap_to_words",
    "windows_to_clips",
]
