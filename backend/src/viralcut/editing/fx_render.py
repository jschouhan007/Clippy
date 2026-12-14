"""Deterministic translation of a resolved :class:`FxScene` into FFmpeg + ASS.

This is the Phase 3 "render integration" bridge. It consumes a validated
:class:`~viralcut.fx.contracts.FxScene` (pure data) and produces concrete FFmpeg
filter fragments and an assembled ``-filter_complex`` graph - never raw shell
strings, always argument lists.

Time model
----------
Cue windows are supplied on three clocks (S/E/F). For rendering we:

* apply **spatial / colour** effects (zoom, shake, flash, glitch, desaturate,
  accent, censor mask) on the source stream *before* the time-warp, in **E** time;
* apply the **time-warp** (speed ramps + freezes) with
  :mod:`viralcut.fx.warp` (E -> F);
* overlay **audio** (music/SFX/bleep tones) and **captions** on the finished **F**
  timeline, converting cue times E -> F with :func:`viralcut.fx.clocks.e_to_f`.

Windows 11 / correctness
------------------------
Every path that reaches a filter argument goes through
:func:`viralcut.editing.captions.escape_ffmpeg_filter_path`; extra media inputs
use plain ``-i`` arguments (which FFmpeg does not filter-parse) so they need no
escaping. Renders remain atomic because the caller writes to ``*.part`` and
renames.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from viralcut.editing.captions import (
    CAPTION_PRESETS,
    CaptionConfig,
    CaptionLine,
    CaptionLineWord,
    CaptionTrack,
    escape_ffmpeg_filter_path,
)
from viralcut.fx.audio_bus import (
    build_bleep_chain,
    build_bleep_source,
    build_music_chain,
    build_sfx_chain,
    loudnorm_filter,
    music_available,
    silence_source,
)
from viralcut.fx.captions_style import animation_tags, look_for
from viralcut.fx.censor import bleep_spans_from_cues
from viralcut.fx.clocks import e_to_f, f_to_e
from viralcut.fx.contracts import FxCaptionStyle, FxCue, FxHookTitle, FxScene
from viralcut.fx.kinds import FxCueKind
from viralcut.fx.warp import (
    build_audio_warp_complex,
    build_video_warp_complex,
    total_f_duration,
)

__all__ = [
    "FX_RENDER_VERSION",
    "TRANSITION_TYPES",
    "ComplexGraph",
    "SfxRequest",
    "animation_tags_for",
    "build_audio_fx_filters",
    "build_bleep_overlay_windows",
    "build_ffmpeg_complex",
    "build_transition_chain",
    "build_video_fx_filters",
    "caption_config_for",
    "cue_e_time",
    "cue_span_e",
    "describe_scene",
    "hook_window_f",
    "remap_cues_to_kept",
    "remap_track_to_f",
    "scene_has_audio_fx",
    "scene_has_video_fx",
    "sfx_requests",
]

#: Version of the FX-render translation policy.
FX_RENDER_VERSION = "1.0"

#: The six transition types (``cut`` is the hard-cut fallback).
TRANSITION_TYPES = ("cut", "fade", "zoom", "whip", "slide", "wipe")

#: Default transition envelope length (seconds).
_TRANSITION_DURATION = 0.30

_MIN_WINDOW = 0.08


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


# ---------------------------------------------------------------------------
# Clock helpers
# ---------------------------------------------------------------------------
def cue_e_time(cue: FxCue, warp: Any) -> float:
    """Return a cue's start converted to the E (edit) clock."""
    if cue.clock == "F":
        return round(f_to_e(cue.start, warp), 6)
    # S and E clocks are already clip-local for a single-clip scene.
    return float(cue.start)


def cue_span_e(cue: FxCue, warp: Any) -> tuple[float, float]:
    """Return a cue's ``(start, end)`` in E time, giving instants a min width."""
    start = cue_e_time(cue, warp)
    if cue.end is None:
        return start, start + _MIN_WINDOW
    end = cue.end if cue.clock != "F" else round(f_to_e(cue.end, warp), 6)
    if end - start < _MIN_WINDOW:
        end = start + _MIN_WINDOW
    return start, end


def _f_window(cue: FxCue, warp: Any, duration_f: float) -> tuple[float, float]:
    """Return ``(start_f, end_f)`` for a cue, clamped to the finished duration."""
    e_start, e_end = cue_span_e(cue, warp)
    start = round(e_to_f(e_start, warp), 6)
    end = round(e_to_f(e_end, warp), 6)
    if end - start < _MIN_WINDOW:
        end = start + _MIN_WINDOW
    return max(0.0, min(start, duration_f)), min(max(end, start + _MIN_WINDOW), duration_f)


# ---------------------------------------------------------------------------
# Video FX translation
# ---------------------------------------------------------------------------
def _zoom_filter(cue: FxCue, width: int, height: int) -> str:
    """Translate a :class:`ZoomCue` into a time-gated centre punch-in crop."""
    start, end = float(cue.start), float(cue.end if cue.end is not None else cue.start)
    zoom = round(1.05 + 0.12 * _clamp01(cue.intensity), 3)
    win = f"between(t\\,{start:.3f}\\,{end:.3f})"
    return (
        f"crop=w='if({win},iw/{zoom:.3f},iw)':"
        f"h='if({win},ih/{zoom:.3f},ih)':"
        "x='(iw-ow)/2':y='(ih-oh)/2':exact=1,"
        f"scale={width}:{height},setsar=1"
    )


def _accent_filter(cue: FxCue) -> str:
    """Translate an :class:`AccentCue` into a brief saturation/contrast pop."""
    start, end = float(cue.start), float(cue.end if cue.end is not None else cue.start)
    gain = round(1.05 + 0.25 * _clamp01(cue.intensity), 3)
    return (
        f"eq=saturation={gain:.3f}:contrast={gain:.3f}:"
        f"enable='between(t\\,{start:.3f}\\,{end:.3f})'"
    )


