"""Retention-aware clip scoring, dead-air trimming & boundary refinement.

Evaluates hook clarity, pacing, pause ratio, audio energy alignment, scene
boundaries, and closing payoff strength without making inflated guarantees.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from viralcut.fx.audio_analysis import AudioAnalysisResult

__all__ = [
    "RetentionDiagnostics",
    "evaluate_clip_retention",
    "refine_clip_boundaries_for_retention",
]

_PAYOFF_ENDINGS = (".", "!", "?")


class RetentionDiagnostics(BaseModel):
    """Structured editorial retention diagnostics for a candidate clip."""

    model_config = ConfigDict(extra="forbid")

    hook_strength: float = Field(..., ge=0.0, le=1.0)
    pacing_score: float = Field(..., ge=0.0, le=1.0)
    payoff_strength: float = Field(..., ge=0.0, le=1.0)
    pause_ratio: float = Field(..., ge=0.0, le=1.0)
    audio_energy_score: float = Field(..., ge=0.0, le=1.0)
    loop_readiness: float = Field(..., ge=0.0, le=1.0)
    composite_retention: float = Field(..., ge=0.0, le=1.0)
    notes: list[str] = Field(default_factory=list)


def refine_clip_boundaries_for_retention(
    start: float,
    end: float,
    words: list[Any],
    *,
    max_duration: float = 180.0,
) -> tuple[float, float]:
    """Trim dead opening/trailing silence and align end cleanly to final payoff word."""
    s = max(0.0, float(start))
    e = max(s + 1.0, float(end))
    scoped = [
        w
        for w in words
        if float(getattr(w, "end", 0.0)) > s and float(getattr(w, "start", 0.0)) < e
    ]
    if not scoped:
        return s, min(e, s + max_duration)

    first_w_start = float(getattr(scoped[0], "start", s))
    # Remove dead air > 0.35s before the first spoken word
    if first_w_start - s > 0.35:
        s = max(s, first_w_start - 0.15)

    # Walk backwards from end to snap cleanly after strong sentence punctuation
    best_end = float(getattr(scoped[-1], "end", e)) + 0.20
    if len(scoped) >= 6:
        for w in reversed(scoped[-min(8, len(scoped)) :]):
            txt = str(getattr(w, "text", "")).strip()
            we = float(getattr(w, "end", e)) + 0.18
            if txt.endswith(_PAYOFF_ENDINGS) and we - s >= max(8.0, (e - s) * 0.65):
                best_end = min(e, we)
                break

    refined_end = min(e, best_end, s + max_duration)
    if refined_end <= s + 1.0:
        refined_end = min(e, s + max_duration)
    return round(s, 3), round(refined_end, 3)


def evaluate_clip_retention(
    *,
    start: float,
    end: float,
    words: list[Any],
    rule_scores: dict[str, float] | None = None,
    audio_analysis: AudioAnalysisResult | None = None,
) -> RetentionDiagnostics:
    """Compute grounded retention quality diagnostics from speech + audio signals."""
    dur = max(0.5, float(end) - float(start))
    scores = rule_scores or {}
    hook_s = float(scores.get("hook", 0.5))
    comp_s = float(scores.get("completeness", 0.5))

    scoped = [
        w
        for w in words
        if float(getattr(w, "end", 0.0)) > start and float(getattr(w, "start", 0.0)) < end
    ]
    notes: list[str] = []

    # Speech cadence & long pause penalty
    wps = len(scoped) / dur
    long_pauses = 0
    for i in range(1, len(scoped)):
        gap = float(getattr(scoped[i], "start", 0.0)) - float(getattr(scoped[i - 1], "end", 0.0))
        if gap > 0.7:
            long_pauses += 1

    cadence_fit = max(0.0, min(1.0, 1.0 - abs(wps - 2.6) / 2.6))
    pause_ratio = audio_analysis.silence_ratio if audio_analysis else min(1.0, (long_pauses * 0.9) / dur)
    pacing = max(0.0, min(1.0, cadence_fit * 0.7 + (1.0 - min(0.8, pause_ratio)) * 0.3))

    # Payoff check: strong terminal punctuation near end + late energy peak
    tail_text = " ".join(str(getattr(w, "text", "")).strip() for w in scoped[-5:])
    has_punct_ending = tail_text.rstrip().endswith(_PAYOFF_ENDINGS)
    p_rel_list = [
        (p - float(start)) if audio_analysis.duration > dur + 1.0 else p
        for p in (audio_analysis.energy_peaks if audio_analysis else [])
    ]
    late_energy = any(0.0 <= p_rel <= dur and p_rel >= dur * 0.65 for p_rel in p_rel_list)
    payoff = max(0.0, min(1.0, comp_s * 0.65 + (0.2 if has_punct_ending else 0.0) + (0.15 if late_energy else 0.0)))

    # Audio energy alignment
    if audio_analysis:
        energy_score = max(0.0, min(1.0, 0.35 + audio_analysis.dynamic_range * 0.8))
    else:
        energy_score = 0.55

    # Loop readiness: opening starts smoothly mid-thought bridge or strong hook without trailing silence
    first_delay = (float(getattr(scoped[0], "start", start)) - start) if scoped else 0.5
    loop_ready = max(0.0, min(1.0, (1.0 if first_delay < 0.3 else 0.5) * 0.5 + (0.5 if has_punct_ending else 0.25)))

    composite = round(
        0.30 * hook_s + 0.25 * pacing + 0.25 * payoff + 0.20 * energy_score,
        3,
    )

    if hook_s >= 0.7:
        notes.append("Strong opening hook in the first 3 seconds.")
    elif hook_s < 0.4:
        notes.append("Consider tightening the opening line or adding a hook title.")
    if pause_ratio > 0.28:
        notes.append("Noticeable dead air detected — silence tightening recommended.")
    if has_punct_ending:
        notes.append("Clean narrative payoff ending without cut-off speech.")
    else:
        notes.append("Ending falls mid-clause — consider nudging Out point cleanly.")

    return RetentionDiagnostics(
        hook_strength=round(hook_s, 3),
        pacing_score=round(pacing, 3),
        payoff_strength=round(payoff, 3),
        pause_ratio=round(pause_ratio, 3),
        audio_energy_score=round(energy_score, 3),
        loop_readiness=round(loop_ready, 3),
        composite_retention=composite,
        notes=notes,
    )
