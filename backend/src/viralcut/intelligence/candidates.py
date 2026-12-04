"""Candidate window generation with word-boundary snapping.

Builds candidate clip windows from the topic units produced by
:mod:`viralcut.intelligence.segmenter`, then *snaps* every start/end to real word
boundaries so a cut never lands mid-word. Windows respect a configurable
``[min_duration, max_duration)`` range where ``max_duration`` is hard-capped just
under 60 seconds (the platform limit for short-form clips).

The module is fully deterministic and offline: no LLM, no network. It emits
:class:`~viralcut.core.schemas.CandidateClip` objects with *stable* IDs
(hash of the snapped boundaries + source hash) and an empty ``scores`` map for
the scoring stage to populate.
"""

from __future__ import annotations

from dataclasses import dataclass

from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.schemas import CandidateClip
from viralcut.intelligence.segmenter import SegmentationResult, TextUnit, WordToken

__all__ = [
    "CandidateConfig",
    "CandidateWindow",
    "generate_candidates",
    "snap_to_words",
    "windows_to_clips",
]

#: Hard ceiling for any clip; modern short platforms allow up to 3 mins (180s).
HARD_MAX_DURATION = 180.0


@dataclass(frozen=True)
class CandidateConfig:
    """Tunable bounds for candidate generation and snapping."""

    #: Minimum acceptable clip duration (seconds).
    min_duration: float = 15.0
    #: Target maximum clip duration (seconds); clamped to ``HARD_MAX_DURATION``.
    max_duration: float = 50.0
    #: Optional preferred duration (seconds) such as 30, 45, 60, 90.
    target_duration: float | None = None
    #: Absolute floor used only for a trailing window that cannot be extended.
    absolute_min_duration: float = 6.0
    #: Small lead-in added before the first word (bounded by the previous word).
    lead_padding: float = 0.15
    #: Small tail added after the last word (bounded by the next word).
    tail_padding: float = 0.20

    def resolved_max(self) -> float:
        """Return ``max_duration`` clamped strictly below the hard cap."""
        return min(float(self.max_duration), HARD_MAX_DURATION)


@dataclass(frozen=True)
class CandidateWindow:
    """A candidate window in terms of snapped word indices and time."""

    id: str
    start: float
    end: float
    text: str
    first_word: int
    last_word: int
    unit_ids: tuple[int, ...]

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def _stable_id(source_hash: str, start: float, end: float) -> str:
    """Return a deterministic id for a window."""
    digest = hash_dict(
        {"s": source_hash, "a": round(start, 3), "b": round(end, 3)}
    )
    return f"cand-{short_hash(digest, length=12)}"


def snap_to_words(
    start: float,
    end: float,
    words: list[WordToken],
    config: CandidateConfig,
    *,
    media_duration: float | None = None,
) -> tuple[float, float, int, int] | None:
    """Snap ``[start, end]`` to word boundaries and apply bounded padding.

    Returns ``(snapped_start, snapped_end, first_word, last_word)`` or ``None``
    when no word overlaps the interval. ``first_word``/``last_word`` are indices
    into ``words``. Padding never crosses a neighbouring word boundary.
    """
    if not words:
        return None

    first: int | None = None
    last: int | None = None
    for index, word in enumerate(words):
        if word.end <= start:
            continue
        if word.start >= end and last is not None:
            break
        if first is None:
            first = index
        if word.start < end:
            last = index
    if first is None:
        # Interval fell entirely between words: use the nearest preceding word.
        for index in range(len(words) - 1, -1, -1):
            if words[index].end <= start:
                first = last = index
                break
    if first is None or last is None:
        first = last = 0

    snapped_start = words[first].start
    snapped_end = words[last].end

    # Lead padding bounded by the end of the previous word (and 0.0).
    lower_bound = words[first - 1].end if first > 0 else 0.0
    snapped_start = max(lower_bound, snapped_start - max(0.0, config.lead_padding))

    # Tail padding bounded by the start of the next word (and media duration).
    upper_bound = words[last + 1].start if last + 1 < len(words) else snapped_end
    if media_duration is not None:
        upper_bound = min(upper_bound, media_duration) if upper_bound else media_duration
    snapped_end = min(upper_bound, snapped_end + max(0.0, config.tail_padding))
    snapped_end = max(snapped_end, words[last].end)
    if media_duration is not None:
        snapped_end = min(snapped_end, media_duration)
        if snapped_start >= snapped_end:
            snapped_start = max(0.0, snapped_end - config.absolute_min_duration)

    return snapped_start, snapped_end, first, last


def _unit_text(units: list[TextUnit], indices: range) -> str:
    return " ".join(units[i].text for i in indices).strip()


def _split_oversized_unit(
    unit: TextUnit,
    words: list[WordToken],
    max_duration: float,
) -> list[tuple[int, int]]:
    """Split a unit longer than ``max_duration`` into word-aligned chunks."""
    spans: list[tuple[int, int]] = []
    first = unit.word_indices[0]
    chunk_start = first
    for offset, word_index in enumerate(unit.word_indices):
        if offset == 0:
            continue
        duration = words[word_index].end - words[chunk_start].start
        if duration > max_duration:
            spans.append((chunk_start, unit.word_indices[offset - 1]))
            chunk_start = word_index
    spans.append((chunk_start, unit.word_indices[-1]))
    return spans


