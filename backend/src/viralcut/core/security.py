"""Cryptographic, session, rate-limiting, and HTTP security helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

SESSION_COOKIE_NAME = "clipcat_session"
OAUTH_STATE_COOKIE_NAME = "clipcat_oauth_state"

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    """Hash ``password`` with scrypt + 16-byte random salt."""
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Constant-time password verification against a stored scrypt hash."""
    if not password or not stored_hash:
        return False
    try:
        parts = stored_hash.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an opaque session or promo token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def sign_payload(payload: str, secret: str) -> str:
    """Sign an ASCII payload using HMAC-SHA256 (URL-safe)."""
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
    encoded_sig = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    encoded_body = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f"{encoded_body}.{encoded_sig}"


def verify_signed_payload(token: str | None, secret: str) -> str | None:
    """Verify and return payload signed with :func:`sign_payload`, or ``None``."""
    if not token or "." not in token:
        return None
    try:
        encoded_body, encoded_sig = token.split(".", 1)
        pad_b = "=" * (-len(encoded_body) % 4)
        payload_bytes = base64.urlsafe_b64decode((encoded_body + pad_b).encode("ascii"))
        payload = payload_bytes.decode("utf-8")
        expected_sig = hmac.new(
            secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
        ).digest()
        pad_s = "=" * (-len(encoded_sig) % 4)
        actual_sig = base64.urlsafe_b64decode((encoded_sig + pad_s).encode("ascii"))
        if not hmac.compare_digest(actual_sig, expected_sig):
            return None
        return payload
    except Exception:
        return None


def safe_relative_redirect(target: str | None, fallback: str = "/studio") -> str:
    """Sanitize a post-login redirect to relative same-origin paths only."""
    if not target:
        return fallback
    cleaned = target.strip()
    if not cleaned.startswith("/") or cleaned.startswith("//") or "\\" in cleaned:
        return fallback
    return cleaned


def mask_code_hint(code: str) -> str:
    """Return masked preview of a promo code for Admin tables."""
    clean = code.strip().upper()
    if len(clean) <= 6:
        return f"{clean[:2]}****"
    return f"{clean[:4]}...{clean[-4:]}"


class InMemoryRateLimiter:
    """Thread-safe sliding-window rate limiter with bounded key eviction."""

    def __init__(self, *, max_keys: int = 10_000) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._last_seen: dict[str, float] = {}
        self._max_keys = max(16, int(max_keys))

    def _evict_if_needed(self, cutoff: float) -> None:
        expired = [
            k
            for k, q in self._hits.items()
            if (not q or q[-1] < cutoff)
        ]
        for k in expired:
            self._hits.pop(k, None)
            self._last_seen.pop(k, None)
        while len(self._hits) >= self._max_keys and self._last_seen:
            oldest_key = min(self._last_seen, key=lambda k: self._last_seen[k])
            self._hits.pop(oldest_key, None)
            self._last_seen.pop(oldest_key, None)

    def check(self, key: str, *, limit: int, window_seconds: float) -> tuple[bool, int]:
        """Record a hit and return ``(allowed, retry_after_seconds)``."""
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            if key not in self._hits and len(self._hits) >= self._max_keys:
                self._evict_if_needed(cutoff)
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            self._last_seen[key] = now
            if len(q) >= limit:
                retry_after = max(1, int(window_seconds - (now - q[0])))
                return False, retry_after
            q.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._last_seen.clear()


auth_rate_limiter = InMemoryRateLimiter()
