"""Pydantic schemas for Studio 3: Manhwa Story Studio."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Studio3Mode = Literal["auto", "studio"]
Studio3JobStatus = Literal[
    "queued",
    "fetching",
    "processing",
    "analyzing",
    "scripting",
    "voicing",
    "rendering",
    "done",
    "failed",
    "cancelled",
]
Studio3PresetId = Literal[
    "recap_narrator",
    "pov",
    "villain",
    "hype",
    "emotional",
    "comedy",
    "mystery",
]
Studio3Language = Literal["en", "hi", "hinglish"]
Studio3AspectRatio = Literal["9:16", "1:1", "16:9"]


def utcnow_iso() -> str:
    """Return ISO-8601 UTC timestamp."""
    return datetime.now(UTC).isoformat()


class SourceAttribution(BaseModel):
    """Source attribution carried alongside project & post pack."""

    title: str = ""
    chapter: str = ""
    link: str = ""
    creator: str = ""


PanelCategory = Literal[
    "high_graphic",
    "face_closeup",
    "action_scene",
    "dialogue",
    "establishing",
    "transition",
    "blank_or_half_cut",
]


class OcrBlockRecord(BaseModel):
    """Single OCR bounding box + recognized text fragment on a panel."""

    text: str
    bbox: list[int] = Field(default_factory=list)  # [x, y, w, h]
    conf: float = Field(default=0.0, ge=0.0, le=1.0)


OcrStatus = Literal["pending", "running", "done", "cached", "failed"]


class PanelRecord(BaseModel):
    """Single chapter image or sliced panel in reading order."""

    id: str
    order: int = Field(ge=0)
    filename: str
    raw_path: str
    panel_path: str
    cleaned_path: str | None = None
    source_url: str | None = None
    width: int = Field(ge=0)
    height: int = Field(ge=0)
    file_size_bytes: int = Field(default=0, ge=0)
    sha256: str = ""
    kept: bool = True
    is_hero: bool = False
    is_tall: bool = False
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    notes: str = ""
    # Phase 2 CV, OCR, framing & visual curation fields
    focal_x: float = Field(default=0.5, ge=0.0, le=1.0)
    focal_y: float = Field(default=0.45, ge=0.0, le=1.0)
    face_boxes: list[dict[str, int]] = Field(default_factory=list)
    bubble_boxes: list[dict[str, int]] = Field(default_factory=list)
    ocr_text: str = ""
    ocr_raw_text: str = ""
    ocr_blocks: list[OcrBlockRecord] = Field(default_factory=list)
    ocr_sfx_lines: list[str] = Field(default_factory=list)
    ocr_status: OcrStatus = "pending"
    ignored: bool = False
    is_strip_capture: bool = False
    strip_y_start: int | None = None
    strip_y_end: int | None = None
    source_panel_ids: list[str] = Field(default_factory=list)
    visual_score: float = Field(default=0.0, ge=0.0, le=10.0)
    panel_category: PanelCategory = "dialogue"
    has_clear_faces: bool = False
    is_blank_or_cut: bool = False
    is_promo_or_credit: bool = False
    is_duplicate: bool = False
    promo_reason: str = ""


class TrashedPanelRecord(BaseModel):
    """Soft-deleted panel retained in the job's Trash Bin for exact-index recovery."""

    panel: PanelRecord
    original_index: int = Field(ge=0)
    deleted_at: str = Field(default_factory=utcnow_iso)


class FetchStats(BaseModel):
    """Diagnostics captured during chapter URL or file ingestion."""

    strategy: str = "unknown"  # static | playwright | manual_upload | cache
    adapter: str = "generic"
    candidates_found: int = 0
    filtered_ads_or_small: int = 0
    filtered_duplicates: int = 0
    kept_count: int = 0
    from_cache: bool = False


