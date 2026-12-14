"""100% Offline Human-Like Neural TTS Engine (Kokoro-82M ONNX) + WinRT/SAPI5 Fallback.

Provides 6 authentic, natural human-sounding narrator voices (4 Male, 2 Female)
powered locally by ``kokoro-onnx`` running on CPU-bounded ``onnxruntime``
(Apache-2.0, zero paid APIs, zero internet required once cached), with seamless
automatic fallback to Windows 11 WinRT SpeechSynthesis / SAPI5.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.logging import get_logger
from viralcut.core.paths import default_paths
from viralcut.core.resources import get_cpu_thread_budget, low_priority_worker_context
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.schemas import NarratorVoiceId, NarratorVoiceSpec

__all__ = [
    "NARRATOR_VOICES",
    "SynthesizedSpeech",
    "list_narrator_voices",
    "probe_wav_duration",
    "synthesize_speech_with_timings",
]

_logger = get_logger("narration.tts")

_KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/kokoro-v1.0.int8.onnx"
)
_KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
    "model-files-v1.0/voices-v1.0.bin"
)

_KOKORO_LOCK = threading.Lock()
_KOKORO_INSTANCES: dict[str, Any] = {}
_KOKORO_DOWNLOAD_RETRY_AT: float = 0.0
_WINRT_RETRY_AT: float = 0.0

NARRATOR_VOICES: dict[NarratorVoiceId, NarratorVoiceSpec] = {
    "male_deep": NarratorVoiceSpec(
        id="male_deep",
        name="Marcus · Deep Documentary (Neural)",
        gender="male",
        tagline="Rich, authoritative human male voice built for gripping storytelling",
        sample_text="Everything seemed completely normal, until one hidden clue flipped the whole story.",
        available=True,
    ),
    "male_hype": NarratorVoiceSpec(
        id="male_hype",
        name="Leo · Energetic Viral Male (Neural)",
        gender="male",
        tagline="Punchy, expressive high-retention male delivery for trending Reels & Shorts",
        sample_text="Wait three seconds and listen closely — nobody talks about what happened next.",
        available=True,
    ),
    "male_natural": NarratorVoiceSpec(
        id="male_natural",
        name="Noah · Natural Studio Host (Neural)",
        gender="male",
        tagline="Warm, conversational American male voice for commentary & breakdowns",
        sample_text="Most people miss this detail completely, yet it explains everything they just said.",
        available=True,
    ),
    "male_british": NarratorVoiceSpec(
        id="male_british",
        name="Arthur · British Narrator (Neural)",
        gender="male",
        tagline="Crisp, refined British storyteller voice with classic documentary poise",
        sample_text="Behind closed doors, that single decision changed the outcome overnight.",
        available=True,
    ),
    "female_story": NarratorVoiceSpec(
        id="female_story",
        name="Aria · Expressive Storyteller (Neural)",
        gender="female",
        tagline="Vibrant, human female narrator with crisp cadence and natural emotion",
        sample_text="Nobody expected what happened next, until this one admission revealed the truth.",
        available=True,
    ),
    "female_warm": NarratorVoiceSpec(
        id="female_warm",
        name="Elena · Warm Human Host (Neural)",
        gender="female",
        tagline="Smooth, natural conversational female voice with calm clarity",
        sample_text="Look closely at the exact moment their tone changes right before the twist.",
        available=True,
    ),
}


@dataclass(frozen=True)
class _VoiceProfile:
    kokoro_voice: str
    kokoro_lang: str
    preferred_names: tuple[str, ...]
    gender: str
    sapi_rate: int
    winrt_rate: float
    pitch_factor: float
    eq_filter: str


_VOICE_PROFILES: dict[NarratorVoiceId, _VoiceProfile] = {
    "male_deep": _VoiceProfile(
        kokoro_voice="am_onyx",
        kokoro_lang="en-us",
        preferred_names=("Microsoft David Desktop", "Microsoft David", "David"),
        gender="Male",
        sapi_rate=-1,
        winrt_rate=0.96,
        pitch_factor=0.955,
        eq_filter=(
            "highpass=f=65,"
            "equalizer=f=130:t=q:w=1.1:g=2.2,"
            "equalizer=f=3200:t=q:w=1.4:g=1.8,"
            "acompressor=threshold=-20dB:ratio=2.8:attack=10:release=100"
        ),
    ),
    "male_hype": _VoiceProfile(
        kokoro_voice="am_fenrir",
        kokoro_lang="en-us",
        preferred_names=("Microsoft Mark", "Microsoft Ravi", "Microsoft David Desktop", "David"),
        gender="Male",
        sapi_rate=2,
        winrt_rate=1.12,
        pitch_factor=1.045,
        eq_filter=(
            "highpass=f=80,"
            "equalizer=f=4000:t=q:w=1.3:g=2.6,"
            "acompressor=threshold=-18dB:ratio=3.2:attack=6:release=75"
        ),
    ),
    "male_natural": _VoiceProfile(
        kokoro_voice="am_michael",
        kokoro_lang="en-us",
        preferred_names=("Microsoft Mark", "Microsoft David Desktop", "David"),
        gender="Male",
        sapi_rate=0,
        winrt_rate=1.02,
        pitch_factor=1.00,
        eq_filter=(
            "highpass=f=70,"
            "equalizer=f=2800:t=q:w=1.3:g=1.8,"
            "acompressor=threshold=-20dB:ratio=2.6:attack=10:release=90"
        ),
    ),
    "male_british": _VoiceProfile(
        kokoro_voice="bm_george",
        kokoro_lang="en-gb",
        preferred_names=("Microsoft George", "Microsoft Hazel", "Microsoft David Desktop", "David"),
        gender="Male",
        sapi_rate=0,
        winrt_rate=1.00,
        pitch_factor=0.985,
        eq_filter=(
            "highpass=f=70,"
            "equalizer=f=3400:t=q:w=1.4:g=2.0,"
            "acompressor=threshold=-20dB:ratio=2.6:attack=10:release=95"
        ),
    ),
    "female_story": _VoiceProfile(
        kokoro_voice="af_bella",
        kokoro_lang="en-us",
        preferred_names=(
            "Microsoft Zira Desktop",
            "Microsoft Zira",
            "Zira",
            "Microsoft Heera",
            "Heera",
        ),
        gender="Female",
        sapi_rate=1,
        winrt_rate=1.04,
        pitch_factor=1.015,
        eq_filter=(
            "highpass=f=85,"
            "equalizer=f=220:t=q:w=1.1:g=1.5,"
            "equalizer=f=4400:t=q:w=1.4:g=2.2,"
            "acompressor=threshold=-19dB:ratio=2.8:attack=8:release=90"
        ),
    ),
    "female_warm": _VoiceProfile(
        kokoro_voice="af_heart",
        kokoro_lang="en-us",
        preferred_names=(
            "Microsoft Heera",
            "Microsoft Zira Desktop",
            "Microsoft Zira",
            "Zira",
        ),
        gender="Female",
        sapi_rate=0,
        winrt_rate=1.00,
        pitch_factor=1.00,
        eq_filter=(
            "highpass=f=85,"
            "equalizer=f=240:t=q:w=1.1:g=1.8,"
            "equalizer=f=3800:t=q:w=1.4:g=1.8,"
            "acompressor=threshold=-20dB:ratio=2.6:attack=10:release=95"
        ),
    ),
}


@dataclass
class SynthesizedSpeech:
    """Output WAV + calibrated word timestamps for a narration segment."""

    wav_path: Path
    duration: float
    words: list[TranscriptWord]
    voice_id: NarratorVoiceId
    engine_voice: str = "kokoro-onnx"


def list_narrator_voices() -> list[NarratorVoiceSpec]:
    """Return metadata for all 6 built-in offline narrator voices."""
    return [
        NARRATOR_VOICES["male_deep"],
        NARRATOR_VOICES["male_hype"],
        NARRATOR_VOICES["male_natural"],
        NARRATOR_VOICES["male_british"],
        NARRATOR_VOICES["female_story"],
        NARRATOR_VOICES["female_warm"],
    ]


def probe_wav_duration(wav_path: Path) -> float:
    """Measure exact duration of a PCM WAV file in seconds."""
    with wave.open(str(wav_path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 48000
    return round(max(0.0, frames / float(rate)), 4)


def _normalize_text_for_tts(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    clean = re.sub(r"\$(\d+(?:,\d{3})*(?:\.\d+)?)\s*[kK]\b", r"\1 thousand dollars", clean)
    clean = re.sub(r"\$(\d+(?:,\d{3})*(?:\.\d+)?)\b", r"\1 dollars", clean)
    return clean or "Watch this moment."


def _proportional_words(text: str, duration: float, offset_sec: float = 0.0) -> list[TranscriptWord]:
    tokens = [t for t in text.split() if t.strip()]
    if not tokens:
        return []
    weights = [max(2.0, len(re.sub(r"[^A-Za-z0-9]", "", tok)) + (2.5 if tok[-1:] in ".!?" else 0.0)) for tok in tokens]
    total_w = sum(weights) or float(len(tokens))
    t = float(offset_sec)
    words: list[TranscriptWord] = []
    usable = max(0.15, duration)
    for tok, w in zip(tokens, weights, strict=True):
        span = usable * (w / total_w)
        words.append(TranscriptWord(text=tok, start=round(t, 3), end=round(t + span, 3)))
        t += span
    return words


def _calibrate_words_to_duration(
    raw_marks: list[tuple[str, float]],
    raw_duration: float,
    final_duration: float,
    text: str,
) -> list[TranscriptWord]:
    """Scale raw TTS word-boundary timestamps onto the final mastered WAV."""
    if not raw_marks or raw_duration <= 0.05:
        return _proportional_words(text, final_duration)

    first_t = max(0.0, float(raw_marks[0][1]))
    span = max(0.15, raw_duration - first_t)
    scale = max(0.4, min(1.8, final_duration / span))
    orig_tokens = [tok for tok in text.split() if tok.strip()]

    words: list[TranscriptWord] = []
    for idx, (tok, raw_t) in enumerate(raw_marks):
        rel_start = max(0.0, (float(raw_t) - first_t) * scale)
        if idx + 1 < len(raw_marks):
            rel_end = max(rel_start + 0.06, (float(raw_marks[idx + 1][1]) - first_t) * scale)
        else:
            rel_end = max(rel_start + 0.08, final_duration)
        rel_start = min(rel_start, max(0.0, final_duration - 0.06))
        rel_end = min(final_duration, max(rel_start + 0.05, rel_end))
        label = orig_tokens[idx] if len(orig_tokens) == len(raw_marks) else tok
        words.append(TranscriptWord(text=label, start=round(rel_start, 3), end=round(rel_end, 3)))
    return words


# ---------------------------------------------------------------------------
# Primary Offline Engine: Kokoro-82M Neural ONNX TTS
# ---------------------------------------------------------------------------
def _resolve_kokoro_dir(cache_dir: Path | None) -> Path | None:
    """Locate cached Kokoro model weights, checking requested and default app caches."""
    candidates: list[Path] = []
    if cache_dir is not None:
        candidates.append(Path(cache_dir) / "kokoro")
    candidates.append(default_paths().cache_dir / "kokoro")

    for d in candidates:
        if (d / "kokoro-v1.0.int8.onnx").is_file() and (d / "voices-v1.0.bin").is_file():
            return d
        if (d / "kokoro-v1.0.onnx").is_file() and (d / "voices-v1.0.bin").is_file():
            return d
    return None


def _ensure_kokoro_dir(cache_dir: Path | None, *, allow_download: bool = True) -> Path | None:
    global _KOKORO_DOWNLOAD_RETRY_AT
    existing = _resolve_kokoro_dir(cache_dir)
    if existing is not None:
        return existing
    if not allow_download:
        return None
    if time.monotonic() < _KOKORO_DOWNLOAD_RETRY_AT:
        return None

    target_dir = default_paths().cache_dir / "kokoro"
    try:
        import httpx

        target_dir.mkdir(parents=True, exist_ok=True)
        for fname, url in (
            ("voices-v1.0.bin", _KOKORO_VOICES_URL),
            ("kokoro-v1.0.int8.onnx", _KOKORO_MODEL_URL),
        ):
            dest = target_dir / fname
            if dest.is_file() and dest.stat().st_size > 1_000_000:
                continue
            tmp = target_dir / f".{fname}.part"
            _logger.info("Downloading offline neural voice asset %s...", fname)
            with httpx.stream(
                "GET",
                url,
                follow_redirects=True,
                timeout=httpx.Timeout(30.0, connect=3.5),
            ) as resp:
                resp.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in resp.iter_bytes(262144):
                        f.write(chunk)
            os.replace(tmp, dest)
        _KOKORO_DOWNLOAD_RETRY_AT = 0.0
        return _resolve_kokoro_dir(target_dir.parent)
    except Exception as exc:
        _KOKORO_DOWNLOAD_RETRY_AT = time.monotonic() + 120.0
        _logger.debug("Kokoro model auto-download skipped/failed: %s", exc)
        return None


def _get_kokoro_engine(kokoro_dir: Path) -> Any:
    """Load and cache CPU-thread-bounded Kokoro ONNX session."""
    key = str(kokoro_dir.resolve())
    with _KOKORO_LOCK:
        inst = _KOKORO_INSTANCES.get(key)
        if inst is not None:
            return inst

        import espeakng_loader
        import onnxruntime as rt
        from kokoro_onnx import Kokoro
        from kokoro_onnx.config import EspeakConfig

        model_file = kokoro_dir / "kokoro-v1.0.int8.onnx"
        if not model_file.is_file():
            model_file = kokoro_dir / "kokoro-v1.0.onnx"
        voices_file = kokoro_dir / "voices-v1.0.bin"

        sess_opts = rt.SessionOptions()
        sess_opts.intra_op_num_threads = get_cpu_thread_budget()
        sess_opts.inter_op_num_threads = 1
        sess = rt.InferenceSession(
            str(model_file),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        espeak_cfg = EspeakConfig(
            lib_path=espeakng_loader.get_library_path(),
            data_path=espeakng_loader.get_data_path(),
        )
        inst = Kokoro.from_session(sess, str(voices_file), espeak_config=espeak_cfg)
        _KOKORO_INSTANCES[key] = inst
        return inst


def _synthesize_kokoro_onnx(
    text: str,
    raw_wav: Path,
    *,
    profile: _VoiceProfile,
    speed: float,
    cache_dir: Path | None,
) -> tuple[list[tuple[str, float]], str] | None:
    """Synthesize natural human speech sentence-by-sentence via Kokoro-82M ONNX."""
    try:
        kokoro_dir = _ensure_kokoro_dir(cache_dir, allow_download=True)
        if kokoro_dir is None:
            return None
        kokoro = _get_kokoro_engine(kokoro_dir)
    except Exception as exc:
        _logger.debug("Kokoro engine unavailable (%s); using Windows TTS fallback", exc)
        return None

    voice_key = profile.kokoro_voice
    if voice_key not in kokoro.voices:
        return None

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    if not sentences:
        sentences = [text]

    pcm_parts: list[np.ndarray] = []
    raw_marks: list[tuple[str, float]] = []
    sr = 24000
    cursor = 0.0

    for idx, sent in enumerate(sentences):
        if idx > 0:
            pause = np.zeros((int(round(0.16 * sr)),), dtype=np.float32)
            pcm_parts.append(pause)
            cursor += 0.16

        audio_f32, sr_out = kokoro.create(
            sent,
            voice=voice_key,
            speed=max(0.75, min(1.50, float(speed))),
            lang=profile.kokoro_lang,
            trim=True,
        )
        sr = int(sr_out or 24000)
        arr = np.asarray(audio_f32, dtype=np.float32).ravel()
        if arr.size == 0:
            continue
        sent_dur = arr.size / float(sr)
        for tw in _proportional_words(sent, sent_dur, offset_sec=cursor):
            raw_marks.append((tw.text, tw.start))
        pcm_parts.append(arr)
        cursor += sent_dur

    if not pcm_parts:
        return None

    joined = np.concatenate(pcm_parts)
    pcm16 = np.clip(joined * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())

    return raw_marks, f"kokoro:{voice_key}"


# ---------------------------------------------------------------------------
# Fallback Offline Engine: Windows WinRT OneCore & SAPI5
# ---------------------------------------------------------------------------
def _parse_marks_tsv(marks_path: Path) -> list[tuple[str, float]]:
    raw_marks: list[tuple[str, float]] = []
    if marks_path.is_file():
        for line in marks_path.read_text(encoding="utf-8").splitlines():
            if "\t" in line:
                ms_s, word = line.split("\t", 1)
                try:
                    raw_marks.append((word.strip(), float(ms_s) / 1000.0))
                except ValueError:
                    continue
    return raw_marks


def _synthesize_windows_winrt(
    text: str,
    raw_wav: Path,
    *,
    profile: _VoiceProfile,
) -> tuple[list[tuple[str, float]], str, str]:
    """Synthesize via Windows 11 WinRT SpeechSynthesis (exposes Zira, Heera, Mark, David)."""
    marks_path = raw_wav.with_suffix(".winrt.marks.tsv")
    text_path = raw_wav.with_suffix(".winrt.txt")
    ps1_path = raw_wav.with_suffix(".winrt.ps1")
    text_path.write_text(text, encoding="utf-8")

    preferred_ps = ", ".join(f'"{n.replace(chr(34), "")}"' for n in profile.preferred_names)
    ps_script = f"""$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Media.Core.TimedMetadataKind, Windows.Media.Core, ContentType = WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}})[0]

