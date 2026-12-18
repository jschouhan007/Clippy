"""Local Windows WinRT OneCore / SAPI5 SpeechSynthesis provider adapter."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from viralcut.core.config import Settings
from viralcut.core.logging import get_logger
from viralcut.narration.providers.base import CancelCheckFn, ProviderAudioResult
from viralcut.narration.schemas import NarratorVoiceId
from viralcut.providers.errors import ProviderCancelledError, ProviderUnavailableError

_logger = get_logger("narration.providers.windows_local")
_WINRT_RETRY_AT = 0.0


class WindowsLocalTTSProvider:
    """Offline Windows speech fallback using WinRT OneCore / SAPI5 with boundary events."""

    provider_id = "windows_local"
    is_remote = False
    max_chars_per_request = 3500

    def model_id(self, settings: Settings) -> str:
        return "windows-onecore-sapi5"

    def is_configured(self, settings: Settings) -> bool:
        return sys.platform.startswith("win")

    def synthesize_chunk(
        self,
        text: str,
        *,
        voice_id: NarratorVoiceId,
        speed: float,
        settings: Settings,
        cancel_check: CancelCheckFn | None = None,
        language: str = "en",
    ) -> ProviderAudioResult:
        global _WINRT_RETRY_AT
        from viralcut.narration.tts import (
            _VOICE_PROFILES,
            _calibrate_words_to_duration,
            _synthesize_windows_sapi5,
            _synthesize_windows_winrt,
            probe_wav_duration,
        )

        if not sys.platform.startswith("win"):
            raise ProviderUnavailableError("Windows TTS is only available on Windows", provider_id=self.provider_id)
        if cancel_check and cancel_check():
            raise ProviderCancelledError(provider_id=self.provider_id)

        profile = _VOICE_PROFILES.get(voice_id, _VOICE_PROFILES["male_deep"])
        fd, tmp_str = tempfile.mkstemp(prefix="clippy_win_tts_", suffix=".wav")
        os.close(fd)
        raw_wav = Path(tmp_str)
        try:
            raw_marks: list[tuple[str, float]] = []
            picked_voice = "windows"
            used_winrt = False
            if time.monotonic() >= _WINRT_RETRY_AT:
                try:
                    raw_marks, picked_voice, _gender = _synthesize_windows_winrt(
                        text, raw_wav, profile=profile, language=language
                    )
                    used_winrt = raw_wav.is_file() and raw_wav.stat().st_size >= 256
                except subprocess.TimeoutExpired:
                    _WINRT_RETRY_AT = time.monotonic() + 300.0
                except Exception as exc:
                    _logger.debug("WinRT TTS unavailable (%s); trying SAPI5", exc)

            if not used_winrt:
                try:
                    raw_marks, picked_voice, _gender = _synthesize_windows_sapi5(
                        text,
                        raw_wav,
                        profile=profile,
                        rate=profile.sapi_rate,
                        language=language,
                    )
                except Exception as exc:
                    raise ProviderUnavailableError(
                        f"Windows SAPI5/WinRT TTS failed: {exc}",
                        provider_id=self.provider_id,
                    ) from exc

            if not raw_wav.is_file() or raw_wav.stat().st_size < 128:
                raise ProviderUnavailableError("Windows TTS produced empty audio", provider_id=self.provider_id)

            import wave as _wave
            from viralcut.core.ffmpeg import run_ffmpeg

            raw_dur = probe_wav_duration(raw_wav)
            with _wave.open(str(raw_wav), "rb") as wf:
                in_sr = wf.getframerate() or 22050

            pitch = profile.pitch_factor
            clamped_speed = max(0.75, min(1.50, float(speed)))
            filters: list[str] = []
            if abs(pitch - 1.0) > 0.005:
                shifted_sr = max(8000, int(round(in_sr * pitch)))
                tempo_comp = clamped_speed / pitch
                filters.append(f"asetrate={shifted_sr},aresample=44100")
            else:
                tempo_comp = clamped_speed
                filters.append("aresample=44100")

            rem_t = tempo_comp
            while rem_t > 2.0:
                filters.append("atempo=2.0")
                rem_t /= 2.0
            while rem_t < 0.5:
                filters.append("atempo=0.5")
                rem_t /= 0.5
            filters.append(f"atempo={rem_t:.5f}")

            pitched_wav = raw_wav.with_suffix(".pitched.wav")
            try:
                run_ffmpeg(
                    [
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-i",
                        str(raw_wav),
                        "-af",
                        ",".join(filters),
                        "-ac",
                        "1",
                        "-ar",
                        "44100",
                        "-c:a",
                        "pcm_s16le",
                        str(pitched_wav),
                    ]
                )
                pitched_dur = probe_wav_duration(pitched_wav)
                words = _calibrate_words_to_duration(raw_marks, raw_dur, pitched_dur, text)
                audio_bytes = pitched_wav.read_bytes()
            finally:
                try:
                    pitched_wav.unlink(missing_ok=True)
                except OSError:
                    pass

            timing_kind = "provider_exact" if raw_marks else "estimated"
            return ProviderAudioResult(
                audio_bytes=audio_bytes,
                source_format="wav",
                sample_rate=44100,
                channels=1,
                provider_id=self.provider_id,
                model_id=self.model_id(settings),
                provider_voice_id=picked_voice,
                word_timings=words,
                timing_kind=timing_kind,  # type: ignore[arg-type]
                duration_seconds=pitched_dur,
            )
        finally:
            try:
                raw_wav.unlink(missing_ok=True)
            except OSError:
                pass
