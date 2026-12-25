"""Fish Audio S3 Pro (Free) TTS adapter.

Supports:
1. Direct Fish Audio REST endpoint (``POST https://api.fish.audio/v1/tts`` with
   ``model: s3-pro-free`` header and ``VIRALCUT_FISH_API_KEY``).
2. Unified OpenRouter speech route (``POST https://openrouter.ai/api/v1/audio/speech``
   with ``model: fish-audio/s3-pro:free`` and ``VIRALCUT_OPENROUTER_API_KEY``) when no
   dedicated Fish Audio key is configured.
"""

from __future__ import annotations

import base64
from typing import Any

from viralcut.core.config import Settings
from viralcut.core.logging import get_logger, redact_secrets
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.providers.base import (
    FISH_PERSONA_MAP,
    CancelCheckFn,
    ProviderAudioResult,
    parse_retry_after,
    resolve_emotion_profile,
    resolve_provider_voice,
)
from viralcut.narration.schemas import NarratorVoiceId
from viralcut.providers.errors import (
    ProviderCancelledError,
    ProviderConfigError,
    ProviderMalformedResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    classify_http_status,
)
from viralcut.providers.health import ProviderState, record_provider_outcome

_logger = get_logger("narration.providers.fish_audio")


def _extract_words_from_json(payload: dict[str, Any]) -> list[TranscriptWord]:
    raw_words = payload.get("words") or payload.get("timestamps") or []
    words: list[TranscriptWord] = []
    if isinstance(raw_words, list):
        for item in raw_words:
            if not isinstance(item, dict):
                continue
            tok = str(item.get("word") or item.get("text") or "").strip()
            if not tok:
                continue
            start = max(0.0, float(item.get("start") or item.get("start_time") or 0.0))
            end = max(start + 0.02, float(item.get("end") or item.get("end_time") or start + 0.15))
            words.append(TranscriptWord(text=tok, start=round(start, 3), end=round(end, 3)))
    return words


