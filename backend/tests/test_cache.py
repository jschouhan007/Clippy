"""Tests for the stage cache."""

from __future__ import annotations

from pathlib import Path

from viralcut.core.cache import CacheKey, StageCache


def _key(**overrides: str) -> CacheKey:
    base = {
        "source_hash": "abc123",
        "stage_name": "transcribe",
        "stage_version": "1",
        "params_hash": "params",
    }
    base.update(overrides)
    return CacheKey(**base)  # type: ignore[arg-type]


def test_set_get_roundtrip(tmp_path: Path) -> None:
    cache = StageCache(tmp_path)
    key = _key()
    assert cache.get(key) is None
    assert cache.exists(key) is False

    cache.set(key, {"segments": [1, 2, 3]})
    assert cache.exists(key) is True
    assert cache.get(key) == {"segments": [1, 2, 3]}


def test_different_keys_do_not_collide(tmp_path: Path) -> None:
    cache = StageCache(tmp_path)
    key_a = _key(stage_name="transcribe")
    key_b = _key(stage_name="scenes")
    cache.set(key_a, {"a": 1})
    cache.set(key_b, {"b": 2})
    assert cache.get(key_a) == {"a": 1}
    assert cache.get(key_b) == {"b": 2}


def test_from_params_is_deterministic() -> None:
    key_a = CacheKey.from_params(
        source_hash="h", stage_name="s", stage_version="1", params={"x": 1, "y": 2}
    )
    key_b = CacheKey.from_params(
        source_hash="h", stage_name="s", stage_version="1", params={"y": 2, "x": 1}
    )
    assert key_a.digest() == key_b.digest()


def test_delete_and_clear(tmp_path: Path) -> None:
    cache = StageCache(tmp_path)
    key = _key()
    cache.set(key, {"v": 1})
    assert cache.delete(key) is True
    assert cache.delete(key) is False

    cache.set(key, {"v": 1})
    cache.set(_key(stage_name="other"), {"v": 2})
    cache.clear()
    assert cache.exists(key) is False
