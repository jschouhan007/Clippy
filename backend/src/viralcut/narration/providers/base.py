"""Shared contracts, voice mapping, safe boundary chunking, and FFmpeg WAV normalization."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from viralcut.core.config import Settings
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.logging import get_logger
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.schemas import NarratorVoiceId, TimingKind
from viralcut.providers.errors import ProviderCancelledError, ProviderMalformedResponseError

_logger = get_logger("narration.providers.base")

CancelCheckFn = Callable[[], bool]

# Canonical expressive acting profiles shared across Fish Audio S3 Pro, HeyGen,
# Kokoro ONNX, and Windows TTS. Speed & pitch vary delivery across every engine;
# `fish_direction` gives Fish Audio S3 Pro vivid line-by-line acting cues;
# `audio_fx` applies subtle natural EQ/dynamics so even non-instructed engines
# sound distinct between whispers, villain threats, hype action, and heartbreak.
EMOTION_PROFILES: dict[str, dict[str, Any]] = {
    "neutral": {
        "speed_mult": 1.00,
        "pitch_semitones": 0.0,
        "fish_direction": "Deliver naturally with engaging storyteller inflection and clear pacing.",
        "audio_fx": "",
    },
    "hype": {
        "speed_mult": 1.11,
        "pitch_semitones": 0.6,
        "fish_direction": "Deliver with explosive hype, punchy high energy, rising excitement, and sharp emphasis on key words.",
        "audio_fx": "equalizer=f=3400:t=q:w=1.2:g=2.4,volume=1.4dB",
    },
    "angry": {
        "speed_mult": 1.08,
        "pitch_semitones": 0.25,
        "fish_direction": "Deliver with fierce anger, gritty vocal tension, clipped aggressive consonants, and sharp intensity.",
        "audio_fx": "equalizer=f=2400:t=q:w=1.1:g=2.8,acompressor=threshold=-22dB:ratio=3.2:attack=5:release=60,volume=1.8dB",
    },
    "shock": {
        "speed_mult": 1.06,
        "pitch_semitones": 0.8,
        "fish_direction": "Deliver with sudden stunned shock, sharp gasp energy, wide pitch lift, and urgent disbelief.",
        "audio_fx": "equalizer=f=3800:t=q:w=1.3:g=2.0,volume=1.0dB",
    },
    "dramatic": {
        "speed_mult": 0.94,
        "pitch_semitones": -0.45,
        "fish_direction": "Deliver with cinematic movie-trailer weight, deliberate pauses, rising tension, and commanding gravitas.",
        "audio_fx": "equalizer=f=130:t=q:w=1.1:g=2.4,equalizer=f=2900:t=q:w=1.3:g=1.4",
    },
    "mystery": {
        "speed_mult": 0.93,
        "pitch_semitones": -0.75,
        "fish_direction": "Deliver in an eerie, suspenseful, hushed low tone with intrigued slow pacing and quiet tension.",
        "audio_fx": "equalizer=f=150:t=q:w=1.2:g=2.0,highshelf=f=5500:g=-1.8",
    },
    "villain": {
        "speed_mult": 0.91,
        "pitch_semitones": -1.2,
        "fish_direction": "Deliver coldly and menacingly like a ruthless anime villain — slow, calculating, dark smug authority.",
        "audio_fx": "equalizer=f=115:t=q:w=1.0:g=3.0,equalizer=f=2800:t=q:w=1.4:g=1.2,acompressor=threshold=-20dB:ratio=2.8:attack=10:release=110",
    },
    "whisper": {
        "speed_mult": 0.89,
        "pitch_semitones": -0.35,
        "fish_direction": "Deliver in a hushed, breathless, intimate whisper full of secrecy, suspense, or quiet dread.",
        "audio_fx": "highpass=f=140,lowpass=f=5200,equalizer=f=3200:t=q:w=1.5:g=1.6,volume=-2.2dB",
    },
    "sad": {
        "speed_mult": 0.88,
        "pitch_semitones": -0.55,
        "fish_direction": "Deliver softly with genuine sorrow, fragile vulnerability, gentle slowing pauses, and heartfelt emotion.",
        "audio_fx": "highshelf=f=4500:g=-2.2,equalizer=f=220:t=q:w=1.1:g=1.6,volume=-1.0dB",
    },
    "emotional": {
        "speed_mult": 0.92,
        "pitch_semitones": -0.2,
        "fish_direction": "Deliver with deep heartfelt emotion, warm sincerity, natural breathing pauses, and moving storytelling.",
        "audio_fx": "equalizer=f=210:t=q:w=1.1:g=1.8,equalizer=f=3000:t=q:w=1.4:g=1.0",
    },
    "comedy": {
        "speed_mult": 1.06,
        "pitch_semitones": 0.45,
        "fish_direction": "Deliver with playful witty comedic timing, deadpan-to-amused bounce, and lively sarcastic charm.",
        "audio_fx": "equalizer=f=3100:t=q:w=1.2:g=1.6",
    },
}

_EMOTION_ALIASES: dict[str, str] = {
    "anger": "angry",
    "furious": "angry",
    "rage": "angry",
    "sadness": "sad",
    "heartbroken": "sad",
    "cry": "sad",
    "crying": "sad",
    "fear": "whisper",
    "scared": "whisper",
    "terrified": "whisper",
    "suspense": "mystery",
    "eerie": "mystery",
    "intense": "dramatic",
    "epic": "dramatic",
    "tense": "dramatic",
    "excited": "hype",
    "sarcastic": "comedy",
    "funny": "comedy",
    "warm": "emotional",
    "dark": "villain",
    "cold": "villain",
    "menacing": "villain",
    "surprised": "shock",
}


def resolve_emotion_key(emotion: str | None) -> str:
    raw = re.sub(r"[^a-z]+", "", (emotion or "neutral").strip().lower())
    if raw in EMOTION_PROFILES:
        return raw
    return _EMOTION_ALIASES.get(raw, "neutral")


def resolve_emotion_profile(emotion: str | None) -> dict[str, Any]:
    return EMOTION_PROFILES[resolve_emotion_key(emotion)]

# Documented public preset defaults (never invent unknown IDs).
# OpenRouter catalogue / custom voice reference mappings can be supplied via
# VIRALCUT_TTS_VOICE_MAP_JSON='{"fish_audio":{"male_deep":"..."}, "heygen_openrouter":{"female_story":"nadine"}}'.
# Verified live OpenRouter HeyGen Voice Turbo FREE enum:
# https://openrouter.ai/api/v1/audio/speech/models -> heygen/heygen-voice-1-turbo:free
HEYGEN_FREE_VOICES: tuple[tuple[str, str, str, str], ...] = (
    ("nadine", "Nadine (HeyGen Free)", "female", "Warm expressive female narrator"),
    ("tabitha", "Tabitha (HeyGen Free)", "female", "Crisp bright female storyteller"),
    ("noelle", "Noelle (HeyGen Free)", "female", "Smooth cinematic female lead"),
    ("meredith", "Meredith (HeyGen Free)", "female", "Clear poised documentary female"),
    ("sabrina", "Sabrina (HeyGen Free)", "female", "Friendly conversational female"),
    ("bram", "Bram (HeyGen Free)", "male", "Deep commanding dramatic male"),
    ("gareth", "Gareth (HeyGen Free)", "male", "Refined poised male narrator"),
    ("lucian", "Lucian (HeyGen Free)", "male", "Dark smooth villain/mystery male"),
    ("weston", "Weston (HeyGen Free)", "male", "Energetic punchy hype male"),
    ("vincent", "Vincent (HeyGen Free)", "male", "Natural casual male host"),
)
HEYGEN_FREE_VOICE_IDS: set[str] = {vid for vid, _, _, _ in HEYGEN_FREE_VOICES}

# Fish Audio S3 Pro / S2.1 Pro (Free) accept open-ended style instructions on OpenRouter
FISH_VOICE_PERSONAS: tuple[tuple[str, str, str, str, str], ...] = (
    ("default", "Fish Default (Auto)", "male", "Balanced natural storyteller", "Speak clearly with natural, engaging short-form storytelling pacing."),
    ("deep_narrator", "Fish Deep Dramatic", "male", "Deep intense movie-trailer male", "Speak with a deep, dramatic, gripping documentary voice full of suspense."),
    ("hype_action", "Fish Hype Action", "male", "High-energy viral shonen recap", "Speak with high energy, punchy emphasis, and fast exciting action-recap pacing."),
    ("villain_dark", "Fish Dark Villain", "male", "Cold menacing antagonist tone", "Speak slowly with a cold, menacing, low-pitched villainous tone and subtle tension."),
    ("anime_mc", "Fish Anime MC", "male", "Young determined hero voice", "Speak with youthful determination, confident energy, and expressive anime protagonist emotion."),
    ("calm_doc", "Fish Calm Host", "male", "Smooth relaxed commentary male", "Speak calmly, warmly, and clearly like a thoughtful video essay host."),
    ("female_story", "Fish Female Story", "female", "Expressive dramatic female narrator", "Speak with an expressive, captivating female storyteller voice full of natural emotion."),
    ("female_warm", "Fish Female Warm", "female", "Warm soothing female lead", "Speak gently and warmly with clear, natural conversational female delivery."),
    ("female_sharp", "Fish Female Lead", "female", "Bold energetic female hero", "Speak with confident, sharp, spirited young female protagonist energy."),
    ("hindi_story", "Fish Hindi Storyteller", "male", "Natural Hindi (हिन्दी) narrator", "Speak naturally in crisp conversational Hindi (हिन्दी) with engaging storyteller pacing and emotion."),
)
FISH_PERSONA_MAP: dict[str, tuple[str, str, str, str]] = {
    pid: (label, gender, tag, instr) for pid, label, gender, tag, instr in FISH_VOICE_PERSONAS
}

_DEFAULT_FISH_DIRECT_VOICES: dict[NarratorVoiceId, str] = {}
_DEFAULT_FISH_OPENROUTER_VOICES: dict[NarratorVoiceId, str] = {
    "male_deep": "default",
    "male_hype": "default",
    "male_natural": "default",
    "male_british": "default",
    "female_story": "default",
    "female_warm": "default",
}
_DEFAULT_HEYGEN_VOICES: dict[NarratorVoiceId, str] = {
    "male_deep": "bram",
    "male_hype": "weston",
    "male_natural": "vincent",
    "male_british": "gareth",
    "female_story": "nadine",
    "female_warm": "sabrina",
}

_CATALOGUE_LOCK = threading.Lock()
_CATALOGUE_CACHE: dict[str, tuple[float, list[str]]] = {}


@dataclass
class ProviderAudioResult:
    """Validated audio payload + provenance returned by any TTS provider adapter."""

    audio_bytes: bytes
    source_format: Literal["wav", "pcm", "mp3", "ogg"]
    sample_rate: int
    channels: int
    provider_id: str
    model_id: str
    provider_voice_id: str
    word_timings: list[TranscriptWord] = field(default_factory=list)
    timing_kind: TimingKind = "estimated"
    duration_seconds: float | None = None
    request_id: str | None = None


class TTSProviderAdapter(Protocol):
    """Contract shared by remote and local TTS engines."""

    provider_id: str
    is_remote: bool
    max_chars_per_request: int

    def model_id(self, settings: Settings) -> str: ...

    def is_configured(self, settings: Settings) -> bool: ...

    def synthesize_chunk(
        self,
        text: str,
        *,
        voice_id: NarratorVoiceId,
        speed: float,
        settings: Settings,
        cancel_check: CancelCheckFn | None = None,
        language: str = "en",
        emotion: str = "neutral",
        voice_direction: str = "",
    ) -> ProviderAudioResult: ...


def split_text_on_boundaries(text: str, *, max_chars: int = 4500) -> list[str]:
    """Split text on paragraph, sentence, then word boundaries without cutting words."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        return []
    limit = max(60, int(max_chars))
    if len(clean) <= limit:
        return [clean]

    sentences = [s.strip() for s in re.split(r"(?<=[.!?…。।])\s+", clean) if s.strip()]
    if not sentences:
        sentences = [clean]

    chunks: list[str] = []
    current = ""
    for sent in sentences:
        if len(sent) > limit:
            if current:
                chunks.append(current)
                current = ""
            # Word-boundary split for ultra-long run-on sentences
            words = sent.split(" ")
            sub = ""
            for word in words:
                if len(word) > limit:
                    if sub:
                        chunks.append(sub)
                        sub = ""
                    # Defensive fallback for single unbroken token > limit
                    for i in range(0, len(word), limit):
                        chunks.append(word[i : i + limit])
                    continue
                cand = f"{sub} {word}".strip() if sub else word
                if len(cand) <= limit:
                    sub = cand
                else:
                    if sub:
                        chunks.append(sub)
                    sub = word
            if sub:
                chunks.append(sub)
            continue

        cand = f"{current} {sent}".strip() if current else sent
        if len(cand) <= limit:
            current = cand
        else:
            if current:
                chunks.append(current)
            current = sent
    if current:
        chunks.append(current)
    return chunks


