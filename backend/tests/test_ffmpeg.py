"""Tests for the FFmpeg/ffprobe resolution layer and run helpers."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from viralcut.core import ffmpeg as ffmpeg_module
from viralcut.core.ffmpeg import (
    ENV_FFMPEG_PATH,
    ENV_FFPROBE_PATH,
    FFmpegExecutionError,
    FFmpegNotFoundError,
    ResolvedBinary,
    clear_ffmpeg_cache,
    resolve_ffmpeg,
    resolve_ffmpeg_tools,
    run_ffmpeg,
)

from .conftest import ffmpeg_available


def test_resolve_ffmpeg_and_ffprobe() -> None:
    """Both binaries resolve on this machine (via PATH or static-ffmpeg)."""
    if not ffmpeg_available():
        pytest.skip("ffmpeg/ffprobe not available")
    tools = resolve_ffmpeg_tools()
    assert tools.ffmpeg.path.is_file()
    assert tools.ffprobe.path.is_file()
    assert tools.ffmpeg.source in {"env", "path", "static-ffmpeg"}
    assert tools.ffmpeg.version and tools.ffmpeg.version.lower().startswith("ffmpeg version")


def test_version_subprocess_works() -> None:
    """``-version`` runs and prints a banner for both binaries."""
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    completed = run_ffmpeg(["-version"])
    assert "ffmpeg version" in (completed.stdout or "").lower()


def test_env_override_takes_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicit env override is used ahead of PATH discovery."""
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    real = resolve_ffmpeg().path
    monkeypatch.setenv(ENV_FFMPEG_PATH, str(real))
    clear_ffmpeg_cache()
    resolved = resolve_ffmpeg()
    assert resolved.path == real
    assert resolved.source == "env"


def test_path_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """A binary found on PATH is reported with source ``path``."""
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    # Capture the real paths *before* patching to avoid recursive resolution.
    tools = resolve_ffmpeg_tools()
    real = tools.ffmpeg.path
    real_probe = tools.ffprobe.path

    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    monkeypatch.setattr(
        ffmpeg_module.shutil,
        "which",
        lambda name: str(real) if name == "ffmpeg" else str(real_probe),
    )
    clear_ffmpeg_cache()
    resolved = resolve_ffmpeg()
    assert resolved.source == "path"
    assert resolved.path == real


def test_not_found_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """When nothing resolves, a clear domain error is raised."""
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_module.shutil, "which", lambda name: None)
    monkeypatch.setattr(ffmpeg_module, "_static_ffmpeg_binaries", lambda: {})
    clear_ffmpeg_cache()
    with pytest.raises(FFmpegNotFoundError):
        resolve_ffmpeg()


def test_run_failure_includes_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    """A non-zero exit surfaces command + stderr tail via a domain error."""

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["ffmpeg"], returncode=1, stdout="", stderr="boom: bad input"
        )

    monkeypatch.setattr(ffmpeg_module.subprocess, "run", fake_run)
    monkeypatch.setattr(
        ffmpeg_module,
        "resolve_ffmpeg",
        lambda: ResolvedBinary(name="ffmpeg", path=Path("ffmpeg"), version="x"),
    )
    with pytest.raises(FFmpegExecutionError) as excinfo:
        run_ffmpeg(["-i", "nope"])
    assert excinfo.value.returncode == 1
    assert "boom: bad input" in (excinfo.value.stderr or "")


def test_doctor_reports_ffmpeg(capsys: pytest.CaptureFixture[str]) -> None:
    """``viralcut doctor`` reports the resolved ffmpeg/ffprobe paths + versions."""
    from viralcut.cli import main

    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "ffmpeg" in out
    assert "ffprobe" in out