class Studio3Settings(BaseModel):
    """User-configurable settings for a Studio 3 job."""

    mode: Studio3Mode = "studio"
    preset: Studio3PresetId = "recap_narrator"
    target_duration_sec: int = Field(default=45, ge=15, le=180)
    language: Studio3Language = "en"
    voice_id: str = "male_deep"
    enable_voice: bool = True
    voice_engine: str = "auto"
    voice_speed: float = Field(default=1.04, ge=0.75, le=1.50)
    voice_pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    voice_mode: Literal["single_narrator", "multi_character"] = "single_narrator"
    loop_ending: bool = False
    aspect_ratio: Studio3AspectRatio = "9:16"
    preset_pack_id: str = "action_hype"
    burn_captions: bool = True
    # Heavy optional processing features — off by default for 8 GB RAM responsiveness
    enable_upscale: bool = False
    enable_bubble_removal: bool = False
    scraper_profile: Literal["auto", "aggressive_scroll", "conservative"] = "auto"
    previous_job_id: str | None = None
    series_continuity_hook: str = ""
    custom_instruction: str = ""


class Studio3Job(BaseModel):
    """Persistent job manifest stored in ``studio3_jobs/<job_id>/job.json``."""

    job_id: str
    name: str
    source_url: str | None = None
    source_attribution: SourceAttribution = Field(default_factory=SourceAttribution)
    status: Studio3JobStatus = "queued"
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    stage_message: str = "Queued"
    error: str | None = None
    blocked_reason: str | None = None
    settings: Studio3Settings = Field(default_factory=Studio3Settings)
    fetch_stats: FetchStats | None = None
    panels_sliced: bool = False
    has_analysis: bool = False
    has_story: bool = False
    has_script: bool = False
    has_audio: bool = False
    has_timeline: bool = False
    has_render: bool = False
    render_outputs: dict[str, Any] | None = None
    panels: list[PanelRecord] = Field(default_factory=list)
    deleted_panels: list[TrashedPanelRecord] = Field(default_factory=list)
    created_at: str = Field(default_factory=utcnow_iso)
    updated_at: str = Field(default_factory=utcnow_iso)


class Studio3CreateJobRequest(BaseModel):
    """Payload to create a new Studio 3 job (URL fetch or manual-upload ready)."""

    name: str | None = None
    source_url: str | None = None
    start_fetch: bool = True
    previous_job_id: str | None = None
    settings: Studio3Settings = Field(default_factory=Studio3Settings)
    source_attribution: SourceAttribution | None = None


class Studio3FetchRequest(BaseModel):
    """Payload to fetch (or retry with a new URL) into an existing job."""

    source_url: str
    scraper_profile: Literal["auto", "aggressive_scroll", "conservative"] | None = None


class Studio3PanelOrderItem(BaseModel):
    id: str
    kept: bool | None = None
    is_hero: bool | None = None


class Studio3PanelsPatchRequest(BaseModel):
    """Update panel keep/exclude status, hero markers, reading order, or attribution."""

    ordered_ids: list[str] | None = None
    updates: list[Studio3PanelOrderItem] = Field(default_factory=list)
    source_attribution: SourceAttribution | None = None
    settings: Studio3Settings | None = None


class Studio3CapabilitiesResponse(BaseModel):
    presets: list[dict[str, str]]
    models: dict[str, Any]
    dependencies: dict[str, bool]
    voices: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Phase 2: Panel OCR, Vision Analysis, Story Summary & Series Bible
# ---------------------------------------------------------------------------


class PanelDialogueLine(BaseModel):
    speaker: str = "Narrator"
    line: str = ""


class PanelAnalysis(BaseModel):
    panel_id: str
    text: list[PanelDialogueLine] = Field(default_factory=list)
    action: str = ""
    emotion: str = "neutral"
    importance: int = Field(default=5, ge=1, le=10)
    confidence: float = Field(default=0.75, ge=0.0, le=1.0)
    visual_quality: int = Field(default=6, ge=1, le=10)
    panel_category: PanelCategory = "dialogue"
    has_clear_faces: bool = False
    is_complete_panel: bool = True
    curation_reason: str = ""
    ocr_raw: str = ""


class AnalysisDocument(BaseModel):
    job_id: str
    generator: str = "local_ocr_cv"
    model_used: str = ""
    analyzed_at: str = Field(default_factory=utcnow_iso)
    panels: list[PanelAnalysis] = Field(default_factory=list)
    filtered_panel_ids: list[str] = Field(default_factory=list)
    hero_panel_ids: list[str] = Field(default_factory=list)


