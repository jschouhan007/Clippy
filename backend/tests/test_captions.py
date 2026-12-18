"""Tests for caption rebasing and the SRT / ASS writers (offline, fast).

Covers clip-local time rebasing, boundary clamping, word dropping, line wrapping,
both subtitle writers, and the Windows FFmpeg filter-path escaping helper.
"""

from __future__ import annotations

from pathlib import Path

from viralcut.core.schemas import TranscriptWord
from viralcut.editing.captions import (
    CAPTION_PRESETS,
    CaptionConfig,
    build_caption_track,
    escape_ffmpeg_filter_path,
    format_ass_timestamp,
    format_srt_timestamp,
    render_ass,
    render_srt,
    write_ass,
    write_srt,
)
from viralcut.intelligence.segmenter import WordToken

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _words(spec: list[tuple[str, float, float]]) -> list[TranscriptWord]:
    return [TranscriptWord(text=text, start=start, end=end) for text, start, end in spec]


def _tokens(spec: list[tuple[str, float, float]]) -> list[WordToken]:
    return [
        WordToken(index=index, text=text, start=start, end=end)
        for index, (text, start, end) in enumerate(spec)
    ]


# ---------------------------------------------------------------------------
# Rebasing / clamping
# ---------------------------------------------------------------------------


def test_build_caption_track_rebases_to_clip_local_time() -> None:
    words = _words([("hello", 10.0, 10.5), ("world", 10.6, 11.0)])
    track = build_caption_track(words, 10.0, 20.0)
    assert not track.is_empty
    first = track.lines[0]
    assert first.start == 0.0
    assert first.words[0].text == "hello"
    assert first.words[0].start == 0.0
    assert first.words[0].end == 0.5
    assert first.words[1].start == 0.6


def test_build_caption_track_drops_words_outside_window() -> None:
    words = _words(
        [
            ("before", 1.0, 2.0),  # entirely before
            ("inside", 5.0, 5.5),  # inside
            ("after", 30.0, 31.0),  # entirely after
        ]
    )
    track = build_caption_track(words, 4.0, 6.0)
    words_seen = [word.text for line in track.lines for word in line.words]
    assert words_seen == ["inside"]


def test_build_caption_track_clamps_straddling_words() -> None:
    # "straddle" starts before the window and ends inside it.
    words = _words([("straddle", 3.0, 4.5)])
    track = build_caption_track(words, 4.0, 10.0)
    word = track.lines[0].words[0]
    assert word.start == 0.0
    assert word.end == 0.5


def test_build_caption_track_clamps_trailing_word() -> None:
    # Word extends past the window end -> clamped to window duration.
    words = _words([("tail", 9.0, 12.0)])
    track = build_caption_track(words, 4.0, 10.0)
    word = track.lines[0].words[0]
    assert word.start == 5.0
    assert word.end == 6.0  # 10.0 - 4.0


def test_build_caption_track_empty_window() -> None:
    track = build_caption_track(_words([("x", 0.0, 1.0)]), 5.0, 5.0)
    assert track.is_empty


def test_build_caption_track_accepts_word_tokens() -> None:
    track = build_caption_track(_tokens([("hi", 2.0, 2.4)]), 2.0, 4.0)
    assert track.lines[0].words[0].text == "hi"
    assert track.lines[0].words[0].start == 0.0


def test_build_caption_track_wraps_long_lines() -> None:
    words = _words([(f"w{index}", index * 0.3, index * 0.3 + 0.2) for index in range(12)])
    config = CaptionConfig(max_chars_per_line=8)
    track = build_caption_track(words, 0.0, 10.0, config=config)
    assert len(track.lines) >= 2
    for line in track.lines:
        assert len(line.text) <= 8 or len(line.words) == 1


def test_build_caption_track_breaks_on_pause() -> None:
    words = _words([("one", 0.0, 0.3), ("two", 2.0, 2.3)])
    track = build_caption_track(words, 0.0, 10.0)
    assert len(track.lines) == 2


# ---------------------------------------------------------------------------
# Timestamp formatting
# ---------------------------------------------------------------------------


def test_format_srt_timestamp() -> None:
    assert format_srt_timestamp(0.0) == "00:00:00,000"
    assert format_srt_timestamp(1.5) == "00:00:01,500"
    assert format_srt_timestamp(3661.25) == "01:01:01,250"


