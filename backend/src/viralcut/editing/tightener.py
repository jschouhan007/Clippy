"""Silence and filler-word tightener for short-form clips.

Inspired by Chopify and ClippyMe, this module plans dead-air removal and filler-word
cuts (um, uh, er) to maintain high retention pace in vertical shorts. It also remaps
word-level transcript timestamps to the tightened timeline so captions stay 100% aligned.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from viralcut.core.schemas import TranscriptWord

__all__ = [
    "FILLER_SEQS",
    "FILLER_WORDS",
    "TightenedTimeline",
    "build_ffmpeg_select_expression",
    "parse_select_keep_ranges",
    "plan_tightened_cuts",
    "quantize_keep_ranges",
    "remap_words_to_tightened",
]

FILLER_WORDS: set[str] = {
    "um",
    "uh",
    "uhh",
    "umm",
    "erm",
    "er",
    "hmm",
    "mmm",
    "mm",
    "ah",
    "eh",
}

FILLER_SEQS: set[tuple[str, str]] = {
    ("you", "know"),
    ("i", "mean"),
    ("kind", "of"),
    ("sort", "of"),
}

_WORD_NORM_RE = re.compile(r"[^\w']")


@dataclass(frozen=True)
class TightenedTimeline:
    """Calculated keep-ranges and tightened transcript words."""

    original_duration: float
    tightened_duration: float
    saved_seconds: float
    keep_ranges: list[tuple[float, float]]  # [(start_rel, end_rel), ...] relative to clip_start
    remapped_words: list[TranscriptWord]


def _clean_token(text: str) -> str:
    return _WORD_NORM_RE.sub("", (text or "").lower())


def plan_tightened_cuts(
    words: Sequence[TranscriptWord],
    clip_start: float,
    clip_end: float,
    *,
    max_silence_gap: float = 2.25,
    post_dialogue_hold: float | None = None,
    pre_dialogue_lead: float = 0.15,
    cut_fillers: bool = True,
    guard_band: float = 0.12,
    min_keep_duration: float = 0.25,
) -> list[tuple[float, float]]:
    """Calculate keep ranges relative to clip_start, trimming excess dead air cleanly.

    Args:
        words: Spoken words with absolute timestamps.
        clip_start: Beginning of clip in source timeline (seconds).
        clip_end: End of clip in source timeline (seconds).
        max_silence_gap: Silence threshold in seconds; gaps larger than this trigger trimming.
            When ``>= 2.0`` (default), dialogue continues naturally for 2.0s before excess
            silence is cut.
        post_dialogue_hold: Explicit seconds to hold after dialogue ends before trimming.
        pre_dialogue_lead: Seconds of pre-speech lead-in preserved before the next line.
        cut_fillers: Whether to cut standalone hesitation filler words (um, uh, etc.).
            Conversational multi-word phrases stay untouched to avoid choppy sentences.
        guard_band: Seconds preserved around start/end of the clip.
        min_keep_duration: Smallest keep chunk kept (avoids micro-stutter).

    Returns:
        List of (start, end) tuples relative to clip_start (0.0 to tightened_duration).
    """
    total_dur = max(0.0, clip_end - clip_start)
    sub = [w for w in words if float(w.end) > clip_start and float(w.start) < clip_end]
    if not sub:
        return [(0.0, total_dur)]

    drops: list[tuple[float, float]] = []
    dropped_filler_idxs: set[int] = set()

    # 1. Identify standalone hesitation filler words (skip conversational phrases
    # in FILLER_SEQS so rapid multi-word cuts don't make sentences feel choppy).
    if cut_fillers:
        tokens = [_clean_token(w.text) for w in sub]
        for i, w in enumerate(sub):
            if tokens[i] in FILLER_WORDS:
                drops.append((float(w.start), float(w.end)))
                dropped_filler_idxs.add(i)

    # 2. Identify long dead silences between consecutive real dialogue words.
    # Let dialogue settle naturally for post_dialogue_hold (default 2.0s) after
    # speech finishes before trimming remaining dead air.
    if post_dialogue_hold is not None:
        effective_hold = max(0.0, post_dialogue_hold)
        effective_lead = max(0.02, pre_dialogue_lead)
    elif max_silence_gap >= 2.0:
        effective_hold = 2.0
        effective_lead = max(0.02, pre_dialogue_lead)
    else:
        effective_lead = min(max(0.02, pre_dialogue_lead), max(0.05, max_silence_gap * 0.2))
        effective_hold = max(0.05, max_silence_gap - effective_lead - 0.10)

    dialogue_words = [w for i, w in enumerate(sub) if i not in dropped_filler_idxs]
    min_required_gap = max(max_silence_gap, effective_hold + effective_lead + 0.08)
    for a, b in zip(dialogue_words, dialogue_words[1:]):
        a_end = float(a.end)
        b_start = float(b.start)
        gap = b_start - a_end
        if gap > min_required_gap:
            drop_start = a_end + effective_hold
            drop_end = b_start - effective_lead
            if drop_end > drop_start + 0.08:
                drops.append((drop_start, drop_end))

    # Clamp drops within safe guard band of clip and coalesce overlapping ranges
    safe_start = clip_start + guard_band
    safe_end = clip_end - guard_band
    raw_clamped = [
        (max(s, safe_start), min(e, safe_end))
        for s, e in sorted(drops)
        if min(e, safe_end) > max(s, safe_start) + 0.08
    ]
    clamped_drops: list[tuple[float, float]] = []
    for ds, de in raw_clamped:
        if clamped_drops and ds <= clamped_drops[-1][1] + 0.02:
            clamped_drops[-1] = (clamped_drops[-1][0], max(clamped_drops[-1][1], de))
        else:
            clamped_drops.append((ds, de))

    # Invert drops into keep ranges
    keeps: list[tuple[float, float]] = []
    current = clip_start

    for s, e in clamped_drops:
        if s > current:
            keeps.append((current, s))
        current = max(current, e)

    if current < clip_end:
        keeps.append((current, clip_end))

    # Convert to clip-local seconds
    rel_keeps = [
        (round(s - clip_start, 3), round(e - clip_start, 3))
        for s, e in keeps
        if (e - s) >= min_keep_duration
    ]

    return rel_keeps or [(0.0, total_dur)]


def remap_words_to_tightened(
    words: Sequence[TranscriptWord],
    clip_start: float,
    keep_ranges: Sequence[tuple[float, float]],
) -> list[TranscriptWord]:
    """Re-time words onto the tightened timeline.

    Args:
        words: Spoken words with absolute timestamps.
        clip_start: Original clip start timestamp.
        keep_ranges: List of (start_rel, end_rel) keep intervals.

    Returns:
        List of TranscriptWord objects with local timestamps [0.0..new_duration].
    """
    remapped: list[TranscriptWord] = []

    for w in words:
        w_start = float(w.start)
        w_end = float(w.end)
        offset = 0.0
        new_start: float | None = None
        new_end: float | None = None

        for k_start, k_end in keep_ranges:
            abs_k_start = clip_start + k_start
            abs_k_end = clip_start + k_end
            overlap_s = max(w_start, abs_k_start)
            overlap_e = min(w_end, abs_k_end)

            if overlap_e > overlap_s:
                if new_start is None:
                    new_start = offset + (overlap_s - abs_k_start)
                new_end = offset + (overlap_e - abs_k_start)
            elif new_start is not None:
                break

            offset += k_end - k_start

        if new_start is not None and new_end is not None:
            if new_end <= new_start:
                new_end = new_start + 0.05
            remapped.append(
                TranscriptWord(
                    text=w.text,
                    start=round(new_start, 3),
                    end=round(new_end, 3),
                    confidence=w.confidence,
                )
            )

    return remapped


def build_ffmpeg_select_expression(keep_ranges: Sequence[tuple[float, float]]) -> str:
    """Build an FFmpeg select filter expression from keep ranges.

    Example:
        `between(t,0.0,3.2)+between(t,3.8,7.5)`
    """
    if not keep_ranges:
        return "1"
    terms = [f"between(t,{s:.3f},{e:.3f})" for s, e in keep_ranges]
    return "+".join(terms)


_BETWEEN_RE = re.compile(r"between\(\s*t\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*,\s*([0-9]+(?:\.[0-9]+)?)\s*\)")


def parse_select_keep_ranges(select_expression: str | None) -> list[tuple[float, float]] | None:
    """Parse ``between(t,s,e)`` clauses back into clip-local ``(start, end)`` pairs."""
    if not select_expression or select_expression.strip() in {"", "1"}:
        return None
    ranges: list[tuple[float, float]] = []
    for m in _BETWEEN_RE.finditer(select_expression):
        s = max(0.0, float(m.group(1)))
        e = float(m.group(2))
        if e > s:
            ranges.append((s, e))
    return ranges or None


def quantize_keep_ranges(
    keep_ranges: Sequence[tuple[float, float]],
    fps: float = 30.0,
) -> list[tuple[float, float]]:
    """Snap keep intervals onto exact ``1 / fps`` frame ticks and merge overlaps.

    Ensures FFmpeg frame-exact ``trim`` segments, ``atrim`` audio slices, and
    ``remap_words_to_tightened`` subtitle timestamps stay identically aligned
    without cumulative per-cut A/V or caption drift.
    """
    if not keep_ranges:
        return []
    step_fps = max(1.0, float(fps))
    frame_spans: list[tuple[int, int]] = []
    for s, e in keep_ranges:
        sf = max(0, int(round(float(s) * step_fps)))
        ef = max(sf + 1, int(round(float(e) * step_fps)))
        if frame_spans and sf <= frame_spans[-1][1]:
            prev_s, prev_e = frame_spans[-1]
            frame_spans[-1] = (prev_s, max(prev_e, ef))
        else:
            frame_spans.append((sf, ef))
    return [(sf / step_fps, ef / step_fps) for sf, ef in frame_spans]