class StoryCharacter(BaseModel):
    name: str
    look: str = ""
    role: str = ""
    aliases: list[str] = Field(default_factory=list)


class StoryEvent(BaseModel):
    order: int = Field(ge=1)
    panel_ids: list[str] = Field(default_factory=list)
    summary: str = ""
    emotion: str = ""


class StorySummary(BaseModel):
    job_id: str
    title: str = ""
    chapter: str = ""
    series_slug: str = ""
    summary: str = ""
    characters: list[StoryCharacter] = Field(default_factory=list)
    events: list[StoryEvent] = Field(default_factory=list)
    conflict: str = ""
    twist: str = ""
    cliffhanger: str = ""
    low_confidence_panels: list[str] = Field(default_factory=list)
    generator: str = "deterministic"
    updated_at: str = Field(default_factory=utcnow_iso)


class SeriesBible(BaseModel):
    series_slug: str
    title: str
    characters: list[StoryCharacter] = Field(default_factory=list)
    past_events: list[str] = Field(default_factory=list)
    pronunciation_dict: dict[str, str] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=utcnow_iso)


class Studio3ManualCropRequest(BaseModel):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=20)
    height: int = Field(gt=20)


class Studio3ManualSplitRequest(BaseModel):
    split_ratio: float = Field(ge=0.1, le=0.9)


class Studio3ManualMergeRequest(BaseModel):
    panel_ids: list[str] = Field(min_length=2)


class Studio3AutoFrameRequest(BaseModel):
    aspect_ratio: Studio3AspectRatio | None = None
    stack_short_panels: bool = True


class Studio3StoryUpdateRequest(BaseModel):
    analysis: AnalysisDocument | None = None
    story: StorySummary | None = None


# ---------------------------------------------------------------------------
# Phase 3: Script Writer, Hooks, Multi-Voice TTS & Word Timings
# ---------------------------------------------------------------------------

ScriptBeatRole = Literal["hook", "setup", "escalation", "twist", "cliffhanger", "loop"]


class ScriptWordTiming(BaseModel):
    text: str
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)


class ScriptBeat(BaseModel):
    id: str
    order: int = Field(ge=0)
    role: ScriptBeatRole = "escalation"
    text: str = ""
    panel_ids: list[str] = Field(default_factory=list)
    speaker: str = "Narrator"
    voice_id: str | None = None
    emotion: str = "intense"
    pause_after_sec: float = Field(default=0.18, ge=0.0, le=2.0)
    audio_path: str | None = None
    audio_duration: float = Field(default=0.0, ge=0.0)
    word_timings: list[ScriptWordTiming] = Field(default_factory=list)
    timing_kind: str = "estimated"
    tts_provider: str = ""


class NarrationScript(BaseModel):
    job_id: str
    preset: Studio3PresetId = "recap_narrator"
    language: Studio3Language = "en"
    target_duration_sec: int = Field(default=45, ge=15, le=180)
    custom_instruction: str = ""
    loop_ending: bool = False
    part_index: int = Field(default=1, ge=1)
    total_parts: int = Field(default=1, ge=1)
    hook_options: list[str] = Field(default_factory=list)
    selected_hook_index: int = Field(default=0, ge=0)
    lines: list[ScriptBeat] = Field(default_factory=list)
    voice_mode: Literal["single_narrator", "multi_character"] = "single_narrator"
    character_voices: dict[str, str] = Field(default_factory=dict)
    pronunciation_dict: dict[str, str] = Field(default_factory=dict)
    voice_id: str = "male_deep"
    enable_voice: bool = True
    voice_engine: str = "auto"
    voice_speed: float = Field(default=1.04, ge=0.75, le=1.50)
    voice_pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    preview_audio_path: str | None = None
    total_audio_duration: float = Field(default=0.0, ge=0.0)
    generator: str = "deterministic"
    updated_at: str = Field(default_factory=utcnow_iso)


class Studio3GenerateScriptRequest(BaseModel):
    preset: Studio3PresetId | None = None
    target_duration_sec: int | None = Field(default=None, ge=15, le=180)
    language: Studio3Language | None = None
    custom_instruction: str | None = None
    loop_ending: bool | None = None
    part_index: int = Field(default=1, ge=1)
    total_parts: int = Field(default=1, ge=1)