def _fetch_openrouter_speech_voices(
    model_slug: str,
    *,
    api_key: str,
    base_url: str,
    timeout: float = 8.0,
) -> list[str]:
    """Best-effort cached lookup of documented OpenRouter speech voices for ``model_slug``."""
    cache_key = f"{base_url}|{model_slug}"
    now = time.monotonic()
    with _CATALOGUE_LOCK:
        cached = _CATALOGUE_CACHE.get(cache_key)
        if cached and now - cached[0] < 1800.0:
            return list(cached[1])

    try:
        import httpx

        url = f"{base_url.rstrip('/')}/audio/speech/models/{model_slug}"
        headers = {"Authorization": f"Bearer {api_key}"}
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url, headers=headers)
            if resp.status_code != 200:
                return []
            data = resp.json()
        voices: list[str] = []
        raw_list = data.get("voices") or data.get("data", {}).get("voices") if isinstance(data, dict) else None
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, str) and item.strip():
                    voices.append(item.strip())
                elif isinstance(item, dict) and item.get("id"):
                    voices.append(str(item["id"]).strip())
        with _CATALOGUE_LOCK:
            _CATALOGUE_CACHE[cache_key] = (now, voices)
        return voices
    except Exception:
        return []


def resolve_provider_voice(
    provider_id: str,
    voice_id: NarratorVoiceId,
    *,
    settings: Settings | None = None,
    direct_mode: bool = False,
) -> str | None:
    """Map Clippy's internal voice profile to a documented/configured provider voice ID.

    Returns ``None`` if no explicit/default provider voice reference is required
    (e.g. Fish Audio direct accepts omitted ``reference_id`` -> default S3 Pro speaker).
    """
    raw_override = os.environ.get("VIRALCUT_TTS_VOICE_MAP_JSON", "").strip()
    if raw_override:
        try:
            mapping = json.loads(raw_override)
            if isinstance(mapping, dict):
                prov_map = mapping.get(provider_id)
                if isinstance(prov_map, dict) and prov_map.get(voice_id):
                    return str(prov_map[voice_id]).strip()
        except Exception:
            _logger.debug("Ignoring malformed VIRALCUT_TTS_VOICE_MAP_JSON override")

    if provider_id == "fish_audio":
        if isinstance(voice_id, str) and voice_id.startswith("fish:"):
            # OpenRouter Fish uses "default" voice + persona instructions
            return "default"
        if direct_mode:
            return _DEFAULT_FISH_DIRECT_VOICES.get(voice_id)
        return _DEFAULT_FISH_OPENROUTER_VOICES.get(voice_id, "default")

    if provider_id == "heygen_openrouter":
        if isinstance(voice_id, str) and voice_id.startswith("heygen:"):
            raw_name = voice_id.split(":", 1)[1].strip().lower()
            if raw_name in HEYGEN_FREE_VOICE_IDS:
                return raw_name
        default_pick = _DEFAULT_HEYGEN_VOICES.get(voice_id, "nadine")
        # If OpenRouter key & non-local mode allow, validate against cached voice catalogue
        if settings and not settings.local_only:
            or_key = settings.resolved_openrouter_api_key()
            model_base = (settings.tts_heygen_model or "heygen/heygen-voice-1-turbo:free").split(":", 1)[0]
            if or_key and _CATALOGUE_CACHE.get(f"{settings.openrouter_base_url or 'https://openrouter.ai/api/v1'}|{model_base}"):
                known = _CATALOGUE_CACHE[f"{settings.openrouter_base_url or 'https://openrouter.ai/api/v1'}|{model_base}"][1]
                if known and default_pick not in known:
                    return known[0]
        return default_pick

    return None


