"""Offline AI Clickbait Dialogue & Retention Analyzer.

Identifies scroll-stopping, high-retention spoken dialogues from transcribed
captions (contrarian claims, curiosity open-loops, confessions/reveals,
concrete numbers/stakes, direct viewer challenges, and emotional reactions),
anchors candidate clips directly onto those dialogues, scores clips for
dialogue-driven retention, and distills punchy clickbait hook captions grounded
strictly in what speakers in the video actually said.

100% offline & deterministic — zero external API dependencies.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from viralcut.intelligence.candidates import (
    HARD_MAX_DURATION,
    CandidateConfig,
    CandidateWindow,
    _stable_id,
    snap_to_words,
)

if TYPE_CHECKING:
    from viralcut.intelligence.segmenter import SegmentationResult, WordToken

__all__ = [
    "ClickbaitRetentionScore",
    "DialogueHook",
    "distill_clickbait_caption",
    "extract_dialogue_hooks",
    "generate_clickbait_anchored_windows",
    "score_clickbait_retention",
]

_TERMINAL_CHARS = frozenset(".!?…。।")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…。।])\s+")
_WORD_RE = re.compile(r"[A-Za-z0-9'$%€£₹-]+")

_LEADING_FILLERS = frozenset(
    {
        "uh",
        "um",
        "erm",
        "ah",
        "yeah",
        "yes",
        "okay",
        "ok",
        "well",
        "so",
        "and",
        "but",
        "basically",
        "actually",
        "literally",
        "like",
    }
)

_CONTRARIAN_CLAIMS: tuple[str, ...] = (
    "nobody talks about",
    "no one tells you",
    "nobody tells you",
    "everyone thinks",
    "everyone believes",
    "biggest lie",
    "biggest mistake",
    "worst mistake",
    "stop believing",
    "stop doing",
    "truth is",
    "the truth about",
    "unpopular opinion",
    "completely wrong",
    "dead wrong",
    "100% wrong",
    "changed everything",
    "changed my life",
    "they don't want",
    "nobody knows",
    "the real truth",
)

_CONFESSION_REVEALS: tuple[str, ...] = (
    "i lost",
    "we lost",
    "i made",
    "we made",
    "i spent",
    "i quit",
    "got fired",
    "almost died",
    "dark side",
    "confess",
    "admit",
    "the secret",
    "my secret",
    "behind closed doors",
    "real reason",
    "never told",
    "nobody knew",
    "ruined my",
    "saved my",
    "caught",
    "exposed",
    "banned",
    "blew up",
)

_CURIOSITY_LOOPS: tuple[str, ...] = (
    "wait until",
    "watch what happens",
    "here's what happened",
    "here is what happened",
    "you won't believe",
    "that's when",
    "the crazy part",
    "the scary part",
    "the wild part",
    "the insane part",
    "guess what",
    "here's why",
    "here is why",
    "here's the catch",
    "here's the thing",
    "here is the thing",
    "what if",
    "listen closely",
    "this one thing",
    "the problem is",
    "do you know why",
    "have you ever wondered",
)

_URGENCY_OPENERS: tuple[str, ...] = (
    "don't",
    "do not",
    "never",
    "stop",
    "watch",
    "listen",
    "imagine",
    "wake up",
    "warning",
    "careful",
    "if you",
    "why you",
    "how to",
)

_TENSION_REACTION_WORDS = frozenset(
    {
        "insane",
        "crazy",
        "unbelievable",
        "shocking",
        "wild",
        "unreal",
        "mindblowing",
        "ridiculous",
        "scary",
        "terrifying",
        "brutal",
        "impossible",
        "disaster",
        "nightmare",
        "genius",
        "viral",
        "secret",
        "lie",
        "mistake",
        "truth",
        "destroyed",
        "exposed",
        "banned",
        "fired",
        "million",
        "billion",
    }
)

_TENSION_PHRASES: tuple[str, ...] = (
    "wait what",
    "no way",
    "hold on",
    "are you kidding",
    "are you serious",
    "oh my god",
    "trust me",
    "think about it",
    "out of nowhere",
)

_STAKES_RE = re.compile(
    r"(?:[$₹€£]\s*\d+(?:[.,]\d+)?(?:\s*[kmb]\b)?)"
    r"|(?:\b\d+(?:\.\d+)?\s*(?:%|percent|k\b|m\b|million|billion|thousand|x\b|hours?|days?|weeks?|months?|years?|minutes?|seconds?)\b)"
    r"|\b(?:zero to|overnight|every single day|once in a lifetime)\b",
    re.IGNORECASE,
)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


@dataclass(frozen=True)
class DialogueHook:
    """A high-retention spoken dialogue span extracted from the transcript."""

    start: float
    end: float
    first_word: int
    last_word: int
    text: str
    category: str
    score: float
    headline: str
    setup_first_word: int | None = None


@dataclass(frozen=True)
class ClickbaitRetentionScore:
    """Retention & clickbait dialogue evaluation for a candidate clip."""

    clickbait_hook: float
    retention_arc: float
    dialogue_punch: float
    combined_bonus: float
    hook_caption: str
    retention_highlights: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def _score_utterance(text: str) -> tuple[float, str, list[str]]:
    """Score one spoken sentence/utterance for clickbait & retention pull."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return 0.0, "dialogue", []

    lowered = clean.lower()
    tokens = [t.lower().strip(".,!?\"'") for t in clean.split() if t.strip()]
    word_count = len(tokens)
    if word_count < 2:
        return 0.05, "dialogue", []

    score = 0.08
    signals: dict[str, float] = {}
    reasons: list[str] = []

    contrarian_hits = sum(1 for p in _CONTRARIAN_CLAIMS if p in lowered)
    if contrarian_hits:
        pts = min(0.45, 0.28 + 0.12 * (contrarian_hits - 1))
        score += pts
        signals["Contrarian Hook"] = pts
        reasons.append("Contrarian or assumption-breaking dialogue")

    reveal_hits = sum(1 for p in _CONFESSION_REVEALS if p in lowered)
    if reveal_hits:
        pts = min(0.45, 0.26 + 0.12 * (reveal_hits - 1))
        score += pts
        signals["Reveal / Stakes"] = pts
        reasons.append("High-stakes reveal or personal confession")

    curiosity_hits = sum(1 for p in _CURIOSITY_LOOPS if p in lowered)
    if curiosity_hits:
        pts = min(0.42, 0.25 + 0.12 * (curiosity_hits - 1))
        score += pts
        signals["Curiosity Gap"] = pts
        reasons.append("Curiosity open-loop keeping viewers watching")

    stakes_matches = _STAKES_RE.findall(lowered)
    if stakes_matches:
        pts = min(0.32, 0.18 + 0.07 * (len(stakes_matches) - 1))
        score += pts
        signals["Concrete Stakes"] = pts
        reasons.append("Concrete numbers, money, or timeframe stakes")

    tension_phrase_hits = sum(1 for p in _TENSION_PHRASES if p in lowered)
    tension_word_hits = sum(1 for t in tokens if t in _TENSION_REACTION_WORDS)
    if tension_phrase_hits or tension_word_hits:
        pts = min(0.30, 0.14 * tension_phrase_hits + 0.10 * tension_word_hits)
        score += pts
        signals["Emotional Punch"] = pts
        reasons.append("High-energy reaction or emotional tension")

    if any(lowered.startswith(prefix) for prefix in _URGENCY_OPENERS):
        score += 0.15
        signals.setdefault("Direct Challenge", 0.15)

    if "?" in clean:
        score += 0.16
        signals.setdefault("Curiosity Question", 0.16)
        reasons.append("Provocative spoken question")
    if "!" in clean:
        score += 0.08
        signals.setdefault("Vocal Emphasis", 0.08)

    if any(t in {"you", "your", "you're", "you've"} for t in tokens[:8]):
        score += 0.08

    # Concise punchy lines (4-20 words) carry stronger hook punch than sprawling walls of text.
    if 4 <= word_count <= 20:
        score += 0.07
    elif word_count > 36:
        score -= 0.06

    # Slight penalty when starting weakly mid-continuation with no stronger cue.
    if tokens and tokens[0] in _LEADING_FILLERS and len(signals) == 0:
        score -= 0.06

    best_cat = max(signals, key=lambda k: signals[k]) if signals else "Compelling Dialogue"
    return round(_clamp(score), 4), best_cat, reasons


