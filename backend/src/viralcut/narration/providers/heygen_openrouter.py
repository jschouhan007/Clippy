"""HeyGen Voice Turbo (free) adapter via OpenRouter `/audio/speech`."""

from __future__ import annotations

import base64
from typing import Any

from viralcut.core.config import Settings
from viralcut.core.logging import redact_secrets
from viralcut.core.schemas import TranscriptWord
from viralcut.narration.providers.base import (
    CancelCheckFn,
    ProviderAudioResult,
    parse_retry_after,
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


def _parse_heygen_word_timings(payload: dict[str, Any]) -> list[TranscriptWord]:
    raw = (
        payload.get("words")
        or payload.get("timestamps")
        or (payload.get("alignment") or {}).get("words")
        or []
    )
    out: list[TranscriptWord] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        tok = str(item.get("word") or item.get("text") or "").strip()
        if not tok:
            continue
        start = max(0.0, float(item.get("start") or item.get("start_time") or 0.0))
        end = max(start + 0.02, float(item.get("end") or item.get("end_time") or start + 0.14))
        out.append(TranscriptWord(text=tok, start=round(start, 3), end=round(end, 3)))
    return out


class HeyGenOpenRouterTTSProvider:
    """Secondary cloud TTS adapter using ``heygen/heygen-voice-1-turbo:free`` on OpenRouter."""

    provider_id = "heygen_openrouter"
    is_remote = True
    max_chars_per_request = 4800  # OpenRouter published limit is 5,000 chars per request

    def model_id(self, settings: Settings) -> str:
        return settings.tts_heygen_model or "heygen/heygen-voice-1-turbo:free"

    def is_configured(self, settings: Settings) -> bool:
        return bool(not settings.local_only and settings.resolved_openrouter_api_key())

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
        import httpx

        if settings.local_only:
            raise ProviderConfigError("local_only=True blocks HeyGen OpenRouter", provider_id=self.provider_id)
        if cancel_check and cancel_check():
            raise ProviderCancelledError(provider_id=self.provider_id)

        api_key = settings.resolved_openrouter_api_key()
        if not api_key:
            raise ProviderConfigError("Missing VIRALCUT_OPENROUTER_API_KEY", provider_id=self.provider_id)

        model = self.model_id(settings)
        url = f"{(settings.openrouter_base_url or 'https://openrouter.ai/api/v1').rstrip('/')}/audio/speech"
        voice_ref = resolve_provider_voice(self.provider_id, voice_id, settings=settings) or "nadine"

        payload: dict[str, Any] = {
            "model": model,
            "input": text[:5000],
            "voice": voice_ref,
            "response_format": "pcm",
            "timestamp_granularities": ["word"],
            "provider": {"only": ["heygen"]},
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://clippy.local",
            "X-Title": "Clippy AI Studio",
        }
        timeout = max(5.0, float(settings.tts_request_timeout_seconds or 90.0))

        try:
            with httpx.Client(timeout=timeout) as client:
                if cancel_check and cancel_check():
                    raise ProviderCancelledError(provider_id=self.provider_id)
                resp = client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="HeyGen OpenRouter timed out")
            raise ProviderTimeoutError(f"HeyGen OpenRouter timeout: {exc}", provider_id=self.provider_id) from exc
        except httpx.HTTPError as exc:
            record_provider_outcome(self.provider_id, ProviderState.ERROR, reason="HeyGen OpenRouter network error")
            raise ProviderUnavailableError(redact_secrets(f"HeyGen OpenRouter network error: {exc}"), provider_id=self.provider_id) from exc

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
        ct = (resp.headers.get("content-type") or "").lower()
        is_json = "json" in ct or raw.lstrip().startswith(b"{")
        if is_json:
            try:
                data = resp.json()
            except Exception as exc:
                raise ProviderMalformedResponseError("HeyGen OpenRouter returned malformed JSON", provider_id=self.provider_id) from exc
            if isinstance(data, dict) and data.get("error"):
                raise ProviderUnavailableError(redact_secrets(str(data["error"])), provider_id=self.provider_id)
            b64 = data.get("audio") or data.get("audio_base64") or "" if isinstance(data, dict) else ""
            if not b64:
                raise ProviderMalformedResponseError("HeyGen OpenRouter JSON missing base64 audio", provider_id=self.provider_id)
            try:
                audio_bytes = base64.b64decode(b64)
            except Exception as exc:
                raise ProviderMalformedResponseError("HeyGen base64 audio decode failed", provider_id=self.provider_id) from exc

            src_fmt = "wav" if audio_bytes.startswith(b"RIFF") else ("mp3" if audio_bytes.startswith(b"ID3") else "pcm")
            words = _parse_heygen_word_timings(data)
            sr = int(data.get("sample_rate") or 44100)
            ch = int(data.get("channels") or 1)
            record_provider_outcome(self.provider_id, ProviderState.AVAILABLE, reason="HeyGen Voice Turbo OK")
            return ProviderAudioResult(
                audio_bytes=audio_bytes,
                source_format=src_fmt,  # type: ignore[arg-type]
                sample_rate=sr,
                channels=ch,
                provider_id=self.provider_id,
                model_id=model,
                provider_voice_id=voice_ref,
                word_timings=words,
                timing_kind="provider_exact" if words else "estimated",
                request_id=req_id,
            )

        # Raw binary audio response (PCM mono 44.1 kHz default, or WAV/MP3)
        if len(raw) < 128:
            raise ProviderMalformedResponseError(
                f"HeyGen OpenRouter returned empty audio bytes ({len(raw)})",
                provider_id=self.provider_id,
            )
        src_fmt = "wav" if raw.startswith(b"RIFF") else ("mp3" if (raw.startswith(b"ID3") or raw[:2] == b"\xff\xfb") else "pcm")
        record_provider_outcome(self.provider_id, ProviderState.AVAILABLE, reason="HeyGen Voice Turbo OK")
        return ProviderAudioResult(
            audio_bytes=raw,
            source_format=src_fmt,  # type: ignore[arg-type]
            sample_rate=44100,
            channels=1,
            provider_id=self.provider_id,
            model_id=model,
            provider_voice_id=voice_ref,
            word_timings=[],
            timing_kind="estimated",
            request_id=req_id,
        )
