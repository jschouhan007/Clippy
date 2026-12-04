"""Autonomous AI Effect Decision Engine & Unified Timeline Representation.

Replaces raw hash-only effect selection with deterministic multi-signal planning
across speech timestamps, semantic emphasis, acoustic beats/energy, scene cuts,
speaker counts, and ContentProfile rules—explicitly exercising restraint when
no effect is the better editorial choice.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from viralcut.fx.audio_analysis import AudioAnalysisResult
from viralcut.fx.keyframes import KeyframeTrack, keyframe_preset_track
from viralcut.fx.profiles import ContentProfileSpec, detect_content_profile, get_profile
from viralcut.fx.registry import (
    check_effect_compatibility,
    get_effect,
    validate_effect_params,
)

__all__ = [
    "ClipTimelinePlan",
    "TimelineEffectEvent",
    "ai_direct_clip",
]

_SOLEMN_WORDS = frozenset({
    "died", "death", "grief", "cancer", "loss", "funeral", "depression",
    "tragic", "heartbreak", "tears", "sorry", "trauma", "pain", "cry",
})
_SURPRISE_WORDS = frozenset({
    "secret", "shocking", "never", "stop", "truth", "insane", "crazy",
    "wait", "mistake", "warning", "unreal", "nobody", "exposed", "always",
})
_COMEDY_WORDS = frozenset({
    "haha", "lol", "bro", "literally", "imagine", "funny", "joke", "bruh",
})
_STAT_RE = re.compile(r"(\$\d[\d,.]*[kmbKMB]?|\d+(?:\.\d+)?%|\b\d{2,}\s*(?:million|billion|thousand|times|days|years|percent)\b)")


class TimelineEffectEvent(BaseModel):
    """Unified timeline effect entry shared by AI, Manual UI, Preview & Export."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(..., min_length=1, max_length=64)
    effect_id: str = Field(..., min_length=1, max_length=64)
    category: str = ""
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)
    intensity: float = Field(default=0.65, ge=0.05, le=1.0)
    direction: str = "left"
    params: dict[str, Any] = Field(default_factory=dict)
    keyframes: list[KeyframeTrack] = Field(default_factory=list)
    source: Literal["ai", "manual"] = "ai"
    reason: str = ""
    requires_confirmation: bool = False
    confirmed: bool = True
    enabled: bool = True


class ClipTimelinePlan(BaseModel):
    """Complete persisted per-clip effect, keyframe, profile & transition timeline."""

    model_config = ConfigDict(extra="forbid")

    clip_id: str
    profile_id: str = "talking_head"
    auto_detected_profile: str = "talking_head"
    profile_reason: str = ""
    color_look: str = "none"
    transition_in: str = "cut"
    transition_out: str = "cut"
    transition_between_cuts: str = "cut"
    beat_markers: list[float] = Field(default_factory=list)
    bpm: float = 120.0
    events: list[TimelineEffectEvent] = Field(default_factory=list)
    keyframe_tracks: list[KeyframeTrack] = Field(default_factory=list)
    rejected_notes: list[str] = Field(default_factory=list)
    version: int = 1


