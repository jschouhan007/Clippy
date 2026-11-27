"""Editing package: edit plan, captions, FFmpeg render engine and render stage.

Public surface:

* :mod:`viralcut.editing.plan` — build/validate the engine-independent edit plan.
* :mod:`viralcut.editing.captions` — clip-local caption tracks + SRT/ASS writers.
* :mod:`viralcut.editing.render` — FFmpeg clip renderer (atomic, 1080x1920).
* :mod:`viralcut.editing.fx_render` — ``FxScene`` → ``-filter_complex`` + ASS (Phase 3).
* :mod:`viralcut.editing.punch_in` — dynamic punch-in / multi-punch crop filters.
* :mod:`viralcut.editing.tightener` — silence/filler removal + word retiming.
* :mod:`viralcut.editing.stage` — the resumable ``RenderStage`` pipeline stage.
"""

from __future__ import annotations

from viralcut.editing.captions import (
    CAPTION_PRESETS,
    CaptionConfig,
    CaptionLine,
    CaptionTrack,
    build_caption_track,
    escape_ffmpeg_filter_path,
    render_ass,
    render_srt,
    write_ass,
    write_srt,
)
from viralcut.editing.emojis import annotate_words_with_emojis
from viralcut.editing.plan import (
    PlanConfig,
    build_edit_plan,
    compute_crop_box,
    resolve_crop_strategy,
    validate_plan,
)
from viralcut.editing.fx_render import (
    ComplexGraph,
    build_audio_fx_filters,
    build_caption_ass,
    build_ffmpeg_complex,
    build_transition_chain,
    build_video_fx_filters,
    caption_config_for,
    describe_scene,
    remap_cues_to_kept,
    remap_track_to_f,
    scene_has_audio_fx,
    scene_has_video_fx,
)
from viralcut.editing.punch_in import (
    PunchInConfig,
    build_multi_punch_crop_filter,
    build_punch_in_crop_filter,
)
from viralcut.editing.render import (
    ClipRenderRequest,
    ClipRenderResult,
    RenderConfig,
    build_video_filter,
    compute_output_paths,
    extract_thumbnail,
    render_clip,
)
from viralcut.editing.stage import RenderedClip, RenderResult, RenderStage
from viralcut.editing.tightener import (
    TightenedTimeline,
    build_ffmpeg_select_expression,
    plan_tightened_cuts,
    remap_words_to_tightened,
)

__all__ = [
    "CAPTION_PRESETS",
    "CaptionConfig",
    "CaptionLine",
    "CaptionTrack",
    "ClipRenderRequest",
    "ClipRenderResult",
    "ComplexGraph",
    "PlanConfig",
    "PunchInConfig",
    "RenderConfig",
    "RenderResult",
    "RenderStage",
    "RenderedClip",
    "TightenedTimeline",
    "annotate_words_with_emojis",
    "build_audio_fx_filters",
    "build_caption_ass",
    "build_caption_track",
    "build_edit_plan",
    "build_ffmpeg_complex",
    "build_ffmpeg_select_expression",
    "build_multi_punch_crop_filter",
    "build_punch_in_crop_filter",
    "build_transition_chain",
    "build_video_filter",
    "build_video_fx_filters",
    "caption_config_for",
    "compute_crop_box",
    "compute_output_paths",
    "describe_scene",
    "escape_ffmpeg_filter_path",
    "extract_thumbnail",
    "plan_tightened_cuts",
    "remap_cues_to_kept",
    "remap_track_to_f",
    "remap_words_to_tightened",
    "render_ass",
    "render_clip",
    "render_srt",
    "resolve_crop_strategy",
    "scene_has_audio_fx",
    "scene_has_video_fx",
    "validate_plan",
    "write_ass",
    "write_srt",
]
