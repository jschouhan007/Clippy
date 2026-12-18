"""Caption track construction and subtitle writers (SRT + ASS/SSA).

Captions are built from the transcript's word stream (:class:`WordToken` from
:mod:`viralcut.intelligence.segmenter`) intersected with a clip's collapsed
source window, then **re-based to clip-local time** so a burned-in subtitle file
matches the trimmed clip. Words that fall entirely outside the window are
dropped; words that straddle a boundary are clamped to it.

Two writers are provided:

* :func:`write_srt` - a portable SubRip sidecar (``.srt``).
* :func:`write_ass` - an Advanced SubStation Alpha file (``.ass``) used for
  burned-in styling (font size, bottom position, outline, safe margins for 9:16).

:func:`escape_ffmpeg_filter_path` is the Windows footgun guard: it converts an
absolute path into something safe to embed inside an FFmpeg ``subtitles=`` /
``ass=`` filter argument.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from viralcut.core.schemas import TranscriptWord
from viralcut.intelligence.segmenter import WordToken

__all__ = [
    "CAPTION_PRESETS",
    "CaptionConfig",
    "CaptionLine",
    "CaptionLineWord",
    "CaptionTrack",
    "build_caption_track",
    "caption_config_for_language",
    "caption_config_for_platform",
    "escape_ffmpeg_filter_path",
    "format_ass_timestamp",
    "format_srt_timestamp",
    "render_ass",
    "render_srt",
    "write_ass",
    "write_srt",
]


def _has_devanagari_text(text: str | None) -> bool:
    if not text:
        return False
    return any("\u0900" <= ch <= "\u097f" for ch in text)


def caption_config_for_language(
    config: CaptionConfig,
    language: str | None = None,
    *,
    track: CaptionTrack | None = None,
    extra_text: str | None = None,
) -> CaptionConfig:
    """Adapt font and letter-spacing for Hindi Devanagari so libass shapes matras cleanly."""
    from dataclasses import replace as _replace

    lang_norm = (language or "").strip().lower()
    is_hindi = lang_norm in {"hi", "hin", "hindi", "hi-in"} or _has_devanagari_text(extra_text)
    if not is_hindi and track is not None:
        is_hindi = any(_has_devanagari_text(line.text) for line in track.lines)

    if not is_hindi:
        return config

    updates: dict[str, object] = {}
    if config.font_name != "Nirmala UI":
        updates["font_name"] = "Nirmala UI"
    # Non-zero horizontal Spacing in ASS detaches Devanagari matras/conjuncts.
    if config.spacing != 0.0:
        updates["spacing"] = 0.0
    if not updates:
        return config
    return _replace(config, **updates)


@dataclass(frozen=True)
class CaptionConfig:
    """Styling and layout parameters for burned-in captions (minimal, readable)."""

    font_name: str = "Arial"
    font_size: int = 48
    #: Outline (border) thickness in pixels.
    outline: int = 3
    #: ASS colours are ``&HAABBGGRR`` (alpha, blue, green, red); alpha 00 = opaque.
    primary_colour: str = "&H00FFFFFF"  # white text
    outline_colour: str = "&H00000000"  # black outline
    highlight_colour: str = "&H0000FFFF"  # active word highlight colour (default yellow)
    karaoke: bool = False  # when True, renders animated active-word karaoke styling
    emojis: bool = False  # when True, inserts contextual emojis next to keywords
    uppercase: bool = False  # when True, forces all words to uppercase
    style_preset: str = "default"
    #: Vertical alignment: 2 = bottom-centre in ASS.
    alignment: int = 2
    #: Safe-area margins (pixels) that avoid platform UI chrome on 9:16.
    margin_l: int = 60
    margin_r: int = 60
    #: Bottom margin: raised well clear of the bottom edge for 9:16 safe area.
    margin_v: int = 260
    max_chars_per_line: int = 22
    max_lines: int = 2
    #: Screen geometry recorded in the ASS header (matches the render target).
    play_res_x: int = 1080
    play_res_y: int = 1920
    #: Platform safe area margins (pixels from edges to avoid UI chrome).
    safe_area_top: int = 150
    safe_area_bottom: int = 300
    #: ASS typography & poppy word-emphasis enhancements.
    bold: int = -1  # -1 = bold, 0 = regular
    italic: int = 0  # -1 = italic, 0 = regular
    spacing: float = 0.0
    border_style: int = 1  # 1 = outline + drop shadow, 3 = opaque box/pill backdrop
    shadow: float = 0.0
    back_colour: str = "&H64000000"  # &HAABBGGRR box/shadow colour
    word_pop_scale: int = 100  # >100 (e.g. 120) pops active karaoke word scale


CAPTION_PRESETS: dict[str, CaptionConfig] = {
    "default": CaptionConfig(),
    "karaoke_yellow": CaptionConfig(
        font_name="Arial",
        font_size=52,
        outline=4,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H0000FFFF",  # Vibrant yellow
        karaoke=True,
        style_preset="karaoke_yellow",
    ),
    "karaoke_green": CaptionConfig(
        font_name="Arial",
        font_size=52,
        outline=4,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H0000FF00",  # Vibrant lime
        karaoke=True,
        style_preset="karaoke_green",
    ),
    "hormozi": CaptionConfig(
        font_name="Arial",
        font_size=54,
        outline=4,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H0066FF00",  # High-energy green
        karaoke=True,
        emojis=True,
        uppercase=True,
        style_preset="hormozi",
    ),
    "mrbeast": CaptionConfig(
        font_name="Arial",
        font_size=56,
        outline=5,
        primary_colour="&H0000FFFF",  # Bright yellow
        outline_colour="&H00000000",
        highlight_colour="&H000000FF",  # Red active word pop
        karaoke=True,
        emojis=True,
        uppercase=True,
        style_preset="mrbeast",
    ),
    "clean_white": CaptionConfig(
        font_name="Arial",
        font_size=46,
        outline=3,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H00FFFFFF",
        karaoke=False,
        style_preset="clean_white",
    ),
    "minimal": CaptionConfig(
        font_name="Arial",
        font_size=42,
        outline=2,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H00FFFFFF",
        karaoke=False,
        style_preset="minimal",
    ),
    "bold_hook": CaptionConfig(
        font_name="Arial",
        font_size=54,
        outline=4,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H0000FFFF",  # High-contrast yellow pop
        karaoke=True,
        emojis=False,
        uppercase=True,
        style_preset="bold_hook",
    ),
    "podcast": CaptionConfig(
        font_name="Arial",
        font_size=50,
        outline=3,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H0079FBC1",  # Crisp mint/lime highlight
        karaoke=True,
        emojis=False,
        uppercase=False,
        style_preset="podcast",
    ),
    # --- Trending & Poppy Creator Caption Styles ---------------------------
    "tiktok_pop": CaptionConfig(
        font_name="Arial Black",
        font_size=58,
        outline=5,
        shadow=3.0,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00000000",
        highlight_colour="&H0079FBC1",  # Acid-lime/mint pop
        karaoke=True,
        emojis=True,
        uppercase=True,
        max_chars_per_line=14,
        word_pop_scale=122,
        style_preset="tiktok_pop",
    ),
    "hormozi_pill": CaptionConfig(
        font_name="Arial Black",
        font_size=54,
        outline=10,
        border_style=3,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00121414",
        back_colour="&HD8121414",
        highlight_colour="&H0000E5FF",  # Gold/amber active word pop
        karaoke=True,
        emojis=True,
        uppercase=True,
        max_chars_per_line=16,
        word_pop_scale=116,
        style_preset="hormozi_pill",
    ),
    "beast_slam": CaptionConfig(
        font_name="Impact",
        font_size=64,
        outline=6,
        shadow=4.0,
        spacing=1.0,
        primary_colour="&H0000FFFF",
        outline_colour="&H00000000",
        highlight_colour="&H000033FF",  # Fiery red-orange active punch
        karaoke=True,
        emojis=True,
        uppercase=True,
        max_chars_per_line=12,
        word_pop_scale=126,
        style_preset="beast_slam",
    ),
    "neon_cyber": CaptionConfig(
        font_name="Trebuchet MS",
        font_size=54,
        outline=3,
        shadow=5.0,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00C800FF",  # Electric magenta neon rim
        back_colour="&H90C800FF",
        highlight_colour="&H00FFFF00",  # Electric cyan pop
        karaoke=True,
        emojis=True,
        uppercase=True,
        max_chars_per_line=16,
        word_pop_scale=118,
        style_preset="neon_cyber",
    ),
    "neon_lime": CaptionConfig(
        font_name="Segoe UI Black",
        font_size=54,
        outline=4,
        shadow=4.0,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00183018",
        back_colour="&H9022FF66",
        highlight_colour="&H0079FBC1",  # Neon lime active word
        karaoke=True,
        emojis=True,
        uppercase=True,
        max_chars_per_line=15,
        word_pop_scale=120,
        style_preset="neon_lime",
    ),
    "glass_box": CaptionConfig(
        font_name="Segoe UI",
        font_size=46,
        outline=11,
        border_style=3,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00141819",
        back_colour="&HB8141819",  # Frosted dark translucent pill
        highlight_colour="&H0079FBC1",
        karaoke=True,
        emojis=False,
        uppercase=False,
        max_chars_per_line=22,
        word_pop_scale=112,
        style_preset="glass_box",
    ),
    "serif_editorial": CaptionConfig(
        font_name="Georgia",
        font_size=50,
        bold=0,
        italic=-1,
        outline=2,
        shadow=3.0,
        primary_colour="&H00F8F8F2",
        outline_colour="&H00121212",
        highlight_colour="&H007BE0FF",  # Warm champagne gold
        karaoke=True,
        emojis=False,
        uppercase=False,
        max_chars_per_line=20,
        word_pop_scale=110,
        style_preset="serif_editorial",
    ),
    "creator_mint": CaptionConfig(
        font_name="Segoe UI Black",
        font_size=52,
        outline=4,
        shadow=3.0,
        primary_colour="&H00FFFFFF",
        outline_colour="&H000D1412",
        highlight_colour="&H0060FFA8",
        karaoke=True,
        emojis=True,
        uppercase=False,
        max_chars_per_line=18,
        word_pop_scale=118,
        style_preset="creator_mint",
    ),
    "fire_gradient": CaptionConfig(
        font_name="Impact",
        font_size=58,
        outline=5,
        shadow=4.0,
        primary_colour="&H00FFFFFF",
        outline_colour="&H00180000",
        highlight_colour="&H00007BFF",  # Vibrant tangerine flame
        karaoke=True,
        emojis=True,
        uppercase=True,
        max_chars_per_line=14,
        word_pop_scale=122,
        style_preset="fire_gradient",
    ),
    "retro_arcade": CaptionConfig(
        font_name="Consolas",
        font_size=48,
        outline=3,
        shadow=3.0,
        spacing=1.5,
        primary_colour="&H00B0FF98",
        outline_colour="&H000C1808",
        highlight_colour="&H0000FFFF",  # Arcade yellow active word
        karaoke=True,
        emojis=False,
        uppercase=True,
        max_chars_per_line=20,
        word_pop_scale=114,
        style_preset="retro_arcade",
    ),
}


@dataclass(frozen=True)
class CaptionLineWord:
    """A single word within a caption line, in clip-local time."""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class CaptionLine:
    """A caption cue spanning several words on screen simultaneously."""

    start: float
    end: float
    words: list[CaptionLineWord] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words).strip()

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class CaptionTrack:
    """A clip-local caption track plus the clip window it was derived from."""

    clip_start: float
    clip_end: float
    lines: list[CaptionLine] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.lines

    @property
    def duration(self) -> float:
        return max(0.0, self.clip_end - self.clip_start)


def _split_lines(
    words: list[CaptionLineWord], config: CaptionConfig
) -> list[list[CaptionLineWord]]:
    """Greedily wrap words into lines bounded by char/line budgets.

    A new line begins when adding the next word would exceed
    ``max_chars_per_line``, when there is a clear pause (>= 0.5s) between
    words, or at natural language break points (after punctuation, before
    conjunctions) for more readable captions.
    """
    # Natural break points for more readable captions
    _BREAK_BEFORE = frozenset({
        "and", "but", "or", "so", "because", "that", "which", "when",
        "if", "then", "while", "although", "however", "therefore",
    })
    _NO_BREAK_AFTER = frozenset({
        "a", "an", "the", "in", "on", "at", "for", "with", "of", "to",
        "by", "from", "is", "are", "was", "were",
    })

    lines: list[list[CaptionLineWord]] = []
    current: list[CaptionLineWord] = []
    current_len = 0
    pause_threshold = 0.5

    for i, word in enumerate(words):
        if not word.text:
            continue
        projected = current_len + (1 if current else 0) + len(word.text)
        big_gap = bool(current) and (word.start - current[-1].end) >= pause_threshold

        # Natural language break: before conjunctions (after first 3 words)
        natural_break = False
        if current and len(current) >= 3:
            word_lower = word.text.lower().rstrip(".,!?;:")
            if word_lower in _BREAK_BEFORE:
                natural_break = True
            # Don't break if previous word is an article/preposition
            prev_lower = current[-1].text.lower().rstrip(".,!?;:")
            if prev_lower in _NO_BREAK_AFTER:
                natural_break = False

        # Break after punctuation (comma, semicolon, colon)
        punct_break = False
        if current and len(current) >= 2:
            prev_text = current[-1].text.rstrip()
            if prev_text and prev_text[-1] in ",;:—":
                punct_break = True

        should_break = (
            projected > config.max_chars_per_line
            or big_gap
            or (natural_break and projected > config.max_chars_per_line * 0.5)
            or (punct_break and projected > config.max_chars_per_line * 0.6)
        )

        if current and should_break:
            lines.append(current)
            current = []
            current_len = 0
            projected = len(word.text)
        current.append(word)
        current_len = projected

    if current:
        lines.append(current)
    return lines


def build_caption_track(
    words: list[WordToken] | list[TranscriptWord],
    clip_start: float,
    clip_end: float,
    *,
    config: CaptionConfig | None = None,
) -> CaptionTrack:
    """Build a clip-local caption track from transcript words.

    Words entirely outside ``[clip_start, clip_end]`` are dropped and words that
    straddle a boundary are clamped. Returned timestamps are relative to
    ``clip_start``.
    """
    resolved = config or CaptionConfig()
    track = CaptionTrack(clip_start=clip_start, clip_end=clip_end)
    if clip_end <= clip_start:
        return track

    local_words: list[CaptionLineWord] = []
    for word in words:
        start = float(word.start)
        end = float(word.end)
        if end <= clip_start or start >= clip_end:
            continue
        local_start = round(max(0.0, start - clip_start), 4)
        local_end = round(min(clip_end - clip_start, end - clip_start), 4)
        if local_end <= local_start:
            # Guard against zero-length words after clamping.
            local_end = min(clip_end - clip_start, local_start + 0.01)
        text = (word.text or "").strip()
        if not text:
            continue
        local_words.append(CaptionLineWord(text=text, start=local_start, end=local_end))

    local_words.sort(key=lambda w: (w.start, w.end))

    if resolved.uppercase:
        local_words = [
            CaptionLineWord(text=w.text.upper(), start=w.start, end=w.end)
            for w in local_words
        ]

    if resolved.emojis:
        from viralcut.editing.emojis import annotate_words_with_emojis

        local_words = annotate_words_with_emojis(local_words)

    for line_words in _split_lines(local_words, resolved):
        if not line_words:
            continue
        track.lines.append(
            CaptionLine(
                start=line_words[0].start,
                end=max(word.end for word in line_words),
                words=line_words,
            )
        )
    return track


def caption_config_for_platform(
    base: CaptionConfig | None,
    width: int,
    height: int,
    *,
    raise_for_low_face: bool = False,
    font_name_override: str | None = None,
    brand_highlight_ass: str | None = None,
    font_size_override: int | None = None,
) -> CaptionConfig:
    """Adapt caption PlayRes, wrap budget, font size, and safe-area margins for target dimensions."""
    from dataclasses import replace as _replace

    resolved = base or CaptionConfig()
    base_font_size = (
        max(24, min(120, int(font_size_override)))
        if font_size_override is not None
        else resolved.font_size
    )
    aspect = width / max(1, height)
    if aspect >= 1.4:  # 16:9 landscape
        margin_v = max(60, int(height * 0.08))
        margin_l = max(80, int(width * 0.08))
        font_size = max(28, int(base_font_size * 0.85))
        max_chars = max(32, int(resolved.max_chars_per_line * 1.6))
    elif aspect >= 0.9:  # 1:1 square
        margin_v = max(90, int(height * 0.11))
        margin_l = 60
        font_size = max(30, int(base_font_size * 0.92))
        max_chars = max(24, int(resolved.max_chars_per_line * 1.15))
    else:  # 9:16 portrait (TikTok/Reels/Shorts bottom chrome safe zone)
        margin_v = max(resolved.margin_v, int(height * 0.155))
        if raise_for_low_face:
            margin_v = max(margin_v, int(height * 0.24))
        margin_l = resolved.margin_l
        font_size = base_font_size
        max_chars = resolved.max_chars_per_line

    updates: dict[str, object] = {
        "play_res_x": width,
        "play_res_y": height,
        "margin_v": margin_v,
        "margin_l": margin_l,
        "margin_r": margin_l,
        "font_size": font_size,
        "max_chars_per_line": max_chars,
        "safe_area_bottom": margin_v,
    }
    if font_name_override:
        updates["font_name"] = font_name_override
    if brand_highlight_ass:
        updates["highlight_colour"] = brand_highlight_ass
    return _replace(resolved, **updates)


# ---------------------------------------------------------------------------
# Timestamp formatting
# ---------------------------------------------------------------------------
def format_srt_timestamp(seconds: float) -> str:
    """Format ``seconds`` as ``HH:MM:SS,mmm`` (SRT)."""
    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def format_ass_timestamp(seconds: float) -> str:
    """Format ``seconds`` as ``H:MM:SS.cc`` (ASS, centiseconds)."""
    total_cs = max(0, round(seconds * 100))
    hours, remainder = divmod(total_cs, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    secs, centis = divmod(remainder, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{centis:02d}"


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------
def render_srt(track: CaptionTrack) -> str:
    """Render ``track`` as SubRip (``.srt``) text."""
    blocks: list[str] = []
    for index, line in enumerate(track.lines, start=1):
        blocks.append(
            f"{index}\n"
            f"{format_srt_timestamp(line.start)} --> {format_srt_timestamp(line.end)}\n"
            f"{line.text}\n"
        )
    return "\n".join(blocks)


def _ass_style_line(config: CaptionConfig) -> str:
    return (
        "Style: Default,"
        f"{config.font_name},{config.font_size},"
        f"{config.primary_colour},&H000000FF,{config.outline_colour},{config.back_colour},"
        f"{config.bold},{config.italic},0,0,"
        f"100,100,{config.spacing:g},0,"
        f"{config.border_style},"
        f"{config.outline},{config.shadow:g},"
        f"{config.alignment},"
        f"{config.margin_l},{config.margin_r},{config.margin_v},1"
    )


def _format_color_tag(color: str) -> str:
    c = color.strip()
    if not c.endswith("&"):
        c += "&"
    return f"{{\\c{c}}}"


#: Hook-title banner presets: ``(font_size, primary, outline, alignment, margin_v)``.
HOOK_TITLE_STYLES: dict[str, tuple[int, str, str, int, int]] = {
    "stack": (44, "&H0000FFFF", "&H00000000", 8, 160),
    "outline": (46, "&H00FFFFFF", "&H000000FF", 8, 170),
    "slam": (54, "&H0000FFFF", "&H00000000", 8, 150),
    "neon": (44, "&H0000FF00", "&H00FF00FF", 8, 165),
    "viral_lime": (48, "&H0079FBC1", "&H00000000", 8, 155),
    "fire_red": (52, "&H000055FF", "&H00000000", 8, 155),
    "cyan_glow": (46, "&H00FFFF00", "&H00900090", 8, 160),
}


def _hook_style_line(config: CaptionConfig, hook_style: str) -> str:
    """Return the ``Style: HookTitle`` line for ``hook_style``."""
    size, primary, outline_colour, alignment, margin_v = HOOK_TITLE_STYLES.get(
        hook_style, HOOK_TITLE_STYLES["stack"]
    )
    return (
        f"Style: HookTitle,{config.font_name},{size},"
        f"{primary},&H000000FF,{outline_colour},&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,3,1,{alignment},60,60,{margin_v},1"
    )


def render_ass(
    track: CaptionTrack,
    *,
    config: CaptionConfig | None = None,
    hook_title: str | None = None,
    hook_duration: float = 4.0,
    hook_style: str = "stack",
    animation: str = "none",
    animation_intensity: float = 0.5,
) -> str:
    """Render ``track`` as an ASS/SSA subtitle file with a readable default or karaoke style.

    Args:
        track: Clip-local caption track.
        config: Optional caption styling configuration.
        hook_title: Optional top-banner headline burned across the opening seconds.
        hook_duration: How many seconds the hook banner remains visible (default 4.0s).
        hook_style: Hook banner preset (``stack``/``outline``/``slam``/``neon``).
        animation: Caption animation (``none``/``karaoke``/``pop``/``fade``/``bounce``).
            ``none`` reproduces the pre-Phase-3 output exactly.
        animation_intensity: 0..1 strength hint for the animation.
    """
    resolved = config or CaptionConfig()
    resolved = caption_config_for_language(
        resolved,
        track=track,
        extra_text=hook_title,
    )
    styles = [_ass_style_line(resolved)]
    if hook_title and hook_title.strip():
        styles.append(_hook_style_line(resolved, hook_style))

    anim_tag = ""
    if animation and animation not in {"none", "karaoke"}:
        try:
            from viralcut.fx.captions_style import animation_tags

            anim_tag = animation_tags(animation, animation_intensity)
        except Exception:  # pragma: no cover - defensive; never break rendering
            anim_tag = ""

    header = "\n".join(
        [
            "[Script Info]",
            "; Generated by ViralCut AI",
            "ScriptType: v4.00+",
            f"PlayResX: {resolved.play_res_x}",
            f"PlayResY: {resolved.play_res_y}",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding",
            *styles,
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
            "Effect, Text",
        ]
    )
    events: list[str] = []

    if hook_title and hook_title.strip():
        clean_hook = hook_title.strip().replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
        events.append(
            f"Dialogue: 1,0:00:00.00,{format_ass_timestamp(hook_duration)},HookTitle,,0,0,0,,{clean_hook}"
        )

    if not resolved.karaoke:
        for line in track.lines:
            text = line.text.replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
            events.append(
                "Dialogue: 0,"
                f"{format_ass_timestamp(line.start)},{format_ass_timestamp(line.end)},"
                f"Default,,0,0,0,,{anim_tag}{text}"
            )
    else:
        pop_scale = max(100, int(getattr(resolved, "word_pop_scale", 100) or 100))
        if pop_scale > 100:
            hi_c = resolved.highlight_colour.strip()
            hi_c = hi_c if hi_c.endswith("&") else f"{hi_c}&"
            pr_c = resolved.primary_colour.strip()
            pr_c = pr_c if pr_c.endswith("&") else f"{pr_c}&"
            highlight_tag = f"{{\\c{hi_c}\\fscx{pop_scale}\\fscy{pop_scale}}}"
            primary_tag = f"{{\\c{pr_c}\\fscx100\\fscy100}}"
        else:
            highlight_tag = _format_color_tag(resolved.highlight_colour)
            primary_tag = _format_color_tag(resolved.primary_colour)

        for line in track.lines:
            if not line.words:
                text = line.text.replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
                events.append(
                    "Dialogue: 0,"
                    f"{format_ass_timestamp(line.start)},{format_ass_timestamp(line.end)},"
                    f"Default,,0,0,0,,{text}"
                )
                continue

            first_word_start = line.words[0].start
            has_lead_in = first_word_start > line.start + 0.05
            if has_lead_in:
                all_text = line.text.replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
                lead_text = f"{anim_tag}{all_text}" if anim_tag else all_text
                events.append(
                    "Dialogue: 0,"
                    f"{format_ass_timestamp(line.start)},{format_ass_timestamp(first_word_start)},"
                    f"Default,,0,0,0,,{lead_text}"
                )

            prev_word_end = first_word_start if has_lead_in else line.start
            n_words = len(line.words)
            for i, word in enumerate(line.words):
                w_start = max(prev_word_end, float(word.start))
                w_end = max(w_start + 0.05, float(word.end))
                # Bridge brief inter-word pauses inside the same subtitle line so
                # karaoke lines do not flicker out and back in mid-sentence.
                if i + 1 < n_words:
                    next_start = max(w_end, float(line.words[i + 1].start))
                    if next_start - w_end <= 0.5:
                        w_end = next_start
                prev_word_end = w_end

                parts: list[str] = []
                for j, other in enumerate(line.words):
                    escaped_word = other.text.replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
                    if j == i:
                        parts.append(f"{highlight_tag}{escaped_word}{primary_tag}")
                    else:
                        parts.append(escaped_word)

                # Animate line entrance once instead of restarting pop/bounce on every word.
                # For fade animations on karaoke lines, apply fade-in only on the first word
                # and fade-out only on the final word so early words never fade out mid-line.
                line_anim = ""
                if anim_tag and not has_lead_in:
                    if animation == "fade":
                        if i == 0 and n_words == 1:
                            line_anim = anim_tag
                        elif i == 0:
                            line_anim = "{\\fad(120,0)}"
                    elif i == 0:
                        line_anim = anim_tag
                if animation == "fade" and i == n_words - 1 and n_words > 1 and line.end <= prev_word_end + 0.05:
                    line_anim = f"{line_anim}{{\\fad(0,120)}}"
                event_text = f"{line_anim}{' '.join(parts)}" if line_anim else " ".join(parts)
                events.append(
                    "Dialogue: 0,"
                    f"{format_ass_timestamp(w_start)},{format_ass_timestamp(w_end)},"
                    f"Default,,0,0,0,,{event_text}"
                )

            last_word_end = prev_word_end
            if line.end > last_word_end + 0.05:
                all_text = line.text.replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
                events.append(
                    "Dialogue: 0,"
                    f"{format_ass_timestamp(last_word_end)},{format_ass_timestamp(line.end)},"
                    f"Default,,0,0,0,,{all_text}"
                )

    body = "\n".join(events)
    return f"{header}\n{body}\n"


def write_srt(path: Path, track: CaptionTrack) -> Path:
    """Write ``track`` as SRT, creating parent directories; return the path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_srt(track), encoding="utf-8")
    return target


