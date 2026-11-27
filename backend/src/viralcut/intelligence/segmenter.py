"""Offline sentence / topic segmentation of a transcript.

This module turns a :class:`~viralcut.core.schemas.Transcript` into coherent
*units* of thought using only deterministic signals — punctuation, pause gaps
between words, and length constraints. No LLM, network access or audio is
required, so it works in fully local/offline mode.

Two levels are produced:

* **Sentences** — a new sentence starts after terminal punctuation
  (``. ! ? … 。 ।``) or after a pause longer than
  :attr:`SegmentationConfig.sentence_pause_seconds`.
* **Topic units** — consecutive sentences are grouped until a word-count /
  duration budget is hit or a long topic pause occurs. Topic units always end on
  a sentence boundary, which is what the candidate generator relies on to avoid
  cutting mid-thought.

Words are flattened into a single global stream so word boundaries can later be
used for snapping cut points (see :mod:`viralcut.intelligence.candidates`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from viralcut.core.schemas import Transcript, TranscriptSegment, TranscriptWord

__all__ = [
    "SegmentationConfig",
    "SegmentationResult",
    "TextUnit",
    "WordToken",
    "flatten_words",
    "segment_transcript",
]

#: Characters that terminate a sentence (ASCII + common non-Latin terminators).
_TERMINAL_PUNCTUATION = frozenset(".!?…。।")
#: Closing quotes/brackets that may trail terminal punctuation.
_TRAILING_CLOSERS = frozenset("\"')]}»\u201d\u2019")


def _ends_sentence(text: str) -> bool:
    """Return whether ``text`` ends with terminal punctuation."""
    stripped = text.strip()
    if not stripped:
        return False
    # Peel off trailing closing quotes/brackets (e.g. ``word?"``).
    while stripped and stripped[-1] in _TRAILING_CLOSERS:
        stripped = stripped[:-1].rstrip()
    return bool(stripped) and stripped[-1] in _TERMINAL_PUNCTUATION


@dataclass(frozen=True)
class WordToken:
    """A single word with its global index in the flattened transcript."""

    index: int
    text: str
    start: float
    end: float
    confidence: float | None = None
    segment_id: int = 0


@dataclass(frozen=True)
class TextUnit:
    """A coherent sentence/topic unit spanning a contiguous word range."""

    id: int
    start: float
    end: float
    text: str
    word_indices: tuple[int, ...]
    sentence_count: int
    ends_sentence: bool

    @property
    def duration(self) -> float:
        """Wall-clock duration of the unit in seconds."""
        return max(0.0, self.end - self.start)

    @property
    def num_words(self) -> int:
        """Number of words contained in the unit."""
        return len(self.word_indices)


@dataclass(frozen=True)
class SegmentationConfig:
    """Tunable thresholds for :func:`segment_transcript`."""

    #: Pause (seconds) between words that forces a sentence break.
    sentence_pause_seconds: float = 0.6
    #: Pause (seconds) that forces a topic break between sentences.
    topic_pause_seconds: float = 1.4
    #: Hard word-count ceiling for a single topic unit.
    max_unit_words: int = 45
    #: Hard duration ceiling (seconds) for a single topic unit.
    max_unit_seconds: float = 30.0
    #: Minimum words for a stand-alone unit (very short tail units are merged).
    min_unit_words: int = 2


@dataclass
class SegmentationResult:
    """Flattened words plus derived sentence/topic units."""

    words: list[WordToken] = field(default_factory=list)
    units: list[TextUnit] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        return len(self.words)

    @property
    def unit_count(self) -> int:
        return len(self.units)


def _synthesise_words(segment: TranscriptSegment) -> list[TranscriptWord]:
    """Approximate word timing for a segment that has no word timestamps.

    The segment text is split on whitespace and the segment duration is divided
    evenly across the tokens. This keeps snapping functional even for a
    degenerate transcript, at the cost of coarser boundaries.
    """
    parts = [part for part in segment.text.split() if part]
    if not parts:
        return []
    span = max(0.0, float(segment.end) - float(segment.start))
    step = span / len(parts) if parts else 0.0
    words: list[TranscriptWord] = []
    for offset, part in enumerate(parts):
        word_start = float(segment.start) + (step * offset)
        word_end = word_start + step if step > 0 else word_start
        words.append(TranscriptWord(text=part, start=word_start, end=word_end))
    return words


def flatten_words(transcript: Transcript) -> list[WordToken]:
    """Return the transcript's words as one globally-indexed stream."""
    tokens: list[WordToken] = []
    for segment in transcript.segments:
        words = list(segment.words)
        if not words:
            words = _synthesise_words(segment)
        for word in words:
            text = word.text.strip() or word.text
            tokens.append(
                WordToken(
                    index=len(tokens),
                    text=text,
                    start=float(word.start),
                    end=float(word.end),
                    confidence=word.confidence,
                    segment_id=segment.id,
                )
            )
    return tokens