def _shake_filter(cue: FxCue, width: int, height: int) -> str:
    """Translate a :class:`ShakeCue` into a sinusoidal crop jitter."""
    start, end = float(cue.start), float(cue.end if cue.end is not None else cue.start)
    amp = max(2, round(3 + 12 * _clamp01(cue.intensity)))
    pad_px = amp * 2
    win = f"between(t\\,{start:.3f}\\,{end:.3f})"
    x = f"if({win}\\,{amp}*sin(50*t)\\,0)"
    y = f"if({win}\\,{amp}*sin(37*t)\\,0)"
    return (
        f"scale={width + pad_px}:{height + pad_px},"
        f"crop={width}:{height}:'(iw-{width})/2+{x}':'(ih-{height})/2+{y}',setsar=1"
    )


def _flash_filter(cue: FxCue) -> str:
    """Translate a :class:`FlashCue` into a gated brightness spike."""
    start, end = float(cue.start), float(cue.end if cue.end is not None else cue.start)
    gain = round(0.15 + 0.35 * _clamp01(cue.intensity), 3)
    return (
        f"eq=brightness={gain:.3f}:"
        f"enable='between(t\\,{start:.3f}\\,{end:.3f})'"
    )


def _glitch_filter(cue: FxCue) -> str:
    """Translate a :class:`GlitchCue` into gated RGB/chroma channel shifts."""
    start, end = float(cue.start), float(cue.end if cue.end is not None else cue.start)
    shift = max(1, round(2 + 6 * _clamp01(cue.intensity)))
    win = f"between(t\\,{start:.3f}\\,{end:.3f})"
    return f"chromashift=cbh={shift}:crh=-{shift}:enable='{win}'"


def _desaturate_filter(cue: FxCue) -> str:
    """Translate a :class:`DesaturateCue` into a gated grayscale window."""
    start, end = float(cue.start), float(cue.end if cue.end is not None else cue.start)
    return f"hue=s=0:enable='between(t\\,{start:.3f}\\,{end:.3f})'"


from viralcut.fx.color_grading import COLOR_LOOKS, resolve_color_look_name

#: Visual effect presets applied to the whole clip for one or more grade cues.
GRADE_EFFECTS: dict[str, str] = {k: v for k, v in COLOR_LOOKS.items() if v}


def _preset_for_style(name: str, intensity: float) -> str:
    """Return the strongest matching grade preset for a generic ``GRADE`` cue."""
    resolved = resolve_color_look_name(name)
    return GRADE_EFFECTS.get(resolved, GRADE_EFFECTS["cinematic"])


# ---------------------------------------------------------------------------
# Transitions
# ---------------------------------------------------------------------------
def build_transition_chain(
    transition: str,
    *,
    offset: float,
    duration: float = _TRANSITION_DURATION,
    in_label: str = "vpre",
    out_label: str = "vtrans",
    width: int = 1080,
    height: int = 1920,
    target_fps: float = 30.0,
) -> list[str]:
    """Return ``xfade`` chains for one transition at ``offset`` (F clock).

    ``cut`` (and any unknown type) degrades to a hard cut: the scene is a single
    stream, so a hard cut needs no filter at all - the ``null`` pass-through keeps
    the graph assembled and the label valid.
    """
    name = (transition or "cut").lower()
    offset = max(0.0, float(offset))
    if name not in TRANSITION_TYPES or name == "cut" or duration <= 0.0:
        return [f"[{in_label}]null[{out_label}]"]
    if name == "fade":
        return [
            f"[{in_label}]fade=t=in:st={offset:.3f}:d={duration:.3f}:color=black[{out_label}]"
        ]
    if name == "whip":
        speed = int(max(1, round(1080 / max(0.05, duration))))
        t_end = offset + duration
        return [
            f"[{in_label}]rotate=a='if(between(t\\,{offset:.3f}\\,{t_end:.3f})\\,{speed}*PI*(t-{offset:.3f})\\,0)':ow=iw:oh=ih:c=black[{out_label}]"
        ]
    if name == "zoom":
        fps_int = max(1, int(round(target_fps)))
        return [
            f"[{in_label}]zoompan=z='min(zoom+0.0015,1.2)':d=1:s={width}x{height}:fps={fps_int}[{out_label}]"
        ]
    if name == "wipe":
        return [
            f"[{in_label}]fade=t=in:st={offset:.3f}:d={duration:.3f}:alpha=1[{out_label}]"
        ]
    # slide
    return [
        f"[{in_label}]fade=t=in:st={offset:.3f}:d={duration:.3f}:color=white[{out_label}]"
    ]


# ---------------------------------------------------------------------------
# Video aggregate
# ---------------------------------------------------------------------------
def build_video_fx_filters(scene: FxScene, width: int, height: int) -> list[str]:
    """Return E-clock video filter fragments for ``scene`` (excluding captions).

    Zoom/push/pull vs nudge is chosen from ``cue.params['purpose']`` so the
    resolver's taxonomy (punch/zoom) is honoured without adding new cue kinds.
    The fragments are ordered deterministically by ``(start, cue_id)``.
    """
    filters: list[str] = []
    for cue in sorted(scene.cues, key=lambda item: (item.start, item.cue_id)):
        kind = cue.kind
        if kind == FxCueKind.ZOOM:
            filters.append(_zoom_filter(cue, width, height))
        elif kind == FxCueKind.ACCENT:
            filters.append(_accent_filter(cue))
        elif kind == FxCueKind.SHAKE:
            filters.append(_shake_filter(cue, width, height))
        elif kind == FxCueKind.FLASH:
            filters.append(_flash_filter(cue))
        elif kind == FxCueKind.GLITCH:
            filters.append(_glitch_filter(cue))
        elif kind == FxCueKind.DESATURATE:
            filters.append(_desaturate_filter(cue))
    return filters


def _grade_filters(scene: FxScene) -> list[str]:
    """Return whole-clip grade filters implied by the scene's style/params."""
    filters: list[str] = []
    seen: set[str] = set()
    for cue in scene.cues:
        params = cue.params or {}
        raw_preset = str(params.get("grade") or params.get("look") or "")
        if cue.kind == FxCueKind.ACCENT and params.get("purpose") == "grade":
            raw_preset = raw_preset or scene.style.value
        preset = resolve_color_look_name(raw_preset) if raw_preset else ""
        if preset and preset in GRADE_EFFECTS and preset not in seen:
            seen.add(preset)
            filters.append(f"format=yuv420p,{GRADE_EFFECTS[preset]},format=yuv420p")
    return filters


