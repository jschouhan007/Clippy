"""Provider capabilities, configuration status, and runtime health registry.

Strictly separates:
* ``configured`` — credentials & config appear present locally.
* ``available`` — usable / checked ok (or local engine ready).
* ``disabled`` — disabled via ``local_only`` or feature toggle.
* ``rate-limited`` — recent 429 cooldown observed.
* ``error`` — recent auth/upstream/validation failure observed.
* ``not checked`` — configured remotely, not yet probed on network.

Secrets are NEVER stored or returned in status payloads.
"""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from viralcut.core.config import Settings
from viralcut.core.logging import redact_secrets

DEFAULT_NEMOTRON_MODEL = "nvidia/nemotron-3.5-super-vl:free"
DEFAULT_FISH_MODEL = "s3-pro-free"
DEFAULT_FISH_OPENROUTER_MODEL = "fish-audio/s3-pro:free"
DEFAULT_HEYGEN_MODEL = "heygen/heygen-voice-1-turbo:free"


class ProviderState(StrEnum):
    CONFIGURED = "configured"
    AVAILABLE = "available"
    DISABLED = "disabled"
    RATE_LIMITED = "rate-limited"
    ERROR = "error"
    NOT_CHECKED = "not checked"


@dataclass(frozen=True)
class ProviderCapabilities:
    text: bool = False
    image: bool = False
    video: bool = False
    tts: bool = False
    timings: bool = False
    streaming: bool = False
    asr: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {
            "text": self.text,
            "image": self.image,
            "video": self.video,
            "tts": self.tts,
            "timings": self.timings,
            "streaming": self.streaming,
            "asr": self.asr,
        }


@dataclass(frozen=True)
class ProviderDescriptor:
    provider_id: str
    display_name: str
    model_id: str
    is_remote: bool
    configured: bool
    state: ProviderState
    capabilities: ProviderCapabilities
    reason: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "model_id": self.model_id,
            "is_remote": self.is_remote,
            "configured": self.configured,
            "state": self.state.value,
            "capabilities": self.capabilities.as_dict(),
            "reason": redact_secrets(self.reason),
            **self.extra,
        }


_STATE_LOCK = threading.Lock()
_RUNTIME_STATES: dict[str, tuple[ProviderState, str, float]] = {}


def record_provider_outcome(
    provider_id: str,
    state: ProviderState,
    *,
    reason: str = "",
    cooldown_seconds: float | None = None,
) -> None:
    """Record runtime observation for ``provider_id`` without storing secrets."""
    until = time.monotonic() + float(cooldown_seconds or 0.0) if cooldown_seconds else 0.0
    with _STATE_LOCK:
        _RUNTIME_STATES[provider_id] = (state, redact_secrets(reason)[:220], until)


def get_provider_runtime_state(provider_id: str) -> tuple[ProviderState, str] | None:
    """Return active runtime state for ``provider_id``, expiring timed cooldowns."""
    with _STATE_LOCK:
        entry = _RUNTIME_STATES.get(provider_id)
        if entry is None:
            return None
        state, reason, until = entry
        if until > 0.0 and time.monotonic() >= until:
            _RUNTIME_STATES.pop(provider_id, None)
            return None
        return state, reason


def reset_provider_runtime_states() -> None:
    """Clear memoized runtime health states (primarily for tests)."""
    with _STATE_LOCK:
        _RUNTIME_STATES.clear()


def _kokoro_available_locally(settings: Settings) -> tuple[bool, str]:
    try:
        import espeakng_loader  # noqa: F401
        import kokoro_onnx  # noqa: F401
    except Exception:
        return False, "Optional local packages kokoro-onnx / espeakng_loader not installed"

    cache_kokoro = settings.resolved_cache_dir() / "kokoro"
    if (
        (cache_kokoro / "kokoro-v1.0.int8.onnx").is_file()
        and (cache_kokoro / "voices-v1.0.bin").is_file()
    ) or (
        (cache_kokoro / "kokoro-v1.0.onnx").is_file()
        and (cache_kokoro / "voices-v1.0.bin").is_file()
    ):
        return True, "Cached local ONNX neural voice weights ready"
    return True, "kokoro-onnx installed (model assets download on first local synthesis unless local_only=true)"


def _merge_runtime_state(
    provider_id: str,
    base_state: ProviderState,
    base_reason: str,
) -> tuple[ProviderState, str]:
    runtime = get_provider_runtime_state(provider_id)
    if runtime is None:
        return base_state, base_reason
    r_state, r_reason = runtime
    if base_state == ProviderState.DISABLED:
        return base_state, base_reason
    return r_state, r_reason or base_reason


