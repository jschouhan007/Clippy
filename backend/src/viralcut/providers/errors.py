"""Typed provider errors and HTTP failure classification with secret redaction."""

from __future__ import annotations

from viralcut.core.exceptions import ViralCutError
from viralcut.core.logging import redact_secrets


class ProviderError(ViralCutError):
    """Base error raised by local or remote AI/TTS/vision provider adapters."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str = "unknown",
        status_code: int | None = None,
        retryable: bool = False,
        fallback_allowed: bool = True,
    ) -> None:
        safe_msg = redact_secrets(message)
        super().__init__(safe_msg)
        self.provider_id = provider_id
        self.status_code = status_code
        self.retryable = retryable
        self.fallback_allowed = fallback_allowed
        self.sanitized_message = safe_msg


class ProviderConfigError(ProviderError):
    """Invalid provider/model configuration or missing required credentials."""

    def __init__(self, message: str, *, provider_id: str = "unknown") -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=None,
            retryable=False,
            fallback_allowed=True,
        )


class ProviderAuthError(ProviderError):
    """Authentication/authorization failure (401/403 or missing API key)."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str = "unknown",
        status_code: int | None = 401,
    ) -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=status_code,
            retryable=False,
            fallback_allowed=True,
        )


class ProviderRateLimitError(ProviderError):
    """Quota or HTTP 429 rate-limit response."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str = "unknown",
        retry_after: float | None = None,
    ) -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=429,
            retryable=True,
            fallback_allowed=True,
        )
        self.retry_after = retry_after


class ProviderTimeoutError(ProviderError):
    """Request timeout or transient connection reset."""

    def __init__(self, message: str, *, provider_id: str = "unknown") -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=408,
            retryable=True,
            fallback_allowed=True,
        )


class ProviderUnavailableError(ProviderError):
    """Upstream 5xx outage or network unreachability."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str = "unknown",
        status_code: int | None = 503,
    ) -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=status_code,
            retryable=True,
            fallback_allowed=True,
        )


class ProviderInvalidRequestError(ProviderError):
    """Client/request validation failure (400/422, bad voice, too long)."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str = "unknown",
        status_code: int | None = 400,
        fallback_allowed: bool = False,
    ) -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=status_code,
            retryable=False,
            fallback_allowed=fallback_allowed,
        )


class ProviderMalformedResponseError(ProviderError):
    """Unexpected payload, invalid JSON, unknown frame index, or non-audio bytes."""

    def __init__(self, message: str, *, provider_id: str = "unknown") -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=None,
            retryable=False,
            fallback_allowed=True,
        )


class ProviderPrivacyBlockedError(ProviderError):
    """Blocked locally by consent or safety/face gate before any outbound call."""

    def __init__(self, message: str, *, provider_id: str = "unknown") -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=None,
            retryable=False,
            fallback_allowed=False,
        )


class ProviderCancelledError(ProviderError):
    """Execution cancelled by user request."""

    def __init__(self, message: str = "Cancelled by user.", *, provider_id: str = "unknown") -> None:
        super().__init__(
            message,
            provider_id=provider_id,
            status_code=None,
            retryable=False,
            fallback_allowed=False,
        )


def classify_http_status(
    provider_id: str,
    status_code: int,
    *,
    detail: str = "",
    retry_after: float | None = None,
) -> ProviderError:
    """Convert an HTTP error status code into a typed, sanitized ProviderError."""
    clean_detail = redact_secrets((detail or "").strip())[:240]
    suffix = f": {clean_detail}" if clean_detail else ""
    if status_code in (401, 403):
        return ProviderAuthError(
            f"{provider_id} rejected credentials (HTTP {status_code}){suffix}",
            provider_id=provider_id,
            status_code=status_code,
        )
    if status_code == 429:
        return ProviderRateLimitError(
            f"{provider_id} rate-limited or quota exhausted (HTTP 429){suffix}",
            provider_id=provider_id,
            retry_after=retry_after,
        )
    if status_code == 408:
        return ProviderTimeoutError(
            f"{provider_id} timed out (HTTP 408){suffix}",
            provider_id=provider_id,
        )
    if status_code in (400, 404, 422):
        return ProviderInvalidRequestError(
            f"{provider_id} rejected request (HTTP {status_code}){suffix}",
            provider_id=provider_id,
            status_code=status_code,
            fallback_allowed=False,
        )
    if status_code >= 500:
        return ProviderUnavailableError(
            f"{provider_id} upstream error (HTTP {status_code}){suffix}",
            provider_id=provider_id,
            status_code=status_code,
        )
    return ProviderUnavailableError(
        f"{provider_id} HTTP error ({status_code}){suffix}",
        provider_id=provider_id,
        status_code=status_code,
    )
