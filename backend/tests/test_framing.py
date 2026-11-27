"""Tests for the Phase 4 framing policies and filter builders (offline, fast).

Covers :mod:`viralcut.fx.framing`: deterministic policy selection from synthetic
face layouts / cut rates / target aspect, and the well-formedness (plus Windows
path escaping) of the ``blurred_fit`` and ``split_layout`` filter builders. No
FFmpeg process is started here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from viralcut.core.schemas import Scene
from viralcut.fx.contracts import FaceBox, FaceSample
from viralcut.fx.framing import (
    FRAMING_VERSION,
    FramingPolicy,
    SplitLayout,
    blurred_fit_filter,
    choose_framing,
    escape_filter_path,
    split_layout_filter,
)


def _box(fx: float = 0.4) -> FaceBox:
    return FaceBox(x=fx, y=0.2, width=0.2, height=0.2)


def _sample(*xs: float, t: float = 0.0) -> FaceSample:
    return FaceSample(t=t, boxes=[_box(x) for x in xs])


def _scene(index: int, start: float, end: float) -> Scene:
    return Scene(index=index, start=start, end=end)


# ---------------------------------------------------------------------------
# Policy selection
# ---------------------------------------------------------------------------
def test_version_and_enum_values() -> None:
    assert FRAMING_VERSION == "1.0.0"
    assert FramingPolicy.SINGLE_SPEAKER == "single_speaker"
    assert FramingPolicy.BLURRED_FIT == "blurred_fit"
    assert FramingPolicy.INTERVIEW_SPLIT == "interview_split"
    assert FramingPolicy.GAMING_TOP_BOTTOM == "gaming_top_bottom"
    assert SplitLayout.STACKED == "stacked"
    assert SplitLayout.SIDE_BY_SIDE == "side_by_side"


def test_two_faces_selects_interview_split() -> None:
    faces = [_sample(0.1, 0.6, t=i * 0.5) for i in range(5)]
    assert choose_framing(None, faces, "9:16") is FramingPolicy.INTERVIEW_SPLIT


def test_single_face_selects_single_speaker() -> None:
    faces = [_sample(0.4, t=i * 0.5) for i in range(5)]
    assert choose_framing(None, faces, 9 / 16) is FramingPolicy.SINGLE_SPEAKER


def test_sparse_faces_still_single_speaker() -> None:
    # 3 of 5 samples show one face (0.6 >= 0.5) -> single speaker.
    faces = [
        _sample(0.4, t=0.0),
        _sample(0.4, t=0.5),
        _sample(0.4, t=1.0),
        FaceSample(t=1.5, boxes=[]),
        FaceSample(t=2.0, boxes=[]),
    ]
    assert choose_framing(None, faces, "9:16") is FramingPolicy.SINGLE_SPEAKER


def test_no_faces_portrait_fast_cut_is_gaming_top_bottom() -> None:
    # 4 scenes of 1.5s each -> mean < 2.0s -> fast cut; portrait target.
    scenes = [_scene(i, i * 1.5, (i + 1) * 1.5) for i in range(4)]
    assert choose_framing(scenes, None, "9:16") is FramingPolicy.GAMING_TOP_BOTTOM


def test_no_faces_portrait_slow_cut_is_blurred_fit() -> None:
    scenes = [_scene(i, i * 10.0, (i + 1) * 10.0) for i in range(2)]
    assert choose_framing(scenes, None, "9:16") is FramingPolicy.BLURRED_FIT


def test_landscape_target_is_blurred_fit() -> None:
    assert choose_framing(None, None, "16:9") is FramingPolicy.BLURRED_FIT


def test_choose_framing_accepts_plain_box_sequences() -> None:
    sequences = [[_box(0.1), _box(0.6)] for _ in range(4)]
    assert choose_framing(None, sequences, "9:16") is FramingPolicy.INTERVIEW_SPLIT


def test_invalid_aspect_raises() -> None:
    with pytest.raises(ValueError):
        choose_framing(None, None, "not-a-ratio")


# ---------------------------------------------------------------------------
# Blurred-fit builder
# ---------------------------------------------------------------------------
def test_blurred_fit_uses_split_and_overlay_without_background() -> None:
    graph = blurred_fit_filter(1080, 1920)
    assert "split=2" in graph
    assert "gblur=sigma=24.0" in graph
    assert "force_original_aspect_ratio=decrease" in graph
    assert "overlay=(W-w)/2:(H-h)/2" in graph
    assert graph.endswith("[vout]")


def test_blurred_fit_escapes_background_image_path(tmp_path: Path) -> None:
    background = tmp_path / "bg image.jpg"
    graph = blurred_fit_filter(background_image=background)
    escaped = escape_filter_path(background)
    assert f"movie={escaped}:loop=0" in graph
    assert escaped.startswith("'") and escaped.endswith("'")
    assert "\\:" in escaped
    # No raw drive-letter backslash survives into the filtergraph.
    assert "C:\\" not in graph


def test_blurred_fit_rejects_bad_dimensions() -> None:
    with pytest.raises(ValueError):
        blurred_fit_filter(0, 1920)


# ---------------------------------------------------------------------------
# Split-layout builder
# ---------------------------------------------------------------------------
def test_split_layout_stacked_full_width_cells() -> None:
    graph = split_layout_filter(1080, 1920, layout=SplitLayout.STACKED)
    assert "vstack=inputs=2" in graph
    assert "scale=1080:960" in graph  # (1920 - 0) // 2
    assert graph.endswith("[vout]")


def test_split_layout_side_by_side_half_width_cells() -> None:
    graph = split_layout_filter(1080, 1920, layout="side_by_side")
    assert "hstack=inputs=2" in graph
    assert "scale=540:1920" in graph  # 1080 // 2


def test_split_layout_gap_pads_first_cell_stacked() -> None:
    graph = split_layout_filter(1080, 1920, layout=SplitLayout.STACKED, gap=100)
    assert "scale=1080:910" in graph  # (1920 - 100) // 2
    assert "pad=1080:1010:0:0:color=black" in graph
    assert "vstack=inputs=2" in graph


def test_split_layout_gap_pads_first_cell_side_by_side() -> None:
    graph = split_layout_filter(1080, 1920, layout=SplitLayout.SIDE_BY_SIDE, gap=100)
    assert "scale=490:1920" in graph  # (1080 - 100) // 2
    assert "pad=590:1920:0:0:color=black" in graph
    assert "hstack=inputs=2" in graph


def test_split_layout_divider_image_is_escaped(tmp_path: Path) -> None:
    divider = tmp_path / "rule.png"
    graph = split_layout_filter(divider_image=divider)
    escaped = escape_filter_path(divider)
    assert f"movie={escaped}:loop=0[sldiv]" in graph
    assert "overlay=(W-w)/2:(H-h)/2" in graph
    assert escaped.startswith("'") and escaped.endswith("'")
    assert "C:\\" not in graph


def test_split_layout_rejects_unknown_layout() -> None:
    with pytest.raises(ValueError):
        split_layout_filter(1080, 1920, layout="diagonal")