def scene_has_video_fx(scene: FxScene) -> bool:
    """Return whether ``scene`` adds any video filter beyond the base chain."""
    if scene.hook is not None:
        return True
    if _grade_filters(scene):
        return True
    return any(
        cue.kind
        in {
            FxCueKind.ZOOM,
            FxCueKind.ACCENT,
            FxCueKind.SHAKE,
            FxCueKind.FLASH,
            FxCueKind.GLITCH,
            FxCueKind.DESATURATE,
        }
        for cue in scene.cues
    )


def build_bleep_overlay_windows(scene: FxScene) -> list[tuple[float, float]]:
    """Return F-clock ``(start, end)`` windows for visual censor masking."""
    spans = bleep_spans_from_cues(scene.cues)
    windows: list[tuple[float, float]] = []
    for span in spans:
        start = round(e_to_f(span.start, scene.warp), 6)
        end = round(e_to_f(span.end, scene.warp), 6)
        windows.append((max(0.0, start), max(start + _MIN_WINDOW, end)))
    return windows


# ---------------------------------------------------------------------------
# Audio FX
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SfxRequest:
    """A single SFX hit to inject onto the F timeline."""

    sample: str
    start_f: float
    gain_db: float = -6.0


def sfx_requests(scene: FxScene) -> list[SfxRequest]:
    """Return the SFX hits (sample + F-clock start) required by ``scene``."""
    hits: list[SfxRequest] = []
    for cue in scene.cues:
        if cue.kind != FxCueKind.SFX:
            continue
        sample = str((cue.params or {}).get("sample", "impact"))
        e_start = cue_e_time(cue, scene.warp)
        f_start = round(e_to_f(e_start, scene.warp), 6) if scene.warp is not None else e_start
        hits.append(SfxRequest(sample=sample, start_f=max(0.0, f_start)))
    return hits


def build_audio_fx_filters(scene: FxScene, duration_f: float) -> list[str]:
    """Return independent audio filter fragments for ``scene``.

    Captions/overlays are not part of this list; it is the ``-af``-style summary
    used by tests and by the (simpler) single-input path. The full graph is built
    by :func:`build_ffmpeg_complex`.
    """
    filters: list[str] = []
    for span in bleep_spans_from_cues(scene.cues):
        start = round(e_to_f(span.start, scene.warp), 6)
        end = round(e_to_f(span.end, scene.warp), 6)
        filters.append(f"volume=0:enable='between(t\\,{start:.3f}\\,{end:.3f})'")
    filters.append(loudnorm_filter())
    return filters


def scene_has_audio_fx(scene: FxScene) -> bool:
    """Return whether ``scene`` needs a filter_complex audio graph."""
    if scene.warp is not None and not scene.warp.is_identity():
        return True
    if any(cue.kind == FxCueKind.SFX for cue in scene.cues):
        return True
    if bleep_spans_from_cues(scene.cues):
        return True
    if scene.duration_f > 0 and (scene.warp is not None or scene.style.value == "chaotic"):
        return True
    return scene.warp is not None


# ---------------------------------------------------------------------------
# Captions / hooks
# ---------------------------------------------------------------------------
def caption_config_for(style: FxCaptionStyle | None) -> CaptionConfig:
    """Return a :class:`CaptionConfig` built from an FX caption descriptor."""
    if style is None:
        return CAPTION_PRESETS["default"]
    look = look_for(style)
    base = CAPTION_PRESETS.get(look.template, CAPTION_PRESETS["default"])
    return replace(
        base,
        font_size=look.font_size,
        outline=look.outline,
        primary_colour=look.primary_colour,
        highlight_colour=look.highlight_colour,
        outline_colour=look.outline_colour,
        margin_v=look.margin_v,
        alignment=look.alignment,
        karaoke=look.karaoke,
        uppercase=look.uppercase,
    )


def animation_tags_for(style: FxCaptionStyle | None) -> str:
    """Return the ASS animation tag prefix for a caption descriptor."""
    if style is None:
        return ""
    look = look_for(style)
    return animation_tags(look.animation, style.intensity)


def hook_window_f(scene: FxScene) -> tuple[float, float] | None:
    """Return the hook title's F-clock ``(start, end)`` window, or ``None``."""
    hook: FxHookTitle | None = scene.hook
    if hook is None:
        return None
    start = round(e_to_f(hook.e_start, scene.warp), 6)
    end = round(e_to_f(hook.e_end, scene.warp), 6)
    if end <= start:
        end = start + 0.8
    return max(0.0, start), end


def remap_track_to_f(track: CaptionTrack, warp: Any) -> CaptionTrack:
    """Return ``track`` with every timestamp mapped E -> F (for burn-in)."""
    if warp is None:
        return track
    lines: list[CaptionLine] = []
    for line in track.lines:
        words = [
            CaptionLineWord(
                word.text,
                round(e_to_f(word.start, warp), 6),
                round(e_to_f(word.end, warp), 6),
            )
            for word in line.words
        ]
        lines.append(
            CaptionLine(
                round(e_to_f(line.start, warp), 6),
                round(e_to_f(line.end, warp), 6),
                words,
            )
        )
    return CaptionTrack(
        clip_start=round(e_to_f(track.clip_start, warp), 6),
        clip_end=round(e_to_f(track.clip_end, warp), 6),
        lines=lines,
    )


# ---------------------------------------------------------------------------
# Tightener integration
# ---------------------------------------------------------------------------
def _map_e_to_kept(e_time: float, keep_ranges: Sequence[tuple[float, float]]) -> float | None:
    """Map an E timestamp to its tightened position, or ``None`` if it was cut."""
    elapsed = 0.0
    for start, end in keep_ranges:
        if e_time < start:
            return None
        if e_time <= end:
            return elapsed + (e_time - start)
        elapsed += end - start
    return None


def _remap_kept_time(value: float, keep_ranges: Sequence[tuple[float, float]]) -> float | None:
    return _map_e_to_kept(value, keep_ranges)