def parse_retry_after(headers: Any) -> float | None:
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return None
    try:
        return max(0.0, min(30.0, float(raw)))
    except Exception:
        return None


def wrap_pcm_as_wav(
    pcm_bytes: bytes,
    *,
    sample_rate: int = 44100,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    """Wrap raw linear PCM s16le bytes into a valid RIFF WAV container in memory."""
    import io

    if not pcm_bytes or len(pcm_bytes) < channels * sample_width * 10:
        raise ProviderMalformedResponseError("Raw PCM response too short to be valid speech audio")
    # Trim trailing incomplete frame if odd byte count
    frame_bytes = channels * sample_width
    usable_len = (len(pcm_bytes) // frame_bytes) * frame_bytes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(max(1, int(channels)))
        wf.setsampwidth(max(1, int(sample_width)))
        wf.setframerate(max(8000, int(sample_rate)))
        wf.writeframes(pcm_bytes[:usable_len])
    return buf.getvalue()


def normalize_provider_audio_to_wav(
    result: ProviderAudioResult,
    out_wav: Path,
    *,
    eq_filter: str = "",
    target_sample_rate: int = 48000,
    target_channels: int = 2,
    cancel_check: CancelCheckFn | None = None,
) -> tuple[float, list[TranscriptWord]]:
    """Decode & normalize provider audio into canonical stereo 48kHz PCM WAV atomically."""
    if cancel_check and cancel_check():
        raise ProviderCancelledError(provider_id=result.provider_id)

    payload = result.audio_bytes
    if result.source_format == "pcm":
        payload = wrap_pcm_as_wav(
            payload,
            sample_rate=result.sample_rate or 44100,
            channels=result.channels or 1,
            sample_width=2,
        )
        in_suffix = ".wav"
    else:
        in_suffix = f".{result.source_format}"

    if not payload or len(payload) < 64:
        raise ProviderMalformedResponseError(
            f"{result.provider_id} returned empty audio buffer",
            provider_id=result.provider_id,
        )

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    raw_in = out_wav.with_name(f".tts_in_{os.getpid()}_{id(result)}{in_suffix}")
    tmp_out = out_wav.with_name(f".tts_norm_{os.getpid()}_{id(result)}.wav")
    try:
        raw_in.write_bytes(payload)
        filters: list[str] = [f"aresample={target_sample_rate}"]
        if eq_filter:
            filters.append(eq_filter)
        filters.append("silenceremove=start_periods=1:start_threshold=-55dB:start_silence=0.03")
        filters.append("loudnorm=I=-14:TP=-1.5:LRA=9")

        run_ffmpeg(
            [
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(raw_in),
                "-af",
                ",".join(filters),
                "-ac",
                str(target_channels),
                "-ar",
                str(target_sample_rate),
                "-c:a",
                "pcm_s16le",
                str(tmp_out),
            ]
        )
        if not tmp_out.is_file() or tmp_out.stat().st_size < 128:
            raise ProviderMalformedResponseError(
                f"{result.provider_id} normalized WAV was empty or unreadable",
                provider_id=result.provider_id,
            )
        with wave.open(str(tmp_out), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            ch = wf.getnchannels()
            if frames <= 0 or ch != target_channels or rate != target_sample_rate:
                raise ProviderMalformedResponseError(
                    f"Normalized audio metadata mismatch (frames={frames}, ch={ch}, rate={rate})",
                    provider_id=result.provider_id,
                )
            dur = round(frames / float(rate), 4)
        if dur < 0.08:
            raise ProviderMalformedResponseError(
                f"{result.provider_id} synthesized audio too short ({dur}s)",
                provider_id=result.provider_id,
            )
        os.replace(tmp_out, out_wav)
        return dur, list(result.word_timings)
    finally:
        for p in (raw_in, tmp_out):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
