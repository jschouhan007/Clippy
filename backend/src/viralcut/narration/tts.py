"""100% Offline Human-Like Neural TTS Engine (Kokoro-82M ONNX) + WinRT/SAPI5 Fallback.

Provides 6 authentic, natural human-sounding narrator voices (4 Male, 2 Female)
powered locally by ``kokoro-onnx`` running on CPU-bounded ``onnxruntime``
(Apache-2.0, zero paid APIs, zero internet required once cached), with seamless
automatic fallback to Windows 11 WinRT SpeechSynthesis / SAPI5.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.config import Settings, get_settings
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.languages import contains_devanagari, normalize_language_code
from viralcut.core.logging import get_logger
from viralcut.core.paths import default_paths
from viralcut.core.resources import get_cpu_thread_budget, get_onnx_execution_providers, low_priority_worker_context
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.schemas import NarratorVoiceId, NarratorVoiceSpec, SupportedLanguage, TimingKind
from viralcut.providers.errors import (
    ProviderCancelledError,
    ProviderConfigError,
    ProviderError,
    ProviderRateLimitError,
    ProviderUnavailableError,
)
from viralcut.providers.health import ProviderState, record_provider_outcome

__all__ = [
    "NARRATOR_VOICES",
    "SynthesizedSpeech",
    "list_narrator_voices",
    "probe_wav_duration",
    "resolve_tts_providers",
    "synthesize_diagnostic_tone_wav",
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
        sample_text_hi="सब कुछ बिल्कुल सामान्य लग रहा था, लेकिन एक अनदेखे सुराग ने पूरी कहानी पलट दी।",
        available=True,
    ),
    "male_hype": NarratorVoiceSpec(
        id="male_hype",
        name="Leo · Energetic Viral Male (Neural)",
        gender="male",
        tagline="Punchy, expressive high-retention male delivery for trending Reels & Shorts",
        sample_text="Wait three seconds and listen closely — nobody talks about what happened next.",
        sample_text_hi="बस तीन सेकंड रुकिए और ध्यान से सुनिए — इसके आगे जो हुआ उसने सबको चौंका दिया!",
        available=True,
    ),
    "male_natural": NarratorVoiceSpec(
        id="male_natural",
        name="Noah · Natural Studio Host (Neural)",
        gender="male",
        tagline="Warm, conversational American male voice for commentary & breakdowns",
        sample_text="Most people miss this detail completely, yet it explains everything they just said.",
        sample_text_hi="ज़्यादातर लोग इस छोटी सी बात को अनदेखा कर देते हैं, जबकि यही असली वजह बताती है।",
        available=True,
    ),
    "male_british": NarratorVoiceSpec(
        id="male_british",
        name="Arthur · British Narrator (Neural)",
        gender="male",
        tagline="Crisp, refined British storyteller voice with classic documentary poise",
        sample_text="Behind closed doors, that single decision changed the outcome overnight.",
        sample_text_hi="पर्दे के पीछे लिए गए उस एक फैसले ने रातों-रात पूरा नतीजा बदल दिया।",
        available=True,
    ),
    "female_story": NarratorVoiceSpec(
        id="female_story",
        name="Aria · Expressive Storyteller (Neural)",
        gender="female",
        tagline="Vibrant, human female narrator with crisp cadence and natural emotion",
        sample_text="Nobody expected what happened next, until this one admission revealed the truth.",
        sample_text_hi="किसी ने नहीं सोचा था कि आगे क्या होगा, जब तक इस एक सच ने सब कुछ साफ़ नहीं कर दिया।",
        available=True,
    ),
    "female_warm": NarratorVoiceSpec(
        id="female_warm",
        name="Elena · Warm Human Host (Neural)",
        gender="female",
        tagline="Smooth, natural conversational female voice with calm clarity",
        sample_text="Look closely at the exact moment their tone changes right before the twist.",
        sample_text_hi="ध्यान से देखिए, ठीक इसी पल उनकी आवाज़ का अंदाज़ पूरी तरह बदल जाता है।",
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
    """Output WAV + calibrated word timestamps + provider provenance for narration."""

    wav_path: Path
    duration: float
    words: list[TranscriptWord]
    voice_id: NarratorVoiceId
    engine_voice: str = "kokoro-onnx"
    provider_id: str = "kokoro_local"
    model_id: str = "kokoro-v1.0.int8"
    provider_voice_id: str = ""
    timing_kind: TimingKind = "estimated"
    request_id: str | None = None
    is_diagnostic_tone: bool = False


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
    weights = [
        max(
            2.0,
            len(re.sub(r"[^A-Za-z0-9\u0900-\u097F]", "", tok))
            + (2.5 if tok[-1:] in ".!?।" else 0.0),
        )
        for tok in tokens
    ]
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
        providers = get_onnx_execution_providers()
        try:
            sess = rt.InferenceSession(
                str(model_file),
                sess_options=sess_opts,
                providers=providers,
            )
        except Exception:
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
    allow_download: bool = True,
    language: str = "en",
) -> tuple[list[tuple[str, float]], str] | None:
    """Synthesize natural human speech sentence-by-sentence via Kokoro-82M ONNX."""
    try:
        kokoro_dir = _ensure_kokoro_dir(cache_dir, allow_download=allow_download)
        if kokoro_dir is None:
            return None
        kokoro = _get_kokoro_engine(kokoro_dir)
    except Exception as exc:
        _logger.debug("Kokoro engine unavailable (%s); using Windows TTS fallback", exc)
        return None

    resolved_lang = "hi" if (language == "hi" or contains_devanagari(text)) else "en"
    if resolved_lang == "hi":
        hi_voice_map: dict[str, tuple[str, ...]] = {
            "am_onyx": ("hm_omega", "hm_psi"),
            "am_fenrir": ("hm_psi", "hm_omega"),
            "am_michael": ("hm_psi", "hm_omega"),
            "bm_george": ("hm_omega", "hm_psi"),
            "af_bella": ("hf_alpha", "hf_beta"),
            "af_heart": ("hf_beta", "hf_alpha"),
        }
        hi_candidates = hi_voice_map.get(
            profile.kokoro_voice,
            ("hm_omega", "hm_psi") if profile.gender.lower() == "male" else ("hf_alpha", "hf_beta"),
        )
        voice_key = next((v for v in hi_candidates if v in kokoro.voices), None)
        if not voice_key:
            return None
        kokoro_lang = "hi"
    else:
        voice_key = profile.kokoro_voice
        kokoro_lang = profile.kokoro_lang
        if voice_key not in kokoro.voices:
            return None

    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", text.strip()) if s.strip()]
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
            lang=kokoro_lang,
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
    language: str = "en",
) -> tuple[list[tuple[str, float]], str, str]:
    """Synthesize via Windows 11 WinRT SpeechSynthesis (supports EN and HI OneCore voices)."""
    marks_path = raw_wav.with_suffix(".winrt.marks.tsv")
    text_path = raw_wav.with_suffix(".winrt.txt")
    ps1_path = raw_wav.with_suffix(".winrt.ps1")
    text_path.write_text(text, encoding="utf-8")

    want_hi = language == "hi" or contains_devanagari(text)
    if want_hi:
        names = (
            ("Microsoft Madhur", "Microsoft Hemant", "Hemant", "Microsoft Swara", "Microsoft Kalpana", "Kalpana", *profile.preferred_names)
            if profile.gender.lower() == "male"
            else ("Microsoft Swara", "Microsoft Kalpana", "Kalpana", "Microsoft Madhur", "Microsoft Hemant", *profile.preferred_names)
        )
        lang_pref_ps = f'$langVoices = @($voices | Where-Object {{ $_.Language -like "hi*" }}); if ($langVoices.Count -gt 0) {{ $gMatch = $langVoices | Where-Object {{ $_.Gender.ToString() -eq "{profile.gender}" }} | Select-Object -First 1; if ($gMatch) {{ $picked = $gMatch }} else {{ $picked = $langVoices[0] }} }}'
    else:
        names = profile.preferred_names
        lang_pref_ps = ""

    preferred_ps = ", ".join(f'"{n.replace(chr(34), "")}"' for n in names)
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
{lang_pref_ps}
if (-not $picked) {{
    foreach ($p in $preferred) {{
        $match = $voices | Where-Object {{ $_.DisplayName -like "*$p*" }} | Select-Object -First 1
        if ($match) {{ $picked = $match; break }}
    }}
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
    language: str = "en",
) -> tuple[list[tuple[str, float]], str, str]:
    """Fallback synthesizer using Windows SAPI5 System.Speech.Synthesis."""
    marks_path = raw_wav.with_suffix(".marks.tsv")
    text_path = raw_wav.with_suffix(".input.txt")
    ps1_path = raw_wav.with_suffix(".synth.ps1")
    text_path.write_text(text, encoding="utf-8")

    want_hi = language == "hi" or contains_devanagari(text)
    names = (
        ("Hemant", "Kalpana", "Madhur", "Swara", *profile.preferred_names)
        if want_hi
        else profile.preferred_names
    )
    preferred_ps = ", ".join(f'"{n.replace(chr(34), "")}"' for n in names)
    lang_sapi_ps = 'if (-not $pickedInfo) { $hiMatch = $installed | Where-Object { $_.VoiceInfo.Culture.Name -like "hi*" } | Select-Object -First 1; if ($hiMatch) { $pickedInfo = $hiMatch.VoiceInfo } }' if want_hi else ""
    ps_script = f"""$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$installed = @($synth.GetInstalledVoices() | Where-Object {{ $_.Enabled }})
