"""Shared pytest fixtures.

Keeps tests fast and fully offline by default: temporary directories and a
temporary SQLite file are used so nothing touches the real user profile or
network. FFmpeg-dependent fixtures generate tiny synthetic media with the
resolved ffmpeg binary and skip gracefully when ffmpeg is unavailable.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from viralcut.core.config import reset_settings_cache
from viralcut.core.ffmpeg import FFmpegError, clear_ffmpeg_cache, resolve_ffmpeg, run_ffmpeg
from viralcut.projects import db as db_module


@pytest.fixture(autouse=True)
def _isolate_settings() -> Iterator[None]:
    """Ensure the memoised settings/engine never leak between tests."""
    reset_settings_cache()
    db_module.reset_engine()
    clear_ffmpeg_cache()
    yield
    reset_settings_cache()
    db_module.reset_engine()
    clear_ffmpeg_cache()


@pytest.fixture()
def tmp_db_url(tmp_path: Path) -> str:
    """Return a ``sqlite:///`` URL pointing at a temp database file."""
    return f"sqlite:///{(tmp_path / 'test.db').as_posix()}"


def ffmpeg_available() -> bool:
    """Return whether ffmpeg resolves and runs on this machine."""
    try:
        resolve_ffmpeg()
    except FFmpegError:
        return False
    try:
        run_ffmpeg(["-version"])
    except FFmpegError:
        return False
    return True


@pytest.fixture()
def synthetic_video(tmp_path: Path) -> Path:
    """Generate a 1s color test video with a sine audio track (skips if no ffmpeg)."""
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    target = tmp_path / "synthetic.mp4"
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=15:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(target),
        ]
    )
    return target.resolve()


@pytest.fixture()
def synthetic_video_no_audio(tmp_path: Path) -> Path:
    """Generate a 1s video with no audio track (skips if no ffmpeg)."""
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    target = tmp_path / "silent.mp4"
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=15:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(target),
        ]
    )
    return target.resolve()