def _format_hook_caption(sentence: str, *, max_words: int = 8) -> str:
    """Distill a spoken sentence into a punchy clickbait caption grounded in its own words."""
    clean = re.sub(r"\s+", " ", sentence or "").strip()
    if not clean:
        return ""

    raw_words = clean.split()
    # Strip trailing punctuation check to keep ? or ! if strong
    end_punct = ""
    if raw_words[-1][-1:] in {"?", "!"}:
        end_punct = raw_words[-1][-1]

    # Peel boring conversational fillers from the start only if meaningful text follows
    idx = 0
    while idx < len(raw_words) - 3:
        probe = raw_words[idx].lower().strip(",.!?:;\"'")
        if probe in _LEADING_FILLERS:
            idx += 1
        else:
            break
    trimmed = raw_words[idx:] if idx < len(raw_words) else raw_words

    if len(trimmed) <= max_words:
        phrase = " ".join(trimmed)
    else:
        # Look for a high-impact clause after a comma/colon/dash that fits or up to max_words
        joined = " ".join(trimmed)
        clauses = [c.strip() for c in re.split(r"[,;:—–-]\s+", joined) if c.strip()]
        best_clause = ""
        best_score = -1.0
        for clause in clauses:
            c_words = clause.split()
            if len(c_words) < 3:
                continue
            sc, _, _ = _score_utterance(clause)
            if len(c_words) <= max_words:
                sc += 0.1
            if sc > best_score:
                best_score = sc
                best_clause = clause
        if best_clause:
            chosen_words = best_clause.split()[:max_words]
        else:
            chosen_words = trimmed[:max_words]
        phrase = " ".join(chosen_words)

    # Clean dangling trailing commas/colons and enforce character budget
    phrase = phrase.rstrip(".,;:—–- ").strip()
    while len(phrase) > 54 and " " in phrase:
        phrase = phrase.rsplit(" ", 1)[0].rstrip(".,;:—–- ")
    if end_punct and not phrase.endswith(("?", "!")):
        if len(phrase) <= 53:
            phrase = f"{phrase}{end_punct}"

    return phrase.upper()


