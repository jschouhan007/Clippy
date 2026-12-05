"""FFmpeg / ffprobe resolution and execution helpers.

The pipeline needs ``ffmpeg`` and ``ffprobe`` but must **not** require a manual
system install (hard product constraint: no required paid tooling, and a smooth
first run). Resolution therefore follows a strict order:

1. Explicit environment override — ``VIRALCUT_FFMPEG_PATH`` / ``VIRALCUT_FFPROBE_PATH``.
2. An executable found on ``PATH``.
3. A binary bundled by a pip package (``static-ffmpeg``, which ships *both*
   ``ffmpeg`` and ``ffprobe`` for win64/macOS/Linux).

Resolved paths and version strings are cached for the process lifetime. All
subprocess calls use ``shell=False`` with an absolute executable path so they
behave identically under ``cmd.exe`` and POSIX shells. Failures raise
:class:`FFmpegNotFoundError` / :class:`FFmpegExecutionError` with a trimmed
stderr tail for diagnosis.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

__all__ = [
    "FFmpegError",
    "FFmpegExecutionError",
    "FFmpegNotFoundError",
    "FFmpegTools",
    "ResolvedBinary",
    "clear_ffmpeg_cache",
    "detect_hw_encoder",
    "get_hw_encoder_args",
    "resolve_ffmpeg",
    "resolve_ffmpeg_tools",
    "resolve_ffprobe",
    "run_ffmpeg",
    "run_ffprobe",
]

#: Environment variables that override binary discovery.
ENV_FFMPEG_PATH = "VIRALCUT_FFMPEG_PATH"
ENV_FFPROBE_PATH = "VIRALCUT_FFPROBE_PATH"

_STDERR_TAIL_CHARS = 2000


class FFmpegError(RuntimeError):
    """Base class for FFmpeg/ffprobe resolution and execution errors."""


class FFmpegNotFoundError(FFmpegError):
    """Raised when no ``ffmpeg``/``ffprobe`` binary could be located."""


class FFmpegExecutionError(FFmpegError):
    """Raised when an ffmpeg/ffprobe invocation fails.

    Carries the command, the exit code (if any) and a trimmed tail of stderr so
    callers can surface a useful message without dumping megabytes of logs.
    """

    def __init__(
        self,
        message: str,
        *,
        command: list[str],
        returncode: int | None = None,
        stderr: str | None = None,
    ) -> None:
        super().__init__(message)
        self.command = command
        self.returncode = returncode
        self.stderr = stderr


@dataclass(frozen=True)
class ResolvedBinary:
    """A resolved executable and its reported version."""

    name: str
    path: Path
    version: str | None = None
    source: str = "unknown"

    def as_dict(self) -> dict[str, str | None]:
        return {
            "name": self.name,
            "path": str(self.path),
            "version": self.version,
            "source": self.source,
        }


@dataclass(frozen=True)
class FFmpegTools:
    """Both resolved binaries as a single bundle."""

    ffmpeg: ResolvedBinary
    ffprobe: ResolvedBinary

    def as_dict(self) -> dict[str, dict[str, str | None]]:
        return {"ffmpeg": self.ffmpeg.as_dict(), "ffprobe": self.ffprobe.as_dict()}


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _probe_version(path: Path) -> str | None:
    """Return the first output line of ``<path> -version`` (never raises)."""
    try:
        completed = subprocess.run(
            [str(path), "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = _first_line(completed.stdout or completed.stderr)
    return line or None


def _static_ffmpeg_binaries() -> dict[str, Path]:
    """Return binaries bundled by the optional ``static-ffmpeg`` package.

    ``static-ffmpeg`` exposes ``static_ffmpeg.add_paths()`` which downloads (on
    first use) and returns paths to both ``ffmpeg`` and ``ffprobe``. Import and
    call are wrapped defensively so a missing package or failed download simply
    yields an empty mapping.
    """
    try:
        import static_ffmpeg
    except Exception:  # pragma: no cover - optional dependency
        return {}
    try:
        result = static_ffmpeg.add_paths(weak=False)
    except Exception:  # pragma: no cover - download/runtime failures
        return {}
    binaries: dict[str, Path] = {}
    if isinstance(result, dict):
        for key, value in result.items():
            if value:
                binaries[str(key).lower()] = Path(str(value))
    return binaries


def _from_env(env_var: str) -> Path | None:
    raw = os.environ.get(env_var)
    if not raw:
        return None
    candidate = Path(raw).expanduser()
    if candidate.is_file():
        return candidate
    return None


def _from_path(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None


def _resolve_one(
    name: str,
    *,
    env_var: str,
    static: dict[str, Path],
) -> ResolvedBinary:
    """Resolve a single binary using the documented order."""
    override = _from_env(env_var)
    if override is not None:
        return ResolvedBinary(
            name=name, path=override, version=_probe_version(override), source="env"
        )

    on_path = _from_path(name)
    if on_path is not None:
        return ResolvedBinary(
            name=name, path=on_path, version=_probe_version(on_path), source="path"
        )

    bundled = static.get(name)
    if bundled is not None and bundled.is_file():
        return ResolvedBinary(
            name=name, path=bundled, version=_probe_version(bundled), source="static-ffmpeg"
        )

    raise FFmpegNotFoundError(
        f"Could not locate '{name}'. Set {env_var} to an absolute path, add it to "
        f"PATH, or install the 'static-ffmpeg' package which bundles ffmpeg/ffprobe."
    )


@lru_cache(maxsize=1)
def resolve_ffmpeg_tools() -> FFmpegTools:
    """Resolve and cache both ``ffmpeg`` and ``ffprobe``."""
    static = _static_ffmpeg_binaries()
    ffmpeg = _resolve_one("ffmpeg", env_var=ENV_FFMPEG_PATH, static=static)
    ffprobe = _resolve_one("ffprobe", env_var=ENV_FFPROBE_PATH, static=static)
    return FFmpegTools(ffmpeg=ffmpeg, ffprobe=ffprobe)


@lru_cache(maxsize=1)
def resolve_ffmpeg() -> ResolvedBinary:
    """Return the resolved ``ffmpeg`` binary (cached)."""
    return resolve_ffmpeg_tools().ffmpeg


@lru_cache(maxsize=1)
def resolve_ffprobe() -> ResolvedBinary:
    """Return the resolved ``ffprobe`` binary (cached)."""
    return resolve_ffmpeg_tools().ffprobe


def clear_ffmpeg_cache() -> None:
    """Clear memoised resolutions (primarily for tests)."""
    resolve_ffmpeg_tools.cache_clear()
    resolve_ffmpeg.cache_clear()
    resolve_ffprobe.cache_clear()


def _run(
    binary: ResolvedBinary,
    args: list[str],
    *,
    timeout: float | None,
    binary_label: str,
) -> subprocess.CompletedProcess[str]:
    command = [str(binary.path), *args]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise FFmpegExecutionError(
            f"Failed to run {binary_label}: {exc}",
            command=command,
        ) from exc

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        tail = stderr[-_STDERR_TAIL_CHARS:]
        raise FFmpegExecutionError(
            f"{binary_label} exited with code {completed.returncode} "
            f"for command: {' '.join(command)}",
            command=command,
            returncode=completed.returncode,
            stderr=tail or None,
        )
    return completed


def run_ffmpeg(
    args: list[str], *, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``ffmpeg`` with ``args``; raise :class:`FFmpegExecutionError` on failure."""
    return _run(resolve_ffmpeg(), args, timeout=timeout, binary_label="ffmpeg")