class Studio3RegenLineRequest(BaseModel):
    instruction: str = ""


class Studio3SynthesizeRequest(BaseModel):
    voice_id: str | None = None
    enable_voice: bool | None = None
    voice_engine: str | None = None
    voice_speed: float | None = Field(default=None, ge=0.75, le=1.50)
    voice_pitch_semitones: float | None = Field(default=None, ge=-6.0, le=6.0)
    voice_mode: Literal["single_narrator", "multi_character"] | None = None
    character_voices: dict[str, str] | None = None
    pronunciation_dict: dict[str, str] | None = None
    line_ids: list[str] | None = None  # None -> synthesize all lines + merged preview mix
    skip_word_align: bool = False


class Studio3VoicePreviewRequest(BaseModel):
    text: str | None = None
    language: Studio3Language = "en"
    speed: float = Field(default=1.04, ge=0.75, le=1.50)
    pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    emotion: str = "intense"
    tts_provider: str = "auto"


# ---------------------------------------------------------------------------
# Phase 4, 6 & 7: Timeline Edit Engine, Presets, VFX, Audio, Render & Extras
# ---------------------------------------------------------------------------

MotionEffect = Literal[
    "ken_burns",
    "zoom_in",
    "zoom_out",
    "punch_zoom",
    "crash_zoom",
    "zoom_out_reveal",
    "pan_vertical",
    "pan_down",
    "pan_up",
    "pan_lr",
    "diagonal",
    "orbit",
    "handheld",
    "pulse_zoom",
    "whip_pan_motion",
    "dolly_zoom",
    "bounce",
    "pop_in",
    "shake",
    "slight_rotate",
    "parallax_25d",
    "static",
]

TransitionEffect = Literal[
    "cut",
    "fade",
    "fade_fast",
    "fade_slow",
    "fade_grays",
    "cross_dissolve",
    "blur_dissolve",
    "morph_cross",
    "dip_black",
    "dip_white",
    "flash",
    "whip_pan",
    "zoom_in",
    "zoom_out",
    "zoom_punch",
    "zoom_through",
    "slide",
    "slide_right",
    "slide_up",
    "slide_down",
    "push_left",
    "push_right",
    "cover_reveal",
    "reveal_left",
    "circle_wipe",
    "circle_close",
    "spin",
    "glitch",
    "slash_wipe",
    "sword_slash",
    "diag_wipe",
    "rgb_split",
    "split_open",
    "curtain",
    "blinds",
    "pixel_dissolve",
    "shatter_tx",
    "ink_wipe",
    "page_turn",
    "film_burn",
    "light_leak",
    "shake_cut",
    "squeeze_h",
    "wind_left",
    "ripple_tx",
]

VfxOverlay = Literal[
    "none",
    "speed_lines",
    "focus_lines",
    "impact_frame",
    "particles",
    "sparkles",
    "embers",
    "rain",
    "glow",
    "vignette",
    "film_grain",
    "light_leak",
    "chroma_aberration",
    "scanlines",
    "letterbox",
    "flicker",
    "glitch_rgb",
    "bw_to_color",
]

CaptionStyleMode = Literal[
    "none",
    "default",
    "word_pop",
    "chunk_2_4",
    "karaoke",
    "karaoke_yellow",
    "karaoke_green",
    "typewriter",
    "impact_shake",
    "character_color",
    "tiktok_pop",
    "fire_gradient",
    "retro_arcade",
    "hormozi",
    "hormozi_pill",
    "mrbeast",
    "beast_slam",
    "neon_cyber",
    "neon_lime",
    "glass_box",
    "serif_editorial",
    "creator_mint",
    "bold_hook",
    "podcast",
    "minimal",
    "clean_white",
]

CaptionPosition = Literal["bottom_safe", "middle", "top_safe"]


