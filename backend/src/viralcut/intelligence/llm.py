"""Provider-neutral LLM router for candidate judgement.

The LLM is **only ever an accelerator/judge**, never a required component:

* It maps *candidate indices* to scores/labels/plain-language reasons.
* It must never emit source timestamps, shell commands or executable code; the
  response schema (:class:`LLMJudgement`) forbids extra fields so such output is
  rejected and the deterministic fallback is used instead.

Supported providers (all optional):

* ``openai-compatible`` — any endpoint exposing ``/chat/completions``
  (OpenAI, Groq, Together, local vLLM, ...). Requires ``base_url`` + ``api_key``.
* ``ollama`` — a local Ollama daemon (no API key).
* ``none`` (default) — straight to the deterministic rule scorer.

Design guarantees:

* **Local-only mode is respected.** When ``settings.local_only`` is true the
  router never performs a network call and reports why. This is a hard guard, not
  a hint.
* **Secrets come only from settings/env** (``VIRALCUT_LLM_*``); none are hardcoded.
* **Remote disclosure**: before any remote call the exact text that would be sent
  is logged (truncated preview + character count).
* **Fail-safe**: any error, timeout, HTTP failure or invalid JSON causes
  :meth:`LLMRouter.judge` to return ``None`` so the caller falls back deterministically.
* ``httpx`` is imported lazily so a fully-offline install never needs it at import
  time (it is a declared dependency so remote providers work out of the box).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.config import Settings, get_settings
from viralcut.core.hashing import hash_payload, short_hash
from viralcut.core.logging import get_logger, redact_secrets
from viralcut.core.schemas import CandidateClip

__all__ = [
    "PROMPT_VERSION",
    "CandidateExcerpt",
    "LLMCandidateScore",
    "LLMClient",
    "LLMJudgement",
    "LLMResponseError",
    "LLMRouter",
    "build_request",
    "candidate_set_hash",
]

_logger = get_logger("intelligence.llm")

#: Bump when the prompt/schema changes so cached responses invalidate.
PROMPT_VERSION = "1.1.0"

#: Maximum characters of a single candidate excerpt sent to the model.
_MAX_EXCERPT_CHARS = 700
#: Maximum characters logged as a disclosure preview.
_DISCLOSURE_PREVIEW_CHARS = 240

_SYSTEM_PROMPT = (
    "You are an elite short-form video editor ranking transcript excerpts for viral "
    "potential on TikTok, Instagram Reels, and YouTube Shorts. You DO NOT know or "
    "produce timestamps. For each excerpt you return ONLY a score between 0 and 1 "
    "plus short labels/reasons based on 8 core virality signals: "
    "1. Hook Moments (curiosity gap, pattern interrupt); "
    "2. Emotional Peaks (surprise, excitement, vulnerability); "
    "3. Opinion Bombs (polarizing, counter-intuitive); "
    "4. Revelation Moments (surprising facts, mindset shifts); "
    "5. Conflict/Tension (direct problem confronting); "
    "6. Quotable One-Liners (standalone punchlines); "
    "7. Story Peaks (climax/payoff); "
    "8. Practical Value (actionable hack or insight). "
    "Never output shell commands, code, file paths, or timing values. "
    "Respond with a single JSON object and nothing else."
)

_INSTRUCTIONS = (
    "Score each excerpt from 0.0 (poor) to 1.0 (viral gold) for short-form potential. "
    "Evaluate against the 8 virality signals: hook strength in first 3 seconds, "
    "emotional resonance, practical insight, clarity, and standalone self-containment. "
    "Return JSON exactly shaped as: "
    '{"scores":[{"index":<int>,"score":<0..1>,'
    '"hook_quality":<0..1>,"clarity":<0..1>,"emotion":<0..1>,"value":<0..1>,'
    '"label":"<short label e.g. Hook Moment | Revelation | One-Liner>","reason":"<one short sentence>"}]}. '
    "Include every provided index exactly once. Do not add any other keys."
)


class LLMResponseError(Exception):
    """Raised internally when a model response cannot be parsed/validated."""


class LLMCandidateScore(BaseModel):
    """A per-candidate judgement keyed by candidate index."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=0)
    score: float = Field(ge=0.0, le=1.0)
    hook_quality: float | None = Field(default=None, ge=0.0, le=1.0)
    clarity: float | None = Field(default=None, ge=0.0, le=1.0)
    emotion: float | None = Field(default=None, ge=0.0, le=1.0)
    value: float | None = Field(default=None, ge=0.0, le=1.0)
    label: str | None = None
    reason: str | None = None


