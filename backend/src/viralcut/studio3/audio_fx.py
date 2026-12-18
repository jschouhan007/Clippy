"""Studio 3 Procedural Royalty-Free SFX & Mood Music Resolver (Zero-Cost Offline)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.config import Settings, get_settings
from viralcut.fx.music_gen import (
    BUILTIN_MUSIC_TRACKS,
    _write_stereo_wav,
    get_music_track_path,
    get_sfx_dir,
)

__all__ = [
    "SFX_LICENSE",
    "ensure_studio3_sfx_library",
    "get_sfx_path",
    "pick_sfx_for_emotion",
    "resolve_music_track",
]

SFX_LICENSE = "ClipCat Procedural Zero-Cost Offline Synth (CC0 / Royalty-Free)"
_SR = 48000


def ensure_studio3_sfx_library(settings: Settings | None = None) -> Path:
    """Ensure built-in whoosh, pop, boom, slash, heartbeat & riser SFX WAVs exist on disk."""
    cfg = settings or get_settings()
    sfx_dir = get_sfx_dir(cfg.resolved_cache_dir(), getattr(cfg, "fx_sfx_dir", None))

    # 1. boom.wav — deep sub drop impact
    boom_p = sfx_dir / "boom.wav"
    if not boom_p.is_file():
        dur = 0.65
        t = np.linspace(0.0, dur, int(_SR * dur), endpoint=False, dtype=np.float32)
        freq = 115.0 * np.exp(-5.2 * t) + 34.0
        phase = np.cumsum(2.0 * math.pi * freq / _SR)
        env = np.exp(-5.8 * t) * (1.0 - np.exp(-160.0 * t))
        sig = 0.78 * np.sin(phase) * env
        _write_stereo_wav(boom_p, sig, sig)

    # 2. slash.wav — sharp metallic anime blade cut
    slash_p = sfx_dir / "slash.wav"
    if not slash_p.is_file():
        dur = 0.34
        n = int(_SR * dur)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        rng = np.random.default_rng(7)
        noise = rng.normal(0.0, 1.0, n).astype(np.float32)
        sweep = np.sin(2.0 * math.pi * (2800.0 - 2100.0 * (t / dur)) * t)
        env = np.exp(-11.0 * t) * (1.0 - np.exp(-220.0 * t))
        sig = (0.45 * noise + 0.38 * sweep) * env
        _write_stereo_wav(slash_p, sig, sig * 0.94)

    # 3. heartbeat.wav — double thump tension pulse
    hb_p = sfx_dir / "heartbeat.wav"
    if not hb_p.is_file():
        dur = 0.70
        t = np.linspace(0.0, dur, int(_SR * dur), endpoint=False, dtype=np.float32)
        p1 = np.exp(-((t - 0.08) ** 2) / (2.0 * 0.022**2)) * np.sin(2.0 * math.pi * 55.0 * t)
        p2 = np.exp(-((t - 0.25) ** 2) / (2.0 * 0.025**2)) * np.sin(2.0 * math.pi * 48.0 * t) * 0.8
        sig = 0.72 * (p1 + p2)
        _write_stereo_wav(hb_p, sig, sig)

    # 4. riser.wav — tension upward sweep before twist
    riser_p = sfx_dir / "riser.wav"
    if not riser_p.is_file():
        dur = 0.95
        t = np.linspace(0.0, dur, int(_SR * dur), endpoint=False, dtype=np.float32)
        freq = 140.0 + 780.0 * (t / dur) ** 2.2
        phase = np.cumsum(2.0 * math.pi * freq / _SR)
        env = (t / dur) ** 1.4 * np.exp(-0.5 * np.maximum(0.0, t - 0.85) * 30.0)
        sig = 0.42 * np.sin(phase) * env
        _write_stereo_wav(riser_p, sig, sig)

    return sfx_dir


def get_sfx_path(name: str, settings: Settings | None = None) -> Path | None:
    sfx_dir = ensure_studio3_sfx_library(settings)
    clean = (name or "whoosh").strip().lower()
    cand = sfx_dir / f"{clean}.wav"
    if cand.is_file():
        return cand
    fallback = sfx_dir / "whoosh.wav"
    return fallback if fallback.is_file() else None


def pick_sfx_for_emotion(emotion: str, role: str) -> str:
    em = (emotion or "").strip().lower()
    rl = (role or "").strip().lower()
    if rl == "hook":
        return "boom"
    if rl == "twist":
        return "riser"
    if em in {"anger", "action", "rage"}:
        return "slash"
    if em in {"hype", "shock", "awe"}:
        return "boom"
    if em in {"mystery", "emotional", "sadness", "fear"}:
        return "heartbeat"
    if em == "comedy":
        return "pop"
    return "whoosh"


def resolve_music_track(
    track_id: str,
    custom_path: str | None = None,
    *,
    settings: Settings | None = None,
) -> tuple[Path | None, int, str]:
    """Return ``(wav_path, bpm, license_source)`` for the requested mood track or custom file."""
    cfg = settings or get_settings()
    clean = (track_id or "").strip().lower()
    if clean in {"none", "off", ""}:
        return None, 110, ""
    if clean == "custom" and custom_path and Path(custom_path).is_file():
        return Path(custom_path), 115, "User-Supplied Audio"

    # Map mood aliases cleanly to bundled tracks
    aliases = {
        "auto_by_mood": "hype_beat",
        "action": "hype_beat",
        "revenge": "cinematic_pad",
        "dark": "cinematic_pad",
        "sad": "lofi_chill",
        "calm": "lofi_chill",
        "clean": "ambient_tech",
    }
    resolved_id = aliases.get(clean, clean)
    if resolved_id not in BUILTIN_MUSIC_TRACKS:
        resolved_id = "hype_beat"
    info = BUILTIN_MUSIC_TRACKS[resolved_id]
    p = get_music_track_path(cfg.resolved_cache_dir(), resolved_id)
    return p, info.bpm, SFX_LICENSE
