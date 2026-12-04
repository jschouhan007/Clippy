"""Zero-cost local royalty-free music bed & SFX procedural audio generator.

Synthesizes clean, pleasant, seamless WAV music loops and transition SFX locally
using Python's built-in ``wave`` module and ``numpy``. This ensures background
music (with automatic sidechain speech ducking) and SFX cues work completely
offline with zero licensing cost and no external network downloads.
"""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.logging import get_logger

__all__ = [
    "BUILTIN_MUSIC_TRACKS",
    "BUILTIN_SFX_NAMES",
    "MusicTrackInfo",
    "ensure_audio_library",
    "get_music_track_path",
    "get_sfx_dir",
    "list_music_tracks",
]

_logger = get_logger("fx.music_gen")

_SAMPLE_RATE = 48000


@dataclass(frozen=True)
class MusicTrackInfo:
    """Metadata for a bundled procedural royalty-free music bed."""

    id: str
    name: str
    mood: str
    bpm: int
    duration_seconds: float
    description: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "mood": self.mood,
            "bpm": self.bpm,
            "duration_seconds": self.duration_seconds,
            "description": self.description,
        }


BUILTIN_MUSIC_TRACKS: dict[str, MusicTrackInfo] = {
    "lofi_chill": MusicTrackInfo(
        id="lofi_chill",
        name="Lo-Fi Chill Bed",
        mood="warm / calm",
        bpm=78,
        duration_seconds=16.0,
        description="Warm Rhodes-like chord progression with subtle soft pulse for podcasts & explainers.",
    ),
    "hype_beat": MusicTrackInfo(
        id="hype_beat",
        name="Hype Energy",
        mood="energetic / upbeat",
        bpm=120,
        duration_seconds=16.0,
        description="Driving bass pulse and crisp rhythmic ticks for high-retention hooks.",
    ),
    "cinematic_pad": MusicTrackInfo(
        id="cinematic_pad",
        name="Cinematic Suspense",
        mood="dramatic / storytelling",
        bpm=90,
        duration_seconds=16.0,
        description="Deep minor string/synth swell with subtle sub-bass tension.",
    ),
    "ambient_tech": MusicTrackInfo(
        id="ambient_tech",
        name="Ambient Tech",
        mood="clean / modern",
        bpm=105,
        duration_seconds=16.0,
        description="Clean arpeggiated harmonic plucks ideal for tutorials and coding videos.",
    ),
}

BUILTIN_SFX_NAMES: tuple[str, ...] = ("whoosh", "impact", "pop", "transition")