class LLMJudgement(BaseModel):
    """Validated model output: index → score mapping only."""

    model_config = ConfigDict(extra="forbid")

    scores: list[LLMCandidateScore] = Field(default_factory=list)

    def by_index(self) -> dict[int, LLMCandidateScore]:
        return {item.index: item for item in self.scores}


class LLMClient(Protocol):
    """Minimal chat-completion client contract (injectable for tests)."""

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:  # pragma: no cover
        ...


@dataclass(frozen=True)
class CandidateExcerpt:
    """A single candidate reduced to an index + text (no timing sent to LLM)."""

    index: int
    text: str


def build_request(excerpts: Sequence[CandidateExcerpt]) -> tuple[str, str]:
    """Return ``(system_prompt, user_prompt)`` for ``excerpts``.

    Only text is included — never timestamps, IDs or media paths.
    """
    lines: list[str] = [_INSTRUCTIONS, "", "Excerpts:"]
    for excerpt in excerpts:
        text = (excerpt.text or "").strip()[:_MAX_EXCERPT_CHARS]
        lines.append(f"[{excerpt.index}] {text}")
    return _SYSTEM_PROMPT, "\n".join(lines)


def candidate_set_hash(excerpts: Sequence[CandidateExcerpt]) -> str:
    """Return a stable hash of the candidate set (indices + text)."""
    payload = [
        {"index": excerpt.index, "text": (excerpt.text or "").strip()}
        for excerpt in sorted(excerpts, key=lambda item: item.index)
    ]
    return hash_payload(payload)


def _extract_json(text: str) -> str:
    """Extract the first JSON object from ``text`` (tolerates code fences)."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        # Drop an optional leading language tag such as "json\n".
        first_newline = stripped.find("\n")
        if first_newline != -1 and "{" not in stripped[:first_newline]:
            stripped = stripped[first_newline + 1 :]
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise LLMResponseError("no JSON object found in model response")
    return stripped[start : end + 1]


class _OpenAICompatibleClient:
    """Chat-completions client for any OpenAI-compatible endpoint."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout
        self._extra_headers = extra_headers or {}

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        import httpx  # lazy import keeps offline installs light

        url = f"{self._base_url}/chat/completions"
        payload = {
            "model": self._model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {"Authorization": f"Bearer {self._api_key}", **self._extra_headers}
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, json=payload, headers=headers)
                if response.status_code == 400 and "response_format" in payload:
                    fallback_payload = {k: v for k, v in payload.items() if k != "response_format"}
                    response = client.post(url, json=fallback_payload, headers=headers)
                response.raise_for_status()
                data = response.json()
        except Exception as exc:
            raise LLMResponseError(redact_secrets(f"LLM HTTP request failed: {exc}")) from exc
        return str(data["choices"][0]["message"]["content"])


class _OllamaClient:
    """Client for a local Ollama daemon (no API key)."""

    def __init__(self, *, base_url: str, model: str, timeout: float) -> None:
        cleaned = base_url.rstrip("/")
        if cleaned.endswith("/v1"):
            cleaned = cleaned[:-3]
        self._base_url = cleaned
        self._model = model
        self._timeout = timeout

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        import httpx  # lazy import keeps offline installs light

        url = f"{self._base_url}/api/chat"
        payload = {
            "model": self._model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=self._timeout) as client:
            response = client.post(url, json=payload)
            response.raise_for_status()
            data = response.json()
        return str(data["message"]["content"])


ClientFactory = Callable[[], LLMClient]


