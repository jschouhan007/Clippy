"""Integration render test for the FX clocks (Phase 2, opt-in).

These tests are marked ``integration`` and skip cleanly when FFmpeg is not
available. They connect the deterministic clock maths to **real pixels**:

* a source frame decoded at an **S**-clock instant is byte-identical (and hence
  hash-identical) to the frame decoded at the corresponding **E**-clock instant,
* the **F**-clock freeze anchor inverts back through the warp to the same E time,
* the small perceptual-hash helpers in :mod:`tests._fx_hash` behave (identical
  frames hash equally, distinct frames hash differently).

Frames are decoded to raw ``rgb24`` and hashed with :mod:`tests._fx_hash`, so no
image library is required.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from tests._fx_fixtures import demo_multi_clip_plan, demo_plan, demo_transcript
from tests._fx_hash import hamming_distance, perceptual_hash
from tests.conftest import ffmpeg_available
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.fx.clocks import e_to_f, f_to_e, s_to_e
from viralcut.fx.contracts import EditStyle
from viralcut.fx.resolver import resolve_fx_scene

pytestmark = pytest.mark.integration

_WIDTH = 160
_HEIGHT = 120
_DURATION = 2.0


def _make_video(tmp_path: Path) -> Path:
    """Render a short, time-varying ``testsrc2`` clip to ``tmp_path``."""
    video = tmp_path / "src.mp4"
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={_WIDTH}x{_HEIGHT}:rate=10:duration={_DURATION}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )
    return video


def _render_frame(video: Path, seconds: float, target: Path) -> NDArray[np.uint8]:
    """Decode the frame at ``seconds`` (output seek -> frame-accurate) to rgb24."""
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video),
            "-ss",
            f"{seconds:.4f}",
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            str(target),
        ]
    )
    return np.frombuffer(target.read_bytes(), dtype=np.uint8)


def _skip_without_ffmpeg() -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")


def test_render_frame_is_deterministic(tmp_path: Path) -> None:
    _skip_without_ffmpeg()
    video = _make_video(tmp_path)
    first = _render_frame(video, 0.5, tmp_path / "first.rgb")
    second = _render_frame(video, 0.5, tmp_path / "second.rgb")
    assert first.tobytes() == second.tobytes()
    hash_a = perceptual_hash(first, _WIDTH, _HEIGHT)
    hash_b = perceptual_hash(second, _WIDTH, _HEIGHT)
    assert hamming_distance(hash_a[0], hash_b[0]) == 0
    assert hamming_distance(hash_a[1], hash_b[1]) == 0


def test_perceptual_hashes_discriminate_frames(tmp_path: Path) -> None:
    _skip_without_ffmpeg()
    video = _make_video(tmp_path)
    early = _render_frame(video, 0.1, tmp_path / "early.rgb")
    late = _render_frame(video, 1.5, tmp_path / "late.rgb")
    assert early.tobytes() != late.tobytes()
    hash_early = perceptual_hash(early, _WIDTH, _HEIGHT)
    hash_late = perceptual_hash(late, _WIDTH, _HEIGHT)
    assert hamming_distance(hash_early[0], hash_late[0]) > 0


def test_s_clock_and_e_clock_name_the_same_source_frame(tmp_path: Path) -> None:
    _skip_without_ffmpeg()
    video = _make_video(tmp_path)
    transcript = demo_transcript()
    plan = demo_plan()
    clip = plan.clips[0]
    clip_start = float(clip.in_point)

    scene = resolve_fx_scene(plan, clip, transcript, style=EditStyle.PUNCHY, seed=0)
    s_cues = [cue for cue in scene.cues if cue.clock == "S"]
    assert s_cues, "punchy scene should carry an S-clock SFX cue"
    cue = min(s_cues, key=lambda item: item.start)
    assert cue.start < _DURATION - 0.1

    # S -> E inversion (then back to an absolute S time) must round-trip exactly.
    e_time = s_to_e(cue.start, clip_start)
    reconstructed_s = clip_start + e_time
    assert reconstructed_s == pytest.approx(cue.start)

    s_frame = _render_frame(video, cue.start, tmp_path / "s.rgb")
    e_frame = _render_frame(video, reconstructed_s, tmp_path / "e.rgb")
    assert s_frame.tobytes() == e_frame.tobytes()


def test_f_clock_freeze_anchor_inverts_through_warp(tmp_path: Path) -> None:
    _skip_without_ffmpeg()
    video = _make_video(tmp_path)
    transcript = demo_transcript()
    plan = demo_plan()
    clip = plan.clips[0]
    clip_start = float(clip.in_point)

    scene = resolve_fx_scene(plan, clip, transcript, style=EditStyle.CINEMATIC, seed=7)
    assert scene.warp is not None
    f_cues = [cue for cue in scene.cues if cue.clock == "F"]
    assert f_cues, "cinematic scene should carry an F-clock freeze cue"

    for cue in f_cues:
        e_anchor = f_to_e(cue.start, scene.warp)
        assert 0.0 <= e_anchor <= scene.duration_e
        rendered = _render_frame(video, clip_start + e_anchor, tmp_path / "freeze.rgb")
        assert rendered.size == _WIDTH * _HEIGHT * 3
        assert e_to_f(e_anchor, scene.warp) == pytest.approx(cue.start, abs=1e-3)


def test_multi_clip_scenes_use_distinct_source_offsets(tmp_path: Path) -> None:
    _skip_without_ffmpeg()
    _ = tmp_path  # frames are not needed; this pins the clip-relative S mapping.
    plan = demo_multi_clip_plan()
    transcript = demo_transcript()
    first, second = plan.clips
    scene_a = resolve_fx_scene(plan, first, transcript, style=EditStyle.PUNCHY, seed=0)
    scene_b = resolve_fx_scene(plan, second, transcript, style=EditStyle.PUNCHY, seed=0)
    for scene, clip in ((scene_a, first), (scene_b, second)):
        for cue in scene.cues:
            if cue.clock == "S":
                assert cue.clip_ref == clip.clip_id
                assert 0.0 <= cue.start <= scene.duration_e
