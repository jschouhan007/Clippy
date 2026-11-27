"""Tests for the deterministic FX RNG (Phase 2, pure & reproducible).

The resolver's determinism rests entirely on :mod:`viralcut.fx.rng`, so these
tests pin the properties that guarantee byte-identical output *across processes
and platforms*: no dependence on Python's salted :func:`hash`, on the global
:mod:`random` state, or on mapping insertion order. The cross-process test runs a
child interpreter twice with **different** ``PYTHONHASHSEED`` values and asserts
the derived values are identical.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from viralcut.fx.rng import canonicalize, cue_seed, hash01, hash_bits, seed_from

#: ``backend/src`` so the child interpreter finds ``viralcut`` regardless of how
#: the parent process was launched (editable install or ``PYTHONPATH``).
_SRC_DIR = Path(__file__).resolve().parents[1] / "src"

#: Prints three representative derivations as JSON (stable float repr).
_SNIPPET = (
    "import json;"
    "from viralcut.fx.rng import hash01, cue_seed, seed_from;"
    "print(json.dumps(["
    "hash01(7, 'a', 1, {'b': 2, 'a': 1}),"
    "cue_seed(3, 'b1', 'punch'),"
    "seed_from('s', 5)"
    "]))"
)


def _derive_with_hashseed(hashseed: str) -> list[object]:
    """Run the derivation snippet in a child interpreter with ``PYTHONHASHSEED``."""
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = hashseed
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(_SRC_DIR) + (os.pathsep + existing if existing else "")
    completed = subprocess.run(
        [sys.executable, "-c", _SNIPPET],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return json.loads(completed.stdout.strip())


def test_hash01_is_in_unit_interval() -> None:
    for i in range(500):
        assert 0.0 <= hash01(i, "part", i) < 1.0


def test_hash01_is_deterministic() -> None:
    assert hash01(5, "same", 1) == hash01(5, "same", 1)


def test_hash01_differs_for_different_inputs() -> None:
    assert hash01(5, "a") != hash01(5, "b")
    # The type tag keeps the string "1" distinct from the integer 1.
    assert hash01(5, 1) != hash01(5, "1")


def test_dict_ordering_is_irrelevant() -> None:
    assert hash01(1, {"a": 1, "b": 2}) == hash01(1, {"b": 2, "a": 1})


def test_hash_bits_is_unsigned_64_bit() -> None:
    value = hash_bits(1, "x")
    assert 0 <= value < (1 << 64)


def test_cue_seed_is_stable_and_purpose_sensitive() -> None:
    assert cue_seed(9, "seg0", "punch") == cue_seed(9, "seg0", "punch")
    assert cue_seed(9, "seg0", "punch") != cue_seed(9, "seg0", "shake")
    assert cue_seed(9, "seg0", "punch") != cue_seed(9, "seg1", "punch")


def test_seed_from_is_stable_and_non_negative() -> None:
    value = seed_from("source", "punchy")
    assert value == seed_from("source", "punchy")
    assert value >= 0
    assert value != seed_from("source", "clean")


def test_canonicalize_tags_seed_and_parts() -> None:
    text = canonicalize(7, "a", 1)
    assert text.startswith("i7")
    assert "sa" in text
    assert "i1" in text


def test_distribution_is_roughly_uniform() -> None:
    buckets = [0] * 10
    for i in range(2000):
        buckets[min(9, int(hash01(i, "uniform") * 10))] += 1
    # 2000 draws over 10 buckets -> ~200 each; allow a generous +-60 band.
    assert all(140 < count < 260 for count in buckets)


def test_values_are_identical_across_pythonhashseeds() -> None:
    baseline = _derive_with_hashseed("0")
    for hashseed in ("1", "12345", "987654321"):
        assert _derive_with_hashseed(hashseed) == baseline