def _split_sentence_spans(words: Sequence[WordToken]) -> list[tuple[int, int, str]]:
    """Split global ``WordToken`` stream into ``(first_idx, last_idx, text)`` utterances."""
    if not words:
        return []
    spans: list[tuple[int, int, str]] = []
    start_idx = 0
    for idx, word in enumerate(words):
        txt = (word.text or "").strip()
        is_end_punct = bool(txt) and txt.rstrip("\"'”’)]")[-1:] in _TERMINAL_CHARS
        gap = (words[idx + 1].start - word.end) if idx + 1 < len(words) else 0.0
        span_len = idx - start_idx + 1
        should_split = (
            idx == len(words) - 1
            or (is_end_punct and span_len >= 2)
            or (gap >= 0.85 and span_len >= 3)
            or span_len >= 28
        )
        if should_split:
            joined = " ".join((words[k].text or "").strip() for k in range(start_idx, idx + 1)).strip()
            if joined:
                spans.append((start_idx, idx, joined))
            start_idx = idx + 1
    return spans


def extract_dialogue_hooks(
    segmentation: SegmentationResult,
    *,
    min_score: float = 0.26,
) -> list[DialogueHook]:
    """Identify high-retention spoken dialogues from a ``SegmentationResult``.

    Returns dialogue hooks sorted descending by retention/clickbait pull.
    """
    words = segmentation.words
    spans = _split_sentence_spans(words)
    hooks: list[DialogueHook] = []

    for pos, (fw, lw, text) in enumerate(spans):
        score, category, _ = _score_utterance(text)
        if score < min_score:
            continue
        setup_fw: int | None = None
        if pos > 0:
            prev_fw, prev_lw, prev_text = spans[pos - 1]
            prev_gap = words[fw].start - words[prev_lw].end
            prev_dur = words[prev_lw].end - words[prev_fw].start
            # Short reaction/punchline following a quick setup or question keeps setup intact
            if (lw - fw + 1) <= 8 and prev_gap <= 2.2 and prev_dur <= 6.5:
                if "?" in prev_text or (words[prev_lw].end - words[prev_fw].start) <= 5.0:
                    setup_fw = prev_fw

        hooks.append(
            DialogueHook(
                start=float(words[fw].start),
                end=float(words[lw].end),
                first_word=fw,
                last_word=lw,
                text=text,
                category=category,
                score=score,
                headline=_format_hook_caption(text),
                setup_first_word=setup_fw,
            )
        )

    hooks.sort(key=lambda h: (h.score, -h.start), reverse=True)
    return hooks


