"""Tests for the censor/compliance layer and the tightener wiring (Phase 3).

The masking fixtures are hand-authored here (accented Latin, CJK, emoji-prefixed
and overlapping spans) so the policy is proven on our own data - no external
fixture or vendored asset is used.

Includes the tightener timeline re-assembly assertions because censorship and
tightening share the same "cut then re-time" arithmetic.
"""

from __future__ import annotations

import pytest

from viralcut.core.schemas import TranscriptWord
from viralcut.editing.fx_render import remap_cues_to_kept
from viralcut.editing.tightener import (
    build_ffmpeg_select_expression,
    plan_tightened_cuts,
    remap_words_to_tightened,
)
from viralcut.fx.censor import (
    CENSOR_VERSION,
    MASK_CHAR,
    CensorSpan,
    bleep_spans_from_cues,
    detect_censor_word_indices,
    fold_token,
    mask_text,
    mask_word,
    merge_spans,
)
from viralcut.fx.contracts import BleepCue, FxCue
from viralcut.fx.kinds import FxCueKind


def test_version_and_mask_char() -> None:
    assert CENSOR_VERSION == "1.0"
    assert MASK_CHAR == "*"


# ---------------------------------------------------------------------------
# Folding
# ---------------------------------------------------------------------------
def test_fold_token_strips_accents_and_case() -> None:
    assert fold_token("Café") == "cafe"
    assert fold_token("NAÏVE") == "naive"
    assert fold_token("hello") == "hello"


def test_fold_token_leaves_cjk_and_emoji_untouched() -> None:
    assert fold_token("禁止") == "禁止"
    assert fold_token("😀hi") == "😀hi"


# ---------------------------------------------------------------------------
# Word / text masking
# ---------------------------------------------------------------------------
def test_mask_word_masks_only_the_word_body() -> None:
    assert mask_word("hello") == "*****"
    assert mask_word("café") == "****"
    assert mask_word("hello!") == "*****!"
    assert mask_word("😀hello") == "😀*****"
    assert mask_word("😀hi", keep_first=True) == "😀h*"


def test_mask_word_keep_first_single_char_is_unchanged() -> None:
    assert mask_word("a", keep_first=True) == "a"


def test_mask_word_without_any_word_character_is_unchanged() -> None:
    assert mask_word("!!!") == "!!!"


def test_mask_text_accented_match() -> None:
    # Banned word is unaccented; the caption carries the accent.
    assert mask_text("the café is bad", ["cafe"]) == "the **** is bad"


def test_mask_text_cjk_phrase_is_masked_whole() -> None:
    # A CJK run is one \w token, so a phrase bans the entire run.
    assert mask_text("这是 禁止 内容", ["禁止"]) == "这是 **** 内容"


def test_mask_text_emoji_prefix_is_preserved() -> None:
    assert mask_text("😀damn that", ["damn"]) == "😀**** that"


def test_mask_text_is_idempotent() -> None:
    once = mask_text("what the hell", ["hell"])
    assert once == "what the ****"
    assert mask_text(once, ["hell"]) == once


def test_mask_text_preserves_punctuation_and_spacing() -> None:
    assert mask_text("Oh, hell! Really?", ["hell"]) == "Oh, ****! Really?"


def test_mask_text_ignores_one_letter_banned_tokens() -> None:
    # "a" must not mask the "a" inside "bad" (minimum match length guard).
    assert mask_text("bad apple", ["a"]) == "bad apple"


def test_mask_text_no_banned_words_returns_input() -> None:
    assert mask_text("hello world", []) == "hello world"
    assert mask_text("", ["hell"]) == ""


def test_mask_text_custom_mask_and_keep_first() -> None:
    assert mask_text("damn", ["damn"], mask="#") == "####"
    assert mask_text("damn", ["damn"], keep_first=True) == "d***"


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------
def test_detect_censor_word_indices() -> None:
    words = ["the", "damn", "café", "fox"]
    assert detect_censor_word_indices(words, ["damn", "cafe"]) == [1, 2]
    assert detect_censor_word_indices(words, []) == []
    assert detect_censor_word_indices(["ok"], ["x"]) == []


# ---------------------------------------------------------------------------
# Span merging (overlaps)
# ---------------------------------------------------------------------------
def test_merge_spans_unions_overlapping_and_touching() -> None:
    merged = merge_spans(
        [
            CensorSpan(1.0, 2.0),
            CensorSpan(1.5, 2.5),
            CensorSpan(2.5, 3.0),  # touches the previous -> merged
            CensorSpan(5.0, 5.4),
        ]
    )
    assert [(span.start, span.end) for span in merged] == [(1.0, 3.0), (5.0, 5.4)]


def test_merge_spans_sorts_unordered_input() -> None:
    merged = merge_spans([CensorSpan(4.0, 4.5), CensorSpan(0.0, 0.5)])
    assert [(s.start, s.end) for s in merged] == [(0.0, 0.5), (4.0, 4.5)]


def test_merge_spans_empty() -> None:
    assert merge_spans([]) == []


