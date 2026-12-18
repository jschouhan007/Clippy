"""Local Kokoro-82M ONNX TTS provider adapter."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from viralcut.core.config import Settings
from viralcut.narration.providers.base import CancelCheckFn, ProviderAudioResult
from viralcut.narration.schemas import NarratorVoiceId
from viralcut.providers.errors import ProviderCancelledError, ProviderUnavailableError


class KokoroLocalTTSProvider:
    """Offline neural TTS engine powered by kokoro-onnx + onnxruntime CPU."""

    provider_id = "kokoro_local"
    is_remote = False
    max_chars_per_request = 3500

    def model_id(self, settings: Settings) -> str:
        return "kokoro-v1.0.int8"

    def is_configured(self, settings: Settings) -> bool:
        try:
            import espeakng_loader  # noqa: F401
            import kokoro_onnx  # noqa: F401
            return True
        except Exception:
            return False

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
        from viralcut.narration.tts import _VOICE_PROFILES, _synthesize_kokoro_onnx, probe_wav_duration

        if cancel_check and cancel_check():
            raise ProviderCancelledError(provider_id=self.provider_id)

        profile = _VOICE_PROFILES.get(voice_id, _VOICE_PROFILES["male_deep"])
        fd, tmp_str = tempfile.mkstemp(prefix="clippy_kokoro_", suffix=".wav")
        os.close(fd)
        tmp_wav = Path(tmp_str)
        try:
            res = _synthesize_kokoro_onnx(
                text,
                tmp_wav,
                profile=profile,
                speed=speed,
                cache_dir=settings.resolved_cache_dir(),
                allow_download=not settings.local_only,
                language=language,
            )
            if res is None or not tmp_wav.is_file() or tmp_wav.stat().st_size < 128:
                raise ProviderUnavailableError(
                    "Kokoro ONNX model or dependencies unavailable locally",
                    provider_id=self.provider_id,
                )
            raw_marks, picked = res
            dur = probe_wav_duration(tmp_wav)
            from viralcut.narration.tts import _calibrate_words_to_duration

            words = _calibrate_words_to_duration(raw_marks, dur, dur, text)
            return ProviderAudioResult(
                audio_bytes=tmp_wav.read_bytes(),
                source_format="wav",
                sample_rate=24000,
                channels=1,
                provider_id=self.provider_id,
                model_id=self.model_id(settings),
                provider_voice_id=picked,
                word_timings=words,
                timing_kind="estimated",
                duration_seconds=dur,
            )
        finally:
            try:
                tmp_wav.unlink(missing_ok=True)
            except OSError:
                pass