def build_provider_registry(settings: Settings) -> dict[str, ProviderDescriptor]:
    """Assemble safe, secret-free descriptors for every configured AI/TTS provider."""
    or_key = bool(settings.resolved_openrouter_api_key())
    fish_direct_key = bool(settings.resolved_fish_api_key())
    groq_key = bool(settings.resolved_groq_api_key())
    local_only = bool(settings.local_only)

    # 1. OpenRouter / NVIDIA Nemotron (text + vision)
    if local_only:
        vis_state, vis_reason = ProviderState.DISABLED, "Disabled by VIRALCUT_LOCAL_ONLY=true"
    elif not settings.cloud_visual_enabled:
        vis_state = ProviderState.DISABLED if not or_key else ProviderState.CONFIGURED
        vis_reason = "Cloud visual analysis disabled globally (opt-in per project + global setting)"
    elif not or_key:
        vis_state, vis_reason = ProviderState.ERROR, "Missing VIRALCUT_OPENROUTER_API_KEY"
    else:
        vis_state, vis_reason = _merge_runtime_state(
            "openrouter_nemotron",
            ProviderState.NOT_CHECKED,
            "OpenRouter key configured; per-project privacy consent required before sending frames",
        )

    nemotron = ProviderDescriptor(
        provider_id="openrouter_nemotron",
        display_name="NVIDIA Nemotron 3.5 Super VL (free) via OpenRouter",
        model_id=settings.visual_model or settings.openrouter_model or DEFAULT_NEMOTRON_MODEL,
        is_remote=True,
        configured=or_key,
        state=vis_state,
        capabilities=ProviderCapabilities(text=True, image=True),
        reason=vis_reason,
        extra={
            "global_visual_enabled": bool(settings.cloud_visual_enabled),
            "requires_project_consent": bool(settings.cloud_visual_require_project_consent),
            "privacy_notice": "Do not upload personal faces, voices, or confidential footage to free endpoints.",
        },
    )

    # 2. Fish Audio S3 Pro Free (Direct Fish API or OpenRouter fallback route)
    fish_has_route = fish_direct_key or or_key
    fish_route_mode = "direct_api" if fish_direct_key else ("openrouter" if or_key else "none")
    fish_model = settings.tts_fish_model if fish_direct_key else settings.tts_fish_openrouter_model
    if local_only:
        fish_state, fish_reason = ProviderState.DISABLED, "Disabled by VIRALCUT_LOCAL_ONLY=true"
    elif not fish_has_route:
        fish_state, fish_reason = ProviderState.DISABLED, "Missing VIRALCUT_FISH_API_KEY / VIRALCUT_OPENROUTER_API_KEY"
    else:
        default_msg = (
            "Configured via direct Fish Audio endpoint"
            if fish_direct_key
            else "Configured via OpenRouter speech endpoint"
        )
        fish_state, fish_reason = _merge_runtime_state(
            "fish_audio",
            ProviderState.CONFIGURED,
            default_msg,
        )

    fish_desc = ProviderDescriptor(
        provider_id="fish_audio",
        display_name="Fish Audio S3 Pro (free)",
        model_id=fish_model,
        is_remote=True,
        configured=fish_has_route,
        state=fish_state,
        capabilities=ProviderCapabilities(tts=True, timings=True, streaming=True),
        reason=fish_reason,
        extra={"route": fish_route_mode},
    )

    # 3. HeyGen Voice Turbo (free) via OpenRouter
    if local_only:
        hey_state, hey_reason = ProviderState.DISABLED, "Disabled by VIRALCUT_LOCAL_ONLY=true"
    elif not or_key:
        hey_state, hey_reason = ProviderState.DISABLED, "Missing VIRALCUT_OPENROUTER_API_KEY"
    else:
        hey_state, hey_reason = _merge_runtime_state(
            "heygen_openrouter",
            ProviderState.CONFIGURED,
            "Configured via OpenRouter /audio/speech endpoint",
        )

    heygen_desc = ProviderDescriptor(
        provider_id="heygen_openrouter",
        display_name="HeyGen Voice Turbo (free) via OpenRouter",
        model_id=settings.tts_heygen_model or DEFAULT_HEYGEN_MODEL,
        is_remote=True,
        configured=or_key,
        state=hey_state,
        capabilities=ProviderCapabilities(tts=True, timings=True),
        reason=hey_reason,
    )

    # 4. Kokoro ONNX local TTS
    kokoro_ok, kokoro_reason = _kokoro_available_locally(settings)
    kokoro_desc = ProviderDescriptor(
        provider_id="kokoro_local",
        display_name="Kokoro-82M ONNX (Local CPU)",
        model_id="kokoro-v1.0.int8",
        is_remote=False,
        configured=kokoro_ok,
        state=ProviderState.AVAILABLE if kokoro_ok else ProviderState.DISABLED,
        capabilities=ProviderCapabilities(tts=True, timings=False),
        reason=kokoro_reason,
    )

    # 5. Windows WinRT / SAPI5 local TTS
    is_win = sys.platform.startswith("win")
    win_desc = ProviderDescriptor(
        provider_id="windows_local",
        display_name="Windows WinRT / SAPI5 Speech",
        model_id="windows-onecore-sapi5",
        is_remote=False,
        configured=is_win,
        state=ProviderState.AVAILABLE if is_win else ProviderState.DISABLED,
        capabilities=ProviderCapabilities(tts=True, timings=True),
        reason="Built-in Windows speech engine ready" if is_win else "Windows-only local fallback",
    )

    # 6. Groq LPU (Whisper ASR + optional OpenAI-compat text LLM)
    if local_only:
        groq_state, groq_reason = ProviderState.DISABLED, "Disabled by VIRALCUT_LOCAL_ONLY=true"
    elif not groq_key:
        groq_state, groq_reason = ProviderState.DISABLED, "No Groq API key configured (optional)"
    else:
        groq_state, groq_reason = _merge_runtime_state(
            "groq",
            ProviderState.CONFIGURED,
            "Groq key configured for optional Whisper ASR & fast text LLM",
        )

    groq_desc = ProviderDescriptor(
        provider_id="groq",
        display_name="Groq LPU (Whisper Turbo & Text LLM)",
        model_id=settings.groq_whisper_model,
        is_remote=True,
        configured=groq_key,
        state=groq_state,
        capabilities=ProviderCapabilities(text=True, asr=True),
        reason=groq_reason,
    )

    # 7. Prime Intellect INTELLECT-4 (free) text LLM via OpenRouter
    if local_only:
        pi_state, pi_reason = ProviderState.DISABLED, "Disabled by VIRALCUT_LOCAL_ONLY=true"
    elif not or_key:
        pi_state, pi_reason = ProviderState.DISABLED, "Missing VIRALCUT_OPENROUTER_API_KEY"
    else:
        pi_state, pi_reason = _merge_runtime_state(
            "prime_intellect",
            ProviderState.CONFIGURED,
            "Configured as free OpenRouter scriptwriting fallback",
        )
    pi_desc = ProviderDescriptor(
        provider_id="prime_intellect",
        display_name="Prime Intellect: INTELLECT-4 (free) via OpenRouter",
        model_id="prime-intellect/intellect-4:free",
        is_remote=True,
        configured=or_key,
        state=pi_state,
        capabilities=ProviderCapabilities(text=True),
        reason=pi_reason,
    )

    return {
        "openrouter_nemotron": nemotron,
        "prime_intellect": pi_desc,
        "fish_audio": fish_desc,
        "heygen_openrouter": heygen_desc,
        "kokoro_local": kokoro_desc,
        "windows_local": win_desc,
        "groq": groq_desc,
    }