def generate_candidates(
    segmentation: SegmentationResult,
    *,
    source_hash: str = "",
    config: CandidateConfig | None = None,
    media_duration: float | None = None,
) -> list[CandidateWindow]:
    """Generate de-duplicated, snapped candidate windows.

    Deterministic: the same inputs always produce the same ordered windows.
    """
    resolved = config or CandidateConfig()
    max_duration = resolved.resolved_max()
    words = segmentation.words
    units = segmentation.units
    if not words or not units:
        return []

    raw_spans: list[tuple[int, int, tuple[int, ...]]] = []
    for start_index in range(len(units)):
        accumulated: list[int] = []
        window_start = words[units[start_index].word_indices[0]].start
        last_index = start_index
        for unit_index in range(start_index, len(units)):
            unit = units[unit_index]
            unit_end = words[unit.word_indices[-1]].end
            prospective = unit_end - window_start
            if accumulated and prospective > max_duration:
                break
            if not accumulated and prospective > max_duration:
                # A single oversized unit: split it at word boundaries.
                for first, last in _split_oversized_unit(unit, words, max_duration):
                    raw_spans.append((first, last, (unit.id,)))
                accumulated = []
                last_index = unit_index
                break
            accumulated.append(unit_index)
            last_index = unit_index
            target_threshold = (
                max(resolved.min_duration, resolved.target_duration)
                if resolved.target_duration is not None
                else resolved.min_duration
            )
            if prospective >= target_threshold:
                break

        if not accumulated:
            continue
        first_word = units[accumulated[0]].word_indices[0]
        last_word = units[accumulated[-1]].word_indices[-1]
        duration = words[last_word].end - words[first_word].start
        is_tail = last_index == len(units) - 1
        if duration < resolved.min_duration and not (
            is_tail and duration >= resolved.absolute_min_duration
        ):
            continue
        # Avoid mid-sentence / continuation openings when extending by a few units still fits
        start_word_text = words[first_word].text.strip()
        is_weak_start = (
            first_word > 0
            and not (words[first_word - 1].text or "").rstrip().endswith((".", "!", "?"))
            and start_word_text[:1].islower()
        )
        if is_weak_start and len(accumulated) > 1:
            # Try shifting start forward to the next sentence-start unit if duration remains valid
            for shift_idx in range(1, len(accumulated)):
                candidate_first = units[accumulated[shift_idx]].word_indices[0]
                if words[last_word].end - words[candidate_first].start >= resolved.min_duration:
                    prev_text = (words[candidate_first - 1].text or "").rstrip()
                    if prev_text.endswith((".", "!", "?")):
                        first_word = candidate_first
                        duration = words[last_word].end - words[first_word].start
                        break

        unit_ids = tuple(units[i].id for i in accumulated)
        raw_spans.append((first_word, last_word, unit_ids))

    # Snap + de-duplicate by (first_word, last_word), preserving order.
    windows: list[CandidateWindow] = []
    seen: set[tuple[int, int]] = set()
    for first_word, last_word, unit_ids in raw_spans:
        if (first_word, last_word) in seen:
            continue
        seen.add((first_word, last_word))
        raw_start = words[first_word].start
        raw_end = words[last_word].end
        snapped = snap_to_words(
            raw_start, raw_end, words, resolved, media_duration=media_duration
        )
        if snapped is None:  # pragma: no cover - defensive
            continue
        snapped_start, snapped_end, snap_first, snap_last = snapped
        if media_duration is not None:
            snapped_end = min(snapped_end, media_duration)
            if snapped_start >= snapped_end:
                snapped_start = max(0.0, snapped_end - resolved.absolute_min_duration)
        effective_max = min(resolved.resolved_max(), HARD_MAX_DURATION)
        if (
            (snapped_end - snapped_start) > effective_max
            and (snapped_end - snapped_start) <= effective_max + 1.0
        ):
            snapped_end = round(snapped_start + effective_max, 3)
        if (snapped_end - snapped_start) > effective_max + 0.001:
            continue
        text = " ".join(words[i].text for i in range(snap_first, snap_last + 1))
        windows.append(
            CandidateWindow(
                id=_stable_id(source_hash, snapped_start, snapped_end),
                start=snapped_start,
                end=snapped_end,
                text=text,
                first_word=snap_first,
                last_word=snap_last,
                unit_ids=unit_ids,
            )
        )

    windows.sort(key=lambda window: (window.start, window.end))
    return windows


def windows_to_clips(windows: list[CandidateWindow]) -> list[CandidateClip]:
    """Convert windows to :class:`CandidateClip` objects (scores left empty)."""
    return [
        CandidateClip(
            id=window.id,
            start=window.start,
            end=window.end,
            text=window.text,
            scores={},
            rationale=None,
        )
        for window in windows
    ]
