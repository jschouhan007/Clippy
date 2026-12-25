"""Studio 3 Unified Voice Engine: Reuses Studio 2 TTS + Pitch/Pause + Pronunciation Dict + Whisper Alignment.

Implements Section 7 of the Studio 3 spec:
- Reuses ``viralcut.narration.tts.synthesize_speech_with_timings`` (Fish S3 Pro,
  HeyGen Voice Turbo, Kokoro ONNX, Windows Speech) behind a single contract:
  ``synthesize(text, voice, speed, emotion, pitch_semitones, language) -> wav``.
- Filters selectable voices by language support (EN, HI, Hinglish).
- Applies a persisted pronunciation dictionary before synthesis without modifying captions.
- Applies duration-preserving semitone pitch shifting via FFmpeg when requested.
- Falls back to Whisper word-level alignment whenever the TTS engine returns estimated
  timings so captions stay tightly synced to spoken audio.
- Caches audio per line and builds a gap-paused combined preview WAV track.
"""

from __future__ import annotations

import json
import os
import re
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.config import Settings, get_settings
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.languages import contains_devanagari
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_cpu_thread_budget, low_priority_worker_context
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.schemas import NarratorVoiceId
from viralcut.narration.providers.base import (
    FISH_VOICE_PERSONAS,
    HEYGEN_FREE_VOICES,
    resolve_emotion_key,
    resolve_emotion_profile,
)
from viralcut.narration.tts import (
    list_narrator_voices,
    probe_wav_duration,
    synthesize_speech_with_timings,
)
from viralcut.providers.errors import ProviderCancelledError
from viralcut.studio3.schemas import (
    NarrationScript,
    ScriptWordTiming,
    Studio3Language,
)
from viralcut.studio3.storage import (
    get_studio3_job_dirs,
    is_studio3_cancelled,
    load_script,
    load_series_bible,
    load_studio3_job,
    save_script,
    save_series_bible,
    save_studio3_job,
    series_slug_from_title,
    update_studio3_job_status,
)

__all__ = [
    "Studio3VoiceError",
    "Studio3VoiceResult",
    "apply_pronunciation_dict",
    "list_voices_for_language",
    "synthesize",
    "synthesize_script_lines",
]

_logger = get_logger("studio3.voice")

_WHISPER_ALIGN_LOCK = threading.Lock()
_WHISPER_ALIGN_MODEL: Any = None

_VOICE_LANG_SUPPORT: dict[str, tuple[Studio3Language, ...]] = {
    "male_deep": ("en", "hi", "hinglish"),
    "male_hype": ("en", "hi", "hinglish"),
    "male_natural": ("en", "hi", "hinglish"),
    "male_british": ("en", "hinglish"),  # British persona focused on EN / Hinglish
    "female_story": ("en", "hi", "hinglish"),
    "female_warm": ("en", "hi", "hinglish"),
}

_EMOTION_SPEED_MULT: dict[str, float] = {
    "hype": 1.05,
    "anger": 1.04,
    "shock": 1.03,
    "comedy": 1.03,
    "emotional": 0.94,
    "sadness": 0.92,
    "mystery": 0.96,
}


class Studio3VoiceError(RuntimeError):
    """Raised when Studio 3 voice synthesis fails."""


class Studio3VoiceCancelledError(Studio3VoiceError):
    """Raised when user cancels voice synthesis."""


@dataclass(frozen=True)
class Studio3VoiceResult:
    wav_path: Path
    duration: float
    words: list[ScriptWordTiming]
    provider_id: str
    model_id: str
    timing_kind: str
    from_cache: bool = False


_VOICE_TONE_HINTS: dict[str, dict[str, str]] = {
    "male_deep": {"en": "Deep / Dramatic", "hi": "गहरी / दमदार (Deep)", "hinglish": "Deep / Intense"},
    "male_hype": {"en": "Hype / Energetic", "hi": "जोशीली / एनर्जेटिक (Hype)", "hinglish": "High-Energy / Hype"},
    "male_natural": {"en": "Natural / Casual", "hi": "नेचुरल / कहानीकार (Host)", "hinglish": "Natural Host"},
    "male_british": {"en": "British / Poised", "hi": "British Narrator", "hinglish": "Crisp British"},
    "female_story": {"en": "Expressive Story", "hi": "इमोशनल / एक्सप्रेसिव (Story)", "hinglish": "Expressive Story"},
    "female_warm": {"en": "Warm / Calm", "hi": "शांत / साफ़ (Warm)", "hinglish": "Warm / Clear"},
}


