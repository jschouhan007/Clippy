"""Studio 3 Dynamic ASS & SRT Caption Builder (Safe-Zone Aware + EN/HI/Hinglish)."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from viralcut.editing.captions import (
    CaptionLineWord,
    format_ass_timestamp,
    format_srt_timestamp,
)
from viralcut.editing.emojis import annotate_words_with_emojis, is_power_word
from viralcut.studio3.schemas import (
    CaptionRenderConfig,
    NarrationScript,
    TimelinePanelClip,
)

__all__ = ["build_caption_config_for_style", "build_studio3_subtitles"]

_STUDIO3_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "tiktok_pop": {"font_name": "Arial Black", "font_size": 58, "primary": "#FFFFFF", "highlight": "#C1FB79", "outline": "#000000", "ow": 5, "sh": 3.0, "upper": True, "emojis": True},
    "beast_slam": {"font_name": "Impact", "font_size": 64, "primary": "#FFFF00", "highlight": "#FF3B30", "outline": "#000000", "ow": 6, "sh": 4.0, "upper": True, "emojis": True},
    "creator_mint": {"font_name": "Segoe UI Black", "font_size": 52, "primary": "#FFFFFF", "highlight": "#A8FF60", "outline": "#12140D", "ow": 4, "sh": 3.0, "upper": False, "emojis": True},
    "fire_gradient": {"font_name": "Arial Black", "font_size": 58, "primary": "#FFFFFF", "highlight": "#FF7B00", "outline": "#000000", "ow": 5, "sh": 3.0, "upper": True, "emojis": True},
    "hormozi": {"font_name": "Arial Black", "font_size": 54, "primary": "#FFFFFF", "highlight": "#00FF66", "outline": "#000000", "ow": 4, "sh": 2.0, "upper": True, "emojis": True},
    "mrbeast": {"font_name": "Arial Black", "font_size": 56, "primary": "#FFFF00", "highlight": "#FF2A2A", "outline": "#000000", "ow": 5, "sh": 3.0, "upper": True, "emojis": True},
    "bold_hook": {"font_name": "Arial Black", "font_size": 54, "primary": "#FFFFFF", "highlight": "#FFFF00", "outline": "#000000", "ow": 4, "sh": 2.0, "upper": True, "emojis": False},
    "hormozi_pill": {"font_name": "Arial Black", "font_size": 54, "primary": "#FFFFFF", "highlight": "#FFE500", "outline": "#141412", "ow": 10, "sh": 0.0, "upper": True, "emojis": True},
    "glass_box": {"font_name": "Segoe UI", "font_size": 46, "primary": "#FFFFFF", "highlight": "#C1FB79", "outline": "#191814", "ow": 10, "sh": 0.0, "upper": False, "emojis": False},
    "neon_cyber": {"font_name": "Trebuchet MS", "font_size": 54, "primary": "#FFFFFF", "highlight": "#00FFFF", "outline": "#FF00C8", "ow": 3, "sh": 5.0, "upper": True, "emojis": True},
    "neon_lime": {"font_name": "Segoe UI Black", "font_size": 54, "primary": "#FFFFFF", "highlight": "#C1FB79", "outline": "#183018", "ow": 4, "sh": 4.0, "upper": True, "emojis": True},
    "retro_arcade": {"font_name": "Consolas", "font_size": 48, "primary": "#98FFB0", "highlight": "#FFFF00", "outline": "#0B190E", "ow": 3, "sh": 2.0, "upper": True, "emojis": False},
    "serif_editorial": {"font_name": "Georgia", "font_size": 50, "primary": "#F8F8F2", "highlight": "#FFE07B", "outline": "#121212", "ow": 2, "sh": 3.0, "upper": False, "emojis": False},
    "default": {"font_name": "Arial Black", "font_size": 48, "primary": "#FFFFFF", "highlight": "#FFFF00", "outline": "#000000", "ow": 4, "sh": 2.0, "upper": False, "emojis": False},
    "karaoke": {"font_name": "Arial Black", "font_size": 54, "primary": "#FFFFFF", "highlight": "#C1FB79", "outline": "#000000", "ow": 4, "sh": 2.0, "upper": False, "emojis": False},
    "karaoke_yellow": {"font_name": "Arial", "font_size": 52, "primary": "#FFFFFF", "highlight": "#FFFF00", "outline": "#000000", "ow": 4, "sh": 2.0, "upper": False, "emojis": False},
    "karaoke_green": {"font_name": "Arial", "font_size": 52, "primary": "#FFFFFF", "highlight": "#00FF00", "outline": "#000000", "ow": 4, "sh": 2.0, "upper": False, "emojis": False},
    "podcast": {"font_name": "Arial", "font_size": 50, "primary": "#FFFFFF", "highlight": "#C1FB79", "outline": "#000000", "ow": 3, "sh": 2.0, "upper": False, "emojis": False},
    "clean_white": {"font_name": "Arial", "font_size": 46, "primary": "#FFFFFF", "highlight": "#FFFFFF", "outline": "#000000", "ow": 3, "sh": 2.0, "upper": False, "emojis": False},
    "minimal": {"font_name": "Arial", "font_size": 42, "primary": "#FFFFFF", "highlight": "#FFFFFF", "outline": "#000000", "ow": 2, "sh": 1.0, "upper": False, "emojis": False},
}


def build_caption_config_for_style(
    style: str,
    *,
    font_name: str | None = None,
    font_size: int | None = None,
    position: str | None = None,
) -> CaptionRenderConfig:
    """Resolve a Studio 1/3 caption preset slug + optional font/size overrides into ``CaptionRenderConfig``."""
    preset = _STUDIO3_STYLE_PRESETS.get(style, {})
    eff_font = (font_name or "").strip() or str(preset.get("font_name", "Arial Black"))
    eff_size = int(font_size) if font_size is not None else int(preset.get("font_size", 56))
    eff_size = max(24, min(110, eff_size))
    eff_pos = position if position in {"bottom_safe", "middle", "top_safe"} else "bottom_safe"
    return CaptionRenderConfig(
        style=style,  # type: ignore[arg-type]
        font_name=eff_font,
        font_size=eff_size,
        primary_color=str(preset.get("primary", "#FFFFFF")),
        highlight_color=str(preset.get("highlight", "#C1FB79")),
        outline_color=str(preset.get("outline", "#000000")),
        outline_width=int(preset.get("ow", 4)),
        shadow=float(preset.get("sh", 2.0)),
        position=eff_pos,  # type: ignore[arg-type]
        emojis=bool(preset.get("emojis", False)),
        uppercase=bool(preset.get("upper", False)),
    )

_SPEAKER_PALETTE: tuple[str, ...] = (
    "#FFFFFF",
    "#C1FB79",
    "#5CE1E6",
    "#FFD166",
    "#FF8FA3",
    "#B8B8FF",
)


def _css_to_ass_color(hex_color: str, alpha_hex: str = "00") -> str:
    clean = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(clean) == 3:
        clean = "".join(c * 2 for c in clean)
    if len(clean) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", clean):
        clean = "FFFFFF"
    rr, gg, bb = clean[0:2], clean[2:4], clean[4:6]
    return f"&H{alpha_hex.upper()}{bb.upper()}{gg.upper()}{rr.upper()}"


def _has_devanagari(text: str) -> bool:
    return any("\u0900" <= ch <= "\u097f" for ch in (text or ""))


_CACHED_HINDI_FONT: str | None = None
_CACHED_FONT_MAP: dict[str, str] = {}

_LINUX_FONT_FALLBACKS: dict[str, tuple[str, ...]] = {
    "arial black": ("Noto Sans Black", "Liberation Sans", "DejaVu Sans"),
    "impact": ("Oswald", "Liberation Sans Narrow", "Noto Sans Condensed", "DejaVu Sans"),
    "segoe ui black": ("Noto Sans Black", "DejaVu Sans", "Liberation Sans"),
    "segoe ui": ("Noto Sans", "Liberation Sans", "DejaVu Sans"),
    "arial": ("Liberation Sans", "Noto Sans", "DejaVu Sans"),
    "trebuchet ms": ("Liberation Sans", "Noto Sans", "DejaVu Sans"),
    "georgia": ("Noto Serif", "Liberation Serif", "DejaVu Serif"),
    "consolas": ("DejaVu Sans Mono", "Liberation Mono", "Noto Sans Mono"),
}


def resolve_caption_font_for_platform(font_name: str, *, is_hindi: bool = False) -> str:
    """Resolve a real installed font across Windows and Linux Colab/Kaggle so libass never falls back to tiny default glyphs."""
    if is_hindi:
        return resolve_hindi_caption_font()
    raw = (font_name or "Arial Black").strip() or "Arial Black"
    if sys.platform == "win32":
        return raw
    key = raw.lower()
    if key in _CACHED_FONT_MAP:
        return _CACHED_FONT_MAP[key]
    fc_match = shutil.which("fc-match")
    candidates = _LINUX_FONT_FALLBACKS.get(key, (raw, "Liberation Sans", "DejaVu Sans"))
    if fc_match:
        for fam in candidates:
            try:
                proc = subprocess.run(
                    [fc_match, "-f", "%{family}\n", f"{fam}:style=Bold" if "black" in key or "impact" in key else fam],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                matched = (proc.stdout or "").strip().splitlines()
                if proc.returncode == 0 and matched:
                    picked = matched[0].split(",")[0].strip()
                    if picked:
                        _CACHED_FONT_MAP[key] = picked
                        return picked
            except Exception:
                continue
    _CACHED_FONT_MAP[key] = candidates[-1]
    return _CACHED_FONT_MAP[key]


def resolve_hindi_caption_font() -> str:
    """Resolve an installed Devanagari-capable font across Windows and Linux Colab/Kaggle."""
    global _CACHED_HINDI_FONT
    if _CACHED_HINDI_FONT is not None:
        return _CACHED_HINDI_FONT
    if sys.platform == "win32":
        _CACHED_HINDI_FONT = "Nirmala UI"
        return _CACHED_HINDI_FONT
    candidates = ("Noto Sans Devanagari", "Noto Sans Devanagari UI", "Lohit Devanagari", "FreeSans")
    fc_match = shutil.which("fc-match")
    if fc_match:
        for fam in candidates:
            try:
                proc = subprocess.run(
                    [fc_match, "-f", "%{family}\n", f"{fam}:lang=hi"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                )
                matched = (proc.stdout or "").strip().splitlines()
                if proc.returncode == 0 and matched and "dejavu" not in matched[0].lower():
                    _CACHED_HINDI_FONT = matched[0].split(",")[0].strip()
                    return _CACHED_HINDI_FONT
            except Exception:
                continue
    _CACHED_HINDI_FONT = "Noto Sans Devanagari"
    return _CACHED_HINDI_FONT


def _ass_escape(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _collect_timed_words_from_script(
    script: NarrationScript,
    beat_clips: list[TimelinePanelClip],
) -> list[tuple[CaptionLineWord, str, str]]:
    """Map script word_timings into global timeline offsets [(CaptionLineWord, speaker, emotion)]."""
    beat_start_map: dict[str, float] = {}
    for cl in beat_clips:
        if cl.beat_id and cl.beat_id not in beat_start_map:
            beat_start_map[cl.beat_id] = float(cl.start)

    out: list[tuple[CaptionLineWord, str, str]] = []
    cursor = 0.0
    for beat in script.lines:
        base_t = beat_start_map.get(beat.id, cursor)
        if beat.word_timings:
            for wt in beat.word_timings:
                txt = (wt.text or "").strip()
                if not txt:
                    continue
                s = round(base_t + float(wt.start), 3)
                e = round(max(s + 0.06, base_t + float(wt.end)), 3)
                out.append((CaptionLineWord(text=txt, start=s, end=e), beat.speaker, beat.emotion))
        else:
            tokens = [t for t in re.split(r"\s+", (beat.text or "").strip()) if t]
            dur = max(0.8, float(beat.audio_duration or len(tokens) * 0.34))
            step = dur / float(max(1, len(tokens)))
            for i, tok in enumerate(tokens):
                s = round(base_t + i * step, 3)
                e = round(max(s + 0.06, base_t + (i + 1) * step), 3)
                out.append((CaptionLineWord(text=tok, start=s, end=e), beat.speaker, beat.emotion))
        cursor = max(cursor, base_t + float(beat.audio_duration or 1.4) + float(beat.pause_after_sec or 0.14))
    return out


def build_studio3_subtitles(
    script: NarrationScript,
    clips: list[TimelinePanelClip],
    *,
    cfg: CaptionRenderConfig,
    width: int,
    height: int,
    ass_path: Path,
    srt_path: Path,
) -> tuple[Path, Path]:
    """Compile synced ASS + SRT captions matching Studio 3's styles and Shorts safe zones."""
    timed = _collect_timed_words_from_script(script, clips)

    # Apply uppercase / emojis cleanly per word while keeping speaker & emotion metadata
    all_text = " ".join(w.text for w, _, _ in timed)
    is_hindi = _has_devanagari(all_text) or (script.language == "hi" and not any(c.isascii() and c.isalpha() for c in all_text))
    eff_font = resolve_caption_font_for_platform(cfg.font_name or "Arial Black", is_hindi=is_hindi)

    # libass Fontsize measures full em-box (ascenders+descenders), appearing ~1.48x smaller than CSS/Shorts visual size
    res_scale = height / 1920.0 if height >= width else height / 1080.0
    base_size = int(round(cfg.font_size * 1.48 * res_scale))
    eff_size = max(28, min(168, base_size))
    aspect = width / float(max(1, height))
    if cfg.position == "top_safe":
        align = 8
        margin_v = max(56, int(round(height * (0.12 if aspect < 0.9 else 0.08))))
    elif cfg.position == "middle":
        align = 5
        margin_v = 20
    else:
        align = 2
        margin_v = max(68, int(round(height * (0.19 if aspect < 0.9 else 0.09))))

    margin_lr = max(44, int(round(width * 0.06)))
    prim_ass = _css_to_ass_color(cfg.primary_color)
    hi_ass = _css_to_ass_color(cfg.highlight_color)
    out_ass = _css_to_ass_color(cfg.outline_color)
    border_style = 3 if cfg.style in {"hormozi_pill", "glass_box"} else 1
    back_ass = (
        "&HB8141819"
        if cfg.style == "glass_box"
        else ("&HD0121414" if cfg.style == "hormozi_pill" else "&H70000000")
    )
    raw_ow = max(cfg.outline_width, 10) if cfg.style in {"hormozi_pill", "glass_box"} else max(cfg.outline_width, 3)
    outline_w = max(2, int(round(raw_ow * max(0.5, res_scale * 1.2))))
    shadow_scaled = round(max(0.0, float(cfg.shadow) * max(0.5, res_scale * 1.2)), 1)
    bold_flag = 0 if cfg.style == "serif_editorial" else -1
    italic_flag = -1 if cfg.style == "serif_editorial" else 0
    is_karaoke_style = cfg.style in {"default", "karaoke", "karaoke_yellow", "karaoke_green", "podcast"}
    # In ASS \kf karaoke, fill sweeps from SecondaryColour -> PrimaryColour, so put highlight in PrimaryColour
    style_primary = hi_ass if is_karaoke_style else prim_ass
    style_secondary = prim_ass if is_karaoke_style else hi_ass

    processed: list[tuple[CaptionLineWord, str, str]] = []
    if cfg.emojis and not is_hindi:
        annotated = annotate_words_with_emojis([w for w, _, _ in timed])
        for i, nw in enumerate(annotated):
            sp, em = timed[i][1], timed[i][2]
            txt = nw.text.upper() if cfg.uppercase else nw.text
            processed.append((CaptionLineWord(text=txt, start=nw.start, end=nw.end), sp, em))
    else:
        for w, sp, em in timed:
            txt = w.text.upper() if (cfg.uppercase and not is_hindi) else w.text
            processed.append((CaptionLineWord(text=txt, start=w.start, end=w.end), sp, em))

    # Speaker color table for character_color mode
    speaker_colors: dict[str, str] = dict(cfg.character_colors or {})
    pal_idx = 0
    for _, sp, _ in processed:
        if sp and sp not in speaker_colors:
            speaker_colors[sp] = _SPEAKER_PALETTE[pal_idx % len(_SPEAKER_PALETTE)]
            pal_idx += 1

    # Chunk words into events based on style
    events_ass: list[str] = []
    events_srt: list[str] = []
    style = cfg.style

    if style == "word_pop":
        chunks = [[item] for item in processed]
    elif style == "typewriter":
        chunks = []
        i = 0
        while i < len(processed):
            grp = processed[i : i + 4]
            for sub_i in range(len(grp)):
                partial = grp[: sub_i + 1]
                s_t = grp[sub_i][0].start
                e_t = grp[sub_i][0].end if sub_i == len(grp) - 1 else grp[sub_i + 1][0].start
                chunks.append([(CaptionLineWord(" ".join(x[0].text for x in partial), s_t, max(s_t + 0.06, e_t)), grp[0][1], grp[0][2])])
            i += 4
    else:
        max_words = (
            3
            if style in {"tiktok_pop", "fire_gradient", "beast_slam", "impact_shake", "hormozi", "mrbeast", "bold_hook"}
            else 4
        )
        chunks = []
        buf: list[tuple[CaptionLineWord, str, str]] = []
        for item in processed:
            buf.append(item)
            if len(buf) >= max_words or item[0].text.endswith((".", "!", "?", "—")):
                chunks.append(buf)
                buf = []
        if buf:
            chunks.append(buf)

    for idx, ch in enumerate(chunks, start=1):
        s_sec = ch[0][0].start
        e_sec = max(s_sec + 0.12, ch[-1][0].end)
        # Avoid overlapping next chunk
        if idx < len(chunks):
            next_s = chunks[idx][0][0].start
            if e_sec > next_s:
                e_sec = max(s_sec + 0.08, next_s - 0.01)

        speaker = ch[0][1]
        emotion = (ch[0][2] or "").lower()
        t_start = format_ass_timestamp(s_sec)
        t_end = format_ass_timestamp(e_sec)

        if is_karaoke_style:
            tokens_k: list[str] = []
            for w_obj, _, _ in ch:
                cs = max(8, int(round((w_obj.end - w_obj.start) * 100.0)))
                tokens_k.append(f"{{\\kf{cs}}}{_ass_escape(w_obj.text)}")
            ass_line = " ".join(tokens_k)
            events_ass.append(f"Dialogue: 0,{t_start},{t_end},Default,,0,0,0,,{ass_line}")
        elif style == "character_color":
            sp_hex = speaker_colors.get(speaker, cfg.primary_color)
            sp_ass = _css_to_ass_color(sp_hex)
            plain = _ass_escape(" ".join(w.text for w, _, _ in ch))
            ass_line = f"{{\\c{sp_ass}}}{plain}"
            events_ass.append(f"Dialogue: 0,{t_start},{t_end},Default,,0,0,0,,{ass_line}")
        elif style in {"word_pop", "typewriter"}:
            body = " ".join(_ass_escape(w_obj.text) for w_obj, _, _ in ch)
            if style == "word_pop":
                body = f"{{\\c{hi_ass}\\fscx120\\fscy120\\t(0,95,\\fscx100\\fscy100)}}{body}"
            events_ass.append(f"Dialogue: 0,{t_start},{t_end},Default,,0,0,0,,{body}")
        else:
            # Emit true per-word active highlight + pop animation so every viral style pops identically to preview!
            for active_i in range(len(ch)):
                ws = ch[active_i][0].start
                we = ch[active_i][0].end if active_i == len(ch) - 1 else ch[active_i + 1][0].start
                we = max(ws + 0.06, min(e_sec, we))
                if active_i == 0:
                    ws = s_sec
                if active_i == len(ch) - 1:
                    we = e_sec
                parts: list[str] = []
                for wi, (w_obj, _, _) in enumerate(ch):
                    esc = _ass_escape(w_obj.text)
                    if wi == active_i and style not in {"clean_white", "minimal"}:
                        if style in {"tiktok_pop", "beast_slam", "hormozi", "mrbeast", "fire_gradient", "neon_lime", "creator_mint", "impact_shake"}:
                            parts.append(f"{{\\c{hi_ass}\\fscx110\\fscy110\\t(0,80,\\fscx100\\fscy100)}}{esc}{{\\c{prim_ass}}}")
                        else:
                            parts.append(f"{{\\c{hi_ass}}}{esc}{{\\c{prim_ass}}}")
                    elif cfg.keyword_emphasis and is_power_word(w_obj.text) and style not in {"clean_white", "minimal"}:
                        parts.append(f"{{\\c{hi_ass}}}{esc}{{\\c{prim_ass}}}")
                    else:
                        parts.append(esc)
                body = " ".join(parts)
                if active_i == 0 and (style == "impact_shake" or emotion in {"shock", "angry", "hype"}):
                    if style == "impact_shake":
                        body = f"{{\\frz-2\\t(0,55,\\frz2)\\t(55,115,\\frz0)\\fscx112\\fscy112\\t(0,95,\\fscx100\\fscy100)}}{body}"
                    else:
                        body = f"{{\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}}{body}"
                events_ass.append(f"Dialogue: 0,{format_ass_timestamp(ws)},{format_ass_timestamp(we)},Default,,0,0,0,,{body}")
        srt_plain = " ".join(w.text for w, _, _ in ch)
        events_srt.append(
            f"{idx}\n{format_srt_timestamp(s_sec)} --> {format_srt_timestamp(e_sec)}\n{srt_plain}\n"
        )

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{eff_font},{eff_size},{style_primary},{style_secondary},{out_ass},{back_ass},"
        f"{bold_flag},{italic_flag},0,0,100,100,0,0,{border_style},{outline_w},{shadow_scaled:.1f},{align},{margin_lr},{margin_lr},{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text(header + "\n".join(events_ass) + "\n", encoding="utf-8")
    srt_path.write_text("\n".join(events_srt), encoding="utf-8")
    return ass_path, srt_path