def _detect_audio_format(content_type: str, raw: bytes) -> str | None:
    ct = (content_type or "").lower()
    if "json" in ct or raw.lstrip().startswith(b"{"):
        return "json"
    if raw.startswith(b"RIFF") or "wav" in ct:
        return "wav"
    if raw.startswith(b"ID3") or raw[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2") or "mpeg" in ct or "mp3" in ct:
        return "mp3"
    if raw.startswith(b"OggS") or "ogg" in ct:
        return "ogg"
    if "pcm" in ct or "octet-stream" in ct:
        return "pcm"
    return None


class FishAudioTTSProvider:
    """Adapter for Fish Audio S3 Pro Free (`s3-pro-free` / `fish-audio/s3-pro:free`)."""

    provider_id = "fish_audio"
    is_remote = True
    max_chars_per_request = 4000

    def model_id(self, settings: Settings) -> str:
        if settings.resolved_fish_api_key():
            return settings.tts_fish_model or "s3-pro-free"
        return settings.tts_fish_openrouter_model or "fish-audio/s3-pro:free"

    def is_configured(self, settings: Settings) -> bool:
        if settings.local_only:
            return False
        return bool(settings.resolved_fish_api_key() or settings.resolved_openrouter_api_key())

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
    ) -> ProviderAudioResult:
        if settings.local_only:
            raise ProviderConfigError("local_only=True blocks Fish Audio", provider_id=self.provider_id)
        if cancel_check and cancel_check():
            raise ProviderCancelledError(provider_id=self.provider_id)

        fish_key = settings.resolved_fish_api_key()
        or_key = settings.resolved_openrouter_api_key()
        if fish_key:
            return self._call_direct_fish(text, voice_id=voice_id, speed=speed, settings=settings, api_key=fish_key, cancel_check=cancel_check)
        if or_key:
            return self._call_openrouter_fish(
                text,
                voice_id=voice_id,
                speed=speed,
                settings=settings,
                api_key=or_key,
                cancel_check=cancel_check,
                language=language,
                emotion=emotion,
                voice_direction=voice_direction,
            )
        raise ProviderConfigError("Neither VIRALCUT_FISH_API_KEY nor VIRALCUT_OPENROUTER_API_KEY is configured", provider_id=self.provider_id)

    def _call_direct_fish(
        self,
        text: str,
        *,
        voice_id: NarratorVoiceId,
        speed: float,
        settings: Settings,
        api_key: str,
        cancel_check: CancelCheckFn | None = None,
    ) -> ProviderAudioResult:
        import httpx

        model = settings.tts_fish_model or "s3-pro-free"
        url = f"{(settings.tts_fish_base_url or 'https://api.fish.audio/v1').rstrip('/')}/tts"
        ref_id = resolve_provider_voice(self.provider_id, voice_id, settings=settings, direct_mode=True)

        body: dict[str, Any] = {
            "text": text,
            "format": "wav",
            "sample_rate": 44100,
            "normalize": True,
            "prosody": {
                "speed": max(0.75, min(1.50, float(speed))),
                "volume": 0,
                "normalize_loudness": True,
            },
        }
        if ref_id:
            body["reference_id"] = ref_id

        # IMPORTANT: never omit `model: s3-pro-free`; Fish Audio falls back to paid `s3-pro` if omitted.
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "model": model,
        }

        timeout = max(5.0, float(settings.tts_request_timeout_seconds or 90.0))
        try:
            with httpx.Client(timeout=timeout) as client:
                if cancel_check and cancel_check():
                    raise ProviderCancelledError(provider_id=self.provider_id)
                resp = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="Fish Audio request timed out")
            raise ProviderTimeoutError(f"Fish Audio timeout: {exc}", provider_id=self.provider_id) from exc
        except httpx.HTTPError as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="Fish Audio connection failure")
            raise ProviderUnavailableError(redact_secrets(f"Fish Audio network error: {exc}"), provider_id=self.provider_id) from exc

        req_id = resp.headers.get("x-request-id") or resp.headers.get("X-Request-Id")
        if resp.status_code >= 400:
            retry_after = parse_retry_after(resp.headers)
            err = classify_http_status(self.provider_id, resp.status_code, detail=resp.text, retry_after=retry_after)
            state = ProviderState.RATE_LIMITED if resp.status_code == 429 else ProviderState.ERROR
            record_provider_outcome(
                self.provider_id,
                state,
                reason=err.sanitized_message,
                cooldown_seconds=(retry_after or 45.0) if resp.status_code == 429 else None,
            )
            raise err

        raw = resp.content
        fmt = _detect_audio_format(resp.headers.get("content-type", ""), raw)
        if fmt == "json":
            try:
                data = resp.json()
            except Exception as exc:
                raise ProviderMalformedResponseError("Fish Audio returned malformed JSON", provider_id=self.provider_id) from exc
            if isinstance(data, dict) and data.get("error"):
                raise ProviderUnavailableError(redact_secrets(str(data["error"])), provider_id=self.provider_id)
            b64 = data.get("audio") or data.get("audio_base64") or "" if isinstance(data, dict) else ""
            if not b64:
                raise ProviderMalformedResponseError("Fish Audio JSON payload contained no audio bytes", provider_id=self.provider_id)
            audio_bytes = base64.b64decode(b64)
            words = _extract_words_from_json(data)
            record_provider_outcome(self.provider_id, ProviderState.AVAILABLE, reason="Direct Fish Audio S3 Pro Free OK")
            return ProviderAudioResult(
                audio_bytes=audio_bytes,
                source_format="wav",
                sample_rate=44100,
                channels=1,
                provider_id=self.provider_id,
                model_id=model,
                provider_voice_id=ref_id or "default",
                word_timings=words,
                timing_kind="provider_exact" if words else "estimated",
                request_id=req_id,
            )

        if fmt not in ("wav", "mp3", "ogg") or len(raw) < 128:
            raise ProviderMalformedResponseError(
                f"Fish Audio returned non-audio or empty payload ({len(raw)} bytes)",
                provider_id=self.provider_id,
            )

        record_provider_outcome(self.provider_id, ProviderState.AVAILABLE, reason="Direct Fish Audio S3 Pro Free OK")
        return ProviderAudioResult(
            audio_bytes=raw,
            source_format=fmt,  # type: ignore[arg-type]
            sample_rate=44100,
            channels=1,
            provider_id=self.provider_id,
            model_id=model,
            provider_voice_id=ref_id or "default",
            word_timings=[],
            timing_kind="estimated",
            request_id=req_id,
        )

    def _call_openrouter_fish(
        self,
        text: str,
        *,
        voice_id: NarratorVoiceId,
        speed: float,
        settings: Settings,
        api_key: str,
        cancel_check: CancelCheckFn | None = None,
        language: str = "en",
        emotion: str = "neutral",
        voice_direction: str = "",
    ) -> ProviderAudioResult:
        import httpx

        primary_model = settings.tts_fish_openrouter_model or "fish-audio/s3-pro:free"
        # Verified live on https://openrouter.ai/api/v1/audio/speech/models:
        # both models accept response_format in ["mp3", "pcm"] (NOT "wav").
        candidates = [primary_model]
        if primary_model != "fish-audio/s2.1-pro-free:free" and primary_model.endswith(":free"):
            candidates.append("fish-audio/s2.1-pro-free:free")

        url = f"{(settings.openrouter_base_url or 'https://openrouter.ai/api/v1').rstrip('/')}/audio/speech"
        voice_ref = resolve_provider_voice(self.provider_id, voice_id, settings=settings, direct_mode=False) or "default"
        persona_key = (
            voice_id.split(":", 1)[1].strip().lower()
            if isinstance(voice_id, str) and voice_id.startswith("fish:")
            else ""
        )
        persona_entry = FISH_PERSONA_MAP.get(persona_key)
        base_hint = (
            persona_entry[3]
            if persona_entry
            else (
                "Act as an expressive voice actor for a viral manhwa recap."
                if language != "hi"
                else "Speak naturally in crisp conversational Hindi (हिन्दी) as an expressive voice actor."
            )
        )
        emo_prof = resolve_emotion_profile(emotion)
        emo_dir = str(emo_prof.get("fish_direction") or "").strip()
        custom_dir = (voice_direction or "").strip()
        hint_parts = [base_hint]
        if emo_dir:
            hint_parts.append(emo_dir)
        if custom_dir:
            hint_parts.append(f"Acting note: {custom_dir}.")
        if language == "hi" and "hindi" not in base_hint.lower():
            hint_parts.append("Speak strictly in natural conversational Hindi (हिन्दी) with authentic emotion.")
        tone_hint = " ".join(p for p in hint_parts if p).strip()
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://clippy.local",
            "X-Title": "Clippy AI Studio",
        }
        timeout = max(5.0, float(settings.tts_request_timeout_seconds or 90.0))

        last_err: Exception | None = None
        resp: httpx.Response | None = None
        model = primary_model
        for cand_model in candidates:
            model = cand_model
            payload: dict[str, Any] = {
                "model": cand_model,
                "input": text,
                "voice": voice_ref,
                "response_format": "mp3",
                "speed": max(0.5, min(2.0, float(speed))),
                "instructions": tone_hint,
                "timestamp_granularities": ["word"],
            }
            try:
                with httpx.Client(timeout=timeout) as client:
                    if cancel_check and cancel_check():
                        raise ProviderCancelledError(provider_id=self.provider_id)
                    r = client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                last_err = ProviderTimeoutError(f"OpenRouter Fish timeout: {exc}", provider_id=self.provider_id)
                record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="OpenRouter Fish Audio timed out")
                continue
            except httpx.HTTPError as exc:
                last_err = ProviderUnavailableError(redact_secrets(f"OpenRouter Fish network error: {exc}"), provider_id=self.provider_id)
                record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="OpenRouter Fish connection error")
                continue

            if r.status_code < 400:
                resp = r
                break

            retry_after = parse_retry_after(r.headers)
            err = classify_http_status(self.provider_id, r.status_code, detail=r.text, retry_after=retry_after)
            last_err = err
            state = ProviderState.RATE_LIMITED if r.status_code == 429 else ProviderState.ERROR
            record_provider_outcome(
                self.provider_id,
                state,
                reason=err.sanitized_message,
                cooldown_seconds=(retry_after or 45.0) if r.status_code == 429 else None,
            )
            if r.status_code in (404, 429, 500, 502, 503, 504) and cand_model != candidates[-1]:
                continue
            raise err

        if resp is None:
            if last_err is not None:
                raise last_err
            raise ProviderUnavailableError("OpenRouter Fish Audio request failed", provider_id=self.provider_id)

        req_id = resp.headers.get("x-request-id") or resp.headers.get("X-Request-Id")

        raw = resp.content
        fmt = _detect_audio_format(resp.headers.get("content-type", ""), raw)
        if fmt == "json":
            try:
                data = resp.json()
            except Exception as exc:
                raise ProviderMalformedResponseError("OpenRouter Fish returned malformed JSON", provider_id=self.provider_id) from exc
            if isinstance(data, dict) and data.get("error"):
                raise ProviderUnavailableError(redact_secrets(str(data["error"])), provider_id=self.provider_id)
            b64 = data.get("audio") or data.get("audio_base64") or "" if isinstance(data, dict) else ""
            if not b64:
                raise ProviderMalformedResponseError("OpenRouter Fish JSON missing audio field", provider_id=self.provider_id)
            audio_bytes = base64.b64decode(b64)
            words = _extract_words_from_json(data)
            record_provider_outcome(self.provider_id, ProviderState.AVAILABLE, reason="Fish Audio via OpenRouter OK")
            return ProviderAudioResult(
                audio_bytes=audio_bytes,
                source_format="wav",
                sample_rate=44100,
                channels=1,
                provider_id=self.provider_id,
                model_id=model,
                provider_voice_id=voice_ref,
                word_timings=words,
                timing_kind="provider_exact" if words else "estimated",
                request_id=req_id,
            )

        if fmt not in ("wav", "mp3", "pcm", "ogg") or len(raw) < 128:
            raise ProviderMalformedResponseError(
                f"OpenRouter Fish returned unexpected audio payload ({len(raw)} bytes)",
                provider_id=self.provider_id,
            )

        record_provider_outcome(self.provider_id, ProviderState.AVAILABLE, reason="Fish Audio via OpenRouter OK")
        return ProviderAudioResult(
            audio_bytes=raw,
            source_format=fmt,  # type: ignore[arg-type]
            sample_rate=44100,
            channels=1,
            provider_id=self.provider_id,
            model_id=model,
            provider_voice_id=voice_ref,
            word_timings=[],
            timing_kind="estimated",
            request_id=req_id,
        )
