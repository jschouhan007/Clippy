"""Pydantic contracts for Creator Studio No. 2 (AI Narration & Trending Edits)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SupportedLanguage = Literal["en", "hi"]
NarratorVoiceId = Literal[
    "male_deep",
    "male_hype",
    "male_natural",
    "male_british",
    "female_story",
    "female_warm",
]
TimingKind = Literal["provider_exact", "estimated", "none"]
TTSEngineChoice = Literal[
    "auto",
    "fish_audio",
    "heygen_openrouter",
    "kokoro_local",
    "windows_local",
]
NarrationStyle = Literal["viral_storyteller", "dramatic_doc", "fast_recap", "hot_take"]
TransitionPack = Literal["viral_max", "story_cinematic", "chaotic_memes", "clean_recap"]
CaptionAnimStyle = Literal["bounce", "pop", "wiggle", "glitch_reveal", "pulse"]
OriginalAudioMode = Literal["duck_low", "duck_medium", "mute"]


class NarratorVoiceSpec(BaseModel):
    """Metadata describing one of the built-in narrator voices."""

    id: NarratorVoiceId
    name: str
    gender: Literal["male", "female"]
    tagline: str
    sample_text: str
    sample_text_hi: str = ""
    available: bool = True
    fish_voice_id: str | None = None
    heygen_voice_id: str | None = None


class NarrationBeat(BaseModel):
    """One narrated story beat paired with its source video moment and visual FX."""

    model_config = ConfigDict(extra="forbid")

    id: str
    order: int = Field(ge=0)
    role: Literal["hook", "setup", "escalation", "twist", "payoff"] = "escalation"
    narration_text: str = Field(..., min_length=2, max_length=600)
    source_start: float = Field(ge=0.0)
    source_end: float = Field(gt=0.0)
    dialogue_context: str = ""
    visual_effect: Literal[
        "zoom_in", "punch_in", "slow_zoom", "shake", "flash_pop", "none"
    ] = "zoom_in"
    transition_in: Literal[
        "cut",
        "whip_pan",
        "zoom_punch",
        "flash_tx",
        "glitch_tx",
        "slide_left",
        "slide_right",
        "cross_dissolve",
        "spin",
    ] = "whip_pan"


class NarrationPlan(BaseModel):
    """Complete engine-independent narration & high-retention edit plan."""

    model_config = ConfigDict(extra="forbid")

    project_id: str
    source_hash: str
    title: str
    hook_headline: str = ""
    style: NarrationStyle = "viral_storyteller"
    language: SupportedLanguage = "en"
    voice_id: NarratorVoiceId = "male_deep"
    target_duration_sec: float = Field(default=45.0, ge=12.0, le=180.0)
    beats: list[NarrationBeat] = Field(default_factory=list)
    generator: str = "offline-retention-ai"


class NarratedRenderConfig(BaseModel):
    """Render configuration for Creator Studio No. 2 narrated trending edits."""

    model_config = ConfigDict(extra="forbid")

    voice_id: NarratorVoiceId = "male_deep"
    tts_provider: TTSEngineChoice = "auto"
    language: SupportedLanguage = "en"
    voice_speed: float = Field(default=1.06, ge=0.75, le=1.50)
    original_audio_mode: OriginalAudioMode = "duck_low"
    platform: str = "tiktok"
    burn_captions: bool = True
    caption_style: str = "tiktok_pop"
    caption_animation: CaptionAnimStyle = "bounce"
    caption_font_size: int | None = Field(default=None, ge=28, le=96)
    transition_pack: TransitionPack = "viral_max"
    rapid_visual_cuts: bool = True
    motion_vfx: bool = True
    transition_sfx: bool = True
    burn_hook_headline: bool = True
    progress_bar: bool = True
    music_track: str | None = None
    quality_level: str = "high"
    resolution_profile: str = "auto_source"
    fps_mode: str = "source"
    video_codec: str = "h264"


class NarratedRenderResult(BaseModel):
    """Artifacts & telemetry produced by a Studio 2 narrated render."""

    model_config = ConfigDict(extra="forbid")

    output_path: str
    narration_audio_path: str
    caption_ass: str
    caption_srt: str
    thumbnail_path: str | None = None
    duration: float
    beat_count: int
    visual_cut_count: int
    word_count: int
    voice_id: NarratorVoiceId
    encoder: str = "libx264"
    tts_provider: str = "kokoro_local"
    tts_model: str = ""
    timing_kind: TimingKind = "estimated"