class CaptionRenderConfig(BaseModel):
    style: CaptionStyleMode = "chunk_2_4"
    font_name: str = "Arial Black"
    font_size: int = Field(default=56, ge=24, le=110)
    primary_color: str = "#FFFFFF"
    highlight_color: str = "#C1FB79"
    outline_color: str = "#000000"
    outline_width: int = Field(default=4, ge=0, le=10)
    shadow: float = Field(default=2.0, ge=0.0, le=6.0)
    position: CaptionPosition = "bottom_safe"
    emojis: bool = False
    uppercase: bool = False
    keyword_emphasis: bool = True
    character_colors: dict[str, str] = Field(default_factory=dict)


class TimelinePanelClip(BaseModel):
    id: str
    panel_id: str
    beat_id: str = ""
    speaker: str = "Narrator"
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.1)
    motion: MotionEffect = "ken_burns"
    transition_in: TransitionEffect = "cut"
    vfx: VfxOverlay = "none"
    focal_x: float = Field(default=0.5, ge=0.0, le=1.0)
    focal_y: float = Field(default=0.45, ge=0.0, le=1.0)
    is_tall: bool = False


class TimelineSfxCue(BaseModel):
    id: str
    name: str  # whoosh | boom | slash | heartbeat | riser | pop
    time: float = Field(ge=0.0)
    volume: float = Field(default=0.42, ge=0.05, le=1.0)
    emotion: str = ""
    license_source: str = "ClipCat Procedural Zero-Cost Offline Synth (CC0)"


class TimelineMusicTrack(BaseModel):
    track_id: str = "hype_beat"  # none | lofi_chill | hype_beat | cinematic_pad | ambient_tech | custom
    custom_path: str | None = None
    volume: float = Field(default=0.16, ge=0.0, le=0.6)
    auto_duck: bool = True
    beat_sync: bool = False
    bpm: int = Field(default=110, ge=50, le=180)
    license_source: str = "ClipCat Procedural Zero-Cost Offline Synth (CC0)"


class Studio3PresetPack(BaseModel):
    id: str
    name: str
    description: str = ""
    is_custom: bool = False
    caption_style: CaptionStyleMode = "chunk_2_4"
    caption_position: CaptionPosition = "bottom_safe"
    highlight_color: str = "#C1FB79"
    motion_palette: list[MotionEffect] = Field(default_factory=lambda: ["ken_burns", "zoom_in", "punch_zoom"])
    transition_palette: list[TransitionEffect] = Field(default_factory=lambda: ["cut", "cut", "whip_pan", "flash"])
    vfx_overlays: list[VfxOverlay] = Field(default_factory=lambda: ["vignette"])
    color_look: str = "cinematic"
    music_mood: str = "hype_beat"
    music_volume: float = Field(default=0.16, ge=0.0, le=0.5)
    sfx_enabled: bool = True
    beat_sync: bool = False


class TimelineEdit(BaseModel):
    job_id: str
    preset_pack_id: str = "action_hype"
    aspect_ratio: Studio3AspectRatio = "9:16"
    fps: int = Field(default=30, ge=24, le=60)
    duration: float = Field(default=0.0, ge=0.0)
    color_look: str = "cinematic"
    global_vfx: list[VfxOverlay] = Field(default_factory=list)
    parallax_25d: bool = False
    progress_bar: bool = True
    burn_captions: bool = True
    end_card_text: str = ""
    caption_config: CaptionRenderConfig = Field(default_factory=CaptionRenderConfig)
    clips: list[TimelinePanelClip] = Field(default_factory=list)
    sfx_cues: list[TimelineSfxCue] = Field(default_factory=list)
    music: TimelineMusicTrack = Field(default_factory=TimelineMusicTrack)
    updated_at: str = Field(default_factory=utcnow_iso)


class RetentionWarning(BaseModel):
    code: str
    severity: Literal["info", "warn"] = "warn"
    message: str
    time_sec: float | None = None
    panel_id: str | None = None


class PostPack(BaseModel):
    title_options: list[str] = Field(default_factory=list)
    description: str = ""
    hashtags: list[str] = Field(default_factory=list)
    pinned_comment: str = ""
    attribution_line: str = ""
    post_txt: str = ""


class HookVariantResult(BaseModel):
    hook_index: int
    hook_text: str
    mp4_path: str
    duration: float = 0.0