def generate_clickbait_anchored_windows(
    segmentation: SegmentationResult,
    *,
    source_hash: str = "",
    config: CandidateConfig | None = None,
    media_duration: float | None = None,
    min_hook_score: float = 0.30,
    max_anchors: int = 16,
) -> tuple[list[CandidateWindow], list[DialogueHook]]:
    """Build candidate clip windows anchored directly onto high-retention dialogue hooks.

    Instead of blindly cutting at fixed unit intervals (which often buries an
    explosive spoken hook 15 seconds into boring intro chatter), this places the
    clip's start cleanly at the start of high-retention dialogue moments and lets
    the clip run through the payoff/explanation within ``config`` bounds.
    """
    resolved = config or CandidateConfig()
    max_duration = min(resolved.resolved_max(), HARD_MAX_DURATION)
    target_threshold = (
        max(resolved.min_duration, resolved.target_duration)
        if resolved.target_duration is not None
        else min(max_duration, max(resolved.min_duration, (resolved.min_duration + max_duration) * 0.55))
    )

    words = segmentation.words
    hooks = extract_dialogue_hooks(segmentation, min_score=min_hook_score)
    if not words or not hooks:
        return [], hooks

    # Pick spaced anchors so we do not generate duplicate windows for consecutive lines
    selected_anchors: list[DialogueHook] = []
    for hook in hooks:
        if any(abs(hook.start - prev.start) < 3.5 for prev in selected_anchors):
            continue
        selected_anchors.append(hook)
        if len(selected_anchors) >= max_anchors:
            break

    windows: list[CandidateWindow] = []
    seen_spans: set[tuple[int, int]] = set()
    total_words = len(words)

    for anchor in selected_anchors:
        anchor_starts = [anchor.first_word]
        if anchor.setup_first_word is not None and anchor.setup_first_word < anchor.first_word:
            anchor_starts.append(anchor.setup_first_word)

        for fw in anchor_starts:
            start_t = words[fw].start
            lw = anchor.last_word
            # Walk forward ending cleanly at sentence boundaries where possible
            best_sentence_lw: int | None = None
            cursor = lw
            while cursor + 1 < total_words:
                next_w = words[cursor + 1]
                prospective = next_w.end - start_t
                if prospective > max_duration:
                    break
                cursor += 1
                txt = (words[cursor].text or "").strip()
                is_sentence_end = bool(txt) and txt.rstrip("\"'”’)]")[-1:] in _TERMINAL_CHARS
                dur = words[cursor].end - start_t
                if is_sentence_end:
                    best_sentence_lw = cursor
                    if dur >= target_threshold:
                        break
            final_lw = best_sentence_lw if best_sentence_lw is not None and (words[best_sentence_lw].end - start_t) >= resolved.min_duration else cursor

            dur = words[final_lw].end - start_t
            if dur < resolved.min_duration:
                continue

            snapped = snap_to_words(
                words[fw].start,
                words[final_lw].end,
                words,
                resolved,
                media_duration=media_duration,
            )
            if snapped is None:
                continue
            snapped_start, snapped_end, snap_first, snap_last = snapped
            if media_duration is not None:
                snapped_end = min(snapped_end, media_duration)
            if (snapped_end - snapped_start) > max_duration + 0.001:
                continue
            if (snap_first, snap_last) in seen_spans:
                continue
            seen_spans.add((snap_first, snap_last))

            unit_ids = tuple(
                u.id
                for u in segmentation.units
                if u.word_indices and u.word_indices[-1] >= snap_first and u.word_indices[0] <= snap_last
            )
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

    windows.sort(key=lambda w: (w.start, w.end))
    return windows, hooks


def distill_clickbait_caption(
    text: str,
    *,
    hooks: Sequence[DialogueHook] | None = None,
    clip_start: float | None = None,
    clip_end: float | None = None,
    max_words: int = 8,
) -> tuple[str, list[str]]:
    """Derive a punchy transcribed hook caption + quote highlights from clip dialogue.

    Returns ``(hook_caption, retention_highlights)`` grounded exclusively in spoken
    dialogue inside the clip.
    """
    clean_text = re.sub(r"\s+", " ", text or "").strip()
    if not clean_text:
        return "", []

    # Collect scored candidate sentences inside this clip
    scored_lines: list[tuple[float, str, str]] = []
    if hooks and clip_start is not None and clip_end is not None:
        for h in hooks:
            if h.end > clip_start and h.start < clip_end:
                scored_lines.append((h.score, h.text, h.category))

    if not scored_lines:
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(clean_text) if s.strip()]
        if not sentences:
            sentences = [clean_text]
        for idx, sent in enumerate(sentences):
            sc, cat, _ = _score_utterance(sent)
            # Slight opening preference so the burned opening hook reflects the clip intro hook
            if idx <= 1:
                sc += 0.05
            scored_lines.append((sc, sent, cat))

    scored_lines.sort(key=lambda item: item[0], reverse=True)
    top_score, top_sentence, _ = scored_lines[0]
    hook_caption = _format_hook_caption(top_sentence, max_words=max_words)

    highlights: list[str] = []
    seen_hl: set[str] = set()
    for sc, sent, cat in scored_lines:
        if sc < 0.20 and highlights:
            break
        snippet = sent if len(sent) <= 110 else sent[:107].rstrip() + "..."
        key = snippet.lower()
        if key in seen_hl:
            continue
        seen_hl.add(key)
        highlights.append(f"[{cat}] \"{snippet}\"")
        if len(highlights) >= 2:
            break

    if not highlights and top_sentence:
        highlights.append(f"\"{top_sentence[:107]}\"")

    return hook_caption, highlights


