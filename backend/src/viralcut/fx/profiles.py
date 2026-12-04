"""Content-aware editing profiles covering 15 creator & vertical-video verticals."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from viralcut.fx.contracts import EditStyle

EndingBehavior = Literal["natural_payoff", "loop_bridge", "cta_card"]
ZoomBehavior = Literal["none", "subtle", "punchy", "aggressive"]


class ContentProfileSpec(BaseModel):
    """Defines editing style, transitions, captions, color & pacing rules for a genre."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str
    edit_style: EditStyle
    caption_preset: str
    caption_animation: str
    color_look: str
    preferred_transitions: list[str] = Field(default_factory=list)
    zoom_behavior: ZoomBehavior = "subtle"
    max_effects_per_minute: float = 3.5
    use_sfx: bool = True
    use_progress_bar: bool = True
    use_lower_thirds: bool = True
    use_stat_counters: bool = True
    beat_sync: bool = False
    tighten_pauses: bool = False
    ending_behavior: EndingBehavior = "natural_payoff"
    keywords: list[str] = Field(default_factory=list)


CONTENT_PROFILES: dict[str, ContentProfileSpec] = {
    "podcast": ContentProfileSpec(
        id="podcast",
        name="Podcast",
        description="Conversational multi-mic clarity with subtle emphasis zooms & speaker lower-thirds.",
        edit_style="clean",
        caption_preset="podcast",
        caption_animation="karaoke",
        color_look="cinematic",
        preferred_transitions=["tx_cross_dissolve", "tx_blur_dissolve"],
        zoom_behavior="subtle",
        max_effects_per_minute=3.0,
        use_sfx=False,
        use_progress_bar=True,
        use_lower_thirds=True,
        use_stat_counters=True,
        tighten_pauses=True,
        ending_behavior="natural_payoff",
        keywords=["podcast", "episode", "guest", "host", "audience", "mic", "listen"],
    ),
    "interview": ContentProfileSpec(
        id="interview",
        name="Interview",
        description="Clean Q&A pacing preserving natural emotional pauses and eye contact.",
        edit_style="clean",
        caption_preset="clean_white",
        caption_animation="pop",
        color_look="kodak_film",
        preferred_transitions=["tx_cross_dissolve", "tx_cut"],
        zoom_behavior="subtle",
        max_effects_per_minute=2.5,
        use_sfx=False,
        use_progress_bar=True,
        use_lower_thirds=True,
        ending_behavior="natural_payoff",
        keywords=["interview", "question", "asked", "tell me", "perspective", "career"],
    ),
    "talking_head": ContentProfileSpec(
        id="talking_head",
        name="Talking Head",
        description="Creator-centric retention pacing with punch-in hooks, stat pops & tight pauses.",
        edit_style="punchy",
        caption_preset="hormozi_pill",
        caption_animation="pop",
        color_look="vibrant",
        preferred_transitions=["tx_zoom_punch", "tx_push_left"],
        zoom_behavior="punchy",
        max_effects_per_minute=4.5,
        use_sfx=True,
        use_progress_bar=True,
        use_stat_counters=True,
        tighten_pauses=True,
        ending_behavior="cta_card",
        keywords=["here is why", "three things", "mistake", "tip", "advice", "creator", "you need"],
    ),
    "educational": ContentProfileSpec(
        id="educational",
        name="Educational / Explainer",
        description="High-clarity typography, stat counters, step callouts, and structured pacing.",
        edit_style="punchy",
        caption_preset="creator_mint",
        caption_animation="slide_up",
        color_look="high_contrast",
        preferred_transitions=["tx_slide_left", "tx_mask_wipe"],
        zoom_behavior="subtle",
        max_effects_per_minute=4.0,
        use_sfx=True,
        use_progress_bar=True,
        use_lower_thirds=True,
        use_stat_counters=True,
        tighten_pauses=True,
        ending_behavior="loop_bridge",
        keywords=["learn", "study", "science", "percent", "formula", "step", "explain", "how to", "because"],
    ),
    "motivational": ContentProfileSpec(
        id="motivational",
        name="Motivational Speech",
        description="Cinematic push-ins, warm grading, beat-aligned swells & strong payoff endings.",
        edit_style="cinematic",
        caption_preset="bold_hook",
        caption_animation="fade",
        color_look="golden_hour",
        preferred_transitions=["tx_light_leak", "tx_dip_black"],
        zoom_behavior="subtle",
        max_effects_per_minute=3.0,
        use_sfx=True,
        use_progress_bar=False,
        beat_sync=True,
        ending_behavior="natural_payoff",
        keywords=["mindset", "discipline", "success", "fail", "dream", "focus", "grind", "believe"],
    ),
    "gaming": ContentProfileSpec(
        id="gaming",
        name="Gaming Clips",
        description="High-tempo reactions, snappy zoom punches, glitch accents & beat impact shakes.",
        edit_style="chaotic",
        caption_preset="beast_slam",
        caption_animation="bounce",
        color_look="neon_punch",
        preferred_transitions=["tx_whip_pan", "tx_glitch_tx", "tx_zoom_punch"],
        zoom_behavior="aggressive",
        max_effects_per_minute=6.5,
        use_sfx=True,
        beat_sync=True,
        tighten_pauses=True,
        ending_behavior="cta_card",
        keywords=["clutch", "nerf", "buff", "respawn", "boss", "ranked", "fps", "gg", "insane play"],
    ),
    "comedy": ContentProfileSpec(
        id="comedy",
        name="Comedy & Skit",
        description="Comedic timing preservation with deadpan freeze holds and reactive zoom punches.",
        edit_style="punchy",
        caption_preset="tiktok_pop",
        caption_animation="bounce",
        color_look="vibrant",
        preferred_transitions=["tx_cut", "tx_zoom_punch"],
        zoom_behavior="punchy",
        max_effects_per_minute=4.5,
        use_sfx=True,
        use_progress_bar=False,
        ending_behavior="natural_payoff",
        keywords=["joke", "funny", "bro", "laugh", "literally", "imagine", "wait what"],
    ),
    "reaction": ContentProfileSpec(
        id="reaction",
        name="Reaction Clips",
        description="Responsive zooms, freeze highlights, and energetic pop captions synced to reactions.",
        edit_style="punchy",
        caption_preset="hormozi",
        caption_animation="pop",
        color_look="vibrant",
        preferred_transitions=["tx_zoom_punch", "tx_whip_zoom"],
        zoom_behavior="punchy",
        max_effects_per_minute=5.0,
        use_sfx=True,
        use_progress_bar=False,
        ending_behavior="natural_payoff",
        keywords=["react", "watch this", "no way", "oh my", "crazy", "look at"],
    ),
    "storytelling": ContentProfileSpec(
        id="storytelling",
        name="Storytelling",
        description="Narrative-first slow pushes, soft film dissolve, and restraint on flashy SFX.",
        edit_style="cinematic",
        caption_preset="serif_editorial",
        caption_animation="fade",
        color_look="warm_sunset",
        preferred_transitions=["tx_film_dissolve", "tx_light_leak"],
        zoom_behavior="subtle",
        max_effects_per_minute=2.5,
        use_sfx=False,
        use_progress_bar=False,
        ending_behavior="natural_payoff",
        keywords=["story", "remember when", "day", "happened", "years ago", "suddenly", "walked"],
    ),
    "news": ContentProfileSpec(
        id="news",
        name="News & Commentary",
        description="Credible broadcast styling with lower-thirds, stat tags & clean factual cuts.",
        edit_style="clean",
        caption_preset="glass_box",
        caption_animation="slide_up",
        color_look="high_contrast",
        preferred_transitions=["tx_slide_left", "tx_cut"],
        zoom_behavior="none",
        max_effects_per_minute=2.0,
        use_sfx=False,
        use_progress_bar=True,
        use_lower_thirds=True,
        use_stat_counters=True,
        tighten_pauses=True,
        ending_behavior="natural_payoff",
        keywords=["breaking", "report", "announced", "government", "market", "billion", "official"],
    ),
    "documentary": ContentProfileSpec(
        id="documentary",
        name="Documentary",
        description="Filmic pacing with slow push-ins, vignette focus, minimal distraction & clean fades.",
        edit_style="cinematic",
        caption_preset="minimal",
        caption_animation="blur_reveal",
        color_look="moody_dark",
        preferred_transitions=["tx_dip_black", "tx_film_dissolve"],
        zoom_behavior="subtle",
        max_effects_per_minute=2.0,
        use_sfx=False,
        use_progress_bar=False,
        use_lower_thirds=True,
        use_stat_counters=True,
        ending_behavior="natural_payoff",
        keywords=["history", "century", "investigate", "evidence", "mystery", "archive", "inside"],
    ),
    "sports": ContentProfileSpec(
        id="sports",
        name="Sports Highlights",
        description="Dynamic speed ramps, beat-synced zoom surges, flash hits & high-contrast pop.",
        edit_style="chaotic",
        caption_preset="fire_gradient",
        caption_animation="bounce",
        color_look="high_contrast",
        preferred_transitions=["tx_whip_zoom", "tx_flash_tx"],
        zoom_behavior="aggressive",
        max_effects_per_minute=5.5,
        use_sfx=True,
        beat_sync=True,
        ending_behavior="natural_payoff",
        keywords=["goal", "score", "championship", "record", "match", "athlete", "knockout", "win"],
    ),
    "product_demo": ContentProfileSpec(
        id="product_demo",
        name="Product Demo",
        description="Clean studio contrast, feature callouts, smooth focus blur & crisp CTA endings.",
        edit_style="clean",
        caption_preset="neon_lime",
        caption_animation="pop",
        color_look="vibrant",
        preferred_transitions=["tx_push_left", "tx_mask_wipe"],
        zoom_behavior="subtle",
        max_effects_per_minute=3.5,
        use_sfx=True,
        use_progress_bar=True,
        use_lower_thirds=True,
        tighten_pauses=True,
        ending_behavior="cta_card",
        keywords=["product", "feature", "app", "workflow", "battery", "camera", "price", "launch"],
    ),
    "anime_edit": ContentProfileSpec(
        id="anime_edit",
        name="Anime / AMV Edit",
        description="Beat-driven whip pans, RGB impact flashes, speed ramps & rhythmic transitions.",
        edit_style="chaotic",
        caption_preset="neon_cyber",
        caption_animation="glitch_reveal",
        color_look="cool_cyber",
        preferred_transitions=["tx_whip_pan", "tx_flash_tx", "tx_rgb_split_tx"],
        zoom_behavior="aggressive",
        max_effects_per_minute=7.0,
        use_sfx=True,
        beat_sync=True,
        ending_behavior="loop_bridge",
        keywords=["anime", "episode", "arc", "battle", "manga", "power"],
    ),
    "music_clip": ContentProfileSpec(
        id="music_clip",
        name="Music / Beat Clip",
        description="BPM-locked visual pulses, waveform visualizer, teal-orange or cyber look & smooth dissolves.",
        edit_style="cinematic",
        caption_preset="retro_arcade",
        caption_animation="pulse",
        color_look="teal_orange",
        preferred_transitions=["tx_cross_dissolve", "tx_flash_tx", "tx_light_leak"],
        zoom_behavior="punchy",
        max_effects_per_minute=5.0,
        use_sfx=False,
        use_progress_bar=False,
        beat_sync=True,
        ending_behavior="loop_bridge",
        keywords=["song", "beat", "album", "chorus", "lyrics", "concert", "drop", "melody"],
    ),
}