class Studio3RenderOutputs(BaseModel):
    preview_mp4: str | None = None
    final_mp4: str | None = None
    hook_variants: list[HookVariantResult] = Field(default_factory=list)
    cover_path: str | None = None
    post_txt_path: str | None = None
    ass_path: str | None = None
    srt_path: str | None = None
    post_pack: PostPack | None = None
    retention_warnings: list[RetentionWarning] = Field(default_factory=list)
    duration: float = 0.0
    width: int = 1080
    height: int = 1920
    fps: int = 30
    encoder: str = "h264_amf"
    audio_lufs_target: float = -14.0
    rendered_at: str = Field(default_factory=utcnow_iso)


class Studio3TimelineBuildRequest(BaseModel):
    preset_pack_id: str | None = None
    aspect_ratio: Studio3AspectRatio | None = None
    fps: int | None = Field(default=None, ge=24, le=60)
    color_look: str | None = None
    music_track: str | None = None
    sfx_enabled: bool | None = None
    beat_sync: bool | None = None
    parallax_25d: bool | None = None
    end_card_text: str | None = None
    caption_config: CaptionRenderConfig | None = None
    burn_captions: bool | None = None


class Studio3RenderRequest(BaseModel):
    preview_mode: bool = False
    preset_pack_id: str | None = None
    aspect_ratio: Studio3AspectRatio | None = None
    fps: int = Field(default=30, ge=24, le=60)
    color_look: str | None = None
    parallax_25d: bool = False
    end_card_text: str = ""
    attribution_confirmed: bool = True
    hook_variant_indices: list[int] = Field(default_factory=list)
    generate_cover: bool = True
    generate_post_pack: bool = True
    burn_captions: bool | None = None


class Studio3CoverRequest(BaseModel):
    panel_id: str | None = None
    title_text: str = ""
    subtitle_text: str = ""


class Studio3BatchAddRequest(BaseModel):
    urls: list[str] = Field(min_length=1)
    preset: Studio3PresetId = "recap_narrator"
    preset_pack_id: str = "action_hype"
    language: Studio3Language = "en"
    target_duration_sec: int = Field(default=45, ge=15, le=180)
    auto_render: bool = False


class BatchQueueItem(BaseModel):
    id: str
    url: str
    job_id: str | None = None
    preset: Studio3PresetId = "recap_narrator"
    preset_pack_id: str = "action_hype"
    language: Studio3Language = "en"
    target_duration_sec: int = 45
    auto_render: bool = False
    status: Literal["queued", "running", "done", "failed", "cancelled"] = "queued"
    message: str = "Queued"
    created_at: str = Field(default_factory=utcnow_iso)


class PerformanceEntry(BaseModel):
    id: str
    job_id: str
    title: str
    preset: Studio3PresetId = "recap_narrator"
    preset_pack_id: str = "action_hype"
    hook_text: str = ""
    views: int = Field(default=0, ge=0)
    avg_watch_sec: float = Field(default=0.0, ge=0.0)
    retention_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    likes: int = Field(default=0, ge=0)
    notes: str = ""
    logged_at: str = Field(default_factory=utcnow_iso)


# ---------------------------------------------------------------------------
# Manual Panel Picker + Synced Narration Reel Workflow
# ---------------------------------------------------------------------------

PickerFitMode = Literal["fit_width", "contain_blur", "cover", "pan_down"]
PickerEffectMode = Literal["none", "zoom_in", "zoom_out", "pop", "fade", "shake"]


class PanelSelectionItem(BaseModel):
    """Single user-selected panel in the bottom reel timeline strip."""

    panel_id: str
    order: int = Field(ge=0)
    fit_mode: PickerFitMode = "contain_blur"
    effect: PickerEffectMode = "none"
    transition_in: TransitionEffect = "cut"
    min_duration_s: float = Field(default=1.6, ge=0.5, le=20.0)
    is_silent: bool = False
    narration_text: str = ""
    caption_text: str = ""
    voice_override: str | None = None
    emotion: str = "neutral"
    speaker_name: str = "Narrator"
    speaker_role: str = "narrator"
    voice_direction: str = ""
    audio_path: str | None = None
    audio_duration_s: float = Field(default=0.0, ge=0.0)
    word_timings: list[ScriptWordTiming] = Field(default_factory=list)
    timing_kind: str = "provider_exact"
    tts_provider: str = ""


