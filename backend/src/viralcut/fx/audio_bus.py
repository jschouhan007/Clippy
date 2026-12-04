"""Audio bus: music bed + sidechain ducking + loudness normalisation (clean-room).

The renderer mixes three things into the clip's single audio stream:

* the **primary** speech audio (already FX'd and time-warped by the caller),
* an optional **music bed** (CC0 / self-generated only) that is ducked under the
  speech with :ffmpeg:`sidechaincompress`,
* optional **SFX** hits and generated **bleep** tones injected at exact instants.

Finally the whole bus is normalised to the short-form delivery target (default
``-14 LUFS`` integrated, ``-1 dBTP`` true peak) with a single-pass :ffmpeg:`loudnorm`.

Everything here is pure string building (no FFmpeg import, no I/O), so it is fast
to unit test and safe to call on any platform.
"""

from __future__ import annotations

from pathlib import Path

__all__ = [
    "AUDIO_BUS_VERSION",
    "BEEP_FREQ",
    "LOUDNESS_TARGET",
    "MUSIC_GAIN_DB",
    "build_bleep_chain",
    "build_bleep_source",
    "build_music_chain",
    "build_sfx_chain",
    "loudnorm_filter",
    "music_available",
    "silence_source",
]

#: Version of the audio-bus policy (bumped when output changes).
AUDIO_BUS_VERSION = "1.0"

#: Delivery target: ``(integrated LUFS, true-peak dBTP)``.
LOUDNESS_TARGET = (-14.0, -1.0)

#: Music bed gain relative to the normalised mix (speech stays dominant).
MUSIC_GAIN_DB = -18.0

#: Default bleep tone frequency (a clean, unmistakable censor beep).
BEEP_FREQ = 1000.0

#: Working sample rate for generated sources.
_SAMPLE_RATE = 48000


def loudnorm_filter(target: tuple[float, float] = LOUDNESS_TARGET) -> str:
    """Return a single-pass ``loudnorm`` filter string for ``target``."""
    lufs, peak = target
    return f"loudnorm=I={lufs:g}:TP={peak:g}:LRA=11"


def silence_source(out_label: str, duration: float) -> str:
    """Return a silent stereo ``anullsrc`` source chain with a sub-audible floor (prevents loudnorm NaN)."""
    dur = max(0.0, float(duration))
    return (
        f"anullsrc=channel_layout=stereo:sample_rate={_SAMPLE_RATE}:"
        f"d={dur:.4f},dcshift=0.0001,highpass=f=5[{out_label}]"
    )


def build_music_chain(
    *,
    music_label: str,
    main_label: str,
    out_label: str,
    duration_f: float,
    gain_db: float = MUSIC_GAIN_DB,
    duck: bool = True,
    duck_threshold: float = 0.05,
    duck_ratio: float = 8.0,
) -> list[str]:
    """Return chains that trim, duck and mix a music bed under the speech.

    The music is truncated to ``duration_f``, attenuated by ``gain_db``, ducked
    with the speech as the sidechain key (so it drops under voices) and mixed with
    the primary stream into ``out_label``.
    """
    dur = max(0.0, float(duration_f))
    chains = [
        f"[{music_label}]volume={gain_db:g}dB,atrim=0:{dur:.4f},"
        "asetpts=PTS-STARTPTS[mbed]",
    ]
    if duck:
        mk_lbl = f"{main_label}_mk"
        mix_lbl = f"{main_label}_mix"
        chains.append(f"[{main_label}]asplit=2[{mk_lbl}][{mix_lbl}]")
        chains.append(
            f"[mbed][{mk_lbl}]sidechaincompress="
            f"threshold={duck_threshold:g}:ratio={duck_ratio:g}:"
            "attack=5:release=250[mduck]"
        )
    else:
        mix_lbl = main_label
        chains.append("[mbed]anull[mduck]")
    chains.append(
        f"[{mix_lbl}][mduck]amix=inputs=2:duration=first:"
        f"dropout_transition=0[{out_label}]"
    )
    return chains


def build_sfx_chain(
    *,
    input_label: str,
    out_label: str,
    start_f: float,
    gain_db: float = -6.0,
) -> str:
    """Return a chain that delays/attenuates one SFX sample to ``start_f`` (F clock)."""
    delay_ms = max(0, round(float(start_f) * 1000))
    return (
        f"[{input_label}]volume={gain_db:g}dB,adelay={delay_ms}:all=1[{out_label}]"
    )


def build_bleep_source(
    *,
    out_label: str,
    duration: float,
    frequency: float = BEEP_FREQ,
    gain: float = 0.6,
) -> str:
    """Return a generated sine-tone source chain for a censor bleep."""
    dur = max(0.05, float(duration))
    return (
        f"sine=frequency={frequency:g}:sample_rate={_SAMPLE_RATE}:"
        f"duration={dur:.4f},volume={gain:g},aformat=channel_layouts=stereo[{out_label}]"
    )


def build_bleep_chain(*, input_label: str, out_label: str, start_f: float) -> str:
    """Return a chain that places a generated bleep at ``start_f`` (F clock)."""
    delay_ms = max(0, round(float(start_f) * 1000))
    return f"[{input_label}]adelay={delay_ms}:all=1[{out_label}]"


def music_available(music_path: Path | None) -> bool:
    """Return whether ``music_path`` names an existing file (graceful-degrade guard)."""
    if music_path is None:
        return False
    try:
        return Path(music_path).is_file()
    except OSError:
        return False