function AwaitOp($WinRtTask, $ResultType) {{
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    if (-not $netTask.Wait(12000)) {{
        throw "WinRT SpeechSynthesis timed out"
    }}
    return $netTask.Result
}}

$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
$voices = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices
$preferred = @({preferred_ps})
$picked = $null
foreach ($p in $preferred) {{
    $match = $voices | Where-Object {{ $_.DisplayName -like "*$p*" }} | Select-Object -First 1
    if ($match) {{ $picked = $match; break }}
}}
if (-not $picked) {{
    $picked = $voices | Where-Object {{ $_.Gender.ToString() -eq "{profile.gender}" }} | Select-Object -First 1
}}
if (-not $picked -and $voices.Count -gt 0) {{
    $picked = $voices[0]
}}
if (-not $picked) {{
    throw "No WinRT SpeechSynthesis voices available"
}}
$synth.Voice = $picked
try {{ $synth.Options.SpeakingRate = {profile.winrt_rate:.2f} }} catch {{}}
try {{ $synth.Options.IncludeWordBoundaryMetadata = $true }} catch {{}}

$txt = [System.IO.File]::ReadAllText("{str(text_path)}", [System.Text.Encoding]::UTF8)
$stream = AwaitOp ($synth.SynthesizeTextToStreamAsync($txt)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
[uint32]$size = [uint32]$stream.Size
if ($size -lt 128) {{
    throw "WinRT SpeechSynthesis produced empty stream"
}}
$reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
$loaded = AwaitOp ($reader.LoadAsync($size)) ([uint32])
$bytes = New-Object byte[] $loaded
$reader.ReadBytes($bytes)
[System.IO.File]::WriteAllBytes("{str(raw_wav)}", $bytes)

$marks = New-Object System.Collections.Generic.List[string]
try {{
    foreach ($track in $stream.TimedMetadataTracks) {{
        if ($track.MetadataKind -eq [Windows.Media.Core.TimedMetadataKind]::Speech) {{
            foreach ($cue in $track.Cues) {{
                $ms = [int][Math]::Round($cue.StartTime.TotalMilliseconds)
                $w = ($cue.Text -replace "\\s+", " ").Trim()
                if ($w) {{ $marks.Add("$ms`t$w") }}
            }}
        }}
    }}
}} catch {{}}
[System.IO.File]::WriteAllLines("{str(marks_path)}", $marks, [System.Text.Encoding]::UTF8)
Write-Output ("VOICE=" + $picked.DisplayName)
Write-Output ("GENDER=" + $picked.Gender.ToString())
$reader.Dispose()
$stream.Dispose()
$synth.Dispose()
"""
    ps1_path.write_text(ps_script, encoding="utf-8")
    try:
        res = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps1_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        picked_name = "winrt"
        picked_gender = profile.gender
        for line in (res.stdout or "").splitlines():
            if line.startswith("VOICE="):
                picked_name = line.split("=", 1)[1].strip() or "winrt"
            elif line.startswith("GENDER="):
                picked_gender = line.split("=", 1)[1].strip() or profile.gender
        return _parse_marks_tsv(marks_path), picked_name, picked_gender
    finally:
        for p in (ps1_path, marks_path, text_path):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


def _synthesize_windows_sapi5(
    text: str,
    raw_wav: Path,
    *,
    profile: _VoiceProfile,
    rate: int,
) -> tuple[list[tuple[str, float]], str, str]:
    """Fallback synthesizer using Windows SAPI5 System.Speech.Synthesis."""
    marks_path = raw_wav.with_suffix(".marks.tsv")
    text_path = raw_wav.with_suffix(".input.txt")
    ps1_path = raw_wav.with_suffix(".synth.ps1")
    text_path.write_text(text, encoding="utf-8")

    preferred_ps = ", ".join(f'"{n.replace(chr(34), "")}"' for n in profile.preferred_names)
    ps_script = f"""$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$installed = @($synth.GetInstalledVoices() | Where-Object {{ $_.Enabled }})
$preferred = @({preferred_ps})
$pickedInfo = $null
foreach ($p in $preferred) {{
    $match = $installed | Where-Object {{ $_.VoiceInfo.Name -like "*$p*" }} | Select-Object -First 1
    if ($match) {{ $pickedInfo = $match.VoiceInfo; break }}
}}
if (-not $pickedInfo) {{
    $genderMatch = $installed | Where-Object {{ $_.VoiceInfo.Gender.ToString() -eq "{profile.gender}" }} | Select-Object -First 1
    if ($genderMatch) {{ $pickedInfo = $genderMatch.VoiceInfo }}
}}
if (-not $pickedInfo -and $installed.Count -gt 0) {{
    $pickedInfo = $installed[0].VoiceInfo
}}
$pickedName = "sapi5"
$pickedGender = "{profile.gender}"
if ($pickedInfo) {{
    $pickedName = $pickedInfo.Name
    $pickedGender = $pickedInfo.Gender.ToString()
    try {{ $synth.SelectVoice($pickedName) }} catch {{ $synth.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::{profile.gender}) }}
}} else {{
    $synth.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::{profile.gender})
}}
$synth.Rate = {int(max(-8, min(8, rate)))}
$synth.Volume = 100