def score_clickbait_retention(
    text: str,
    *,
    clip_start: float | None = None,
    clip_end: float | None = None,
    dialogue_hooks: Sequence[DialogueHook] | None = None,
) -> ClickbaitRetentionScore:
    """Evaluate how strongly a clip's transcribed dialogue captures & holds retention."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return ClickbaitRetentionScore(
            clickbait_hook=0.0,
            retention_arc=0.0,
            dialogue_punch=0.0,
            combined_bonus=0.0,
            hook_caption="",
            retention_highlights=[],
            reasons=[],
        )

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(clean) if s.strip()]
    if not sentences:
        sentences = [clean]

    sent_evals = [_score_utterance(s) for s in sentences]
    opening_scores = [sc for sc, _, _ in sent_evals[:2]]
    clickbait_hook = max(opening_scores) if opening_scores else 0.0
    if len(opening_scores) >= 2 and opening_scores[0] >= 0.35 and opening_scores[1] >= 0.30:
        clickbait_hook = min(1.0, clickbait_hook + 0.12)

    all_scores = [sc for sc, _, _ in sent_evals]
    peak_score = max(all_scores) if all_scores else 0.0
    # Boost when an earlier or mid-clip trigger is also backed by high-value dialogue hooks
    if dialogue_hooks and clip_start is not None and clip_end is not None:
        scoped_hooks = [h for h in dialogue_hooks if h.end > clip_start and h.start < clip_end]
        if scoped_hooks:
            first_hook = min(scoped_hooks, key=lambda h: h.start)
            clip_dur = max(1.0, clip_end - clip_start)
            if (first_hook.start - clip_start) <= min(5.0, clip_dur * 0.25):
                clickbait_hook = max(clickbait_hook, first_hook.score)
            peak_score = max(peak_score, max(h.score for h in scoped_hooks))

    # Retention arc: rewards clips with BOTH strong opening hook AND mid/late payoff momentum
    tail_scores = all_scores[len(all_scores) // 2 :] if len(all_scores) > 1 else all_scores
    tail_peak = max(tail_scores) if tail_scores else clickbait_hook
    strong_beats = sum(1 for sc in all_scores if sc >= 0.32)
    retention_arc = _clamp(
        0.50 * clickbait_hook
        + 0.30 * tail_peak
        + 0.20 * min(1.0, strong_beats / 2.5)
    )

    avg_punch = sum(all_scores) / max(1, len(all_scores))
    dialogue_punch = _clamp(0.60 * peak_score + 0.40 * avg_punch)

    hook_caption, retention_highlights = distill_clickbait_caption(
        clean,
        hooks=dialogue_hooks,
        clip_start=clip_start,
        clip_end=clip_end,
    )

    reasons: list[str] = []
    for _, _, r_list in sent_evals:
        for r in r_list:
            if r not in reasons:
                reasons.append(r)
                if len(reasons) >= 3:
                    break
        if len(reasons) >= 3:
            break

    combined_bonus = round(
        0.50 * clickbait_hook + 0.30 * retention_arc + 0.20 * dialogue_punch,
        4,
    )

    return ClickbaitRetentionScore(
        clickbait_hook=round(_clamp(clickbait_hook), 4),
        retention_arc=round(retention_arc, 4),
        dialogue_punch=round(dialogue_punch, 4),
        combined_bonus=round(_clamp(combined_bonus), 4),
        hook_caption=hook_caption,
        retention_highlights=retention_highlights,
        reasons=reasons,
    )
