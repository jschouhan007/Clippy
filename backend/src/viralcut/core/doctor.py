"""Tool detection for the ``viralcut doctor`` command.

Probes the local machine for the external tools the full pipeline needs
(``ffmpeg``, ``ffprobe``) plus the optional build tools (``node``, ``pnpm``,
``rustc``, ``cargo``) and the running Python interpreter. Detection never raises
and never fails the task — missing tools are simply reported as absent.

FFmpeg/ffprobe are resolved via :mod:`viralcut.core.ffmpeg` so the report shows
the exact binary the pipeline would use (env override, PATH or the bundled
``static-ffmpeg`` binaries).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass

from viralcut.core.ffmpeg import FFmpegError, resolve_ffmpeg_tools


@dataclass(frozen=True)
class ToolInfo:
    """Result of probing a single external tool."""

    name: str
    present: bool
    version: str | None = None
    path: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "present": self.present,
            "version": self.version,
            "path": self.path,
            "error": self.error,
        }


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _run(cmd: list[str], timeout: float = 10.0) -> str | None:
    """Run ``cmd`` and return the first non-empty output line, or ``None``.

    Uses ``shell=False`` with a resolved executable path so it behaves the same
    on ``cmd.exe`` and POSIX shells. Errors are swallowed and reported as
    ``None`` so detection is always non-fatal.
    """
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return None
    output = completed.stdout or completed.stderr
    line = _first_line(output)
    return line or None


def detect_tool(name: str, version_args: list[str] | None = None) -> ToolInfo:
    """Detect an executable on ``PATH`` and capture a version string.

    ``version_args`` defaults to ``["--version"]``.
    """
    args = version_args or ["--version"]
    resolved = shutil.which(name)
    if resolved is None:
        return ToolInfo(name=name, present=False, error="not found on PATH")
    version = _run([resolved, *args])
    return ToolInfo(name=name, present=True, version=version, path=resolved)


def detect_python() -> ToolInfo:
    """Report the running Python interpreter (always present)."""
    version = f"Python {platform.python_version()}"
    return ToolInfo(name="python", present=True, version=version, path=sys.executable)


def detect_pip() -> ToolInfo:
    """Report the pip available to the running interpreter."""
    version = _run([sys.executable, "-m", "pip", "--version"])
    return ToolInfo(name="pip", present=version is not None, version=version, path=sys.executable)


def _detect_resolved(name: str) -> ToolInfo:
    """Report the *resolved* ffmpeg/ffprobe binary (env → PATH → pip bundle)."""
    try:
        tools = resolve_ffmpeg_tools()
    except FFmpegError as exc:
        return ToolInfo(name=name, present=False, error=str(exc))
    binary = tools.ffmpeg if name == "ffmpeg" else tools.ffprobe
    return ToolInfo(
        name=name,
        present=True,
        version=f"{binary.version} [{binary.source}]" if binary.version else binary.source,
        path=str(binary.path),
    )


def detect_ffmpeg() -> ToolInfo:
    """Detect the resolved ``ffmpeg`` binary via the resolution layer."""
    return _detect_resolved("ffmpeg")


def detect_ffprobe() -> ToolInfo:
    """Detect the resolved ``ffprobe`` binary via the resolution layer."""
    return _detect_resolved("ffprobe")


def detect_node() -> ToolInfo:
    return detect_tool("node", ["--version"])


def detect_pnpm() -> ToolInfo:
    return detect_tool("pnpm", ["--version"])


def detect_rustc() -> ToolInfo:
    return detect_tool("rustc", ["--version"])


def detect_cargo() -> ToolInfo:
    return detect_tool("cargo", ["--version"])


def detect_all() -> list[ToolInfo]:
    """Detect every tool relevant to the viralcut pipeline."""
    return [
        detect_python(),
        detect_pip(),
        detect_ffmpeg(),
        detect_ffprobe(),
        detect_node(),
        detect_pnpm(),
        detect_rustc(),
        detect_cargo(),
    ]


def platform_summary() -> dict[str, str]:
    """Return a short summary of the host environment."""
    return {
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "python": platform.python_version(),
        "executable": sys.executable,
        "cwd": os.getcwd(),
    }