def _map_span_to_kept(
    raw_start: float,
    raw_end: float,
    keep_ranges: Sequence[tuple[float, float]],
) -> tuple[float, float] | None:
    """Map [raw_start, raw_end] onto concatenated kept time by overlapping segments."""
    offset = 0.0
    mapped_start: float | None = None
    mapped_end: float | None = None
    for s_raw, e_raw in keep_ranges:
        ks, ke = float(s_raw), float(e_raw)
        if ke <= ks:
            continue
        ov_s = max(raw_start, ks)
        ov_e = min(raw_end, ke)
        if ov_e > ov_s:
            k_s = offset + (ov_s - ks)
            k_e = offset + (ov_e - ks)
            if mapped_start is None:
                mapped_start = k_s
            mapped_end = k_e
        offset += ke - ks
    if mapped_start is None or mapped_end is None or mapped_end <= mapped_start:
        return None
    return mapped_start, mapped_end


def remap_cues_to_kept(
    cues: Sequence[FxCue],
    keep_ranges: Sequence[tuple[float, float]],
) -> list[FxCue]:
    """Drop cut cues and shift survivors onto the tightened timeline.

    Cue spans overlapping kept segments are clamped cleanly rather than dropped
    solely because their start fell inside a short trimmed pause.
    """
    if not keep_ranges:
        return list(cues)
    duration = sum(max(0.0, float(e) - float(s)) for s, e in keep_ranges)
    out: list[FxCue] = []
    for cue in cues:
        if cue.end is None:
            start = _remap_kept_time(float(cue.start), keep_ranges)
            if start is None:
                continue
            out.append(cue.model_copy(update={"start": round(start, 6)}))
            continue
        span = _map_span_to_kept(float(cue.start), float(cue.end), keep_ranges)
        if span is None:
            continue
        m_start, m_end = span
        m_end = min(duration, m_end)
        if m_end <= m_start:
            continue
        out.append(cue.model_copy(update={"start": round(m_start, 6), "end": round(m_end, 6)}))
    return sorted(out, key=lambda item: (item.start, item.cue_id))


# ---------------------------------------------------------------------------
# Full filter_complex graph
# ---------------------------------------------------------------------------
@dataclass
class ComplexGraph:
    """An assembled ``-filter_complex`` plus the media inputs/codec overrides."""

    chains: list[str]
    video_label: str
    audio_label: str | None
    extra_inputs: list[str] = field(default_factory=list)
    audio_bitrate: str = "128k"
    audio_channels: int = 2
    transition: str = "cut"
    transition_offset: float = 0.0
    duration_f: float = 0.0
    has_warp: bool = False

    @property
    def filter_complex(self) -> str:
        """Return the graph as a single ``;``-joined string."""
        return ";".join(self.chains)


def describe_scene(scene: FxScene) -> dict[str, Any]:
    """Return a small, JSON-safe summary of what ``scene`` will render."""
    return {
        "scene_id": scene.scene_id,
        "style": scene.style.value,
        "duration_e": scene.duration_e,
        "duration_f": scene.duration_f,
        "cue_kinds": sorted({cue.kind.value for cue in scene.cues}),
        "has_warp": scene.warp is not None and not scene.warp.is_identity(),
        "has_hook": scene.hook is not None,
        "video_filters": len(build_video_fx_filters(scene, scene.width, scene.height)),
        "sfx": len(sfx_requests(scene)),
    }


def _transition_spec(scene: FxScene) -> tuple[str, float]:
    """Return ``(transition_type, offset_f)`` for the scene's first transition."""
    for cue in sorted(scene.cues, key=lambda item: (item.start, item.cue_id)):
        if cue.kind == FxCueKind.TRANSITION:
            params = cue.params or {}
            name = str(params.get("type") or params.get("transition") or "cut")
            if name not in TRANSITION_TYPES:
                name = "cut"
            return name, round(e_to_f(cue.start, scene.warp), 6)
    return "cut", 0.0