class PanelSelectionDocument(BaseModel):
    """Persistent autosaved Manual Panel Picker selection & synced reel plan."""

    job_id: str
    tone: Studio3PresetId = "recap_narrator"
    language: Studio3Language = "en"
    words_per_panel: int = Field(default=16, ge=6, le=40)
    allow_spoilers: bool = False
    include_sfx_ocr: bool = False
    character_names: str = ""
    custom_instruction: str = ""
    voice_id: str = "male_deep"
    enable_voice: bool = True
    voice_engine: str = "auto"
    voice_speed: float = Field(default=1.04, ge=0.75, le=1.50)
    voice_pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    pronunciation_dict: dict[str, str] = Field(default_factory=dict)
    outro_text: str = ""
    burn_captions: bool = True
    caption_style: CaptionStyleMode = "karaoke"
    caption_font_name: str = "Arial Black"
    caption_font_size: int | None = Field(default=None, ge=24, le=110)
    caption_position: CaptionPosition = "bottom_safe"
    music_track: str = "hype_beat"
    color_look: str = "none"
    enable_sfx: bool = True
    speed_lines: bool = False
    hook_text: str = ""
    watermark_text: str = ""
    progress_bar: bool = True
    auto_scroll_next: bool = True
    items: list[PanelSelectionItem] = Field(default_factory=list)
    updated_at: str = Field(default_factory=utcnow_iso)


class PickerPanelPatchRequest(BaseModel):
    ocr_text: str | None = None
    ignored: bool | None = None


class PickerSelectionUpdateRequest(BaseModel):
    tone: Studio3PresetId | None = None
    language: Studio3Language | None = None
    words_per_panel: int | None = Field(default=None, ge=6, le=40)
    allow_spoilers: bool | None = None
    include_sfx_ocr: bool | None = None
    character_names: str | None = None
    custom_instruction: str | None = None
    voice_id: str | None = None
    enable_voice: bool | None = None
    voice_engine: str | None = None
    voice_speed: float | None = Field(default=None, ge=0.75, le=1.50)
    voice_pitch_semitones: float | None = Field(default=None, ge=-6.0, le=6.0)
    pronunciation_dict: dict[str, str] | None = None
    outro_text: str | None = None
    burn_captions: bool | None = None
    caption_style: CaptionStyleMode | None = None
    caption_font_name: str | None = None
    caption_font_size: int | None = Field(default=None, ge=24, le=110)
    caption_position: CaptionPosition | None = None
    music_track: str | None = None
    color_look: str | None = None
    enable_sfx: bool | None = None
    speed_lines: bool | None = None
    hook_text: str | None = None
    watermark_text: str | None = None
    progress_bar: bool | None = None
    auto_scroll_next: bool | None = None
    items: list[PanelSelectionItem] | None = None


class PickerSelectionItemPatchRequest(BaseModel):
    fit_mode: PickerFitMode | None = None
    effect: PickerEffectMode | None = None
    transition_in: TransitionEffect | None = None
    min_duration_s: float | None = Field(default=None, ge=0.5, le=20.0)
    is_silent: bool | None = None
    narration_text: str | None = None
    caption_text: str | None = None
    voice_override: str | None = None
    emotion: str | None = None
    speaker_name: str | None = None
    speaker_role: str | None = None
    voice_direction: str | None = None


class PickerBulkPatchRequest(BaseModel):
    """Apply fit mode, motion effect, transition, duration, voice, or emotion to multiple selected panels."""

    panel_ids: list[str] = Field(min_length=1)
    fit_mode: PickerFitMode | None = None
    effect: PickerEffectMode | None = None
    transition_in: TransitionEffect | None = None
    min_duration_s: float | None = Field(default=None, ge=0.5, le=20.0)
    is_silent: bool | None = None
    voice_override: str | None = None
    emotion: str | None = None
    voice_direction: str | None = None


class StripAutoPickRequest(BaseModel):
    """Intelligent AI auto-picker over the stitched continuous chapter strip."""

    target_count: int = Field(default=8, ge=1, le=24)
    replace_existing: bool = True
    avoid_repeats: bool = True
    use_vision_rerank: bool = False
    auto_randomize_fx: bool = False
    auto_generate_cover: bool = True
    custom_prompt: str = ""
    focus: Literal["balanced", "characters", "action", "artwork"] = "balanced"