def write_ass(
    path: Path,
    track: CaptionTrack,
    *,
    config: CaptionConfig | None = None,
    hook_title: str | None = None,
    hook_duration: float = 4.0,
    hook_style: str = "stack",
    animation: str = "none",
    animation_intensity: float = 0.5,
) -> Path:
    """Write ``track`` as ASS, creating parent directories; return the path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_ass(
            track,
            config=config,
            hook_title=hook_title,
            hook_duration=hook_duration,
            hook_style=hook_style,
            animation=animation,
            animation_intensity=animation_intensity,
        ),
        encoding="utf-8",
    )
    return target


# ---------------------------------------------------------------------------
# FFmpeg filter-path escaping (Windows footgun)
# ---------------------------------------------------------------------------
_FFMPEG_FILTER_PATH_TRANS = str.maketrans({
    "\\": "\\\\",
    ":": "\\:",
    "'": "'\\\\\\''",
})


def escape_ffmpeg_filter_path(path: Path | str) -> str:
    r"""Return an absolute path safe to embed in an FFmpeg filter argument.

    FFmpeg's filtergraph parser splits arguments on ``:`` and uses ``\`` as an
    escape character, so a raw Windows path like ``C:\Users\a\f.ass`` breaks.
    The transformation, applied in a single pass, is:

    1. resolve to an absolute path and use forward slashes;
    2. escape ``\`` -> ``\\``, ``:`` -> ``\:``, and ``'`` -> ``'\\\'''`` in one pass;
    3. wrap the whole path in single quotes so embedded spaces survive.

    The result is deterministic and testable on any platform.
    """
    absolute = Path(path).resolve()
    text = absolute.as_posix().translate(_FFMPEG_FILTER_PATH_TRANS)
    return f"'{text}'"