$preferred = @({preferred_ps})
$pickedInfo = $null
{lang_sapi_ps}
if (-not $pickedInfo) {{
    foreach ($p in $preferred) {{
        $match = $installed | Where-Object {{ $_.VoiceInfo.Name -like "*$p*" }} | Select-Object -First 1
        if ($match) {{ $pickedInfo = $match.VoiceInfo; break }}
    }}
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


def synthesize_diagnostic_tone_wav(
    text: str,
    out_wav: Path,
    *,
    voice_id: NarratorVoiceId,
    speed: float,
) -> SynthesizedSpeech:
    """Diagnostics-only harmonic tone WAV. Never treat or return as real narration speech."""
    est_dur = max(1.2, (len(text.split()) / 2.6) / max(0.7, speed))
    base_hz = 135 if voice_id in ("male_deep", "male_british") else (170 if voice_id in ("male_hype", "male_natural") else 235)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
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
        engine_voice="diagnostic-tone-not-speech",
        provider_id="diagnostic_tone",
        model_id="sine-tone-diagnostic",
        provider_voice_id=voice_id,
        timing_kind="estimated",
        is_diagnostic_tone=True,
    )


def resolve_tts_providers(
    settings: Settings,
    *,
    preferred_provider: str | None = None,
) -> list[Any]:
    """Build the ordered TTS provider chain, honoring optional explicit engine override."""
    from viralcut.narration.providers import (
        FishAudioTTSProvider,
        HeyGenOpenRouterTTSProvider,
        KokoroLocalTTSProvider,
        WindowsLocalTTSProvider,
    )

    factories = {
        "fish_audio": FishAudioTTSProvider,
        "heygen_openrouter": HeyGenOpenRouterTTSProvider,
        "kokoro_local": KokoroLocalTTSProvider,
        "windows_local": WindowsLocalTTSProvider,
    }
    ordered_ids: list[str] = []
    pref = (preferred_provider or "auto").strip().lower()
    if pref != "auto" and pref in factories:
        if not settings.local_only or pref in ("kokoro_local", "windows_local"):
            ordered_ids.append(pref)
    if not settings.local_only:
        if settings.tts_primary in factories and settings.tts_primary not in ordered_ids:
            ordered_ids.append(settings.tts_primary)
        if settings.tts_secondary in factories and settings.tts_secondary not in ordered_ids:
            ordered_ids.append(settings.tts_secondary)
    if settings.tts_local_fallback or settings.local_only:
        for loc in ("kokoro_local", "windows_local"):
            if loc not in ordered_ids:
                ordered_ids.append(loc)
    return [factories[pid]() for pid in ordered_ids]


def _merge_chunk_wavs(
    chunk_items: list[tuple[Path, list[TranscriptWord], str]],
    out_wav: Path,
    chunks_text: list[str],
) -> tuple[float, list[TranscriptWord], str]:
    """Concatenate normalized 48kHz stereo chunk WAVs cleanly and offset word timings."""
    pcm_parts: list[np.ndarray] = []
    merged_words: list[TranscriptWord] = []
    sample_rate = 48000
    cursor = 0.0
    final_timing_kind = "provider_exact"

    for idx, (c_wav, c_words, c_kind) in enumerate(chunk_items):
        with wave.open(str(c_wav), "rb") as wf:
            ch = wf.getnchannels()
            sr = wf.getframerate()
            raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        if ch == 1:
            raw = np.repeat(raw, 2)
        elif ch > 2:
            raw = raw.reshape(-1, ch)[:, :2].reshape(-1)
        sample_rate = sr or 48000
        chunk_dur = raw.size / (2.0 * float(sample_rate))
        pcm_parts.append(raw)

        if c_kind != "provider_exact" or not c_words:
            final_timing_kind = "estimated"
            chunk_words = _proportional_words(chunks_text[idx], chunk_dur, offset_sec=cursor)
        else:
            chunk_words = [
                TranscriptWord(
                    text=w.text,
                    start=round(cursor + max(0.0, w.start), 3),
                    end=round(cursor + max(w.start + 0.03, min(chunk_dur, w.end)), 3),
                    confidence=w.confidence,
                )
                for w in c_words
            ]
        merged_words.extend(chunk_words)
        cursor += chunk_dur

    if not pcm_parts:
        raise ProviderUnavailableError("Merged TTS chunks produced zero audio frames", provider_id="tts")

    joined = np.concatenate(pcm_parts)
    tmp_out = out_wav.with_name(f".tts_merge_{os.getpid()}.wav")
    try:
        with wave.open(str(tmp_out), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(joined.tobytes())
        total_dur = probe_wav_duration(tmp_out)
        # Guarantee monotonically bounded timestamps inside [0, total_dur]
        clamped_words: list[TranscriptWord] = []
        last_t = 0.0
        for w in merged_words:
            s = max(last_t, min(max(0.0, total_dur - 0.03), w.start))
            e = max(s + 0.02, min(total_dur, w.end))
            clamped_words.append(TranscriptWord(text=w.text, start=round(s, 3), end=round(e, 3), confidence=w.confidence))
            last_t = e
        os.replace(tmp_out, out_wav)
        return total_dur, clamped_words, final_timing_kind
    finally:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass


def synthesize_speech_with_timings(
    text: str,
    out_wav: Path,
    *,
    voice_id: NarratorVoiceId = "male_deep",
    language: SupportedLanguage | None = None,
    speed: float = 1.0,
    emotion: str = "neutral",
    voice_direction: str = "",
    cache_dir: Path | None = None,
    settings: Settings | None = None,
    providers: list[Any] | None = None,
    preferred_provider: str | None = None,
    cancel_check: Any = None,
) -> SynthesizedSpeech:
    """Synthesize ``text`` (English or Hindi) to stereo 48kHz PCM WAV via Fish -> HeyGen -> Kokoro -> Windows.

    Never sends secrets into cache metadata or returns diagnostic tones as speech.
    """
    from viralcut.narration.providers.base import (
        normalize_provider_audio_to_wav,
        resolve_provider_voice,
        split_text_on_boundaries,
    )

    resolved_settings = settings or get_settings()
    if resolved_settings.app_data_dir is None and cache_dir is not None:
        # Keep provided cache_dir consistent when callers pass tmp_path directly
        resolved_settings = resolved_settings.model_copy(update={"cache_dir": Path(cache_dir)})

    speak_text = _normalize_text_for_tts(text)
    if language is not None:
        resolved_lang: SupportedLanguage = "hi" if normalize_language_code(language, default="en") == "hi" else "en"
    else:
        resolved_lang = "hi" if contains_devanagari(speak_text) else "en"
    clamped_speed = max(0.75, min(1.50, float(speed)))
    profile = _VOICE_PROFILES.get(voice_id, _VOICE_PROFILES["male_deep"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    chain = (
        list(providers)
        if providers is not None
        else resolve_tts_providers(resolved_settings, preferred_provider=preferred_provider)
    )
    if resolved_settings.local_only:
        chain = [p for p in chain if not getattr(p, "is_remote", False)]

    text_hash = short_hash(hash_dict({"t": speak_text}), length=16)
    effective_cache_dir = Path(cache_dir) if cache_dir is not None else resolved_settings.resolved_cache_dir()
    tts_cache_dir = effective_cache_dir / "tts_cache"
    cache_enabled = bool(resolved_settings.tts_cache_enabled)

    # Check cache only along currently preferred provider order & configuration
    if cache_enabled:
        tts_cache_dir.mkdir(parents=True, exist_ok=True)
        for prov in chain:
            if not prov.is_configured(resolved_settings):
                continue
            prov_voice = resolve_provider_voice(prov.provider_id, voice_id, settings=resolved_settings) or voice_id
            key = short_hash(
                hash_dict(
                    {
                        "text_hash": text_hash,
                        "provider": prov.provider_id,
                        "model": prov.model_id(resolved_settings),
                        "provider_voice": prov_voice,
                        "voice_id": voice_id,
                        "language": resolved_lang,
                        "speed": round(clamped_speed, 3),
                        "emotion": (emotion or "neutral").strip().lower(),
                        "direction": (voice_direction or "").strip(),
                        "sr": 48000,
                        "ch": 2,
                        "ver": "tts-v6-expressive",
                    }
                ),
                length=16,
            )
            c_wav = tts_cache_dir / f"{key}.wav"
            c_meta = tts_cache_dir / f"{key}.json"
            if c_wav.is_file() and c_meta.is_file():
                try:
                    meta = json.loads(c_meta.read_text(encoding="utf-8"))
                    if meta.get("is_diagnostic_tone"):
                        continue
                    words = [TranscriptWord.model_validate(w) for w in meta.get("words", [])]
                    tmp_copy = out_wav.with_name(f".copy_{os.getpid()}_{out_wav.name}")
                    tmp_copy.write_bytes(c_wav.read_bytes())
                    os.replace(tmp_copy, out_wav)
                    return SynthesizedSpeech(
                        wav_path=out_wav,
                        duration=float(meta["duration"]),
                        words=words,
                        voice_id=voice_id,
                        engine_voice=str(meta.get("engine_voice", prov.provider_id)),
                        provider_id=str(meta.get("provider_id", prov.provider_id)),
                        model_id=str(meta.get("model_id", prov.model_id(resolved_settings))),
                        provider_voice_id=str(meta.get("provider_voice_id", prov_voice)),
                        timing_kind=str(meta.get("timing_kind", "estimated")),  # type: ignore[arg-type]
                        request_id=meta.get("request_id"),
                        is_diagnostic_tone=False,
                    )
                except Exception:
                    pass
            break  # Only hit cache on the highest-priority configured provider; re-run if primary was skipped/rate-limited

    errors_seen: list[str] = []
    with low_priority_worker_context(low_priority=bool(getattr(resolved_settings, "low_priority_workers", True))):
        for prov in chain:
            if cancel_check and cancel_check():
                raise ProviderCancelledError("TTS cancelled by user", provider_id=prov.provider_id)
            if not prov.is_configured(resolved_settings):
                continue

            chunks = split_text_on_boundaries(
                speak_text,
                max_chars=getattr(prov, "max_chars_per_request", 4000),
            )
            if not chunks:
                chunks = [speak_text]

            chunk_dir = Path(tempfile.mkdtemp(prefix="clippy_ttschunks_", dir=str(out_wav.parent)))
            chunk_results: list[tuple[Path, list[TranscriptWord], str]] = []
            last_req_id: str | None = None
            last_prov_voice: str = voice_id
            prov_failed = False

            try:
                for c_idx, chunk_text in enumerate(chunks):
                    if cancel_check and cancel_check():
                        raise ProviderCancelledError("TTS cancelled by user", provider_id=prov.provider_id)

                    attempts = 2 if getattr(prov, "is_remote", False) else 1
                    p_res = None
                    synth_kwargs: dict[str, Any] = {
                        "voice_id": voice_id,
                        "speed": clamped_speed,
                        "settings": resolved_settings,
                        "cancel_check": cancel_check,
                    }
                    try:
                        sig_params = inspect.signature(prov.synthesize_chunk).parameters
                        has_var_kw = any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
                        )
                        if "language" in sig_params or has_var_kw:
                            synth_kwargs["language"] = resolved_lang
                        if "emotion" in sig_params or has_var_kw:
                            synth_kwargs["emotion"] = (emotion or "neutral").strip().lower()
                        if "voice_direction" in sig_params or has_var_kw:
                            synth_kwargs["voice_direction"] = (voice_direction or "").strip()
                    except Exception:
                        pass

                    for attempt in range(attempts):
                        try:
                            p_res = prov.synthesize_chunk(
                                chunk_text,
                                **synth_kwargs,
                            )
                            break
                        except ProviderCancelledError:
                            raise
                        except ProviderConfigError as exc:
                            errors_seen.append(f"{prov.provider_id}: {exc.sanitized_message}")
                            prov_failed = True
                            break
                        except ProviderRateLimitError as exc:
                            errors_seen.append(f"{prov.provider_id}: {exc.sanitized_message}")
                            if attempt == 0 and exc.retry_after and exc.retry_after <= 2.5:
                                time.sleep(exc.retry_after)
                                continue
                            prov_failed = True
                            break
                        except ProviderError as exc:
                            errors_seen.append(f"{prov.provider_id}: {exc.sanitized_message}")
                            if exc.retryable and attempt + 1 < attempts:
                                time.sleep(0.35 + (0.15 * (attempt + 1)))
                                continue
                            if not exc.fallback_allowed and len(chain) == 1:
                                raise
                            prov_failed = True
                            break
                        except Exception as exc:
                            errors_seen.append(f"{prov.provider_id}: {exc}")
                            prov_failed = True
                            break

                    if prov_failed or p_res is None:
                        break

                    c_wav = chunk_dir / f"c_{c_idx:03d}.wav"
                    c_dur, c_words = normalize_provider_audio_to_wav(
                        p_res,
                        c_wav,
                        eq_filter=profile.eq_filter,
                        cancel_check=cancel_check,
                    )
                    if not c_words or p_res.timing_kind != "provider_exact":
                        c_words = _proportional_words(chunk_text, c_dur)
                        c_kind = "estimated"
                    else:
                        c_kind = "provider_exact"
                    last_req_id = p_res.request_id
                    last_prov_voice = p_res.provider_voice_id or last_prov_voice
                    chunk_results.append((c_wav, c_words, c_kind))

                if prov_failed or len(chunk_results) != len(chunks):
                    continue

                if len(chunk_results) == 1:
                    single_wav, single_words, single_kind = chunk_results[0]
                    total_dur = probe_wav_duration(single_wav)
                    words = single_words
                    timing_kind = single_kind
                    os.replace(single_wav, out_wav)
                else:
                    total_dur, words, timing_kind = _merge_chunk_wavs(chunk_results, out_wav, chunks)

                model_used = prov.model_id(resolved_settings)
                engine_label = f"{prov.provider_id}:{last_prov_voice}"
                record_provider_outcome(
                    prov.provider_id,
                    ProviderState.AVAILABLE,
                    reason=f"Synthesized {total_dur:.1f}s ({timing_kind})",
                )

                result = SynthesizedSpeech(
                    wav_path=out_wav,
                    duration=total_dur,
                    words=words,
                    voice_id=voice_id,
                    engine_voice=engine_label,
                    provider_id=prov.provider_id,
                    model_id=model_used,
                    provider_voice_id=last_prov_voice,
                    timing_kind=timing_kind,  # type: ignore[arg-type]
                    request_id=last_req_id,
                    is_diagnostic_tone=False,
                )

                if cache_enabled and out_wav.is_file():
                    try:
                        tts_cache_dir.mkdir(parents=True, exist_ok=True)
                        prov_voice_key = resolve_provider_voice(prov.provider_id, voice_id, settings=resolved_settings) or voice_id
                        ckey = short_hash(
                            hash_dict(
                                {
                                    "text_hash": text_hash,
                                    "provider": prov.provider_id,
                                    "model": model_used,
                                    "provider_voice": prov_voice_key,
                                    "voice_id": voice_id,
                                    "language": resolved_lang,
                                    "speed": round(clamped_speed, 3),
                                    "sr": 48000,
                                    "ch": 2,
                                    "ver": "tts-v5-hi-voices",
                                }
                            ),
                            length=16,
                        )
                        c_wav = tts_cache_dir / f"{ckey}.wav"
                        c_meta = tts_cache_dir / f"{ckey}.json"
                        tmp_w = tts_cache_dir / f".{ckey}.wav.part"
                        tmp_m = tts_cache_dir / f".{ckey}.json.part"
                        tmp_w.write_bytes(out_wav.read_bytes())
                        tmp_m.write_text(
                            json.dumps(
                                {
                                    "duration": result.duration,
                                    "engine_voice": result.engine_voice,
                                    "provider_id": result.provider_id,
                                    "model_id": result.model_id,
                                    "provider_voice_id": result.provider_voice_id,
                                    "timing_kind": result.timing_kind,
                                    "request_id": result.request_id,
                                    "is_diagnostic_tone": False,
                                    "words": [w.model_dump(mode="json") for w in result.words],
                                }
                            ),
                            encoding="utf-8",
                        )
                        os.replace(tmp_w, c_wav)
                        os.replace(tmp_m, c_meta)
                    except Exception:
                        pass

                return result
            finally:
                import shutil as _shutil

                _shutil.rmtree(chunk_dir, ignore_errors=True)

    detail = "; ".join(errors_seen) if errors_seen else "No cloud or local speech engine available"
    raise ProviderUnavailableError(
        f"All TTS providers failed ({detail}). Configure VIRALCUT_FISH_API_KEY / VIRALCUT_OPENROUTER_API_KEY or run on Windows / install kokoro-onnx.",
        provider_id="tts",
    )