def test_format_ass_timestamp() -> None:
    assert format_ass_timestamp(0.0) == "0:00:00.00"
    assert format_ass_timestamp(1.5) == "0:00:01.50"
    assert format_ass_timestamp(3661.25) == "1:01:01.25"


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def test_render_srt_contains_numbered_cues() -> None:
    track = build_caption_track(_words([("hello", 0.0, 0.5)]), 0.0, 5.0)
    text = render_srt(track)
    assert "1\n" in text
    assert "00:00:00,000 --> 00:00:00,500" in text
    assert "hello" in text


def test_render_ass_has_valid_header_and_style() -> None:
    track = build_caption_track(_words([("hello", 0.0, 0.5)]), 0.0, 5.0)
    text = render_ass(track)
    assert "[Script Info]" in text
    assert "PlayResX: 1080" in text
    assert "PlayResY: 1920" in text
    assert "[V4+ Styles]" in text
    assert "Style: Default," in text
    assert "[Events]" in text
    assert "Dialogue: 0,0:00:00.00,0:00:00.50,Default,,0,0,0,,hello" in text


def test_write_srt_and_ass_create_files(tmp_path: Path) -> None:
    track = build_caption_track(_words([("hello", 0.0, 0.5)]), 0.0, 5.0)
    srt_path = write_srt(tmp_path / "nested" / "clip.srt", track)
    ass_path = write_ass(tmp_path / "nested" / "clip.ass", track)
    assert srt_path.is_file()
    assert ass_path.is_file()
    assert "hello" in srt_path.read_text(encoding="utf-8")
    assert "Default" in ass_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# FFmpeg filter-path escaping (Windows footgun)
# ---------------------------------------------------------------------------


def test_escape_ffmpeg_filter_path_quotes_and_escapes_colon() -> None:
    escaped = escape_ffmpeg_filter_path(r"C:\Users\me\My Videos\clip.ass")
    # Wrapped in single quotes so spaces survive the filtergraph tokeniser.
    assert escaped.startswith("'") and escaped.endswith("'")
    # Drive-letter colon escaped for the filter argument parser.
    assert escaped.startswith("'C\\:")
    # Backslashes are normalised away (path is rendered with forward slashes).
    assert "\\Users" not in escaped
    # Spaces preserved.
    assert "My Videos" in escaped


def test_escape_ffmpeg_filter_path_is_deterministic(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "clip.ass"
    assert escape_ffmpeg_filter_path(target) == escape_ffmpeg_filter_path(target)


def test_escape_ffmpeg_filter_path_handles_spaces(tmp_path: Path) -> None:
    spaced = tmp_path / "a b c" / "clip.ass"
    escaped = escape_ffmpeg_filter_path(spaced)
    assert "a b c" in escaped
    assert escaped.startswith("'")


def test_render_ass_karaoke_highlighting() -> None:
    words = _words([("hello", 0.0, 0.4), ("world", 0.4, 0.8)])
    track = build_caption_track(words, 0.0, 5.0)
    config = CaptionConfig(karaoke=True, highlight_colour="&H0000FFFF")
    text = render_ass(track, config=config)
    assert "Dialogue: 0,0:00:00.00,0:00:00.40,Default,,0,0,0,,{\\c&H0000FFFF&}hello{\\c&H00FFFFFF&} world" in text
    assert "Dialogue: 0,0:00:00.40,0:00:00.80,Default,,0,0,0,,hello {\\c&H0000FFFF&}world{\\c&H00FFFFFF&}" in text


def test_caption_presets() -> None:
    assert "karaoke_yellow" in CAPTION_PRESETS
    assert "karaoke_green" in CAPTION_PRESETS
    assert CAPTION_PRESETS["karaoke_yellow"].karaoke is True
    assert CAPTION_PRESETS["karaoke_yellow"].highlight_colour == "&H0000FFFF"


def test_render_ass_devanagari_forces_nirmala_and_zero_spacing() -> None:
    words = _words([("नमस्ते", 0.0, 0.5), ("दुनिया", 0.5, 1.0)])
    track = build_caption_track(words, 0.0, 4.0, config=CAPTION_PRESETS["beast_slam"])
    ass = render_ass(track, config=CAPTION_PRESETS["beast_slam"])
    assert "Style: Default,Nirmala UI," in ass
    assert ",100,100,0,0," in ass
    assert "नमस्ते" in ass
