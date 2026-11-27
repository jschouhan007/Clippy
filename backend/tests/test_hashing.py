"""Tests for deterministic hashing."""

from __future__ import annotations

from pathlib import Path

from viralcut.core.hashing import (
    hash_bytes,
    hash_dict,
    hash_file,
    hash_payload,
    hash_text,
)


def test_hash_text_is_deterministic_and_hex() -> None:
    digest = hash_text("hello world")
    assert digest == hash_text("hello world")
    assert len(digest) == 64
    int(digest, 16)  # must be valid hex


def test_hash_text_changes_with_content() -> None:
    assert hash_text("a") != hash_text("b")


def test_hash_file_streams_and_matches_bytes(tmp_path: Path) -> None:
    path = tmp_path / "sample.bin"
    payload = b"viralcut" * 10000
    path.write_bytes(payload)
    assert hash_file(path) == hash_bytes(payload)


def test_hash_dict_is_order_independent() -> None:
    assert hash_dict({"a": 1, "b": 2}) == hash_dict({"b": 2, "a": 1})


def test_hash_payload_handles_nested_structures() -> None:
    payload = {"segments": [{"start": 0.0, "text": "hi"}], "lang": "en"}
    assert hash_payload(payload) == hash_payload(dict(payload))


def test_hash_dict_differs_for_different_values() -> None:
    assert hash_dict({"a": 1}) != hash_dict({"a": 2})