# ---------------------------------------------------------------------------
# Bleep spans from cues
# ---------------------------------------------------------------------------
def test_bleep_spans_from_span_and_instant_cues() -> None:
    cues = [
        BleepCue(cue_id="b1", clock="E", start=0.4, end=0.9),
        BleepCue(cue_id="b2", clock="E", start=2.0),  # instant -> min duration
    ]
    spans = bleep_spans_from_cues(cues)
    assert [(round(s.start, 3), round(s.end, 3)) for s in spans] == [
        (0.4, 0.9),
        (2.0, 2.05),
    ]
    assert all(span.reason == "bleep" for span in spans)


def test_bleep_spans_overlap_merge_into_one() -> None:
    cues = [
        BleepCue(cue_id="b1", clock="E", start=0.4, end=1.0),
        BleepCue(cue_id="b2", clock="E", start=0.8, end=1.4),
    ]
    spans = bleep_spans_from_cues(cues)
    assert len(spans) == 1
    assert (spans[0].start, spans[0].end) == (0.4, 1.4)


def test_bleep_spans_ignore_other_kinds() -> None:
    other = FxCue(cue_id="x", kind=FxCueKind.SHAKE, clock="E", start=0.0, end=0.5)
    assert bleep_spans_from_cues([other]) == []


def test_instant_bleep_is_padded_to_min_duration() -> None:
    spans = bleep_spans_from_cues(
        [BleepCue(cue_id="b", clock="E", start=1.0)], min_duration=0.2
    )
    assert (spans[0].start, spans[0].end) == (1.0, 1.2)


# ---------------------------------------------------------------------------
# Tightener: cut planning + re-timing (shared with censor remap)
# ---------------------------------------------------------------------------
def _words() -> list[TranscriptWord]:
    return [
        TranscriptWord(text="hello", start=0.0, end=0.5),
        TranscriptWord(text="um", start=0.6, end=0.9),
        TranscriptWord(text="world", start=1.0, end=1.6),
        # long gap 1.6 -> 4.0 (2.4s) gets trimmed
        TranscriptWord(text="again", start=4.0, end=4.6),
    ]


def test_plan_tightened_cuts_drops_fillers_and_long_silence() -> None:
    keeps = plan_tightened_cuts(_words(), 0.0, 5.0)
    # No keep range may cover the filler word or the trimmed portion past the 2.0s hold (3.60..3.85).
    for start, end in keeps:
        assert not (start <= 0.65 and end >= 0.85), "filler 0.6-0.9 must be cut"
        assert not (start < 3.72 < end), "excess silence after 2.0s hold must be cut"
    # First 2.0s of silence after "world" (1.6 -> 3.6) must remain intact.
    assert any(start <= 1.6 and end >= 3.55 for start, end in keeps)
    assert keeps[0][0] == 0.0
    assert keeps[-1][1] == 5.0


def test_plan_tightened_cuts_without_fillers_keeps_them() -> None:
    keeps = plan_tightened_cuts(_words(), 0.0, 5.0, cut_fillers=False)
    assert any(start <= 0.65 and end >= 0.85 for start, end in keeps)


def test_plan_tightened_cuts_returns_full_range_for_no_words() -> None:
    assert plan_tightened_cuts([], 0.0, 3.0) == [(0.0, 3.0)]


def test_plan_tightened_cuts_are_clip_local() -> None:
    words = [TranscriptWord(text="hi", start=10.0, end=10.5)]
    keeps = plan_tightened_cuts(words, 10.0, 11.0)
    assert keeps[0][0] == pytest.approx(0.0)
    assert keeps[-1][1] == pytest.approx(1.0)


def test_remap_words_to_tightened_compresses_timeline() -> None:
    keeps = [(0.0, 1.0), (4.0, 5.0)]
    remapped = remap_words_to_tightened(_words(), 0.0, keeps)
    # "hello" stays at 0; "again" (4.0-4.6 source) moves to 1.0-1.6 tightened.
    by_text = {word.text: word for word in remapped}
    assert by_text["hello"].start == pytest.approx(0.0)
    assert by_text["again"].start == pytest.approx(1.0)
    assert by_text["again"].end == pytest.approx(1.6)
    # Removed regions are dropped entirely.
    assert "world" not in by_text


def test_remap_words_drops_fully_removed_words() -> None:
    remapped = remap_words_to_tightened(
        [TranscriptWord(text="um", start=0.6, end=0.9)], 0.0, [(0.0, 0.5), (1.0, 2.0)]
    )
    assert remapped == []


def test_build_select_expression() -> None:
    assert build_ffmpeg_select_expression([]) == "1"
    assert (
        build_ffmpeg_select_expression([(0.0, 1.5), (2.0, 3.25)])
        == "between(t,0.000,1.500)+between(t,2.000,3.250)"
    )


def test_remap_cues_to_kept_matches_tightener_math() -> None:
    cue = BleepCue(cue_id="b", clock="E", start=4.0, end=4.5)
    remapped = remap_cues_to_kept([cue], [(0.0, 1.0), (4.0, 5.0)])
    assert len(remapped) == 1
    assert remapped[0].start == pytest.approx(1.0)
    assert remapped[0].end == pytest.approx(1.5)