def build_ffmpeg_complex(
    scene: FxScene,
    *,
    has_audio: bool,
    base_video_filter: str | None = None,
    post_video_filters: Sequence[str] | None = None,
    caption_path: Path | None = None,
    music_path: Path | None = None,
    sfx_dir: Path | None = None,
    loudness_target: tuple[float, float] | None = None,
    select_expression: str | None = None,
    keep_ranges: Sequence[tuple[float, float]] | None = None,
    target_fps: float = 30.0,
    speech_cleanup: bool = False,
    watermark_path: Path | None = None,
    watermark_position: str = "top-right",
    watermark_opacity: float = 0.75,
    watermark_scale: float = 0.14,
    hook_overlay_filter: str | None = None,
    framing_mode: str = "single_speaker",
    shot_plans: Sequence[Any] | None = None,
    timeline_plan: Any | None = None,
    cache_dir: Path | None = None,
) -> ComplexGraph:
    """Assemble the complete filter graph for ``scene``.

    Graph order::

        [0:v] -> base crop/scale (or split/blurred_fit/shot_mixed) [+ post FX/grade]
              -> [paired tightener trim+atrim+concat] -> post-tighten spatial FX
              -> (E->F) time-warp -> (F) transition -> hook overlay -> watermark -> captions -> vout
        [0:a] -> [paired tightener atrim+concat] -> (E->F) time-warp -> music/SFX/bleep mixes
              -> [optional speech cleanup] -> loudnorm -> aout
    """
    from viralcut.editing.tightener import parse_select_keep_ranges

    width = scene.width
    height = scene.height
    duration_e = scene.duration_e
    duration_f = round(total_f_duration(scene.warp, duration_e), 6)
    if duration_f <= 0:
        duration_f = duration_e

    tighten_ranges: list[tuple[float, float]] | None = (
        [(max(0.0, float(s)), float(e)) for s, e in keep_ranges if float(e) > float(s)]
        if keep_ranges is not None
        else parse_select_keep_ranges(select_expression)
    )
    if tighten_ranges is not None and not tighten_ranges:
        tighten_ranges = None

    chains: list[str] = []
    extra_inputs: list[str] = []
    next_input = 1  # 0 is the source video/audio

    post_tail = [f for f in (post_video_filters or ()) if f]
    _color_markers = ("eq=", "colorbalance=", "colortemperature=", "curves=", "vignette=", "hue=", "unsharp=", "lut3d=")
    post_spatial = [f for f in post_tail if not any(m in f for m in _color_markers)]
    post_color = [f for f in post_tail if any(m in f for m in _color_markers)]

    compiled_tl = None
    if timeline_plan is not None:
        from viralcut.fx.timeline_compiler import compile_timeline_plan

        compiled_tl = compile_timeline_plan(
            timeline_plan,
            clip_duration=duration_e,
            width=width,
            height=height,
            cache_dir=cache_dir,
            suppress_base_color_look=bool(post_color),
        )

    # --- video: base framing (+ punch-in spatial), then unified spatial & color FX ---
    spatial_tail: list[str] = []
    spatial_tail.extend(build_video_fx_filters(scene, width, height))

    # Apply one authoritative color-grade stack (never stack auto profile look + explicit Studio visual_effect):
    # priority = explicit manual timeline color events > explicit Studio visual_effect > scene grade / auto look
    has_manual_tl_color = bool(
        timeline_plan is not None
        and any(
            getattr(ev, "enabled", False) and str(getattr(ev, "effect_id", "")).lower().startswith("color_")
            for ev in (getattr(timeline_plan, "events", None) or ())
        )
    )
    if has_manual_tl_color and compiled_tl and compiled_tl.color_filters:
        spatial_tail.extend(compiled_tl.color_filters)
    elif post_color:
        spatial_tail.extend(post_color)
        if compiled_tl and compiled_tl.color_filters:
            # Keyframed eq sliders (if any) without re-applying another color look
            spatial_tail.extend(compiled_tl.color_filters)
    elif compiled_tl and compiled_tl.color_filters:
        spatial_tail.extend(compiled_tl.color_filters)
    else:
        spatial_tail.extend(_grade_filters(scene))

    if compiled_tl is not None:
        spatial_tail.extend(compiled_tl.spatial_filters)

    # When tightening is active, scene/timeline filters run cleanly AFTER tightener trim+concat
    # so whole-clip color grading runs in one single normalized pass instead of splitting across trims.
    pre_tighten_tail = post_spatial if tighten_ranges else [*post_spatial, *spatial_tail]
    reframe_target = "vpre" if tighten_ranges else "vfx"
    vpre_label = reframe_target

    has_mixed_shots = bool(
        shot_plans
        and len(shot_plans) >= 2
        and any(getattr(s, "layout", "crop") == "padded" for s in shot_plans)
        and any(getattr(s, "layout", "crop") == "crop" for s in shot_plans)
    )

    if framing_mode == "blurred_fit":
        from viralcut.fx.framing import blurred_fit_filter

        blur_out = "vblur" if pre_tighten_tail else reframe_target
        chains.append(blurred_fit_filter(width, height, input_label="0:v", output_label=blur_out, downscale_blur=4))
        if pre_tighten_tail:
            chains.append(f"[{blur_out}]" + ",".join(pre_tighten_tail) + f"[{reframe_target}]")
    elif (framing_mode == "shot_mixed" or has_mixed_shots) and shot_plans and len(shot_plans) >= 2:
        from viralcut.core.schemas import CropKeyframe as _CK
        from viralcut.editing.render import build_dynamic_crop_filter
        from viralcut.fx.framing import blurred_fit_filter

        split_labels = [f"smix_{i}" for i in range(len(shot_plans))]
        chains.append("[0:v]" + f"split={len(shot_plans)}" + "".join(f"[{lbl}]" for lbl in split_labels))
        out_labels: list[str] = []
        for idx_s, sh in enumerate(shot_plans):
            in_lbl = split_labels[idx_s]
            trimmed_lbl = f"st_{idx_s}"
            reframed_lbl = f"sr_{idx_s}"
            s_start = max(0.0, float(sh.start_t))
            s_end = max(s_start + 0.04, float(sh.end_t))
            is_first = idx_s == 0
            is_last = idx_s == len(shot_plans) - 1
            if is_first and not is_last and s_start <= 0.0:
                trim_expr = f"trim=end={s_end:.4f},setpts=PTS-STARTPTS"
            else:
                trim_expr = f"trim=start={s_start:.4f}:end={s_end:.4f},setpts=PTS-STARTPTS"
            chains.append(f"[{in_lbl}]{trim_expr}[{trimmed_lbl}]")
            if getattr(sh, "layout", "crop") == "padded":
                chains.append(blurred_fit_filter(width, height, input_label=trimmed_lbl, output_label=reframed_lbl, downscale_blur=4))
            else:
                sb = getattr(sh, "crop_box", None)
                skfs = getattr(sh, "keyframes", None) or []
                if sb is not None and len(skfs) >= 2:
                    shifted = [
                        _CK(
                            t=round(max(0.0, float(k.t) - s_start), 4),
                            crop_x=int(k.crop_x),
                            crop_y=int(k.crop_y),
                            focal_x=float(k.focal_x),
                            face_detected=bool(k.face_detected),
                            is_cut=bool(k.is_cut),
                        )
                        for k in skfs
                    ]
                    cf = build_dynamic_crop_filter(shifted, sb.width, sb.height, width, height)
                    chains.append(f"[{trimmed_lbl}]{cf}[{reframed_lbl}]")
                elif sb is not None:
                    chains.append(f"[{trimmed_lbl}]crop={sb.width}:{sb.height}:{sb.x}:{sb.y},scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1[{reframed_lbl}]")
                else:
                    chains.append(f"[{trimmed_lbl}]scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int,crop={width}:{height},setsar=1[{reframed_lbl}]")
            out_labels.append(f"[{reframed_lbl}]")
        concat_target = "vmixed" if pre_tighten_tail else reframe_target
        chains.append("".join(out_labels) + f"concat=n={len(shot_plans)}:v=1:a=0,setsar=1[{concat_target}]")
        if pre_tighten_tail:
            chains.append(f"[{concat_target}]" + ",".join(pre_tighten_tail) + f"[{reframe_target}]")
    elif framing_mode == "interview_split":
        from viralcut.fx.framing import SplitLayout, split_layout_filter

        chains.append("[0:v]split=2[vs0][vs1]")
        chains.append("[vs0]crop=iw/2:ih:0:0[vleft]")
        chains.append("[vs1]crop=iw/2:ih:iw/2:0[vright]")
        split_out = "vsplit" if pre_tighten_tail else reframe_target
        chains.append(
            split_layout_filter(
                width,
                height,
                layout=SplitLayout.STACKED,
                gap=8,
                first_label="vleft",
                second_label="vright",
                output_label=split_out,
            )
        )
        if pre_tighten_tail:
            chains.append(f"[{split_out}]" + ",".join(pre_tighten_tail) + f"[{reframe_target}]")
    else:
        video_parts: list[str] = []
        if base_video_filter:
            video_parts.append(base_video_filter)
        video_parts.extend(pre_tighten_tail)
        if video_parts:
            chains.append("[0:v]" + ",".join(video_parts) + f"[{reframe_target}]")
        elif tighten_ranges:
            vpre_label = "0:v"
        else:
            chains.append("[0:v]null[vfx]")

    # --- paired tightener trim (video + audio locked via frame grid & concat) ---
    audio_tight_label = "0:a"
    if tighten_ranges:
        step_fps = max(1.0, float(target_fps))
        frame_pairs: list[tuple[int, int]] = []
        for s_raw, e_raw in tighten_ranges:
            sf = max(0, int(round(s_raw * step_fps)))
            ef = max(sf + 1, int(round(e_raw * step_fps)))
            frame_pairs.append((sf, ef))

        chains.append(f"[{vpre_label}]fps={step_fps:g},setpts=PTS-STARTPTS[vtnorm]")
        if has_audio:
            chains.append("[0:a]asetpts=PTS-STARTPTS[atnorm]")

        tight_video_out = "vtightfx" if spatial_tail else "vfx"
        if len(frame_pairs) == 1:
            sf, ef = frame_pairs[0]
            s_t = sf / step_fps
            e_t = ef / step_fps
            chains.append(f"[vtnorm]trim=start_frame={sf}:end_frame={ef},setpts=PTS-STARTPTS[{tight_video_out}]")
            if has_audio:
                chains.append(f"[atnorm]atrim=start={s_t:.6f}:end={e_t:.6f},asetpts=PTS-STARTPTS[atight]")
                audio_tight_label = "atight"
        else:
            k_count = len(frame_pairs)
            v_split_labels = [f"vt_{i}" for i in range(k_count)]
            chains.append("[vtnorm]split=" + str(k_count) + "".join(f"[{l}]" for l in v_split_labels))
            if has_audio:
                a_split_labels = [f"at_{i}" for i in range(k_count)]
                chains.append("[atnorm]asplit=" + str(k_count) + "".join(f"[{l}]" for l in a_split_labels))

            v_seg_labels: list[str] = []
            a_seg_labels: list[str] = []
            v_seg_durs: list[float] = []
            seg_total = len(frame_pairs)
            for idx_k, (sf, ef) in enumerate(frame_pairs):
                s_t = sf / step_fps
                e_t = ef / step_fps
                seg_dur = max(0.0, e_t - s_t)
                v_seg_durs.append(max(0.05, seg_dur))
                chains.append(
                    f"[vt_{idx_k}]trim=start_frame={sf}:end_frame={ef},setpts=PTS-STARTPTS[vseg_{idx_k}]"
                )
                v_seg_labels.append(f"vseg_{idx_k}")
                if has_audio:
                    a_chain = f"[at_{idx_k}]atrim=start={s_t:.6f}:end={e_t:.6f},asetpts=PTS-STARTPTS"
                    fade_d = min(0.015, seg_dur * 0.2)
                    if seg_total > 1 and fade_d >= 0.002:
                        if idx_k > 0:
                            a_chain += f",afade=t=in:st=0:d={fade_d:.4f}"
                        if idx_k < seg_total - 1:
                            out_st = max(0.0, seg_dur - fade_d)
                            a_chain += f",afade=t=out:st={out_st:.4f}:d={fade_d:.4f}"
                    chains.append(f"{a_chain}[aseg_{idx_k}]")
                    a_seg_labels.append(f"aseg_{idx_k}")

            cut_tx = getattr(timeline_plan, "transition_between_cuts", "cut") if timeline_plan else "cut"
            if cut_tx and cut_tx != "cut":
                from viralcut.fx.transitions import build_xfade_concat_chains

                xf_chains, xf_v, xf_a, _ = build_xfade_concat_chains(
                    v_seg_labels,
                    v_seg_durs,
                    [cut_tx] * (k_count - 1),
                    audio_labels=a_seg_labels if has_audio else None,
                    v_out=tight_video_out,
                    a_out="atight",
                )
                chains.extend(xf_chains)
                if xf_v != tight_video_out:
                    chains.append(f"[{xf_v}]null[{tight_video_out}]")
                if has_audio and xf_a:
                    if xf_a != "atight":
                        chains.append(f"[{xf_a}]anull[atight]")
                    audio_tight_label = "atight"
            else:
                concat_inputs: list[str] = []
                for idx_k in range(k_count):
                    concat_inputs.append(f"[{v_seg_labels[idx_k]}]")
                    if has_audio:
                        concat_inputs.append(f"[{a_seg_labels[idx_k]}]")
                if has_audio:
                    chains.append("".join(concat_inputs) + f"concat=n={k_count}:v=1:a=1[{tight_video_out}][atight]")
                    audio_tight_label = "atight"
                else:
                    chains.append("".join(concat_inputs) + f"concat=n={k_count}:v=1:a=0[{tight_video_out}]")

        if spatial_tail:
            chains.append(f"[{tight_video_out}]" + ",".join(spatial_tail) + "[vfx]")

    # --- video: time warp (E -> F) ---
    eff_warp = scene.warp
    if eff_warp is None and compiled_tl is not None and compiled_tl.extra_warp is not None:
        eff_warp = compiled_tl.extra_warp
        duration_f = round(total_f_duration(eff_warp, duration_e), 6) or duration_e
    chains.extend(
        build_video_warp_complex(
            eff_warp,
            duration_e,
            in_label="vfx",
            out_label="vwarp",
            optical_flow=bool(compiled_tl.optical_flow) if compiled_tl else False,
            target_fps=target_fps,
        )
    )

    # --- video: transition passthrough + compiled timeline transitions ---
    transition, offset = _transition_spec(scene)
    chains.extend(
        build_transition_chain(
            transition,
            offset=offset,
            in_label="vwarp",
            out_label="vout",
            width=width,
            height=height,
            target_fps=target_fps,
        )
    )
    video_label = "vout"

    if compiled_tl is not None and compiled_tl.transition_filters:
        chains.append(f"[{video_label}]" + ",".join(compiled_tl.transition_filters) + "[vtx]")
        video_label = "vtx"

    # --- video: masks & focus vignettes ---
    if compiled_tl is not None and compiled_tl.mask_requests:
        from viralcut.fx.overlays import build_mask_filter_chains

        for m_idx, m_req in enumerate(compiled_tl.mask_requests):
            m_out = f"vmask_{m_idx}"
            chains.extend(
                build_mask_filter_chains(
                    m_req["kind"],
                    in_label=video_label,
                    out_label=m_out,
                    start=m_req.get("start"),
                    end=m_req.get("end"),
                    size=float(m_req.get("size", 0.72)),
                    feather=float(m_req.get("feather", 0.25)),
                    invert=bool(m_req.get("invert", False)),
                    width=width,
                    height=height,
                )
            )
            video_label = m_out

    # --- video: particle MOVs & motion graphic PNG overlays ---
    if compiled_tl is not None and compiled_tl.overlays:
        for ov_idx, ov in enumerate(compiled_tl.overlays):
            if not ov.path.is_file():
                continue
            ov_inp = next_input
            next_input += 1
            if ov.is_looping_video:
                extra_inputs += ["-stream_loop", "-1", "-i", str(ov.path)]
            else:
                extra_inputs += ["-loop", "1", "-i", str(ov.path)]
            src_lbl = f"{ov_inp}:v"
            prep_lbl = f"ovp_{ov_idx}"
            if ov.scale_w is not None:
                chains.append(f"[{src_lbl}]scale={ov.scale_w}:-2,format=rgba[{prep_lbl}]")
            else:
                chains.append(f"[{src_lbl}]format=rgba[{prep_lbl}]")
            ov_out = f"vov_{ov_idx}"
            en_ov = f":enable='between(t\\,{ov.start:.3f}\\,{ov.end:.3f})'"
            chains.append(
                f"[{video_label}][{prep_lbl}]overlay=x={ov.x_expr}:y={ov.y_expr}:shortest=1{en_ov}[{ov_out}]"
            )
            video_label = ov_out

    # --- video: progress bar overlay ---
    if compiled_tl is not None and compiled_tl.progress_bar_filter:
        chains.append(f"[{video_label}]{compiled_tl.progress_bar_filter}[vpbar]")
        video_label = "vpbar"

    # --- audio warp ---
    audio_label: str | None = "aout"
    if has_audio:
        audio_in = audio_tight_label
        chains.extend(
            build_audio_warp_complex(eff_warp, duration_e, in_label=audio_in, out_label="awarp")
        )
        # Resample + tiny DC step removes loudnorm NaN on all-zero digital silence across mono/stereo
        chains.append("[awarp]aformat=channel_layouts=stereo,aresample=48000,dcshift=0.0001,highpass=f=5[asafe]")
        main_label = "asafe"
    else:
        chains.append(silence_source("asil", duration_f))
        main_label = "asil"

    # Special time effects (reverse, boomerang, stutter, frame_blend) applied lock-step to both A & V BEFORE captions
    if compiled_tl is not None and compiled_tl.special_time_effects:
        from viralcut.fx.warp import build_special_time_effect_chains

        for st_idx, (st_id, st_s, st_e) in enumerate(compiled_tl.special_time_effects[:1]):
            sv_out = f"vspec_{st_idx}"
            sa_out = f"aspec_{st_idx}"
            st_chains, out_v_lbl, out_a_lbl = build_special_time_effect_chains(
                st_id,
                duration=duration_f,
                start=st_s,
                end=st_e,
                in_video=video_label,
                in_audio=main_label if has_audio else None,
                out_video=sv_out,
                out_audio=sa_out if has_audio else None,
            )
            chains.extend(st_chains)
            video_label = out_v_lbl
            if has_audio and out_a_lbl:
                main_label = out_a_lbl

    # Audio-reactive effects (beat zoom/shake/flash + live waveform / spectrum) BEFORE captions
    if compiled_tl is not None and compiled_tl.audio_reactive_events:
        from viralcut.fx.audio_analysis import build_audio_reactive_filter_chains

        beats = list(getattr(timeline_plan, "beat_markers", ()) or ())
        for ar_idx, ar_ev in enumerate(compiled_tl.audio_reactive_events):
            ar_out = f"vaudr_{ar_idx}"
            ar_aud_out = f"aaudr_{ar_idx}"
            eid_low = (ar_ev.effect_id or "").strip().lower()
            uses_audio_split = eid_low in ("aud_waveform_bar", "aud_spectrum_viz") and has_audio
            ar_chains = build_audio_reactive_filter_chains(
                ar_ev.effect_id,
                beats=beats,
                in_video=video_label,
                in_audio=main_label if has_audio else None,
                out_video=ar_out,
                out_audio=ar_aud_out if uses_audio_split else None,
                width=width,
                height=height,
                intensity=float(ar_ev.intensity),
                color=str(ar_ev.params.get("color", "#C1FB79")),
                start=ar_ev.start,
                end=ar_ev.end,
            )
            chains.extend(ar_chains)
            video_label = ar_out
            if uses_audio_split:
                main_label = ar_aud_out

    # --- video: optional hook drawtext overlay on F timeline ---
    if hook_overlay_filter:
        chains.append(f"[{video_label}]{hook_overlay_filter}[vhook]")
        video_label = "vhook"

    # --- video: optional logo watermark overlay ---
    if watermark_path is not None:
        wm_file = Path(watermark_path)
        if wm_file.is_file():
            wm_index = next_input
            next_input += 1
            extra_inputs += ["-i", str(wm_file)]
            wm_w = max(24, int(round(width * max(0.05, min(0.5, float(watermark_scale))))))
            if wm_w % 2:
                wm_w += 1
            alpha = max(0.05, min(1.0, float(watermark_opacity)))
            margin = max(20, int(round(min(width, height) * 0.03)))
            pos_coords = {
                "top-left": f"{margin}:{margin}",
                "top-right": f"W-w-{margin}:{margin}",
                "bottom-left": f"{margin}:H-h-{margin}",
                "bottom-right": f"W-w-{margin}:H-h-{margin}",
                "center": "(W-w)/2:(H-h)/2",
            }
            norm_pos = str(watermark_position or "top-right").strip().lower().replace("_", "-")
            xy = pos_coords.get(norm_pos, pos_coords["top-right"])
            chains.append(
                f"[{wm_index}:v]scale={wm_w}:-1,format=rgba,colorchannelmixer=aa={alpha:.2f}[wm]"
            )
            chains.append(f"[{video_label}][wm]overlay={xy}[vwm]")
            video_label = "vwm"

    # --- video: caption burn always last so subtitles stay sharp and upright ---
    if caption_path is not None:
        escaped = escape_ffmpeg_filter_path(caption_path)
        chains.append(f"[{video_label}]ass={escaped}[vfinal]")
        video_label = "vfinal"

    # Optional local noise reduction before mixing music / normalizing
    if speech_cleanup and has_audio:
        chains.append(f"[{main_label}]highpass=f=80,afftdn=nf=-25[aclean]")
        main_label = "aclean"

    # Music bed (optional, graceful degrade).
    if music_available(music_path):
        music_index = next_input
        next_input += 1
        extra_inputs += ["-stream_loop", "-1", "-i", str(Path(music_path))]  # type: ignore[arg-type]
        music_label = f"{music_index}:a"
        chains.extend(
            build_music_chain(
                music_label=music_label,
                main_label=main_label,
                out_label="amus",
                duration_f=duration_f,
            )
        )
        main_label = "amus"

    # SFX hits (optional, graceful degrade).
    for index, hit in enumerate(sfx_requests(scene)):
        sample_path = _resolve_sfx_sample(sfx_dir, hit.sample)
        if sample_path is None:
            continue
        sfx_index = next_input
        next_input += 1
        extra_inputs += ["-i", str(sample_path)]
        sfx_label = f"sfx{index}"
        chains.append(
            build_sfx_chain(
                input_label=f"{sfx_index}:a",
                out_label=sfx_label,
                start_f=hit.start_f,
                gain_db=hit.gain_db,
            )
        )
        mixed = f"smix{index}"
        chains.append(
            f"[{main_label}][{sfx_label}]amix=inputs=2:duration=first:"
            f"dropout_transition=0[{mixed}]"
        )
        main_label = mixed

    # Generated censor bleeps (always available - synthesized sine tone, muting underlying speech).
    for index, span in enumerate(bleep_spans_from_cues(scene.cues)):
        start_f = round(e_to_f(span.start, scene.warp), 6)
        end_f = round(e_to_f(span.end, scene.warp), 6)
        muted_label = f"bmute{index}"
        gen_label = f"gen{index}"
        del_label = f"del{index}"
        mixed = f"bmix{index}"
        chains.append(
            f"[{main_label}]volume=0:enable='between(t\\,{start_f:.3f}\\,{end_f:.3f})'[{muted_label}]"
        )
        chains.append(
            build_bleep_source(
                out_label=gen_label, duration=max(_MIN_WINDOW, end_f - start_f)
            )
        )
        chains.append(
            build_bleep_chain(input_label=gen_label, out_label=del_label, start_f=start_f)
        )
        chains.append(
            f"[{muted_label}][{del_label}]amix=inputs=2:duration=first:"
            f"dropout_transition=0[{mixed}]"
        )
        main_label = mixed

    # Loudness normalisation (-14 LUFS / -1 dBTP by default).
    chains.append(
        f"[{main_label}]{loudnorm_filter(loudness_target or (-14.0, -1.0))}[{audio_label}]"
    )

    # Track post-special-time-effect duration if boomerang / stutter expands clip
    eff_total_dur = duration_f
    if compiled_tl is not None and compiled_tl.special_time_effects:
        for st_id, st_s, st_e in compiled_tl.special_time_effects[:1]:
            if st_id == "speed_boomerang":
                eff_total_dur = max(0.2, 2.0 * (st_e - st_s))
            elif st_id == "speed_stutter":
                eff_total_dur = duration_f + 2.0 * min(0.24, (st_e - st_s) * 0.5)

    has_any_warp = (
        (eff_warp is not None and not eff_warp.is_identity())
        or bool(compiled_tl and compiled_tl.special_time_effects)
    )

    return ComplexGraph(
        chains=chains,
        video_label=video_label,
        audio_label=audio_label,
        extra_inputs=extra_inputs,
        transition=transition,
        transition_offset=offset,
        duration_f=round(eff_total_dur, 6),
        has_warp=has_any_warp,
    )


