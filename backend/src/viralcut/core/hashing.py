"""Content hashing utilities.

Provides deterministic sha256 hashing for files (streaming, so large media never
loads fully into memory), for JSON-serialisable payloads, and for dictionaries
using a stable canonical form.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_CHUNK_SIZE = 8 * 1024 * 1024  # 8 MiB streaming hash buffer


def _canonical_json(payload: Any) -> bytes:
    """Serialise ``payload`` to canonical JSON bytes.

    Keys are sorted, separators are compact and non-ASCII is preserved so the
    same logical object always produces the same bytes.
    """
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


def hash_file(path: str | Path, *, algorithm: str = "sha256") -> str:
    """Return the hex digest of ``path`` using a streaming read."""
    hasher = hashlib.new(algorithm)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def hash_bytes(data: bytes, *, algorithm: str = "sha256") -> str:
    """Return the hex digest of a bytes object."""
    hasher = hashlib.new(algorithm)
    hasher.update(data)
    return hasher.hexdigest()


def hash_text(text: str, *, algorithm: str = "sha256") -> str:
    """Return the hex digest of UTF-8 encoded ``text``."""
    return hash_bytes(text.encode("utf-8"), algorithm=algorithm)


def hash_payload(payload: Any, *, algorithm: str = "sha256") -> str:
    """Return the stable digest of any JSON-serialisable payload."""
    return hash_bytes(_canonical_json(payload), algorithm=algorithm)


def hash_dict(mapping: Mapping[str, Any], *, algorithm: str = "sha256") -> str:
    """Return the stable digest of a mapping using canonical JSON ordering."""
    return hash_payload(dict(mapping), algorithm=algorithm)


def canonical_json_bytes(payload: Any) -> bytes:
    """Public accessor for the canonical JSON encoding (for debugging)."""
    return _canonical_json(payload)


def short_hash(value: str, *, length: int = 12) -> str:
    """Return a truncated hash, useful for readable cache keys."""
    return value[:length]
