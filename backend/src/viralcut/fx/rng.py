"""Deterministic seeded RNG for the FX resolver (clean-room).

Every "random-ish" choice the FX resolver makes (which beat gets a punch, which
direction a shake leans, which SFX plays) is derived from a **stable**, SHA-256
based hash - never from Python's salted :func:`hash` and never from the global
:mod:`random` state. This makes the resolver a *pure* function: given the same
seed and inputs it produces byte-identical output across runs, processes and
platforms (see :mod:`viralcut.fx.resolver`).

Two primitives are exposed:

* :func:`hash01` - a stable float in ``[0, 1)`` from a seed plus arbitrary
  "parts"; used for thresholds, intensities and lerps.
* :func:`cue_seed` - a stable integer seed for one cue, composed from the beat id
  and a *purpose* string. Because the cue seed never depends on a global counter,
  adding or removing one beat can never perturb another beat's stream.

This is an independent re-implementation of the *idea* of seeded determinism
(:file:`docs/analysis-supoclip.md`, section 6.6: ``hash01(cue_seed(seed, beat_id,
purpose), n)``). No SupoClip code, schema or fixture was copied.
"""

from __future__ import annotations

import hashlib
from typing import Any

__all__ = [
    "canonicalize",
    "cue_seed",
    "hash01",
    "hash_bits",
    "seed_from",
]

#: Unit-separator used to join canonical tokens (chosen so it cannot appear in a
#: plain string part and therefore cannot create hash collisions by concatenation).
_SEP = "\x1f"

#: Number of mantissa bits of an IEEE-754 double that map exactly from an int.
_MANTISSA_BITS = 53
_MANTISSA_MASK_SHIFT = 64 - _MANTISSA_BITS


def _token(part: Any) -> str:
    """Return a deterministic, type-tagged token for one hash input ``part``.

    The tag prefix keeps, e.g., the string ``"1"`` distinct from the integer
    ``1``. ``bool`` is handled before ``int`` because it subclasses it. Unknown
    object types fall back to a type-qualified token (no memory address) so the
    result stays stable across processes.
    """
    if part is None:
        return "n"
    if isinstance(part, bool):
        return "b1" if part else "b0"
    if isinstance(part, int):
        return f"i{part}"
    if isinstance(part, float):
        return f"f{part!r}"
    if isinstance(part, str):
        return f"s{part}"
    if isinstance(part, (list, tuple)):
        return "l[" + _SEP.join(_token(item) for item in part) + "]"
    if isinstance(part, dict):
        ordered = sorted(part.items(), key=lambda item: str(item[0]))
        return "d{" + _SEP.join(f"{_token(key)}={_token(val)}" for key, val in ordered) + "}"
    return f"o{type(part).__module__}.{type(part).__qualname__}"


def canonicalize(seed: int, *parts: object) -> str:
    """Return the canonical text hashed for ``seed`` plus ``parts``.

    Stable across runs, platforms and ``PYTHONHASHSEED`` values: mapping keys are
    sorted and Python's salted :func:`hash` is never consulted. Exposed mainly so
    tests can assert the exact bytes that feed the digest.
    """
    tokens = [f"i{int(seed)}", *(_token(part) for part in parts)]
    return _SEP.join(tokens)


def _digest(seed: int, *parts: object) -> bytes:
    """Return the SHA-256 digest of the canonical form of the inputs."""
    return hashlib.sha256(canonicalize(seed, *parts).encode("utf-8")).digest()


def hash_bits(seed: int, *parts: object) -> int:
    """Return a stable unsigned 64-bit integer derived from the inputs.

    Uses the first eight bytes of a SHA-256 digest, so the value is uniformly
    distributed and fully reproducible.
    """
    return int.from_bytes(_digest(seed, *parts)[:8], "big")


def hash01(seed: int, *parts: object) -> float:
    """Return a stable float in ``[0, 1)`` derived from ``seed`` and ``parts``.

    The top :data:`_MANTISSA_BITS` bits of the digest are used so the result maps
    exactly onto a double mantissa - a uniform draw with no global state and no
    dependence on wall-clock time or process identity.
    """
    value = hash_bits(seed, *parts) >> _MANTISSA_MASK_SHIFT
    return value / float(1 << _MANTISSA_BITS)


def cue_seed(seed: int, beat_id: str, purpose: str) -> int:
    """Return a stable per-cue integer seed for ``(beat_id, purpose)``.

    Composing the cue seed from the beat id and a purpose label (instead of a
    global index) means each cue owns an independent deterministic stream: adding
    or removing an unrelated beat never changes another cue's draws.
    """
    return hash_bits(seed, "cue", str(beat_id), str(purpose))


def seed_from(*parts: object, base: int = 0) -> int:
    """Return a stable non-negative seed derived from arbitrary ``parts``.

    Convenience for deriving a scene/plan-level seed from structured inputs (for
    example a source hash and a user seed) without reaching for :func:`hash`.
    """
    return hash_bits(base, *parts)