class LLMRouter:
    """Routes candidate judgement to the configured provider, or falls back."""

    prompt_version = PROMPT_VERSION

    def __init__(
        self,
        *,
        provider: str = "none",
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 30.0,
        local_only: bool = True,
        client_factory: ClientFactory | None = None,
        fallback_client: LLMClient | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.local_only = local_only
        self._client_factory = client_factory
        self._fallback_client = fallback_client
        self._client: LLMClient | None = None

    # -- construction ---------------------------------------------------
    @classmethod
    def from_settings(
        cls,
        settings: Settings | None = None,
        *,
        client_factory: ClientFactory | None = None,
    ) -> LLMRouter:
        resolved = settings or get_settings()
        or_key = resolved.resolved_openrouter_api_key()
        groq_key = resolved.resolved_groq_api_key()
        fallback_client = None
        if not resolved.local_only and or_key and resolved.llm_provider != "openrouter":
            fallback_client = _OpenAICompatibleClient(
                base_url=resolved.openrouter_base_url or "https://openrouter.ai/api/v1",
                api_key=or_key,
                model=resolved.openrouter_model,
                timeout=resolved.llm_timeout_seconds,
                extra_headers={
                    "HTTP-Referer": "https://clippy.local",
                    "X-Title": "Clippy AI Studio",
                },
            )

        provider = resolved.llm_provider
        model = resolved.llm_model
        base_url = resolved.llm_base_url
        api_key = resolved.llm_api_key

        if provider == "openrouter":
            base_url = resolved.openrouter_base_url or "https://openrouter.ai/api/v1"
            api_key = or_key or resolved.llm_api_key
            model = resolved.openrouter_model or resolved.llm_model
        elif provider == "groq":
            base_url = resolved.groq_base_url or "https://api.groq.com/openai/v1"
            api_key = groq_key or resolved.llm_api_key
            model = resolved.llm_model or resolved.groq_model

        return cls(
            provider=provider,
            model=model,
            base_url=base_url,
            api_key=api_key,
            timeout=resolved.llm_timeout_seconds,
            local_only=resolved.local_only,
            client_factory=client_factory,
            fallback_client=fallback_client,
        )

    @property
    def is_remote(self) -> bool:
        """Return whether the provider talks to a remote/network endpoint."""
        return self.provider in {"openai-compatible", "openrouter", "groq", "gemini"}

    def unavailability_reason(self) -> str | None:
        """Return a human-readable reason the LLM cannot be used, or ``None``.

        A non-``None`` result means the deterministic fallback must be used and
        is logged by the caller.
        """
        if self.provider in {"none", "", "disabled"}:
            return "llm provider disabled (provider=none)"
        if self.provider == "gemini":
            return "gemini provider is disabled (unimplemented)"
        if self.local_only and self.is_remote:
            return "local_only is enabled; refusing remote LLM call"
        if self.provider == "openai-compatible":
            if not self.base_url:
                return "openai-compatible provider requires llm_base_url"
            if not self.api_key:
                return "openai-compatible provider requires llm_api_key"
            if not self.model:
                return "openai-compatible provider requires llm_model"
        elif self.provider == "openrouter":
            if not self.api_key:
                return "openrouter provider requires openrouter_api_key or llm_api_key"
            if not self.model:
                return "openrouter provider requires openrouter_model or llm_model"
        elif self.provider == "groq":
            if not self.api_key:
                return "groq provider requires groq_api_key or llm_api_key"
            if not self.model:
                return "groq provider requires groq_model or llm_model"
        elif self.provider == "ollama":
            if not self.model:
                return "ollama provider requires llm_model"
        else:
            return f"unsupported llm provider: {self.provider}"
        return None

    def is_available(self) -> bool:
        """Return whether a call could be attempted (config + local-only guard)."""
        return self.unavailability_reason() is None

    # -- client ---------------------------------------------------------
    def _resolve_client(self) -> LLMClient:
        if self._client is not None:
            return self._client
        if self._client_factory is not None:
            self._client = self._client_factory()
            return self._client
        if self.provider == "openai-compatible":
            assert self.base_url and self.api_key and self.model  # guarded above
            self._client = _OpenAICompatibleClient(
                base_url=self.base_url,
                api_key=self.api_key,
                model=self.model,
                timeout=self.timeout,
            )
        elif self.provider == "openrouter":
            assert self.api_key and self.model  # guarded above
            base_url = self.base_url or "https://openrouter.ai/api/v1"
            self._client = _OpenAICompatibleClient(
                base_url=base_url,
                api_key=self.api_key,
                model=self.model,
                timeout=self.timeout,
                extra_headers={
                    "HTTP-Referer": "https://clippy.local",
                    "X-Title": "Clippy AI Studio",
                },
            )
        elif self.provider == "groq":
            assert self.api_key and self.model  # guarded above
            base_url = self.base_url or "https://api.groq.com/openai/v1"
            self._client = _OpenAICompatibleClient(
                base_url=base_url,
                api_key=self.api_key,
                model=self.model,
                timeout=self.timeout,
            )
        elif self.provider == "ollama":
            assert self.model  # guarded above
            base_url = self.base_url or "http://localhost:11434"
            self._client = _OllamaClient(
                base_url=base_url, model=self.model, timeout=self.timeout
            )
        else:  # pragma: no cover - guarded by unavailability_reason
            raise LLMResponseError(f"no client for provider {self.provider!r}")
        return self._client

    # -- judgement ------------------------------------------------------
    def judge(self, candidates: Sequence[CandidateClip]) -> LLMJudgement | None:
        """Ask the model to score ``candidates``; ``None`` means "use fallback".

        Never raises: configuration problems, network errors, timeouts and
        invalid output all result in ``None`` (with a logged reason).
        """
        excerpts = [
            CandidateExcerpt(index=index, text=candidate.text or "")
            for index, candidate in enumerate(candidates)
        ]
        if not excerpts:
            return None

        reason = self.unavailability_reason()
        if reason is not None:
            _logger.info("LLM judgement skipped: %s", reason)
            return None

        system_prompt, user_prompt = build_request(excerpts)
        if self.is_remote:
            preview = user_prompt[:_DISCLOSURE_PREVIEW_CHARS]
            _logger.warning(
                "Remote LLM disclosure: sending %d chars to %s (model=%s). Preview: %s...",
                len(user_prompt),
                self.provider,
                self.model,
                preview.replace("\n", " "),
            )

        try:
            client = self._resolve_client()
            raw = client.complete(system_prompt=system_prompt, user_prompt=user_prompt)
            judgement = self._parse(raw)
        except Exception as exc:
            if self._fallback_client is not None:
                try:
                    _logger.warning(
                        "Primary LLM (%s) failed (%s); trying fallback LLM (NVIDIA Nemotron via OpenRouter)",
                        self.provider,
                        exc,
                    )
                    raw = self._fallback_client.complete(
                        system_prompt=system_prompt, user_prompt=user_prompt
                    )
                    judgement = self._parse(raw)
                    _logger.info("Fallback LLM judgement succeeded: %d scores", len(judgement.scores))
                    return judgement
                except Exception as fb_exc:
                    _logger.warning("Fallback LLM failed too: %s", fb_exc)

            _logger.warning(
                "LLM judgement failed (%s: %s); falling back to deterministic scorer",
                type(exc).__name__,
                exc,
            )
            return None

        _logger.info(
            "LLM judgement ok: %d scores from %s (model=%s)",
            len(judgement.scores),
            self.provider,
            self.model,
        )
        return judgement

    @staticmethod
    def _parse(raw: str) -> LLMJudgement:
        import json

        payload = json.loads(_extract_json(raw))
        judgement = LLMJudgement.model_validate(payload)
        if not judgement.scores:
            raise LLMResponseError("model returned no scores")
        return judgement


def _summarise(judgement: LLMJudgement) -> dict[str, Any]:  # pragma: no cover - debug aid
    return {
        "count": len(judgement.scores),
        "hash": short_hash(hash_payload([s.model_dump() for s in judgement.scores])),
    }
