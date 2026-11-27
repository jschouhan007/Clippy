"""Tests for the E -> F time-warp translation (Phase 3, offline/fast).

Covers the pure math in :mod:`viralcut.fx.warp`: segment planning, the
piecewise ``F(T)`` expression, total F duration, and the A/V-synced
``filter_complex`` chains for rate ramps and freezes. No encoder is invoked.
"""

from __future__ import annotations

from itertools import pairwise

import pytest

from viralcut.fx.clocks import e_to_f, f_to_e
from viralcut.fx.contracts import FreezeSpan, RateSegment, WarpPlan
from viralcut.fx.warp import (
    WARP_VERSION,
    WarpSegment,
    build_audio_warp_complex,
    build_setpts_expression,
    build_video_warp_complex,
    rate_filter_expression,
    total_f_duration,
    warp_segments,
)


def test_version() -> None:
    assert WARP_VERSION == "1.0"


def test_warp_segment_predicates() -> None:
    identity = WarpSegment(0.0, 1.0)
    assert identity.is_identity is True
    assert identity.is_freeze is False

    freeze = WarpSegment(1.0, 1.0, hold_f=0.5)
    assert freeze.is_freeze is True
    assert freeze.is_identity is False


# ---------------------------------------------------------------------------
# Segment planning
# ---------------------------------------------------------------------------
def test_no_warp_is_single_identity_segment() -> None:
    assert warp_segments(None, 6.0) == [WarpSegment(0.0, 6.0)]


def test_rate_span_splits_into_identity_brackets() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=1.0, e_end=3.0, rate=2.0)])
    segments = warp_segments(warp, 6.0)
    assert [(s.e_start, s.e_end, s.rate) for s in segments] == [
        (0.0, 1.0, 1.0),
        (1.0, 3.0, 2.0),
        (3.0, 6.0, 1.0),
    ]
    # Segments are gap-free and cover the whole clip.
    assert segments[0].e_start == 0.0
    assert segments[-1].e_end == 6.0
    for prev, cur in pairwise(segments):
        assert prev.e_end == cur.e_start


def test_freeze_is_inserted_at_its_anchor() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=2.0, hold_f=1.0)])
    segments = warp_segments(warp, 6.0)
    assert [(s.e_start, s.e_end, s.hold_f) for s in segments] == [
        (0.0, 2.0, 0.0),
        (2.0, 2.0, 1.0),
        (2.0, 6.0, 0.0),
    ]


def test_freeze_at_clip_end_is_dropped() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=6.0, hold_f=1.0)])
    segments = warp_segments(warp, 6.0)
    assert all(not segment.is_freeze for segment in segments)
    assert [(s.e_start, s.e_end) for s in segments] == [(0.0, 6.0)]


def test_out_of_range_rate_windows_are_clamped() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=10.0, rate=1.5)])
    segments = warp_segments(warp, 4.0)
    assert segments[-1].e_end == 4.0
    assert segments[-1].rate == 1.5


def test_zero_duration_yields_single_empty_segment() -> None:
    assert warp_segments(None, 0.0) == [WarpSegment(0.0, 0.0)]


# ---------------------------------------------------------------------------
# Duration math (must agree with the clocks module)
# ---------------------------------------------------------------------------
def test_total_f_duration_matches_e_to_f_for_rate_span() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=1.0, e_end=3.0, rate=2.0)])
    # 1s identity + 2s at 2x (== 1s) + 3s identity == 5s
    assert total_f_duration(warp, 6.0) == 5.0
    assert total_f_duration(warp, 6.0) == pytest.approx(e_to_f(6.0, warp))


def test_total_f_duration_adds_freeze_hold() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=2.0, hold_f=1.0)])
    assert total_f_duration(warp, 6.0) == 7.0
    assert total_f_duration(None, 6.0) == 6.0


def test_rate_map_and_inverse_round_trip() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=1.0, e_end=3.0, rate=2.0)])
    for e_time in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.5, 6.0):
        assert f_to_e(e_to_f(e_time, warp), warp) == pytest.approx(e_time, abs=1e-6)


def test_freeze_anchor_inverts_to_its_e_point() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=2.0, hold_f=1.0)])
    # A freeze injects its held F-time AT its anchor, so the anchor lands 1.0s
    # later on the F clock (identical to test_fx_clocks.py::freeze semantics).
    assert e_to_f(2.0, warp) == pytest.approx(3.0)
    assert e_to_f(3.0, warp) == pytest.approx(4.0)
    # Any F instant inside the held window maps back to the freeze anchor.
    assert f_to_e(2.5, warp) == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# F(T) expression
