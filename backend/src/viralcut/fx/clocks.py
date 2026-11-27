"""Deterministic S/E/F clock mapping helpers (clean-room).

The three-clock model is the heart of the FX contracts (see
:mod:`viralcut.fx.contracts` for the full definition):

* **S** - source seconds (original media),
* **E** - edit seconds (after cut assembly, before warp),
* **F** - final seconds (after speed ramps / freezes).

This module provides the *pure, deterministic, I/O-free* conversions between the
clocks. Given the same inputs they always return the same result - there is no
randomness, no global state and no dependency on wall-clock time.

Conversions
-----------
* :func:`s_to_e` / :func:`e_to_s` translate between the source timeline and the
  warp-free edit timeline using a clip's ``clip_start`` (its S-clock in-point).
* :func:`e_to_f` / :func:`f_to_e` apply the optional
  :class:`~viralcut.fx.contracts.WarpPlan`.

The E -> F transform decomposes cleanly into two independent contributions:

1. **Rate scaling** - each rate span ``[e_start, e_end)`` compresses/expands by
   ``1 / rate``; regions outside any rate span are identity.
2. **Freezes** - each freeze at an E instant adds ``hold_f`` F-seconds *without*
   consuming E-time (a step jump in F).

This decomposition is what makes the mapping cheap and exactly invertible (except
inside a freeze jump, whose inverse is defined to be the freeze's E anchor).

``instant_is_safe`` re-exports :func:`viralcut.fx.kinds.instant_is_safe` so callers
can import the whole clock API from one module.
"""

from __future__ import annotations

from viralcut.fx.contracts import RateSegment, WarpPlan
from viralcut.fx.kinds import FxCueKind
from viralcut.fx.kinds import instant_is_safe as _instant_is_safe

__all__ = [
    "EPSILON",
    "e_to_f",
    "e_to_s",
    "f_to_e",
    "instant_is_safe",
    "s_to_e",
]

#: Numerical tolerance for comparisons against warp segment boundaries.
EPSILON = 1e-9


def s_to_e(s_seconds: float, clip_start: float) -> float:
    """Map an S-clock (source) time to the E-clock.

    ``clip_start`` is the clip's in-point in source seconds, so the first frame of
    the clip maps to ``E == 0``. The clip's in-point must not be negative.
    """
    if clip_start < 0:
        raise ValueError("clip_start must be non-negative.")
    return s_seconds - clip_start


def e_to_s(e_seconds: float, clip_start: float) -> float:
    """Inverse of :func:`s_to_e`: map an E-clock time back to source seconds."""
    if clip_start < 0:
        raise ValueError("clip_start must be non-negative.")
    return e_seconds + clip_start


def instant_is_safe(kind: FxCueKind) -> bool:
    """Return ``True`` when ``kind`` may be placed as an instant (point) cue.

    Re-exported from :mod:`viralcut.fx.kinds` so the clock API is importable from
    a single module.
    """
    return _instant_is_safe(kind)


def _sorted_segments(warp: WarpPlan) -> list[RateSegment]:
    return sorted(warp.rate_segments, key=lambda seg: seg.e_start)


def _rate_map(e_seconds: float, segments: list[RateSegment]) -> float:
    """Map E -> F considering only rate segments (freezes excluded).

    Regions outside any rate span are identity; gaps between spans pass through
    unchanged.
    """
    f = 0.0
    covered = 0.0
    for seg in segments:
        if e_seconds <= seg.e_start + EPSILON:
            # The target lies before this span; the remainder is identity-scaled.
            if e_seconds > covered:
                f += e_seconds - covered
                covered = e_seconds
            break
        # Identity region between the last covered position and this span.
        if seg.e_start > covered:
            f += seg.e_start - covered
            covered = seg.e_start
        hi = min(seg.e_end, e_seconds)
        if hi > covered:
            f += (hi - covered) / seg.rate
            covered = hi
        if e_seconds <= seg.e_end + EPSILON:
            break
    # Any remaining E-time past the last processed position is identity-scaled.
    if e_seconds > covered:
        f += e_seconds - covered
    return f


def _freeze_added(e_seconds: float, warp: WarpPlan) -> float:
    """Total F-time contributed by freezes at or before ``e_seconds``."""
    return sum(
        freeze.hold_f
        for freeze in warp.freezes
        if freeze.at_e <= e_seconds + EPSILON
    )


def e_to_f(e_seconds: float, warp: WarpPlan | None = None) -> float:
    """Map an E-clock time to the F-clock, applying the optional ``warp``.

    With no warp (or an identity warp) this is the identity. Rate spans scale by
    ``1 / rate``; freezes at or before ``e_seconds`` add their held F-duration.
    """
    if warp is None:
        return e_seconds
    return _rate_map(e_seconds, _sorted_segments(warp)) + _freeze_added(
        e_seconds, warp
    )


def _rate_inverse(f_seconds: float, segments: list[RateSegment]) -> float:
    """Inverse of :func:`_rate_map` (rate segments only)."""
    e_covered = 0.0
    f_covered = 0.0
    for seg in segments:
        gap = seg.e_start - e_covered
        if f_seconds <= f_covered + gap + EPSILON:
            return e_covered + (f_seconds - f_covered)
        f_covered += gap
        e_covered = seg.e_start
        scaled = (seg.e_end - seg.e_start) / seg.rate
        if f_seconds <= f_covered + scaled + EPSILON:
            return e_covered + (f_seconds - f_covered) * seg.rate
        f_covered += scaled
        e_covered = seg.e_end
    return e_covered + (f_seconds - f_covered)


def f_to_e(f_seconds: float, warp: WarpPlan | None = None) -> float:
    """Inverse of :func:`e_to_f`: map an F-clock time back to the E-clock.

    Freezes contribute held F-time but no E-time, so an F-instant landing inside a
    freeze maps back to that freeze's E anchor.
    """
    if warp is None:
        return f_seconds

    segments = _sorted_segments(warp)
    holds_before = 0.0
    for freeze in sorted(warp.freezes, key=lambda item: item.at_e):
        anchor_f = _rate_map(freeze.at_e, segments) + holds_before
        if f_seconds <= anchor_f + EPSILON:
            # Target is before (or exactly at) this freeze's jump.
            return _rate_inverse(f_seconds - holds_before, segments)
        if f_seconds <= anchor_f + freeze.hold_f + EPSILON:
            # Target falls inside the freeze's held span -> its E anchor.
            return freeze.at_e
        holds_before += freeze.hold_f
    return _rate_inverse(f_seconds - holds_before, segments)