def _split_sentences(
    words: list[WordToken], pause_seconds: float
) -> list[tuple[int, int]]:
    """Return ``(first_index, last_index)`` inclusive spans for sentences."""
    sentences: list[tuple[int, int]] = []
    if not words:
        return sentences

    start_index = 0
    for position, word in enumerate(words):
        is_last = position == len(words) - 1
        next_gap = 0.0 if is_last else max(0.0, words[position + 1].start - word.end)
        if is_last or _ends_sentence(word.text) or next_gap >= pause_seconds:
            sentences.append((start_index, position))
            start_index = position + 1
    return sentences


def _build_units(
    words: list[WordToken],
    sentences: list[tuple[int, int]],
    config: SegmentationConfig,
) -> list[TextUnit]:
    """Group sentences into topic units bounded by word count / duration."""
    units: list[TextUnit] = []
    current: list[tuple[int, int]] = []
    current_words = 0
    previous_end = 0.0

    def flush() -> None:
        nonlocal current, current_words
        if not current:
            return
        first = current[0][0]
        last = current[-1][1]
        text = " ".join(words[i].text for i in range(first, last + 1))
        units.append(
            TextUnit(
                id=len(units),
                start=words[first].start,
                end=words[last].end,
                text=text,
                word_indices=tuple(range(first, last + 1)),
                sentence_count=len(current),
                ends_sentence=_ends_sentence(words[last].text),
            )
        )
        current = []
        current_words = 0

    for sentence in sentences:
        first, last = sentence
        sentence_words = (last - first) + 1
        sentence_start = words[first].start
        gap = max(0.0, sentence_start - previous_end) if current else 0.0

        too_many_words = current_words + sentence_words > config.max_unit_words
        too_long = bool(current) and (
            (words[last].end - words[current[0][0]].start) > config.max_unit_seconds
        )
        topic_break = bool(current) and gap >= config.topic_pause_seconds

        if current and (too_many_words or too_long or topic_break):
            flush()

        current.append(sentence)
        current_words += sentence_words
        previous_end = words[last].end

    flush()
    return _merge_tiny_units(units, config)


def _merge_tiny_units(units: list[TextUnit], config: SegmentationConfig) -> list[TextUnit]:
    """Merge sub-threshold units into their predecessor when possible."""
    if not units:
        return []
    merged: list[TextUnit] = []
    for unit in units:
        if (
            merged
            and unit.num_words < config.min_unit_words
            and (merged[-1].num_words + unit.num_words) <= config.max_unit_words
        ):
            previous = merged.pop()
            indices = previous.word_indices + unit.word_indices
            merged.append(
                TextUnit(
                    id=previous.id,
                    start=previous.start,
                    end=unit.end,
                    text=f"{previous.text} {unit.text}".strip(),
                    word_indices=indices,
                    sentence_count=previous.sentence_count + unit.sentence_count,
                    ends_sentence=unit.ends_sentence,
                )
            )
        else:
            merged.append(
                TextUnit(
                    id=len(merged),
                    start=unit.start,
                    end=unit.end,
                    text=unit.text,
                    word_indices=unit.word_indices,
                    sentence_count=unit.sentence_count,
                    ends_sentence=unit.ends_sentence,
                )
            )
    return merged


def segment_transcript(
    transcript: Transcript,
    config: SegmentationConfig | None = None,
) -> SegmentationResult:
    """Segment ``transcript`` into words, sentences and topic units.

    Deterministic: the same transcript and config always yield the same result.
    """
    resolved = config or SegmentationConfig()
    words = flatten_words(transcript)
    sentences = _split_sentences(words, resolved.sentence_pause_seconds)
    units = _build_units(words, sentences, resolved)
    return SegmentationResult(words=words, units=units)