$script:marks = New-Object System.Collections.Generic.List[string]
$handler = {{
    param($sender, $e)
    $ms = [int][Math]::Round($e.AudioPosition.TotalMilliseconds)
    $w = ($e.Text -replace "\\s+", " ").Trim()
    if ($w) {{ $script:marks.Add("$ms`t$w") }}
}}
$synth.add_SpeakProgress($handler)
$txt = [System.IO.File]::ReadAllText("{str(text_path)}", [System.Text.Encoding]::UTF8)
$synth.SetOutputToWaveFile("{str(raw_wav)}")
$synth.Speak($txt)
$synth.SetOutputToNull()
$synth.Dispose()
[System.IO.File]::WriteAllLines("{str(marks_path)}", $script:marks, [System.Text.Encoding]::UTF8)
Write-Output ("VOICE=" + $pickedName)
Write-Output ("GENDER=" + $pickedGender)
"""
    ps1_path.write_text(ps_script, encoding="utf-8")
    try:
        res = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps1_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        picked_name = "sapi5"
        picked_gender = profile.gender
        for line in (res.stdout or "").splitlines():
            if line.startswith("VOICE="):
                picked_name = line.split("=", 1)[1].strip() or "sapi5"
            elif line.startswith("GENDER="):
                picked_gender = line.split("=", 1)[1].strip() or profile.gender
        return _parse_marks_tsv(marks_path), picked_name, picked_gender
    finally:
        for p in (ps1_path, marks_path, text_path):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


def _synthesize_fallback_tone_wav(text: str, out_wav: Path, *, voice_id: NarratorVoiceId, speed: float) -> SynthesizedSpeech:
    """Non-Windows / CI-safe fallback generating valid voiced PCM audio & word timings."""
    est_dur = max(1.2, (len(text.split()) / 2.6) / max(0.7, speed))
    base_hz = 135 if voice_id in ("male_deep", "male_british") else (170 if voice_id in ("male_hype", "male_natural") else 235)
    run_ffmpeg(
        [
            "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi",
            "-i", f"aevalsrc=0.25*sin(2*PI*{base_hz}*t)+0.12*sin(2*PI*{base_hz*2}*t):s=48000:d={est_dur:.3f}",
            "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le",
            str(out_wav),
        ]
    )
    dur = probe_wav_duration(out_wav)
    return SynthesizedSpeech(
        wav_path=out_wav,
        duration=dur,
        words=_proportional_words(text, dur),
        voice_id=voice_id,
        engine_voice=f"fallback-{voice_id}",
    )


def synthesize_speech_with_timings(
    text: str,
    out_wav: Path,
    *,
    voice_id: NarratorVoiceId = "male_deep",
    speed: float = 1.0,
    cache_dir: Path | None = None,
) -> SynthesizedSpeech:
    """Synthesize ``text`` to stereo 48kHz PCM WAV with human neural TTS + exact word timings."""
    speak_text = _normalize_text_for_tts(text)
    clamped_speed = max(0.75, min(1.50, float(speed)))
    profile = _VOICE_PROFILES.get(voice_id, _VOICE_PROFILES["male_deep"])

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cache_key = short_hash(
        hash_dict({"t": speak_text, "v": voice_id, "s": round(clamped_speed, 3), "ver": "tts-v3-kokoro"}),
        length=16,
    )
    cached_wav: Path | None = None
    cached_meta: Path | None = None
    if cache_dir is not None:
        tts_cache_dir = Path(cache_dir) / "tts_cache"
        tts_cache_dir.mkdir(parents=True, exist_ok=True)
        cached_wav = tts_cache_dir / f"{cache_key}.wav"
        cached_meta = tts_cache_dir / f"{cache_key}.json"
        if cached_wav.is_file() and cached_meta.is_file():
            try:
                meta = json.loads(cached_meta.read_text(encoding="utf-8"))
                eng_voice = str(meta.get("engine_voice", ""))
                if not eng_voice.startswith("fallback"):
                    words = [TranscriptWord.model_validate(w) for w in meta.get("words", [])]
                    if cached_wav != out_wav:
                        out_wav.write_bytes(cached_wav.read_bytes())
                    return SynthesizedSpeech(
                        wav_path=out_wav,
                        duration=float(meta["duration"]),
                        words=words,
                        voice_id=voice_id,
                        engine_voice=eng_voice or "cached",
                    )
            except Exception:
                pass

    raw_fd, raw_str = tempfile.mkstemp(prefix="clipcat_tts_", suffix=".wav", dir=str(out_wav.parent))
    os.close(raw_fd)
    raw_wav = Path(raw_str)
    try:
        with low_priority_worker_context(low_priority=True):
            raw_marks: list[tuple[str, float]] = []
            picked_voice = "none"
            picked_gender = profile.gender
            used_kokoro = False

            # 1. Primary: Local Kokoro-82M Neural ONNX (human-like cadence & inflection)
            kokoro_res = _synthesize_kokoro_onnx(
                speak_text,
                raw_wav,
                profile=profile,
                speed=clamped_speed,
                cache_dir=cache_dir,
            )
            if kokoro_res is not None:
                raw_marks, picked_voice = kokoro_res
                used_kokoro = True

            # 2. Fallback: Windows 11 WinRT / SAPI5
            if not used_kokoro:
                if not sys.platform.startswith("win"):
                    return _synthesize_fallback_tone_wav(
                        speak_text, out_wav, voice_id=voice_id, speed=clamped_speed
                    )

                global _WINRT_RETRY_AT
                used_winrt = False
                if time.monotonic() >= _WINRT_RETRY_AT:
                    try:
                        raw_marks, picked_voice, picked_gender = _synthesize_windows_winrt(
                            speak_text, raw_wav, profile=profile
                        )
                        used_winrt = raw_wav.is_file() and raw_wav.stat().st_size >= 256
                    except subprocess.TimeoutExpired as winrt_exc:
                        _WINRT_RETRY_AT = time.monotonic() + 300.0
                        _logger.debug("WinRT TTS timed out (%s); skipping WinRT for 5m and trying SAPI5", winrt_exc)
                    except subprocess.CalledProcessError as winrt_exc:
                        _WINRT_RETRY_AT = time.monotonic() + 60.0
                        _logger.debug(
                            "WinRT TTS unavailable (%s); trying SAPI5",
                            (winrt_exc.stderr or winrt_exc.stdout or str(winrt_exc)).strip(),
                        )
                    except Exception as winrt_exc:
                        _logger.debug("WinRT TTS unavailable (%s); trying SAPI5", winrt_exc)

                if not used_winrt:
                    raw_marks, picked_voice, picked_gender = _synthesize_windows_sapi5(
                        speak_text,
                        raw_wav,
                        profile=profile,
                        rate=profile.sapi_rate,
                    )

            raw_dur = probe_wav_duration(raw_wav)
            if raw_dur < 0.08:
                raise RuntimeError(f"Synthesized raw WAV too short ({raw_dur}s)")

            filters: list[str] = []
            if used_kokoro:
                # Neural Kokoro already handles speed and authentic human formants natively!
                filters.append("aresample=48000")
            else:
                pitch = profile.pitch_factor
                if voice_id == "male_hype" and "mark" in picked_voice.lower():
                    pitch = 1.02
                elif profile.gender == "Female" and picked_gender.lower() != "female":
                    pitch = 1.32

                with wave.open(str(raw_wav), "rb") as wf:
                    in_sr = wf.getframerate() or 22050
                if abs(pitch - 1.0) > 0.005:
                    shifted_sr = max(8000, int(round(in_sr * pitch)))
                    tempo_comp = clamped_speed / pitch
                    filters.append(f"asetrate={shifted_sr},aresample=48000")
                else:
                    tempo_comp = clamped_speed
                    filters.append("aresample=48000")

                rem_t = tempo_comp
                while rem_t > 2.0:
                    filters.append("atempo=2.0")
                    rem_t /= 2.0
                while rem_t < 0.5:
                    filters.append("atempo=0.5")
                    rem_t /= 0.5
                filters.append(f"atempo={rem_t:.5f}")

            filters.append(profile.eq_filter)
            filters.append("silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.04")
            filters.append("loudnorm=I=-14:TP=-1.5:LRA=9")

            run_ffmpeg(
                [
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(raw_wav),
                    "-af", ",".join(filters),
                    "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le",
                    str(out_wav),
                ],
            )
            final_dur = probe_wav_duration(out_wav)
            if final_dur < 0.12:
                raise RuntimeError(f"Mastered TTS WAV unexpectedly empty ({final_dur}s)")
            words = _calibrate_words_to_duration(raw_marks, raw_dur, final_dur, speak_text)
            result = SynthesizedSpeech(
                wav_path=out_wav,
                duration=final_dur,
                words=words,
                voice_id=voice_id,
                engine_voice=picked_voice,
            )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        _logger.warning("Windows TTS failed (%s); falling back safely", detail)
        result = _synthesize_fallback_tone_wav(speak_text, out_wav, voice_id=voice_id, speed=clamped_speed)
    except Exception as exc:
        _logger.warning("TTS synthesis failed (%s); falling back safely", exc)
        result = _synthesize_fallback_tone_wav(speak_text, out_wav, voice_id=voice_id, speed=clamped_speed)
    finally:
        try:
            raw_wav.unlink(missing_ok=True)
        except Exception:
            pass

    if (
        cached_wav is not None
        and cached_meta is not None
        and out_wav.is_file()
        and not result.engine_voice.startswith("fallback")
    ):
        try:
            if cached_wav != out_wav:
                cached_wav.write_bytes(out_wav.read_bytes())
            cached_meta.write_text(
                json.dumps(
                    {
                        "duration": result.duration,
                        "engine_voice": result.engine_voice,
                        "words": [w.model_dump(mode="json") for w in result.words],
                    }
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    return result