def ai_direct_clip(
    *,
    clip_id: str,
    clip_start: float,
    clip_end: float,
    words: list[Any],
    transcript_text: str = "",
    audio_analysis: AudioAnalysisResult | None = None,
    scene_cuts: list[float] | None = None,
    speaker_count: int = 1,
    profile_override: str | None = None,
    llm_hints: Any | None = None,
) -> ClipTimelinePlan:
    """Autonomously compose contextual, restrained effects for a single clip."""
    duration = max(0.5, float(clip_end) - float(clip_start))
    local_words = []
    for w in words:
        if isinstance(w, dict):
            ws = float(w.get("start", 0.0) or 0.0)
            we = float(w.get("end", ws + 0.2) or (ws + 0.2))
            wtext = str(w.get("text", "") or "").strip()
        else:
            ws = float(getattr(w, "start", 0.0))
            we = float(getattr(w, "end", ws + 0.2))
            wtext = str(getattr(w, "text", "")).strip()
        if we <= clip_start or ws >= clip_end:
            continue
        local_words.append((
            wtext,
            max(0.0, ws - clip_start),
            min(duration, we - clip_start),
        ))

    cut_list = [
        round(c - clip_start, 3)
        for c in (scene_cuts or ())
        if clip_start + 0.35 < c < clip_end - 0.35
    ]
    cut_rate = (len(cut_list) / max(1.0, duration)) * 60.0
    bpm = audio_analysis.bpm if audio_analysis else 120.0
    silence_ratio = audio_analysis.silence_ratio if audio_analysis else 0.15

    detected_spec, det_reason = detect_content_profile(
        transcript_text,
        duration=duration,
        speaker_count=speaker_count,
        cut_rate_per_min=cut_rate,
        bpm=bpm,
        silence_ratio=silence_ratio,
    )
    if profile_override and profile_override != "auto":
        profile: ContentProfileSpec = get_profile(profile_override)
        profile_reason = f"Manual profile '{profile.name}' (Auto-detected: {detected_spec.name})"
    else:
        profile = detected_spec
        profile_reason = det_reason

    events: list[TimelineEffectEvent] = []
    keyframe_tracks: list[KeyframeTrack] = []
    rejected_notes: list[str] = []
    active_ids: list[str] = []

    def _try_add(
        *,
        ev_id: str,
        effect_id: str,
        start: float,
        end: float,
        intensity: float,
        reason: str,
        params: dict[str, Any] | None = None,
        keyframes: list[KeyframeTrack] | None = None,
    ) -> bool:
        defn = get_effect(effect_id)
        if defn is None:
            return False
        compat, bad_why = check_effect_compatibility(effect_id, active_ids, profile.id)
        if not compat:
            rejected_notes.append(bad_why or f"Skipped {defn.name}")
            return False
        same_count = sum(1 for e in events if e.effect_id == effect_id)
        if same_count >= defn.ai_rules.max_per_clip:
            return False
        # Global density budget check (ensure short punchy clips allow at least 2 complementary cues)
        budget_max = max(2, int(round(profile.max_effects_per_minute * (duration / 60.0) + 0.8)))
        if len(events) >= budget_max:
            rejected_notes.append(f"Skipped '{defn.name}' to keep pacing uncluttered (density cap {budget_max}).")
            return False

        needs_confirm = bool(defn.ai_rules.requires_confirmation)
        clamped_int = max(defn.ai_rules.min_intensity, min(defn.ai_rules.max_intensity, intensity))
        clean_params = validate_effect_params(effect_id, {**(params or {}), "intensity": clamped_int})
        s_t = round(max(0.0, min(duration - 0.15, start)), 3)
        e_t = round(min(duration, max(s_t + defn.min_duration, end)), 3)
        events.append(
            TimelineEffectEvent(
                id=ev_id,
                effect_id=effect_id,
                category=defn.category,
                start=s_t,
                end=e_t,
                intensity=round(clamped_int, 2),
                params=clean_params,
                keyframes=keyframes or [],
                source="ai",
                reason=reason,
                requires_confirmation=needs_confirm,
                confirmed=not needs_confirm,
                enabled=not needs_confirm,
            )
        )
        active_ids.append(effect_id)
        return True

    # Detect solemn/emotional restraint BEFORE placing flashy effects
    low_text = (transcript_text or "").lower()
    words_lower = [w.strip(".,!?;:\"'").lower() for w, _, _ in local_words]
    is_solemn = any(w in _SOLEMN_WORDS for w in words_lower)
    wps = len(local_words) / max(1.0, duration)

    if is_solemn:
        rejected_notes.append(
            "Emotional / serious tone detected — omitted flash, shake, speed warps, and meme badges to preserve meaning."
        )
        # At most a gentle slow push-in on emotional moments, and calm fade transition
        if duration >= 4.0 and profile.zoom_behavior != "none":
            kf = keyframe_preset_track("slow_push_in", start=0.5, end=min(duration - 0.5, 5.5), intensity=0.4)
            keyframe_tracks.append(kf)
            _try_add(
                ev_id=f"ai_emo_push_{clip_id[:6]}",
                effect_id="cam_push_in",
                start=0.5,
                end=min(duration - 0.5, 5.5),
                intensity=0.38,
                reason="Emotional delivery -> gentle slow push-in (no jarring cuts)",
                keyframes=[kf],
            )
        return ClipTimelinePlan(
            clip_id=clip_id,
            profile_id=profile.id,
            auto_detected_profile=detected_spec.id,
            profile_reason=profile_reason,
            color_look=profile.color_look,
            transition_in="fade",
            transition_out="fade",
            transition_between_cuts="cross_dissolve",
            beat_markers=audio_analysis.beats if audio_analysis else [],
            bpm=bpm,
            events=events,
            keyframe_tracks=keyframe_tracks,
            rejected_notes=rejected_notes,
        )

    # 1. Opening Hook emphasis (only if strong hook word or energy spike near start)
    opening_words = words_lower[:12]
    has_hook_trigger = (
        any(w in _SURPRISE_WORDS for w in opening_words)
        or "?" in (local_words[min(len(local_words) - 1, 10)][0] if local_words else "")
        or any(t <= 2.5 for t in (audio_analysis.energy_peaks if audio_analysis else ()))
    )
    if has_hook_trigger and profile.zoom_behavior != "none" and duration >= 3.0:
        zoom_id = "soc_punch_zoom" if profile.zoom_behavior in ("punchy", "aggressive") else "cam_smart_zoom"
        kf = keyframe_preset_track("smooth_punch_in", start=0.2, end=min(duration - 0.3, 2.6), intensity=0.55 if profile.zoom_behavior == "subtle" else 0.72)
        keyframe_tracks.append(kf)
        _try_add(
            ev_id="ai_hook_zoom",
            effect_id=zoom_id,
            start=0.2,
            end=min(duration - 0.3, 2.6),
            intensity=0.55 if profile.zoom_behavior == "subtle" else 0.72,
            reason="Strong opening hook detected in first 12 words -> eased punch-in emphasis",
            keyframes=[kf],
        )

    # 2. Statistic / numerical claim callouts
    if profile.use_stat_counters:
        for match in _STAT_RE.finditer(transcript_text or ""):
            stat_val = match.group(1).upper()[:24]
            # Locate timestamp near matching word
            stat_t = duration * 0.45
            token_clean = re.sub(r"[^\w$%]", "", stat_val.lower())
            for w_txt, ws, _we in local_words:
                if token_clean and token_clean in re.sub(r"[^\w$%]", "", w_txt.lower()):
                    stat_t = ws
                    break
            _try_add(
                ev_id=f"ai_stat_{len(events)}",
                effect_id="gfx_stat_counter",
                start=max(0.4, stat_t - 0.1),
                end=min(duration - 0.2, stat_t + 2.4),
                intensity=0.65,
                reason=f"Key metric '{stat_val}' spoken -> clean stat highlight graphic",
                params={"text": stat_val, "color": "#C1FB79"},
            )
            break  # Max 1 stat graphic per clip automatically

    # 3. Comedy / Surprise moment freeze emphasis
    if profile.id in ("comedy", "reaction", "gaming", "talking_head") and duration >= 6.0:
        for idx_w, (w_txt, ws, _we) in enumerate(local_words):
            clean_w = w_txt.strip(".,!?;:\"'").lower()
            if (clean_w in _COMEDY_WORDS or "!" in w_txt) and 2.5 < ws < duration - 2.0:
                _try_add(
                    ev_id=f"ai_freeze_{idx_w}",
                    effect_id="speed_freeze",
                    start=ws,
                    end=min(duration - 0.5, ws + 0.4),
                    intensity=0.55,
                    reason=f"Comedic/reaction beat on '{w_txt}' -> brief freeze-frame emphasis",
                )
                break

    # 4. Beat-reactive subtle zoom / shake when profile has beat_sync
    if profile.beat_sync and audio_analysis and len(audio_analysis.beats) >= 3:
        _try_add(
            ev_id="ai_beat_sync",
            effect_id="aud_beat_zoom",
            start=0.0,
            end=duration,
            intensity=0.55 if profile.edit_style != "chaotic" else 0.75,
            reason=f"Rhythmic pacing ({bpm:.0f} BPM, {len(audio_analysis.beats)} beats) -> subtle beat-synced pulse",
        )
        if profile.id == "music_clip":
            _try_add(
                ev_id="ai_wave_viz",
                effect_id="aud_waveform_bar",
                start=0.0,
                end=duration,
                intensity=0.65,
                reason="Music clip profile -> clean audio waveform visualizer",
                params={"color": "#C1FB79"},
            )

    # 5. Progress bar for retention-oriented educational / talking head / product demos
    if profile.use_progress_bar and duration >= 8.0:
        _try_add(
            ev_id="ai_progress_bar",
            effect_id="gfx_progress_bar",
            start=0.0,
            end=duration,
            intensity=0.85,
            reason=f"{profile.name} profile -> subtle retention progress bar",
            params={"color": "#C1FB79"},
        )

    # 6. CTA pill near ending if profile uses cta_card
    if profile.ending_behavior == "cta_card" and duration >= 7.0:
        _try_add(
            ev_id="ai_cta_end",
            effect_id="gfx_cta_pill",
            start=max(0.0, duration - 2.5),
            end=duration,
            intensity=0.75,
            reason="Ending CTA profile preference -> clean Follow pill near payoff",
            params={"text": "FOLLOW FOR MORE", "color": "#C1FB79"},
        )

    # 7. Optional confirmation-gated suggestion on high-energy moments (disabled by default until user confirms)
    if profile.id in ("gaming", "anime_edit", "reaction") and audio_analysis and audio_analysis.bass_heavy_times:
        bh = audio_analysis.bass_heavy_times[0]
        if 0.5 < bh < duration - 0.5:
            _try_add(
                ev_id="ai_suggest_glitch",
                effect_id="vfx_glitch",
                start=bh,
                end=min(duration, bh + 0.35),
                intensity=0.6,
                reason="High bass transient detected — suggested RGB glitch accent (confirm to enable)",
            )

    # 8. Optional LLM word-ID hints integration when caller supplies EditPlanLLM
    if llm_hints is not None and getattr(llm_hints, "emphases", None):
        word_map = {getattr(w, "id", i): w for i, w in enumerate(words)}
        for idx_h, emp in enumerate(llm_hints.emphases[:2]):
            w_ids = getattr(emp, "word_ids", ())
            resolved = [word_map[wid] for wid in w_ids if wid in word_map]
            if not resolved:
                continue
            hs = max(0.0, float(resolved[0].start) - clip_start)
            he = min(duration, max(hs + 0.9, float(resolved[-1].end) - clip_start))
            _try_add(
                ev_id=f"ai_llm_emp_{idx_h}",
                effect_id="cam_smart_zoom",
                start=hs,
                end=he,
                intensity=0.6,
                reason=f"AI semantic highlight: {getattr(emp, 'reason', '') or 'key point'}",
            )

    if not events:
        rejected_notes.append(
            f"Clean natural flow ({wps:.1f} wps) — restrained from adding distracting mid-clip effects."
        )

    # Pick profile-appropriate boundary transitions
    pref_tx = profile.preferred_transitions[0].removeprefix("tx_") if profile.preferred_transitions else "cut"
    return ClipTimelinePlan(
        clip_id=clip_id,
        profile_id=profile.id,
        auto_detected_profile=detected_spec.id,
        profile_reason=profile_reason,
        color_look=profile.color_look,
        transition_in="fade" if profile.edit_style == "cinematic" else "cut",
        transition_out="fade" if profile.ending_behavior == "natural_payoff" else "cut",
        transition_between_cuts=pref_tx,
        beat_markers=audio_analysis.beats if audio_analysis else [],
        bpm=bpm,
        events=events,
        keyframe_tracks=keyframe_tracks,
        rejected_notes=rejected_notes,
    )