def list_voices_for_language(language: Studio3Language = "en") -> list[dict[str, Any]]:
    """Return built-in neural voices PLUS all live HeyGen Free & Fish Audio OpenRouter voices."""
    out: list[dict[str, Any]] = []
    for spec in list_narrator_voices():
        supported = _VOICE_LANG_SUPPORT.get(spec.id, ("en",))
        if language not in supported:
            continue
        item = spec.model_dump(mode="json")
        item["supported_languages"] = list(supported)
        item["provider_hint"] = "auto"
        item["tone_hint"] = _VOICE_TONE_HINTS.get(spec.id, {}).get(language, spec.tagline)
        out.append(item)

    # All 10 verified free HeyGen Voice Turbo voices on OpenRouter
    for vid, label, gender, tag in HEYGEN_FREE_VOICES:
        out.append(
            {
                "id": f"heygen:{vid}",
                "name": label,
                "gender": gender,
                "tagline": f"{tag} · heygen/heygen-voice-1-turbo:free",
                "sample_text": "Wait until you see what happens in the very next panel!",
                "sample_text_hi": "रुकिए, अगले ही पैनल में जो हुआ वो किसी ने नहीं सोचा था!",
                "available": True,
                "provider_hint": "heygen_openrouter",
                "supported_languages": ["en", "hi", "hinglish"],
                "tone_hint": f"HeyGen Free · {tag}",
            }
        )

    # All Fish Audio S3 Pro / S2.1 Pro style personas on OpenRouter
    for pid, label, gender, tag, _instr in FISH_VOICE_PERSONAS:
        out.append(
            {
                "id": f"fish:{pid}",
                "name": label,
                "gender": gender,
                "tagline": f"{tag} · fish-audio/s3-pro:free",
                "sample_text": "Wait until you see what happens in the very next panel!",
                "sample_text_hi": "रुकिए, अगले ही पैनल में जो हुआ वो किसी ने नहीं सोचा था!",
                "available": True,
                "provider_hint": "fish_audio",
                "supported_languages": ["en", "hi", "hinglish"],
                "tone_hint": f"Fish S3 Pro Free · {tag}",
            }
        )
    return out


def apply_pronunciation_dict(text: str, pronunciation_dict: dict[str, str] | None) -> str:
    """Replace character/term keys with phonetic spellings prior to TTS without altering display text."""
    out = text or ""
    if not pronunciation_dict or not out:
        return out
    # Sort longest key first so multi-word names match before sub-tokens
    for term in sorted(pronunciation_dict.keys(), key=lambda s: len(s), reverse=True):
        phonetic = (pronunciation_dict.get(term) or "").strip()
        clean_term = term.strip()
        if not clean_term or not phonetic:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(clean_term)}(?!\w)", re.IGNORECASE)
        out = pattern.sub(phonetic, out)
    return out


