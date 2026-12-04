"""Stage cache keyed by content and stage identity.

A cache entry is addressed by
``(source_hash, stage_name, stage_version, params_hash)`` and stored as a JSON
artifact under the cache directory. This lets a failed later stage reuse the
expensive output of earlier stages without re-running them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .hashing import hash_dict, hash_text
from .logging import get_logger
from .paths import sanitize_name

_logger = get_logger("core.cache")


@dataclass(frozen=True)
class CacheKey:
    """Immutable cache address.

    ``params_hash`` should be derived from the stage parameters; use
    :meth:`from_params` to compute it deterministically.
    """

    source_hash: str
    stage_name: str
    stage_version: str
    params_hash: str

    @classmethod
    def from_params(
        cls,
        *,
        source_hash: str,
        stage_name: str,
        stage_version: str,
        params: Any | None = None,
    ) -> CacheKey:
        """Build a key, hashing ``params`` into the ``params_hash`` slot."""
        params_hash = hash_dict(params) if isinstance(params, dict) else hash_text(repr(params))
        return cls(
            source_hash=source_hash,
            stage_name=stage_name,
            stage_version=stage_version,
            params_hash=params_hash,
        )

    def digest(self) -> str:
        """Return the combined digest used as the on-disk filename."""
        return hash_dict(self.as_dict())

    def as_dict(self) -> dict[str, str]:
        return {
            "source_hash": self.source_hash,
            "stage_name": self.stage_name,
            "stage_version": self.stage_version,
            "params_hash": self.params_hash,
        }

    def relative_path(self) -> Path:
        """Return the relative artifact path for this key (sanitised)."""
        return (
            Path(sanitize_name(self.stage_name, fallback="stage"))
            / sanitize_name(self.stage_version, fallback="v")
            / f"{self.digest()}.json"
        )


class StageCache:
    """File-backed JSON artifact cache."""

    def __init__(self, cache_dir: str | Path) -> None:
        self.cache_dir = Path(cache_dir)

    # -- path helpers ---------------------------------------------------
    def _path_for(self, key: CacheKey) -> Path:
        return self.cache_dir / key.relative_path()

    # -- operations -----------------------------------------------------
    def exists(self, key: CacheKey) -> bool:
        """Return whether an artifact exists for ``key``."""
        return self._path_for(key).is_file()

    def get(self, key: CacheKey) -> Any | None:
        """Return the cached artifact for ``key``, or ``None`` if absent/corrupt."""
        path = self._path_for(key)
        if not path.is_file():
            return None
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
            _logger.warning("Ignoring corrupt/unreadable stage cache %s: %s", path.name, exc)
            return None

    def set(self, key: CacheKey, value: Any) -> Path:
        """Persist ``value`` for ``key`` and return the artifact path."""
        path = self._path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
        tmp_path.replace(path)
        return path

    def delete(self, key: CacheKey) -> bool:
        """Remove the artifact for ``key``; returns ``True`` if one existed."""
        path = self._path_for(key)
        if path.is_file():
            path.unlink()
            return True
        return False

    def clear(self) -> None:
        """Remove every cached artifact under the cache directory."""
        if not self.cache_dir.exists():
            return
        for child in self.cache_dir.rglob("*.json"):
            child.unlink()