# ---------------------------------------------------------------------------
def test_rate_expression_is_none_for_identity() -> None:
    assert rate_filter_expression(None) is None
    assert rate_filter_expression(WarpPlan(rate_segments=[RateSegment(
        e_start=0.0, e_end=1.0, rate=1.0
    )])) is None


def test_rate_expression_is_piecewise() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=1.0, e_end=3.0, rate=2.0)])
    expr = rate_filter_expression(warp)
    assert expr is not None
    assert expr.startswith("if(lt(T,")
    assert "/2.000000" in expr


def test_rate_expression_folds_in_freezes() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=2.0, hold_f=1.0)])
    expr = rate_filter_expression(warp)
    assert expr is not None
    assert "+1.000000*gte(T,2.000000)" in expr


def test_setpts_expression_uses_pts_variable() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=1.0, e_end=2.0, rate=1.25)])
    expr = build_setpts_expression(warp)
    assert expr is not None
    assert "PTS" in expr
    assert build_setpts_expression(None) is None


# ---------------------------------------------------------------------------
# filter_complex chains
# ---------------------------------------------------------------------------
def test_video_warp_null_passthrough_when_identity() -> None:
    assert build_video_warp_complex(None, 6.0) == ["[0:v]null[vwarp]"]


def test_video_warp_splits_trims_and_concats() -> None:
    warp = WarpPlan(rate_segments=[RateSegment(e_start=1.0, e_end=3.0, rate=2.0)])
    chains = build_video_warp_complex(warp, 6.0)
    assert chains[0] == "[0:v]split=3[vsrc0][vsrc1][vsrc2]"
    assert any("setpts=(PTS-STARTPTS)/2.000000[vseg1]" in chain for chain in chains)
    assert chains[-1] == "[vseg0][vseg1][vseg2]concat=n=3:v=1:a=0[vwarp]"


def test_video_warp_freeze_uses_tpad_clone() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=2.0, hold_f=1.0)])
    chains = build_video_warp_complex(warp, 6.0)
    assert any("tpad=stop_mode=clone:stop_duration=1.0" in chain for chain in chains)


def test_audio_warp_null_passthrough_when_identity() -> None:
    assert build_audio_warp_complex(None, 6.0) == ["[0:a]anull[awarp]"]


def test_audio_warp_clamps_atempo_and_pads_freezes() -> None:
    fast = WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=2.0, rate=3.0)])
    chains = build_audio_warp_complex(fast, 4.0)
    assert any("atempo=2.000000" in chain for chain in chains)  # clamped to 2.0

    slow = WarpPlan(rate_segments=[RateSegment(e_start=0.0, e_end=2.0, rate=0.25)])
    chains = build_audio_warp_complex(slow, 4.0)
    assert any("atempo=0.500000" in chain for chain in chains)  # clamped to 0.5

    freeze = WarpPlan(freezes=[FreezeSpan(at_e=1.0, hold_f=0.5)])
    chains = build_audio_warp_complex(freeze, 4.0)
    assert any("apad=pad_dur=0.5" in chain for chain in chains)


def test_video_and_audio_chains_share_segment_count() -> None:
    warp = WarpPlan(
        rate_segments=[RateSegment(e_start=1.0, e_end=2.0, rate=1.5)],
        freezes=[FreezeSpan(at_e=3.0, hold_f=0.4)],
    )
    video = build_video_warp_complex(warp, 6.0)
    audio = build_audio_warp_complex(warp, 6.0)
    segments = warp_segments(warp, 6.0)
    assert f"split={len(segments)}" in video[0]
    assert f"asplit={len(segments)}" in audio[0]
    # Both end in a concat of the same arity, keeping A/V in sync.
    assert video[-1].endswith(f"concat=n={len(segments)}:v=1:a=0[vwarp]")
    assert audio[-1].endswith(f"concat=n={len(segments)}:v=0:a=1[awarp]")


def test_custom_labels_are_honoured() -> None:
    warp = WarpPlan(freezes=[FreezeSpan(at_e=1.0, hold_f=0.2)])
    video = build_video_warp_complex(warp, 2.0, in_label="vfx", out_label="vwarpx")
    audio = build_audio_warp_complex(warp, 2.0, in_label="awarp_in", out_label="awarp_out")
    assert video[0].startswith("[vfx]split=")
    assert video[-1].endswith("[vwarpx]")
    assert audio[0].startswith("[awarp_in]asplit=")
    assert audio[-1].endswith("[awarp_out]")