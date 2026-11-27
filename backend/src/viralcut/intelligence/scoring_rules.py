"""Transparent, deterministic rule-based scorer for candidate clips.

This is the **final offline fallback** for ranking: it needs no API key, no
network and no model, and always produces the same scores for the same input.
The LLM router (see :mod:`viralcut.intelligence.llm`) is only ever an
*accelerator* on top of these signals.

Weighting follows the product blueprint's initial ranking model, mapped onto the
signals we can compute from the transcript alone::

    hook         0.20   strong opening hook / curiosity
    completeness 0.20   complete thought / payoff (ends & starts on boundary)
    emotion      0.15   emotional / entertainment words + exclamations
    information  0.15   useful info: numbers, content density, lexical variety
    clarity      0.10   context independence (few pronouns + few fillers)
    delivery     0.10   pacing proxy from speech rate (audio energy unavailable)
    length_fit   0.05   closeness to the ideal clip duration

Two multiplicative-style penalties are then subtracted:

    filler     penalises ``um/uh/like/you know`` filler density
    repetition penalises repeated adjacent word pairs (near-duplicate speech)

The combined score is clamped to ``[0, 1]``. All thresholds are documented on
:class:`RuleWeights` and :class:`RuleScorer`. Visual-engagement weighting from the
blueprint is intentionally omitted here (no vision stage yet); it is a
reserved signal for a later subtask.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field

from viralcut.core.schemas import CandidateClip

__all__ = [
    "TEXT_FEATURE_NAMES",
    "RuleScore",
    "RuleScorer",
    "RuleWeights",
    "score_candidates",
]

_WORD_RE = re.compile(r"[A-Za-z0-9']+")
_TERMINAL_PUNCTUATION = frozenset(".!?…。।")

#: Opening phrasing that tends to make a strong hook.
_HOOK_PHRASES = (
    "the truth is",
    "the secret",
    "nobody tells you",
    "no one tells you",
    "here's why",
    "here is why",
    "here's the thing",
    "here is the thing",
    "the biggest mistake",
    "most people",
    "what if",
    "imagine",
    "let me tell you",
    "let me explain",
    "the problem is",
    "the reason",
    "listen",
    "look",
)
#: Discourse markers that signal the clip starts mid-thought (weak hook).
_CONTINUATION_OPENERS = frozenset(
    {"and", "but", "so", "because", "then", "also", "um", "uh", "yeah", "okay", "well", "right"}
)
#: Question/curiosity cue words.
_CURIOSITY_WORDS = frozenset(
    {"who", "what", "why", "how", "when", "where", "which", "secret", "truth", "reason"}
)
#: Emotional / intensity vocabulary.
_EMOTION_WORDS = frozenset(
    {
        "amazing",
        "awesome",
        "incredible",
        "unbelievable",
        "shocking",
        "insane",
        "crazy",
        "wild",
        "huge",
        "massive",
        "terrible",
        "awful",
        "horrible",
        "disaster",
        "nightmare",
        "heartbreaking",
        "inspiring",
        "powerful",
        "love",
        "hate",
        "fear",
        "angry",
        "funny",
        "hilarious",
        "exciting",
        "unreal",
        "mindblowing",
        "breakthrough",
        "genius",
        "stupid",
    }
)
#: Filler words that reduce clarity and pace.
_FILLER_WORDS = frozenset(
    {"um", "uh", "erm", "ah", "like", "basically", "literally", "actually", "sorta", "kinda"}
)
#: Multi-word fillers checked against normalised text.
_FILLER_PHRASES = ("you know", "i mean", "kind of", "sort of")
#: Stopwords excluded from the "content word" density signal.
_STOPWORDS = frozenset(
    {
        "the", "a", "an", "and", "or", "but", "to", "of", "in", "on", "at", "for",
        "with", "is", "are", "was", "were", "be", "been", "being", "it", "this",
        "that", "these", "those", "i", "you", "he", "she", "we", "they", "me",
        "him", "her", "us", "them", "my", "your", "his", "its", "our", "their",
        "as", "by", "from", "up", "down", "out", "over", "do", "does", "did",
        "so", "if", "then", "than", "too", "very", "just", "can", "will", "would",
    }
)
#: Context-dependent pronouns that make a clip less self-contained.
_CONTEXT_PRONOUNS = frozenset(
    {"he", "she", "they", "it", "this", "that", "these", "those", "him", "her", "them", "there"}
)

#: Names of the transcript-derived features this scorer emits (for docs/tests).
TEXT_FEATURE_NAMES = (
    "hook",
    "completeness",
    "emotion",
    "information",
    "clarity",
    "delivery",
    "length_fit",
    "complete_thought",
    "strong_opening",
    "context_completeness",
    "filler_penalty",
    "repetition_penalty",
)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class RuleWeights:
    """Weights and reference points for the deterministic scorer.

    ``hook``, ``completeness``, ``emotion``, ``information``, ``clarity``,
    ``delivery`` and ``length_fit`` are additive weights (they sum to 1.0).
    ``filler`` and ``repetition`` are subtraction weights for the penalties.
    """

    hook: float = 0.20
    completeness: float = 0.20
    emotion: float = 0.15
    information: float = 0.15
    clarity: float = 0.10
    delivery: float = 0.10
    length_fit: float = 0.05
    filler: float = 0.6
    repetition: float = 0.6
    #: Ideal speech rate (words/second) used by the pacing proxy.
    ideal_speech_rate: float = 2.4
    #: Tolerance for the speech-rate gaussian.
    speech_rate_sigma: float = 1.3
    #: Ideal clip duration (seconds) for the length-fit signal.
    ideal_duration: float = 30.0
    #: Tolerance for the length-fit gaussian.
    duration_sigma: float = 20.0

    def additive_total(self) -> float:
        """Return the sum of the additive weights.

        This is ``0.95``: the blueprint's ``0.05`` visual-engagement weight is
        reserved for a later vision stage, so transcript-only scoring tops out
        just below ``1.0`` (the combined score is still clamped to ``[0, 1]``).
        """
        return (
            self.hook
            + self.completeness
            + self.emotion
            + self.information
            + self.clarity
            + self.delivery
            + self.length_fit
        )


@dataclass
class RuleScore:
    """The deterministic score for one candidate."""

    sub_scores: dict[str, float]
    combined: float
    rationale: str
    flags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Features:
    """Intermediate text/timing features extracted from a candidate."""

    word_count: int
    char_count: int
    duration: float
    num_sentences: int
    ends_sentence: bool
    starts_sentence: bool
    question_count: int
    exclamation_count: int
    hook_hits: int
    curiosity_hits: int
    emotion_hits: int
    filler_hits: int
    context_pronoun_hits: int
    number_hits: int
    content_ratio: float
    lexical_diversity: float
    repetition_ratio: float
    first_words: tuple[str, ...]


def _extract_features(candidate: CandidateClip, words_raw: list[str]) -> _Features:
    text = (candidate.text or "").strip()
    lowered = text.lower()
    words_lower = [w.lower() for w in words_raw]
    word_count = max(1, len(words_lower))

    duration = max(0.0, candidate.end - candidate.start)
    question_count = text.count("?")
    exclamation_count = text.count("!")
    num_sentences = sum(text.count(ch) for ch in _TERMINAL_PUNCTUATION) or 1
    ends_sentence = bool(text) and text.rstrip()[-1] in _TERMINAL_PUNCTUATION
    first_char = text[0] if text else ""
    starts_sentence = (not words_lower) or first_char.isupper()

    first_words = tuple(words_lower[:12])

    hook_hits = sum(1 for phrase in _HOOK_PHRASES if phrase in lowered[:80])
    if any(word in _CURIOSITY_WORDS for word in first_words):
        hook_hits += 1
    if len(first_words) >= 2 and " ".join(first_words[:2]) in {
        "and then", "and so", "but then", "so yeah", "yeah so", "you know", "i mean",
    }:
        hook_hits -= 1
    if words_lower and words_lower[0] in _CONTINUATION_OPENERS:
        hook_hits -= 1

    curiosity_hits = sum(1 for word in words_lower if word in _CURIOSITY_WORDS)
    emotion_hits = sum(1 for word in words_lower if word in _EMOTION_WORDS)
    filler_hits = sum(1 for word in words_lower if word in _FILLER_WORDS)
    filler_hits += sum(1 for phrase in _FILLER_PHRASES if phrase in lowered)
    context_pronoun_hits = sum(1 for word in words_lower if word in _CONTEXT_PRONOUNS)
    number_hits = sum(1 for token in words_raw if any(ch.isdigit() for ch in token))

    content_words = [word for word in words_lower if word not in _STOPWORDS]
    content_ratio = len(content_words) / word_count
    lexical_diversity = len(set(words_lower)) / word_count

    bigrams = list(itertools.pairwise(words_lower))
    if bigrams:
        repeats = len(bigrams) - len(set(bigrams))
        repetition_ratio = repeats / len(bigrams)
    else:
        repetition_ratio = 0.0

    return _Features(
        word_count=word_count,
        char_count=len(text),
        duration=duration,
        num_sentences=num_sentences,
        ends_sentence=ends_sentence,
        starts_sentence=starts_sentence,
        question_count=question_count,
        exclamation_count=exclamation_count,
        hook_hits=hook_hits,
        curiosity_hits=curiosity_hits,
        emotion_hits=emotion_hits,
        filler_hits=filler_hits,
        context_pronoun_hits=context_pronoun_hits,
        number_hits=number_hits,
        content_ratio=content_ratio,
        lexical_diversity=lexical_diversity,
        repetition_ratio=repetition_ratio,
        first_words=first_words,
    )


class RuleScorer:
    """Deterministic scorer producing documented sub-scores and a combined score."""

    def __init__(self, weights: RuleWeights | None = None) -> None:
        self.weights = weights or RuleWeights()

    # -- individual signals --------------------------------------------
    def _hook_score(self, features: _Features) -> float:
        score = 0.35
        score += 0.25 * features.hook_hits
        if features.question_count:
            score += 0.15
        if any(word in {"you", "your"} for word in features.first_words):
            score += 0.1
        if features.emotion_hits and features.first_words[:1] != ("",):
            # A strong opening often carries emotion early.
            score += 0.05 * min(features.emotion_hits, 2)
        return _clamp(score)

    def _completeness_score(self, features: _Features) -> float:
        score = 0.2
        if features.ends_sentence:
            score += 0.4
        if features.starts_sentence:
            score += 0.2
        if features.num_sentences >= 2:
            score += 0.15
        if features.word_count >= 20:
            score += 0.05
        return _clamp(score)

    def _emotion_score(self, features: _Features) -> float:
        density = features.emotion_hits / features.word_count
        score = _clamp(density * 24.0)
        score += 0.12 * min(features.exclamation_count, 2)
        return _clamp(score)

    def _information_score(self, features: _Features) -> float:
        number_signal = _clamp(features.number_hits / 4.0)
        content_signal = _clamp(features.content_ratio * 1.6)
        variety_signal = _clamp((features.lexical_diversity - 0.4) / 0.6)
        return _clamp(0.4 * number_signal + 0.35 * content_signal + 0.25 * variety_signal)

    def _clarity_score(self, features: _Features) -> float:
        pronoun_penalty = _clamp((features.context_pronoun_hits / features.word_count) * 6.0)
        filler_penalty = _clamp((features.filler_hits / features.word_count) * 8.0)
        return _clamp(1.0 - 0.5 * pronoun_penalty - 0.5 * filler_penalty)

    def _delivery_score(self, features: _Features) -> float:
        if features.duration <= 0.0:
            return 0.5
        rate = features.word_count / features.duration
        sigma = self.weights.speech_rate_sigma
        ideal = self.weights.ideal_speech_rate
        return _clamp(math.exp(-((rate - ideal) ** 2) / (2 * sigma * sigma)))

    def _length_fit_score(self, features: _Features) -> float:
        sigma = self.weights.duration_sigma
        ideal = self.weights.ideal_duration
        return _clamp(math.exp(-((features.duration - ideal) ** 2) / (2 * sigma * sigma)))

    def _filler_penalty(self, features: _Features) -> float:
        return _clamp((features.filler_hits / features.word_count) * 12.0)

    def _repetition_penalty(self, features: _Features) -> float:
        return _clamp(features.repetition_ratio * 4.0)

    def _complete_thought_score(self, features: _Features) -> float:
        """Score a clip on whether it forms a complete thought.

        High score when the clip starts with a capital letter and ends with
        terminal punctuation (a full thought), lower when only partial.
        """
        score = 0.3
        if features.starts_sentence and features.ends_sentence:
            score = 0.8
        elif features.starts_sentence or features.ends_sentence:
            score = 0.6
        if features.num_sentences >= 3:
            score = min(1.0, score + 0.1)
        return _clamp(score)

    def _strong_opening_score(self, features: _Features) -> float:
        """Score the strength of the clip's opening words.

        Strong hooks (questions, curiosity words, hook phrases) in the first
        3 words score highest; continuation openers score lowest.
        """
        if not features.first_words:
            return 0.4
        first_3 = features.first_words[:3]

        # Check for hook phrase in first few words
        first_text = " ".join(first_3)
        has_hook = any(phrase in first_text for phrase in _HOOK_PHRASES[:8])
        has_curiosity = any(w in _CURIOSITY_WORDS for w in first_3)

        if has_hook or has_curiosity:
            return 0.9
        # Strong verb or question word
        if features.question_count > 0:
            return 0.7
        if first_3[0] in _CONTINUATION_OPENERS:
            return 0.2
        return 0.4

    def _context_completeness_score(self, features: _Features) -> float:
        """Score whether the clip is self-contained (doesn't need external context).

        Penalises clips that start with unresolved pronouns or references.
        """
        score = 0.7
        # Penalise if first 5 words contain many context pronouns
        first_5 = features.first_words[:5]
        early_pronouns = sum(1 for w in first_5 if w in _CONTEXT_PRONOUNS)
        if early_pronouns >= 2:
            score -= 0.3
        elif early_pronouns == 1:
            score -= 0.1

        # Bonus if starts with a proper noun or specific topic introduction
        if features.starts_sentence and features.hook_hits >= 0:
            score += 0.1

        # Bonus if few overall context pronouns relative to word count
        pronoun_ratio = features.context_pronoun_hits / features.word_count
        if pronoun_ratio < 0.05:
            score += 0.1

        return _clamp(score)

    # -- public API -----------------------------------------------------
    def score(self, candidate: CandidateClip) -> RuleScore:
        """Score one candidate; deterministic and side-effect free."""
        words_raw = _WORD_RE.findall(candidate.text or "")
        features = _extract_features(candidate, words_raw)

        sub_scores = {
            "hook": self._hook_score(features),
            "completeness": self._completeness_score(features),
            "emotion": self._emotion_score(features),
            "information": self._information_score(features),
            "clarity": self._clarity_score(features),
            "delivery": self._delivery_score(features),
            "length_fit": self._length_fit_score(features),
            "complete_thought": self._complete_thought_score(features),
            "strong_opening": self._strong_opening_score(features),
            "context_completeness": self._context_completeness_score(features),
            "filler_penalty": self._filler_penalty(features),
            "repetition_penalty": self._repetition_penalty(features),
        }

        weights = self.weights
        combined = (
            weights.hook * sub_scores["hook"]
            + weights.completeness * sub_scores["completeness"]
            + weights.emotion * sub_scores["emotion"]
            + weights.information * sub_scores["information"]
            + weights.clarity * sub_scores["clarity"]
            + weights.delivery * sub_scores["delivery"]
            + weights.length_fit * sub_scores["length_fit"]
            # New signals contribute with modest weights (don't disrupt existing ranking)
            + 0.05 * sub_scores["complete_thought"]
            + 0.05 * sub_scores["strong_opening"]
            + 0.03 * sub_scores["context_completeness"]
            - weights.filler * sub_scores["filler_penalty"]
            - weights.repetition * sub_scores["repetition_penalty"]
        )
        combined = _clamp(combined)
        sub_scores["combined"] = combined

        flags: list[str] = []
        if not features.starts_sentence or features.hook_hits < 0:
            flags.append("weak_opening")
        if not features.ends_sentence:
            flags.append("incomplete_ending")
        if sub_scores["filler_penalty"] > 0.2:
            flags.append("filler_heavy")
        if sub_scores["repetition_penalty"] > 0.2:
            flags.append("repetitive")
        if sub_scores["clarity"] < 0.5:
            flags.append("needs_context")

        rationale = self._rationale(features, sub_scores)
        return RuleScore(
            sub_scores=sub_scores,
            combined=combined,
            rationale=rationale,
            flags=flags,
        )

    def _rationale(self, features: _Features, sub_scores: dict[str, float]) -> str:
        parts = [
            f"{features.word_count} words / {features.duration:.1f}s",
            f"hook={sub_scores['hook']:.2f}",
            f"complete={sub_scores['completeness']:.2f}",
            f"emotion={sub_scores['emotion']:.2f}",
            f"info={sub_scores['information']:.2f}",
            f"clarity={sub_scores['clarity']:.2f}",
            f"delivery={sub_scores['delivery']:.2f}",
        ]
        if sub_scores["filler_penalty"] > 0.0:
            parts.append(f"filler-={sub_scores['filler_penalty']:.2f}")
        if sub_scores["repetition_penalty"] > 0.0:
            parts.append(f"repeat-={sub_scores['repetition_penalty']:.2f}")
        return "rules: " + ", ".join(parts)


def score_candidates(
    candidates: list[CandidateClip],
    *,
    scorer: RuleScorer | None = None,
) -> list[RuleScore]:
    """Score a list of candidates in order (deterministic)."""
    resolved = scorer or RuleScorer()
    return [resolved.score(candidate) for candidate in candidates]