def _trim_tts_silence_wav(wav_path: Path, threshold_db: float = -44.0, pad_sec: float = 0.04) -> None:
    """Trim awkward leading/trailing dead air from synthesized WAV while preserving natural pads."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            n_ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if sw != 2 or sr <= 0 or not raw:
            return
        arr = np.frombuffer(raw, dtype=np.int16)
        frames = arr.reshape(-1, n_ch) if n_ch > 1 else arr.reshape(-1, 1)
        if len(frames) < int(sr * 0.35):
            return
        mono_abs = np.max(np.abs(frames.astype(np.float32)), axis=1) / 32768.0
        thresh = 10.0 ** (threshold_db / 20.0)
        loud = np.where(mono_abs > thresh)[0]
        if loud.size == 0:
            return
        pad = int(round(pad_sec * sr))
        start = max(0, int(loud[0]) - pad)
        end = min(len(frames), int(loud[-1]) + 1 + pad)
        # Only rewrite if trimming shaves at least 0.12s total
        if (len(frames) - (end - start)) < int(round(0.12 * sr)):
            return
        trimmed = frames[start:end]
        tmp_p = wav_path.with_name(f".trim_{os.getpid()}_{wav_path.name}")
        with wave.open(str(tmp_p), "wb") as wf_out:
            wf_out.setnchannels(n_ch)
            wf_out.setsampwidth(sw)
            wf_out.setframerate(sr)
            wf_out.writeframes(trimmed.tobytes())
        os.replace(tmp_p, wav_path)
    except Exception:
        pass


def _apply_pitch_shift_wav(
    src_wav: Path,
    dst_wav: Path,
    pitch_semitones: float,
    emotion_audio_fx: str = "",
) -> None:
    """Duration-invariant pitch shift + subtle emotion EQ/dynamics shaping via FFmpeg."""
    st = max(-6.0, min(6.0, float(pitch_semitones)))
    fx_clean = (emotion_audio_fx or "").strip().strip(",")
    if abs(st) < 0.15 and not fx_clean:
        if src_wav != dst_wav:
            dst_wav.write_bytes(src_wav.read_bytes())
        return
    parts: list[str] = []
    if abs(st) >= 0.15:
        factor = 2.0 ** (st / 12.0)
        inv_tempo = 1.0 / factor
        parts.append(f"asetrate=48000*{factor:.5f},aresample=48000,atempo={inv_tempo:.5f}")
    if fx_clean:
        parts.append(fx_clean)
    afilter = ",".join(parts)
    run_ffmpeg(
        [
            "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(src_wav),
            "-af", afilter,
            "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
            str(dst_wav),
        ]
    )


def _align_words_with_whisper(
    wav_path: Path,
    script_text: str,
    *,
    duration: float,
    language: Studio3Language,
    settings: Settings,
) -> tuple[list[ScriptWordTiming], bool]:
    """Use faster-whisper word timestamps when TTS engine did not supply exact word timings."""
    global _WHISPER_ALIGN_MODEL
    tokens = [t for t in re.split(r"\s+", (script_text or "").strip()) if t]
    if not tokens or duration < 0.35:
        return [], False

    try:
        from faster_whisper import WhisperModel
    except Exception:
        return [], False

    try:
        with _WHISPER_ALIGN_LOCK:
            if _WHISPER_ALIGN_MODEL is None:
                model_dir = settings.resolved_whisper_model_dir()
                model_dir.mkdir(parents=True, exist_ok=True)
                threads = max(1, min(2, get_cpu_thread_budget(getattr(settings, "cpu_threads", 0) or None)))
                _WHISPER_ALIGN_MODEL = WhisperModel(
                    "tiny",
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=threads,
                    download_root=str(model_dir),
                    local_files_only=bool(settings.whisper_local_files_only or settings.local_only),
                )
            model = _WHISPER_ALIGN_MODEL

        w_lang = "hi" if language == "hi" else ("en" if language == "en" else None)
        tx_kwargs: dict[str, Any] = {
            "language": w_lang,
            "word_timestamps": True,
            "vad_filter": False,
        }
        try:
            segments, _info = model.transcribe(str(wav_path), **tx_kwargs)
        except TypeError as exc:
            if "metadata_errors" not in str(exc):
                raise
            from viralcut.transcription.whisper import _decode_pcm16_wav_fallback

            wav_arr = _decode_pcm16_wav_fallback(wav_path)
            if wav_arr is None:
                raise
            segments, _info = model.transcribe(wav_arr, **tx_kwargs)
        detected_words: list[tuple[float, float]] = []
        for seg in segments:
            for w in (getattr(seg, "words", None) or []):
                ws = max(0.0, float(getattr(w, "start", 0.0)))
                we = max(ws + 0.03, float(getattr(w, "end", ws + 0.08)))
                detected_words.append((ws, min(duration, we)))

        if len(detected_words) < max(1, len(tokens) // 2):
            return [], False

        aligned: list[ScriptWordTiming] = []
        n_det = len(detected_words)
        n_tok = len(tokens)
        for i, tok in enumerate(tokens):
            d_idx = min(n_det - 1, int(round(i * (n_det - 1) / float(max(1, n_tok - 1))))) if n_tok > 1 else 0
            ws, we = detected_words[d_idx]
            if aligned and ws < aligned[-1].end:
                ws = min(duration, aligned[-1].end)
                we = max(ws + 0.03, min(duration, we))
            aligned.append(ScriptWordTiming(text=tok, start=round(ws, 3), end=round(we, 3)))
        return aligned, True
    except Exception as exc:
        _logger.debug("Whisper alignment skipped (%s); keeping TTS timings.", exc)
        return [], False


def synthesize(
    text: str,
    *,
    voice: str = "male_deep",
    speed: float = 1.04,
    emotion: str = "neutral",
    voice_direction: str = "",
    pitch_semitones: float = 0.0,
    language: Studio3Language = "en",
    preferred_provider: str | None = None,
    pronunciation_dict: dict[str, str] | None = None,
    out_wav: Path,
    settings: Settings | None = None,
    cancel_check: Any = None,
    skip_word_align: bool = False,
) -> Studio3VoiceResult:
    """Unified Studio 3 voice synthesis contract wrapping existing TTS + Whisper timing."""
    cfg = settings or get_settings()
    clean_display = (text or "").strip()
    if not clean_display:
        raise Studio3VoiceError("Cannot synthesize empty narration line.")

    spoken_text = apply_pronunciation_dict(clean_display, pronunciation_dict)
    valid_voices = {v["id"] for v in list_voices_for_language(language)}
    eff_voice: NarratorVoiceId = (
        voice if voice in valid_voices else ("male_deep" if "male_deep" in valid_voices else next(iter(valid_voices)))  # type: ignore[assignment]
    )
    emo_key = resolve_emotion_key(emotion)
    emo_prof = resolve_emotion_profile(emo_key)
    clean_dir = (voice_direction or "").strip()
    eff_speed = max(0.75, min(1.50, float(speed) * float(emo_prof["speed_mult"])))
    eff_pitch = max(-6.0, min(6.0, float(pitch_semitones) + float(emo_prof["pitch_semitones"])))
    emo_audio_fx = str(emo_prof.get("audio_fx") or "")
    # Use Hindi TTS whenever Hindi is selected OR text contains Devanagari characters
    tts_lang = "hi" if (language == "hi" or contains_devanagari(spoken_text)) else "en"
    if isinstance(eff_voice, str) and eff_voice.startswith("heygen:"):
        pref_prov: str | None = "heygen_openrouter"
    elif isinstance(eff_voice, str) and eff_voice.startswith("fish:"):
        pref_prov = "fish_audio"
    else:
        pref_prov = None if (not preferred_provider or preferred_provider == "auto") else preferred_provider

    # Line-level Studio 3 WAV + JSON cache (includes emotion + acting direction + pitch + pronunciation)
    cache_key = short_hash(
        hash_dict(
            {
                "spoken": spoken_text,
                "display": clean_display,
                "voice": eff_voice,
                "emotion": emo_key,
                "direction": clean_dir,
                "speed": round(eff_speed, 3),
                "pitch": round(eff_pitch, 2),
                "lang": language,
                "tts_lang": tts_lang,
                "provider": pref_prov or "auto",
                "ver": "s3_v3_expressive",
            }
        ),
        length=14,
    )
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cached_wav = out_wav.with_name(f"{out_wav.stem}_{cache_key}.wav")
    cached_meta = cached_wav.with_suffix(".json")

    if cached_wav.is_file() and cached_meta.is_file():
        try:
            meta = json.loads(cached_meta.read_text(encoding="utf-8"))
            words = [ScriptWordTiming.model_validate(w) for w in meta.get("words", [])]
            if out_wav != cached_wav:
                out_wav.write_bytes(cached_wav.read_bytes())
            return Studio3VoiceResult(
                wav_path=out_wav,
                duration=float(meta["duration"]),
                words=words,
                provider_id=str(meta.get("provider_id", "cached")),
                model_id=str(meta.get("model_id", "")),
                timing_kind=str(meta.get("timing_kind", "estimated")),
                from_cache=True,
            )
        except Exception:
            pass

    raw_tmp = out_wav.with_name(f".raw_{out_wav.stem}_{cache_key}.wav")
    try:
        speech = synthesize_speech_with_timings(
            spoken_text,
            raw_tmp,
            voice_id=eff_voice,
            language=tts_lang,  # type: ignore[arg-type]
            speed=eff_speed,
            emotion=emo_key,
            voice_direction=clean_dir,
            settings=cfg,
            preferred_provider=pref_prov,
            cancel_check=cancel_check,
        )
        _apply_pitch_shift_wav(raw_tmp, cached_wav, eff_pitch, emotion_audio_fx=emo_audio_fx)
        _trim_tts_silence_wav(cached_wav)
        dur = probe_wav_duration(cached_wav)

        # Map display words cleanly to timestamps (provider_exact -> Whisper aligner -> proportional fallback)
        timing_kind = speech.timing_kind
        display_tokens = [t for t in re.split(r"\s+", clean_display) if t]
        words_out: list[ScriptWordTiming] = []

        if skip_word_align:
            if speech.words and len(speech.words) >= max(1, len(display_tokens) // 2):
                n_sw = len(speech.words)
                n_dt = len(display_tokens)
                for i, tok in enumerate(display_tokens):
                    si = min(n_sw - 1, int(round(i * (n_sw - 1) / float(max(1, n_dt - 1))))) if n_dt > 1 else 0
                    w_item = speech.words[si]
                    words_out.append(ScriptWordTiming(text=tok, start=round(w_item.start, 3), end=round(min(dur, w_item.end), 3)))
        elif speech.timing_kind == "provider_exact" and len(speech.words) >= max(1, len(display_tokens) // 2):
            n_sw = len(speech.words)
            n_dt = len(display_tokens)
            for i, tok in enumerate(display_tokens):
                si = min(n_sw - 1, int(round(i * (n_sw - 1) / float(max(1, n_dt - 1))))) if n_dt > 1 else 0
                w_item: TranscriptWord = speech.words[si]
                words_out.append(ScriptWordTiming(text=tok, start=round(w_item.start, 3), end=round(min(dur, w_item.end), 3)))
        else:
            aligned, ok_whisper = _align_words_with_whisper(
                cached_wav,
                clean_display,
                duration=dur,
                language=language,
                settings=cfg,
            )
            if ok_whisper and aligned:
                words_out = aligned
                timing_kind = "whisper_aligned"
            elif speech.words:
                n_sw = len(speech.words)
                n_dt = len(display_tokens)
                for i, tok in enumerate(display_tokens):
                    si = min(n_sw - 1, int(round(i * (n_sw - 1) / float(max(1, n_dt - 1))))) if n_dt > 1 else 0
                    w_item = speech.words[si]
                    words_out.append(ScriptWordTiming(text=tok, start=round(w_item.start, 3), end=round(min(dur, w_item.end), 3)))

        if not words_out and display_tokens:
            step = dur / float(len(display_tokens))
            words_out = [
                ScriptWordTiming(text=tok, start=round(i * step, 3), end=round((i + 1) * step, 3))
                for i, tok in enumerate(display_tokens)
            ]

        cached_meta.write_text(
            json.dumps(
                {
                    "duration": dur,
                    "provider_id": speech.provider_id,
                    "model_id": speech.model_id,
                    "timing_kind": timing_kind,
                    "words": [w.model_dump(mode="json") for w in words_out],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        if out_wav != cached_wav:
            out_wav.write_bytes(cached_wav.read_bytes())

        return Studio3VoiceResult(
            wav_path=out_wav,
            duration=dur,
            words=words_out,
            provider_id=speech.provider_id,
            model_id=speech.model_id,
            timing_kind=timing_kind,
            from_cache=False,
        )
    finally:
        raw_tmp.unlink(missing_ok=True)


def _merge_line_wavs(script: NarrationScript, preview_wav: Path) -> float:
    """Concatenate voiced script lines with each line's ``pause_after_sec`` into one WAV."""
    sample_rate = 48000
    pcm_chunks: list[np.ndarray] = []
    total_dur = 0.0

    for line in script.lines:
        if not line.audio_path or not Path(line.audio_path).is_file():
            continue
        with wave.open(line.audio_path, "rb") as wf:
            ch = wf.getnchannels()
            raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
            if ch == 1:
                stereo = np.repeat(raw, 2)
            elif ch > 2:
                stereo = raw.reshape(-1, ch)[:, :2].reshape(-1)
            else:
                stereo = raw
        if stereo.size > 0:
            pcm_chunks.append(stereo)
            total_dur += stereo.size / float(2 * sample_rate)
        if line.pause_after_sec > 0.01:
            sil_samples = int(round(line.pause_after_sec * sample_rate))
            pcm_chunks.append(np.zeros((sil_samples * 2,), dtype=np.int16))
            total_dur += sil_samples / float(sample_rate)

    if not pcm_chunks:
        return 0.0
    combined = np.concatenate(pcm_chunks)
    tmp = preview_wav.with_name(f".{preview_wav.name}.tmp")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(combined.tobytes())
    os.replace(tmp, preview_wav)
    return round(total_dur, 3)


