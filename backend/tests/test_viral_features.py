"""Unit tests for newly integrated viral clipping features:
- Contextual emojis & power words (from supoclip / opusclip)
- Silence & filler tightener (from chopify)
- ASS Hook Title banner and viral presets (hormozi, mrbeast)
- Multi-face 2-speaker focal clustering (from openshorts active-speaker analysis)
"""

from __future__ import annotations

import pytest

from viralcut.core.schemas import TranscriptWord
from viralcut.editing.captions import (
    CAPTION_PRESETS,
    CaptionConfig,
    CaptionLineWord,
    build_caption_track,
    render_ass,
)
from viralcut.editing.emojis import (
    annotate_words_with_emojis,
    is_power_word,
    normalize_word_token,
)
from viralcut.editing.tightener import (
    build_ffmpeg_select_expression,
    plan_tightened_cuts,
    remap_words_to_tightened,
)
from viralcut.vision.face_tracker import _resolve_speaker_focal_x


# ---------------------------------------------------------------------------
# 1. Emoji & Power Word Tests
# ---------------------------------------------------------------------------
def test_normalize_word_token() -> None:
    assert normalize_word_token("Money!") == "money"
    assert normalize_word_token("AI...") == "ai"
    assert normalize_word_token(" growth ") == "growth"


def test_is_power_word() -> None:
    assert is_power_word("secret") is True
    assert is_power_word("INSANE!") is True
    assert is_power_word("apple") is False


def test_annotate_words_with_emojis() -> None:
    words = [
        CaptionLineWord(text="This", start=0.0, end=0.3),
        CaptionLineWord(text="secret", start=0.3, end=0.6),
        CaptionLineWord(text="made", start=0.6, end=0.9),
        CaptionLineWord(text="me", start=0.9, end=1.2),
        CaptionLineWord(text="money", start=1.2, end=1.5),
        CaptionLineWord(text="fast", start=1.5, end=1.8),
    ]

    annotated = annotate_words_with_emojis(words, rate_limit_words=2)
    texts = [w.text for w in annotated]

    assert "secret 🤫" in texts
    assert "money 💰" in texts


# ---------------------------------------------------------------------------
# 2. Silence & Filler Tightener Tests
# ---------------------------------------------------------------------------
def test_plan_tightened_cuts_drops_long_silence() -> None:
    words = [
        TranscriptWord(text="Hello", start=1.0, end=1.5),
        # 1.5s silence gap here between 1.5 and 3.0
        TranscriptWord(text="world", start=3.0, end=3.5),
    ]
    keeps = plan_tightened_cuts(words, 0.0, 4.0, max_silence_gap=0.5)
    assert len(keeps) == 2
    # First chunk keeps around Hello, second chunk around world
    assert keeps[0][0] == 0.0
    assert keeps[1][1] == 4.0


def test_plan_tightened_cuts_keeps_2s_post_dialogue_silence() -> None:
    # A 1.8s natural pause is below the default threshold and stays completely uncut.
    natural_words = [
        TranscriptWord(text="Hello", start=0.5, end=1.0),
        TranscriptWord(text="world", start=2.8, end=3.3),
    ]
    assert plan_tightened_cuts(natural_words, 0.0, 4.0) == [(0.0, 4.0)]

    # A 5.0s dead pause holds 2.0s after dialogue ends (1.0 -> 3.0) before cutting excess silence.
    long_pause_words = [
        TranscriptWord(text="Hello", start=0.5, end=1.0),
        TranscriptWord(text="world", start=6.0, end=6.5),
    ]
    keeps = plan_tightened_cuts(long_pause_words, 0.0, 7.0)
    assert keeps == [(0.0, pytest.approx(3.0)), (pytest.approx(5.85), 7.0)]


def test_plan_tightened_cuts_drops_filler_words() -> None:
    words = [
        TranscriptWord(text="Start", start=0.5, end=0.8),
        TranscriptWord(text="um", start=1.0, end=1.3),
        TranscriptWord(text="point", start=1.6, end=2.0),
    ]
    keeps = plan_tightened_cuts(words, 0.0, 2.5, cut_fillers=True)
    # The 'um' is dropped, producing segmented keeps
    assert len(keeps) >= 2


def test_remap_words_to_tightened() -> None:
    words = [
        TranscriptWord(text="Alpha", start=0.0, end=1.0),
        TranscriptWord(text="Beta", start=3.0, end=4.0),
    ]
    keeps = [(0.0, 1.0), (3.0, 4.0)]
    remapped = remap_words_to_tightened(words, 0.0, keeps)
    assert len(remapped) == 2
    assert remapped[0].text == "Alpha"
    assert remapped[0].start == 0.0
    assert remapped[0].end == 1.0
    assert remapped[1].text == "Beta"
    assert remapped[1].start == 1.0  # Shifted right after Alpha (1.0 + 0)
    assert remapped[1].end == 2.0


def test_build_ffmpeg_select_expression() -> None:
    keeps = [(0.0, 2.5), (3.0, 5.2)]
    expr = build_ffmpeg_select_expression(keeps)
    assert expr == "between(t,0.000,2.500)+between(t,3.000,5.200)"


# ---------------------------------------------------------------------------
# 3. ASS Hook Title Banner & Preset Tests
# ---------------------------------------------------------------------------
def test_render_ass_with_hook_title_banner() -> None:
    words = [TranscriptWord(text="watch", start=0.0, end=0.5)]
    track = build_caption_track(words, 0.0, 5.0)
    ass_text = render_ass(track, hook_title="HOW TO WIN AT LIFE 🚀", hook_duration=3.5)

    assert "Style: HookTitle" in ass_text
    assert "HOW TO WIN AT LIFE 🚀" in ass_text
    assert "0:00:03.50" in ass_text


def test_hormozi_and_mrbeast_presets() -> None:
    assert "hormozi" in CAPTION_PRESETS
    assert "mrbeast" in CAPTION_PRESETS

    hormozi = CAPTION_PRESETS["hormozi"]
    assert hormozi.karaoke is True
    assert hormozi.emojis is True
    assert hormozi.uppercase is True

    mrbeast = CAPTION_PRESETS["mrbeast"]
    assert mrbeast.karaoke is True
    assert mrbeast.highlight_colour == "&H000000FF"


# ---------------------------------------------------------------------------
# 4. Multi-Face 2-Speaker Clustering Tests
# ---------------------------------------------------------------------------
def test_resolve_speaker_focal_x_single_speaker() -> None:
    # Clustered around x=480 on a 1920-wide video
    centers = [475.0, 480.0, 485.0, 478.0]
    focal = _resolve_speaker_focal_x(centers, 1920)
    assert 475.0 <= focal <= 485.0


def test_resolve_speaker_focal_x_two_speaker_podcast() -> None:
    # 1920-wide video: Host at x=400 (4 frames), Guest at x=1500 (2 frames)
    centers = [400.0, 405.0, 395.0, 410.0, 1500.0, 1510.0]
    focal = _resolve_speaker_focal_x(centers, 1920)
    # Must lock onto host cluster (~400), NEVER the empty midpoint (~950)
    assert 390.0 <= focal <= 420.0