def run_ffprobe(
    args: list[str], *, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``ffprobe`` with ``args``; raise :class:`FFmpegExecutionError` on failure."""
    return _run(resolve_ffprobe(), args, timeout=timeout, binary_label="ffprobe")


# ---------------------------------------------------------------------------
# GPU hardware encoder detection
# ---------------------------------------------------------------------------
_logger_ffmpeg = None


def _get_ffmpeg_logger():
    global _logger_ffmpeg
    if _logger_ffmpeg is None:
        from viralcut.core.logging import get_logger
        _logger_ffmpeg = get_logger("core.ffmpeg")
    return _logger_ffmpeg


@lru_cache(maxsize=1)
def detect_hw_encoder() -> str:
    """Auto-detect the best available H.264 hardware encoder.

    Checks for NVENC (NVIDIA), QSV (Intel), AMF (AMD) in priority order.
    Falls back to ``libx264`` (CPU) if no GPU encoder is available.
    The result is cached for the process lifetime.
    """
    logger = _get_ffmpeg_logger()
    ffmpeg_path = str(resolve_ffmpeg().path)

    # List available encoders
    try:
        completed = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15.0,
            check=False,
        )
        encoder_list = completed.stdout or ""
    except Exception:
        logger.info("GPU encoder detection: could not list encoders, using libx264")
        return "libx264"

    # Priority order: NVENC > QSV > AMF
    candidates = []
    for enc in ("h264_nvenc", "h264_qsv", "h264_amf"):
        if enc in encoder_list:
            candidates.append(enc)

    if not candidates:
        logger.info("GPU encoder detection: no hardware encoders found, using libx264")
        return "libx264"

    # Test each candidate with a quick null encode (256x256 satisfies AMD AMF minimum surface size)
    for enc in candidates:
        try:
            test_result = subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "nullsrc=s=256x256:d=0.1",
                    "-c:v", enc, "-f", "null", "-",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                check=False,
            )
            if test_result.returncode == 0:
                logger.info("GPU encoder detection: using %s (hardware accelerated)", enc)
                return enc
        except Exception:
            continue

    logger.info("GPU encoder detection: hardware encoders found but tests failed, using libx264")
    return "libx264"


def get_hw_encoder_args(
    encoder_name: str,
    crf: int,
    preset: str,
    *,
    video_codec: str = "h264",
    prefer_cpu_quality: bool = False,
) -> list[str]:
    """Return quality-oriented encoder arguments for H.264 / H.265 export.

    For ``maximum`` quality (``prefer_cpu_quality=True``), falls back to CPU
    ``libx264``/``libx265`` with 10-bit-safe precision and full psy-RD instead of
    speed-focused GPU modes.
    """
    codec = (video_codec or "h264").strip().lower()
    use_enc = encoder_name
    if prefer_cpu_quality:
        use_enc = "libx265" if codec == "h265" else "libx264"
    elif codec == "h265":
        if encoder_name == "h264_nvenc":
            use_enc = "hevc_nvenc"
        elif encoder_name == "h264_amf":
            use_enc = "hevc_amf"
        else:
            use_enc = "libx265"

    if use_enc == "h264_nvenc":
        return [
            "-c:v", "h264_nvenc",
            "-preset", "p6",
            "-tune", "hq",
            "-rc", "vbr",
            "-cq", str(crf),
            "-spatial-aq", "1",
            "-temporal-aq", "1",
            "-rc-lookahead", "20",
            "-profile:v", "high",
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "hevc_nvenc":
        return [
            "-c:v", "hevc_nvenc",
            "-preset", "p6",
            "-tune", "hq",
            "-rc", "vbr",
            "-cq", str(crf),
            "-spatial-aq", "1",
            "-tag:v", "hvc1",
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "h264_qsv":
        return [
            "-c:v", "h264_qsv",
            "-preset", "slower",
            "-global_quality", str(crf),
            "-look_ahead", "1",
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "h264_amf":
        return [
            "-c:v", "h264_amf",
            "-quality", "quality",
            "-rc", "cqp",
            "-qp_i", str(crf),
            "-qp_p", str(crf),
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "hevc_amf":
        return [
            "-c:v", "hevc_amf",
            "-quality", "quality",
            "-rc", "cqp",
            "-qp_i", str(crf),
            "-qp_p", str(crf),
            "-tag:v", "hvc1",
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "libx265":
        return [
            "-c:v", "libx265",
            "-preset", preset,
            "-crf", str(crf),
            "-tag:v", "hvc1",
            "-pix_fmt", "yuv420p",
        ]
    return [
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-profile:v", "high",
        "-pix_fmt", "yuv420p",
    ]