def _write_stereo_wav(path: Path, left: np.ndarray, right: np.ndarray, sample_rate: int = _SAMPLE_RATE) -> Path:
    """Write normalized float [-1, 1] stereo numpy arrays as 16-bit PCM WAV atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(max(np.max(np.abs(left)), np.max(np.abs(right)), 1e-6))
    if peak > 0.92:
        scale = 0.90 / peak
        left = left * scale
        right = right * scale

    interleaved = np.empty((left.size * 2,), dtype=np.int16)
    interleaved[0::2] = np.clip(left * 32767.0, -32768, 32767).astype(np.int16)
    interleaved[1::2] = np.clip(right * 32767.0, -32768, 32767).astype(np.int16)

    import os
    import tempfile

    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.stem}_", suffix=".wav.tmp"
    )
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with wave.open(str(tmp), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(interleaved.tobytes())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def _soft_envelope(n: int, attack_s: float = 0.02, release_s: float = 0.15, sr: int = _SAMPLE_RATE) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    att = min(n // 2, int(attack_s * sr))
    rel = min(n // 2, int(release_s * sr))
    if att > 0:
        env[:att] = np.linspace(0.0, 1.0, att, dtype=np.float32)
    if rel > 0:
        env[-rel:] = np.linspace(1.0, 0.0, rel, dtype=np.float32)
    return env


def _synth_music_track(track_id: str, dest: Path) -> Path:
    """Deterministically generate a 16-second loopable music bed WAV."""
    dur = 16.0
    sr = _SAMPLE_RATE
    n = int(dur * sr)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)

    if track_id == "lofi_chill":
        # 4 chords x 4 seconds (Dm9 -> G13 -> Cmaj9 -> A7alt-ish warm voicings)
        chords = [
            [146.83, 220.00, 261.63, 329.63],
            [196.00, 246.94, 293.66, 349.23],
            [130.81, 196.00, 246.94, 293.66],
            [110.00, 164.81, 220.00, 261.63],
        ]
        left = np.zeros(n, dtype=np.float32)
        right = np.zeros(n, dtype=np.float32)
        seg_len = n // 4
        for idx, freqs in enumerate(chords):
            s0 = idx * seg_len
            s1 = (idx + 1) * seg_len if idx < 3 else n
            tt = t[s0:s1] - t[s0]
            env = _soft_envelope(s1 - s0, 0.25, 0.35, sr)
            sig = np.zeros(s1 - s0, dtype=np.float32)
            for k, f in enumerate(freqs):
                # Warm fundamental + subtle 2nd harmonic
                sig += 0.22 * np.sin(2.0 * math.pi * f * tt) + 0.05 * np.sin(4.0 * math.pi * f * tt)
                if k % 2 == 0:
                    left[s0:s1] += sig * env * 0.65
                    right[s0:s1] += sig * env * 0.55
                else:
                    left[s0:s1] += sig * env * 0.55
                    right[s0:s1] += sig * env * 0.65
        # Soft low-beat pulse at 78 BPM
        beat_period = 60.0 / 78.0
        beat_phase = np.mod(t, beat_period)
        kick = 0.25 * np.sin(2.0 * math.pi * (55.0 + 40.0 * np.exp(-beat_phase * 25.0)) * beat_phase) * np.exp(-beat_phase * 10.0)
        left += kick
        right += kick

    elif track_id == "hype_beat":
        # Energetic 120 BPM punchy bassline + crisp hi-hat ticks
        beat_len = sr // 2  # 120 BPM = 0.5s per beat
        bass_notes = [55.0, 55.0, 65.41, 73.42, 55.0, 55.0, 82.41, 73.42]
        left = np.zeros(n, dtype=np.float32)
        right = np.zeros(n, dtype=np.float32)
        rng = np.random.default_rng(42)
        noise = rng.normal(0.0, 1.0, n).astype(np.float32)

        phase_beat = np.mod(t, 0.5)
        phase_eighth = np.mod(t, 0.25)
        kick_env = np.exp(-phase_beat * 14.0)
        kick_freq = 48.0 + 75.0 * np.exp(-phase_beat * 32.0)
        kick = 0.42 * np.sin(2.0 * math.pi * kick_freq * phase_beat) * kick_env

        hat = 0.07 * noise * np.exp(-phase_eighth * 45.0)
        # Alternating bass notes per 2 beats
        note_idx = (t // 1.0).astype(int) % len(bass_notes)
        bass_f = np.array([bass_notes[i] for i in note_idx], dtype=np.float32)
        bass = 0.28 * np.tanh(1.6 * np.sin(2.0 * math.pi * bass_f * t)) * (0.4 + 0.6 * np.exp(-phase_eighth * 6.0))

        # Slight stereo shimmer on hat & octave synth
        synth = 0.14 * np.sin(2.0 * math.pi * bass_f * 4.0 * t + 0.3 * np.sin(2.0 * math.pi * 2.0 * t))
        left = kick + bass + hat * 0.9 + synth * 0.7
        right = kick + bass + hat * 1.1 + synth * 1.0

    elif track_id == "cinematic_pad":
        # Rich minor swell (Am -> F -> C -> G)
        roots = [110.0, 87.31, 130.81, 98.0]
        left = np.zeros(n, dtype=np.float32)
        right = np.zeros(n, dtype=np.float32)
        seg_len = n // 4
        for idx, root in enumerate(roots):
            s0 = idx * seg_len
            s1 = (idx + 1) * seg_len if idx < 3 else n
            tt = t[s0:s1] - t[s0]
            env = _soft_envelope(s1 - s0, 0.8, 0.8, sr)
            lfo = 1.0 + 0.08 * np.sin(2.0 * math.pi * 0.5 * tt)
            pad_l = (
                0.28 * np.sin(2.0 * math.pi * root * tt)
                + 0.20 * np.sin(2.0 * math.pi * root * 1.5 * tt)
                + 0.14 * np.sin(2.0 * math.pi * root * 2.38 * tt)
            ) * env * lfo
            pad_r = (
                0.28 * np.sin(2.0 * math.pi * root * 1.002 * tt)
                + 0.20 * np.sin(2.0 * math.pi * root * 1.498 * tt)
                + 0.14 * np.sin(2.0 * math.pi * root * 2.385 * tt)
            ) * env * lfo
            left[s0:s1] = pad_l
            right[s0:s1] = pad_r

    else:  # ambient_tech
        # Clean pentatonic plucks at 105 BPM (16th/8th steps)
        scale = [261.63, 293.66, 329.63, 392.00, 440.00, 523.25, 392.00, 329.63]
        step_dur = 60.0 / 105.0 / 2.0  # 8th note (~0.2857s)
        left = np.zeros(n, dtype=np.float32)
        right = np.zeros(n, dtype=np.float32)
        step_idx = np.floor(t / step_dur).astype(int)
        local_t = t - step_idx * step_dur
        freqs = np.array([scale[i % len(scale)] for i in step_idx], dtype=np.float32)
        pluck_env = np.exp(-local_t * 11.0)
        pluck = (0.28 * np.sin(2.0 * math.pi * freqs * local_t) + 0.10 * np.sin(4.0 * math.pi * freqs * local_t)) * pluck_env
        sub = 0.18 * np.sin(2.0 * math.pi * 65.41 * t)
        pan = 0.5 + 0.3 * np.sin(2.0 * math.pi * 0.25 * t)
        left = sub + pluck * (1.0 - pan * 0.5)
        right = sub + pluck * (0.5 + pan * 0.5)

    # Smooth crossfade loop boundary (100ms) for clickless FFmpeg -stream_loop
    fade_n = min(n // 8, int(0.10 * sr))
    fade = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
    left[:fade_n] *= fade
    right[:fade_n] *= fade
    left[-fade_n:] *= (1.0 - fade)
    right[-fade_n:] *= (1.0 - fade)

    return _write_stereo_wav(dest, left, right, sr)


def _synth_sfx(sfx_name: str, dest: Path) -> Path:
    """Synthesize clean transition SFX (whoosh, impact, pop, transition)."""
    sr = _SAMPLE_RATE
    rng = np.random.default_rng(101)
    if sfx_name == "impact":
        dur = 0.65
        n = int(dur * sr)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        freq = 110.0 * np.exp(-t * 6.5) + 32.0
        sig = 0.7 * np.sin(2.0 * math.pi * freq * t) * np.exp(-t * 5.5)
        punch = 0.25 * rng.normal(0.0, 1.0, n).astype(np.float32) * np.exp(-t * 28.0)
        mono = (sig + punch) * _soft_envelope(n, 0.004, 0.1, sr)
    elif sfx_name == "pop":
        dur = 0.16
        n = int(dur * sr)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        freq = 320.0 + 420.0 * np.exp(-t * 35.0)
        mono = 0.55 * np.sin(2.0 * math.pi * freq * t) * np.exp(-t * 24.0) * _soft_envelope(n, 0.002, 0.03, sr)
    else:  # whoosh / transition
        dur = 0.45
        n = int(dur * sr)
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        noise = rng.normal(0.0, 1.0, n).astype(np.float32)
        # Moving simple filter envelope + pitched sweep
        bell = np.sin(math.pi * (t / dur)) ** 1.6
        sweep = np.sin(2.0 * math.pi * (180.0 + 480.0 * (t / dur)) * t) * 0.25
        # Smooth noise with 3-tap moving average to sound airy instead of harsh
        smoothed = np.convolve(noise, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")
        mono = (0.45 * smoothed + sweep) * bell

    return _write_stereo_wav(dest, mono, mono, sr)


def ensure_audio_library(cache_dir: Path) -> tuple[Path, Path]:
    """Ensure built-in music beds and SFX files exist under ``cache_dir/audio_library``.

    Returns ``(music_dir, sfx_dir)``. Fast & idempotent.
    """
    base = Path(cache_dir) / "audio_library"
    music_dir = base / "music"
    sfx_dir = base / "sfx"
    music_dir.mkdir(parents=True, exist_ok=True)
    sfx_dir.mkdir(parents=True, exist_ok=True)

    for track_id in BUILTIN_MUSIC_TRACKS:
        wav_path = music_dir / f"{track_id}.wav"
        if not wav_path.is_file() or wav_path.stat().st_size == 0:
            _logger.info("Synthesizing bundled royalty-free track: %s", track_id)
            _synth_music_track(track_id, wav_path)

    for sfx_name in BUILTIN_SFX_NAMES:
        sfx_path = sfx_dir / f"{sfx_name}.wav"
        if not sfx_path.is_file() or sfx_path.stat().st_size == 0:
            _synth_sfx(sfx_name, sfx_path)

    return music_dir, sfx_dir


def get_music_track_path(cache_dir: Path, track_id_or_path: str | Path | None) -> Path | None:
    """Resolve a built-in music track id OR custom file path to an existing WAV/MP3 path."""
    if not track_id_or_path:
        return None
    raw = str(track_id_or_path).strip()
    if not raw or raw.lower() == "none":
        return None

    if raw in BUILTIN_MUSIC_TRACKS:
        music_dir, _ = ensure_audio_library(cache_dir)
        candidate = music_dir / f"{raw}.wav"
        return candidate if candidate.is_file() else None

    custom = Path(raw)
    return custom if custom.is_file() else None


def get_sfx_dir(cache_dir: Path, configured_sfx_dir: Path | None = None) -> Path:
    """Return configured SFX dir if valid, otherwise the bundled local SFX directory."""
    if configured_sfx_dir is not None and Path(configured_sfx_dir).is_dir():
        return Path(configured_sfx_dir)
    _, sfx_dir = ensure_audio_library(cache_dir)
    return sfx_dir


def list_music_tracks(cache_dir: Path) -> list[dict[str, Any]]:
    """Ensure tracks are generated and return metadata dictionaries for UI display."""
    music_dir, _ = ensure_audio_library(cache_dir)
    out = []
    for track in BUILTIN_MUSIC_TRACKS.values():
        d = track.as_dict()
        d["path"] = str(music_dir / f"{track.id}.wav")
        out.append(d)
    return out
