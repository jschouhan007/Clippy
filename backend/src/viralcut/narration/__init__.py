"""Creator Studio No. 2 — AI High-Retention Narration, 3-Voice TTS & Trending Reels Engine."""

from __future__ import annotations

from viralcut.narration.schemas import (
    CaptionAnimStyle,
    NarrationBeat,
    NarrationPlan,
    NarrationStyle,
    NarratedRenderConfig,
    NarratedRenderResult,
    NarratorVoiceId,
    NarratorVoiceSpec,
    TransitionPack,
)
from viralcut.narration.scriptwriter import generate_narration_plan
from viralcut.narration.tts import (
    NARRATOR_VOICES,
    list_narrator_voices,
    synthesize_speech_with_timings,
)

__all__ = [
    "NARRATOR_VOICES",
    "CaptionAnimStyle",
    "NarrationBeat",
    "NarrationPlan",
    "NarrationStyle",
    "NarratedRenderConfig",
    "NarratedRenderResult",
    "NarratorVoiceId",
    "NarratorVoiceSpec",
    "TransitionPack",
    "generate_narration_plan",
    "list_narrator_voices",
    "synthesize_speech_with_timings",
]