def _resolve_sfx_sample(sfx_dir: Path | None, sample: str) -> Path | None:
    """Return an existing SFX file for ``sample`` or ``None`` (graceful degrade)."""
    if sfx_dir is None:
        return None
    directory = Path(sfx_dir)
    for suffix in (".wav", ".mp3", ".ogg", ".m4a"):
        candidate = directory / f"{sample}{suffix}"
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover - defensive
            return None
    return None


def build_caption_ass(
    scene: FxScene,
    track: CaptionTrack | None,
    *,
    hook_title: str | None = None,
    config_override: CaptionConfig | None = None,
    allow_hook: bool = True,
) -> str:
    """Render a scene's caption track + hook title to ASS text (F-clock mapped).

    Preserves ``config_override`` (caller platform geometry, caption preset, brand
    highlight color, and non-Latin font overrides) when provided, falling back to
    ``caption_config_for(scene.caption)`` otherwise.
    """
    from viralcut.editing.captions import render_ass

    config = config_override if config_override is not None else caption_config_for(scene.caption)
    mapped = (
        remap_track_to_f(track, scene.warp) if track is not None else CaptionTrack(0.0, 0.0, [])
    )
    if allow_hook:
        hook = hook_title if hook_title is not None else (scene.hook.text if scene.hook else None)
    else:
        hook = None
    window = hook_window_f(scene)
    hook_duration = (window[1] - window[0]) if window else 4.0
    animation = scene.caption.animation if scene.caption is not None else "none"
    intensity = scene.caption.intensity if scene.caption is not None else 0.5
    hook_style = scene.hook.style if scene.hook is not None else "stack"
    return render_ass(
        mapped,
        config=config,
        hook_title=hook,
        hook_duration=hook_duration,
        hook_style=hook_style,
        animation=animation,
        animation_intensity=intensity,
    )