def get_safe_provider_status(settings: Settings) -> dict[str, Any]:
    """Return secret-free provider status snapshot for CLI / API / Frontend UI."""
    registry = build_provider_registry(settings)
    local_only = bool(settings.local_only)

    tts_chain: list[str] = []
    if not local_only:
        if settings.tts_primary not in ("kokoro_local", "windows_local"):
            tts_chain.append(settings.tts_primary)
        if settings.tts_secondary != "none" and settings.tts_secondary not in tts_chain:
            tts_chain.append(settings.tts_secondary)
    if settings.tts_local_fallback or local_only:
        for local_id in ("kokoro_local", "windows_local"):
            if local_id not in tts_chain:
                tts_chain.append(local_id)

    or_configured = bool(settings.resolved_openrouter_api_key())
    cloud_active = (
        not local_only
        and (
            or_configured
            or bool(settings.resolved_fish_api_key())
            or bool(settings.resolved_groq_api_key())
        )
    )

    return {
        "local_only": local_only,
        "active_tier": "hybrid" if cloud_active else "local",
        "llm_provider": "none" if local_only and settings.llm_provider != "ollama" else settings.llm_provider,
        "llm_model": (
            settings.openrouter_model
            if settings.llm_provider == "openrouter"
            else (settings.groq_model if settings.llm_provider == "groq" else (settings.llm_model or "none"))
        ),
        "has_api_key": bool(settings.llm_api_key or settings.resolved_groq_api_key()),
        "has_openrouter_key": or_configured,
        "has_fish_key": bool(settings.resolved_fish_api_key()),
        "has_groq_key": bool(settings.resolved_groq_api_key()),
        "cloud_visual_enabled": bool(not local_only and settings.cloud_visual_enabled),
        "cloud_visual_require_project_consent": bool(settings.cloud_visual_require_project_consent),
        "visual_model": settings.visual_model or DEFAULT_NEMOTRON_MODEL,
        "tts_order": tts_chain,
        "providers": {k: v.as_dict() for k, v in registry.items()},
    }