def get_profile(profile_id: str | None) -> ContentProfileSpec:
    """Return a :class:`ContentProfileSpec`, falling back to ``talking_head``."""
    key = (profile_id or "talking_head").strip().lower()
    return CONTENT_PROFILES.get(key, CONTENT_PROFILES["talking_head"])


def list_profiles() -> list[ContentProfileSpec]:
    """Return all 15 built-in content-aware editing profiles."""
    return list(CONTENT_PROFILES.values())


def detect_content_profile(
    transcript_text: str,
    *,
    duration: float = 30.0,
    speaker_count: int = 1,
    cut_rate_per_min: float = 0.0,
    bpm: float = 120.0,
    silence_ratio: float = 0.15,
) -> tuple[ContentProfileSpec, str]:
    """Classify the best-fit editing profile locally from speech, audio & visual signals."""
    low = (transcript_text or "").lower()
    words = re.findall(r"[a-z0-9']+", low)
    scores: dict[str, float] = {pid: 0.0 for pid in CONTENT_PROFILES}

    for pid, spec in CONTENT_PROFILES.items():
        for kw in spec.keywords:
            if kw in low:
                scores[pid] += 2.2

    # Signal heuristics
    if speaker_count >= 2:
        scores["podcast"] += 2.6
        scores["interview"] += 2.4
    if cut_rate_per_min >= 18.0:
        scores["gaming"] += 2.2
        scores["anime_edit"] += 1.6
        scores["sports"] += 1.5
    elif cut_rate_per_min <= 4.0 and speaker_count == 1:
        scores["talking_head"] += 1.8
        scores["storytelling"] += 1.0

    # Sparse words + steady beats + high audio energy -> music_clip
    wps = len(words) / max(1.0, float(duration))
    if wps < 1.1 and bpm >= 85.0:
        scores["music_clip"] += 3.2

    # High numbers / currency -> educational or news
    num_hits = len(re.findall(r"(\$?\d+[%kmbt]?)", low))
    if num_hits >= 2:
        scores["educational"] += 1.8
        scores["news"] += 1.2

    if silence_ratio > 0.30 and wps < 2.2:
        scores["documentary"] += 1.4
        scores["storytelling"] += 1.2

    best_id = max(scores, key=lambda k: scores[k])
    if scores[best_id] <= 0.5:
        best_id = "podcast" if speaker_count >= 2 else "talking_head"
    spec = CONTENT_PROFILES[best_id]
    reason = (
        f"Selected '{spec.name}' profile ({speaker_count} speaker{'s' if speaker_count != 1 else ''}, "
        f"{wps:.1f} words/s, {cut_rate_per_min:.0f} cuts/min)"
    )
    return spec, reason


__all__ = [
    "CONTENT_PROFILES",
    "ContentProfileSpec",
    "EndingBehavior",
    "ZoomBehavior",
    "detect_content_profile",
    "get_profile",
    "list_profiles",
]