def synthesize_script_lines(
    job_id: str,
    *,
    line_ids: list[str] | None = None,
    voice_id: str | None = None,
    voice_engine: str | None = None,
    voice_speed: float | None = None,
    voice_pitch_semitones: float | None = None,
    voice_mode: str | None = None,
    character_voices: dict[str, str] | None = None,
    pronunciation_dict: dict[str, str] | None = None,
    skip_word_align: bool = False,
    settings: Settings | None = None,
) -> NarrationScript:
    """Synthesize requested lines (or all lines) of ``script.json`` and build combined preview WAV."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    script = load_script(job_id, cfg)
    if job is None or script is None:
        raise Studio3VoiceError(f"Script for job {job_id!r} not found.")

    if voice_id is not None:
        script.voice_id = voice_id
        job.settings.voice_id = voice_id
    if voice_engine is not None:
        script.voice_engine = voice_engine
        job.settings.voice_engine = voice_engine
    if voice_speed is not None:
        script.voice_speed = voice_speed
        job.settings.voice_speed = voice_speed
    if voice_pitch_semitones is not None:
        script.voice_pitch_semitones = voice_pitch_semitones
        job.settings.voice_pitch_semitones = voice_pitch_semitones
    if voice_mode in {"single_narrator", "multi_character"}:
        script.voice_mode = voice_mode  # type: ignore[assignment]
        job.settings.voice_mode = voice_mode  # type: ignore[assignment]
    if character_voices is not None:
        script.character_voices = dict(character_voices)
    if pronunciation_dict is not None:
        script.pronunciation_dict = dict(pronunciation_dict)
        slug = series_slug_from_title(job.source_attribution.title or job.name)
        bible = load_series_bible(slug, cfg)
        if bible is not None:
            bible.pronunciation_dict = dict(pronunciation_dict)
            save_series_bible(bible, cfg)

    target_set = set(line_ids) if line_ids else {b.id for b in script.lines}
    targets = [b for b in script.lines if b.id in target_set]
    if not targets:
        raise Studio3VoiceError("No matching script lines to synthesize.")

    update_studio3_job_status(
        job_id,
        status="voicing",
        progress=0.08,
        stage_message=f"Synthesizing {len(targets)} narration line(s)...",
        clear_errors=True,
        settings=cfg,
    )

    try:
        with low_priority_worker_context(low_priority=True):
            for idx, line in enumerate(targets):
                if is_studio3_cancelled(job_id):
                    raise Studio3VoiceCancelledError("Voice synthesis cancelled by user.")

                chosen_voice = script.voice_id
                if script.voice_mode == "multi_character":
                    chosen_voice = (
                        line.voice_id
                        or script.character_voices.get(line.speaker)
                        or script.voice_id
                    )

                out_wav = dirs.audio_dir / f"{line.id}.wav"
                res = synthesize(
                    line.text,
                    voice=chosen_voice,
                    speed=script.voice_speed,
                    emotion=line.emotion,
                    pitch_semitones=script.voice_pitch_semitones,
                    language=script.language,
                    preferred_provider=script.voice_engine,
                    pronunciation_dict=script.pronunciation_dict,
                    out_wav=out_wav,
                    settings=cfg,
                    cancel_check=lambda: is_studio3_cancelled(job_id),
                    skip_word_align=skip_word_align,
                )
                line.audio_path = str(res.wav_path)
                line.audio_duration = round(res.duration, 3)
                line.word_timings = res.words
                line.timing_kind = res.timing_kind
                line.tts_provider = res.provider_id

                update_studio3_job_status(
                    job_id,
                    status="voicing",
                    progress=0.12 + (0.78 * (idx + 1) / float(max(1, len(targets)))),
                    stage_message=f"Voiced line {idx + 1}/{len(targets)} ({res.provider_id})...",
                    settings=cfg,
                )

        preview_wav = dirs.audio_dir / "preview_mix.wav"
        total_dur = _merge_line_wavs(script, preview_wav)
        if total_dur > 0:
            script.preview_audio_path = str(preview_wav)
            script.total_audio_duration = total_dur
            job.has_audio = True

        save_script(job_id, script, cfg)
        job.has_script = True
        job.status = "done"
        job.progress = 1.0
        job.stage_message = f"Voiced {len(targets)} lines ({script.total_audio_duration:.1f}s total)."
        job.error = None
        save_studio3_job(job, cfg)
        return script
    except (Studio3VoiceCancelledError, ProviderCancelledError) as exc:
        update_studio3_job_status(
            job_id,
            status="cancelled",
            stage_message="Voice synthesis cancelled.",
            error=str(exc),
            settings=cfg,
        )
        raise Studio3VoiceCancelledError(str(exc)) from exc
    except Exception as exc:
        update_studio3_job_status(
            job_id,
            status="failed",
            stage_message="Voice synthesis failed",
            error=str(exc),
            settings=cfg,
        )
        raise Studio3VoiceError(str(exc)) from exc