class StripSwapPanelRequest(BaseModel):
    """Swap an existing selected strip crop with a runner-up [y_start, y_end] view."""

    panel_id: str
    y_start: int = Field(ge=0)
    y_end: int = Field(gt=0)


class PickerNarrationRequest(BaseModel):
    tone: Studio3PresetId | None = None
    language: Studio3Language | None = None
    words_per_panel: int | None = Field(default=None, ge=6, le=40)
    allow_spoilers: bool | None = None
    include_sfx_ocr: bool | None = None
    character_names: str | None = None
    custom_instruction: str | None = None
    target_panel_id: str | None = None
    line_instruction: str | None = None


class PickerTtsRequest(BaseModel):
    voice_id: str | None = None
    enable_voice: bool | None = None
    voice_engine: str | None = None
    voice_speed: float | None = Field(default=None, ge=0.75, le=1.50)
    voice_pitch_semitones: float | None = Field(default=None, ge=-6.0, le=6.0)
    skip_word_align: bool = False


class PickerRenderRequest(BaseModel):
    preview_mode: bool = False
    enable_voice: bool | None = None
    burn_captions: bool | None = None
    caption_style: CaptionStyleMode | None = None
    caption_font_name: str | None = None
    caption_font_size: int | None = Field(default=None, ge=24, le=110)
    caption_position: CaptionPosition | None = None
    music_track: str | None = None
    color_look: str | None = None
    enable_sfx: bool | None = None
    speed_lines: bool | None = None
    hook_text: str | None = None
    watermark_text: str | None = None
    progress_bar: bool | None = None


class StripCropPreviewRequest(BaseModel):
    y_start: int = Field(ge=0)
    y_end: int = Field(gt=0)
    width: int = Field(default=220, ge=80, le=540)


class StripRawSlice(BaseModel):
    """Vertical span [y_start, y_end) of an original downloaded panel inside the stitched strip."""

    panel_id: str
    order: int
    y_start: int = Field(ge=0)
    y_end: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    ocr_text: str = ""
    ocr_status: OcrStatus = "pending"


class StripTileInfo(BaseModel):
    """Lossless horizontal-aligned tile forming the unbroken vertical strip in the browser."""

    filename: str
    y_start: int = Field(ge=0)
    y_end: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class StripManifest(BaseModel):
    """Lossless continuous vertical chapter strip built from raw scraped panels."""

    job_id: str
    strip_version: int = 1
    canonical_width: int = Field(ge=1)
    total_height: int = Field(ge=0)
    raw_slices: list[StripRawSlice] = Field(default_factory=list)
    tiles: list[StripTileInfo] = Field(default_factory=list)
    built_at: str = Field(default_factory=utcnow_iso)


class StripCaptureRequest(BaseModel):
    y_start: int = Field(ge=0)
    y_end: int = Field(gt=0)


class FreeSliceSpec(BaseModel):
    """Exact vertical fraction [y0_ratio, y1_ratio] of a single panel visible inside the 9:16 viewport."""

    panel_id: str
    y0_ratio: float = Field(ge=0.0, le=1.0)
    y1_ratio: float = Field(gt=0.0, le=1.0)


class FreeSliceCaptureRequest(BaseModel):
    """Capture & stitch ONLY the 1–N panel slices overlapping the current Free Crop viewport."""

    slices: list[FreeSliceSpec] = Field(min_length=1, max_length=12)


class StripSnapRequest(BaseModel):
    y_start: int = Field(ge=0)
    y_end: int = Field(gt=0)
    search_radius: int = Field(default=140, ge=20, le=400)


class Studio3PerfLogCreateRequest(BaseModel):
    job_id: str
    title: str = ""
    preset: Studio3PresetId = "recap_narrator"
    preset_pack_id: str = "action_hype"
    hook_text: str = ""
    views: int = Field(default=0, ge=0)
    avg_watch_sec: float = Field(default=0.0, ge=0.0)
    retention_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    likes: int = Field(default=0, ge=0)
    notes: str = ""
