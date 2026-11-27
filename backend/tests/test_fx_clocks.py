"""Tests for the S/E/F clock mapping helpers (Phase 1, pure & deterministic)."""

from __future__ import annotations

import pytest

from viralcut.fx.clocks import EPSILON, e_to_f, e_to_s, f_to_e, s_to_e
from viralcut.fx.contracts import FreezeSpan, RateSegment, WarpPlan

# ---------------------------------------------------------------------------
# S <-> E
# ---------------------------------------------------------------------------


def test_s_to_e_offsets_by_clip_start() -> None:
    assert s_to_e(12.5, 10.0) == pytest.approx(2.5)


def test_e_to_s_inverts_s_to_e() -> None:
    for s in (0.0, 1.0, 3.75, 99.5):
        assert e_to_s(s_to_e(s, 10.0), 10.0) == pytest.approx(s)


def test_s_to_e_rejects_negative_clip_start() -> None:
    with pytest.raises(ValueError):
        s_to_e(1.0, -1.0)
    with pytest.raises(ValueError):
        e_to_s(1.0, -1.0)


# ---------------------------------------------------------------------------
# E <-> F, identity
# ---------------------------------------------------------------------------


def test_identity_when_no_warp() -> None:
    assert e_to_f(7.0) == pytest.approx(7.0)
    assert f_to_e(7.0) == pytest.approx(7.0)


def test_identity_warp_is_passthrough() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=10.0, rate=1.0)])
    assert e_to_f(4.0, warp) == pytest.approx(4.0)
    assert f_to_e(4.0, warp) == pytest.approx(4.0)


# ---------------------------------------------------------------------------
# E <-> F, rate ramps
# ---------------------------------------------------------------------------


def test_rate_span_scales_and_inverts() -> None:
    # 0..10s at 2x speed -> 0..5s in F.
    warp = WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=10.0, rate=2.0)])
    assert e_to_f(5.0, warp) == pytest.approx(2.5)
    assert e_to_f(10.0, warp) == pytest.approx(5.0)
    assert f_to_e(2.5, warp) == pytest.approx(5.0)
    assert f_to_e(5.0, warp) == pytest.approx(10.0)


def test_rate_then_unwarped_tail() -> None:
    # Fast 0..10 then normal 10..20.
    warp = WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=10.0, rate=2.0)])
    assert e_to_f(15.0, warp) == pytest.approx(10.0)  # 5 + (15-10)
    assert f_to_e(10.0, warp) == pytest.approx(15.0)


def test_rate_warp_round_trips() -> None:
    warp = WarpPlan(
        rate_segments=[
            RateSegment(e_start=0.0, e_end=4.0, rate=2.0),
            RateSegment(e_start=4.0, e_end=8.0, rate=0.5),
        ]
    )
    for e in (0.0, 1.5, 4.0, 6.0, 12.0):
        assert f_to_e(e_to_f(e, warp), warp) == pytest.approx(e)


# ---------------------------------------------------------------------------
# E <-> F, freezes
# ---------------------------------------------------------------------------


def test_freeze_adds_held_time_and_inverts() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=5.0, hold_f=1.0)])
    assert e_to_f(3.0, warp) == pytest.approx(3.0)
    assert e_to_f(5.0, warp) == pytest.approx(6.0)
    assert e_to_f(7.0, warp) == pytest.approx(8.0)
    # An F-instant inside the hold maps back to the freeze's E anchor.
    assert f_to_e(5.5, warp) == pytest.approx(5.0)
    assert f_to_e(3.0, warp) == pytest.approx(3.0)
    assert f_to_e(8.0, warp) == pytest.approx(7.0)


def test_freeze_plus_rate_collapses_span() -> None:
    warp = WarpPlan(
        rate_segments=[RateSegment(e_start=0.0, e_end=10.0, rate=2.0)],
        freezes=[FreezeSpan(at_e=5.0, hold_f=0.5)],
    )
    # 5s of 2x = 2.5, plus 0.5 held = 3.0 at the freeze point.
    assert e_to_f(5.0, warp) == pytest.approx(3.0)
    assert f_to_e(3.0, warp) == pytest.approx(5.0)


# ---------------------------------------------------------------------------
# Determinism / purity
# ---------------------------------------------------------------------------


def test_conversions_are_deterministic() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=2.0, hold_f=0.75)])
    first = [e_to_f(t, warp) for t in (0.0, 1.0, 2.0, 3.0)]
    second = [e_to_f(t, warp) for t in (0.0, 1.0, 2.0, 3.0)]
    assert first == second


def test_epsilon_constant_is_positive() -> None:
    assert EPSILON > 0.0
