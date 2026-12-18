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

from contextlib import contextmanager
import contextvars
import os
import shutil
import subprocess
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from viralcut.core.resources import subprocess_priority_kwargs

__all__ = [
    "FFmpegCancelledError",
    "FFmpegError",
    "FFmpegExecutionError",
    "FFmpegNotFoundError",
    "FFmpegTools",
    "ResolvedBinary",
    "active_render_job",
    "cancel_render_job_processes",
    "clear_ffmpeg_cache",
    "clear_render_job_cancellation",
    "detect_hw_decoder",
    "detect_hw_encoder",
    "get_clean_mp4_metadata_args",
    "get_hw_decoder_args",
    "get_hw_encoder_args",
    "is_render_job_cancelled",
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


class FFmpegCancelledError(FFmpegError):
    """Raised when a running FFmpeg step is aborted because the user cancelled the job."""


_ACTIVE_JOB_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "viralcut_active_job_id", default=None
)
_JOB_PROC_LOCK = threading.Lock()
_CANCELLED_JOB_IDS: set[str] = set()
_ACTIVE_JOB_PROCS: dict[str, set[subprocess.Popen[str]]] = {}


@contextmanager
def active_render_job(job_id: str | None) -> Iterator[None]:
    """Bind ``job_id`` to the current execution context so ``run_ffmpeg`` can be cancelled live."""
    if not job_id:
        yield
        return
    token = _ACTIVE_JOB_ID.set(job_id)
    try:
        yield
    finally:
        _ACTIVE_JOB_ID.reset(token)


def is_render_job_cancelled(job_id: str | None = None) -> bool:
    """Return True if ``job_id`` (or current context job) has been marked cancelled."""
    jid = job_id if job_id is not None else _ACTIVE_JOB_ID.get()
    if not jid:
        return False
    with _JOB_PROC_LOCK:
        return jid in _CANCELLED_JOB_IDS


def clear_render_job_cancellation(job_id: str | None) -> None:
    """Reset cancellation state for ``job_id`` (used on fresh retry)."""
    if not job_id:
        return
    with _JOB_PROC_LOCK:
        _CANCELLED_JOB_IDS.discard(job_id)


def cancel_render_job_processes(job_id: str) -> int:
    """Mark ``job_id`` cancelled and immediately terminate any active FFmpeg processes."""
    if not job_id:
        return 0
    with _JOB_PROC_LOCK:
        _CANCELLED_JOB_IDS.add(job_id)
        procs = list(_ACTIVE_JOB_PROCS.get(job_id, ()))

    killed = 0
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                killed += 1
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    return killed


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
    detect_hw_encoder.cache_clear()
    detect_hw_decoder.cache_clear()


def _run(
    binary: ResolvedBinary,
    args: list[str],
    *,
    timeout: float | None,
    binary_label: str,
) -> subprocess.CompletedProcess[str]:
    command = [str(binary.path), *args]
    job_id = _ACTIVE_JOB_ID.get()
    if job_id and is_render_job_cancelled(job_id):
        raise FFmpegCancelledError(f"{binary_label} aborted: render cancelled by user.")

    if not job_id:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                **subprocess_priority_kwargs(low_priority=True),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise FFmpegExecutionError(
                f"Failed to run {binary_label}: {exc}",
                command=command,
            ) from exc
    else:
        proc: subprocess.Popen[str] | None = None
        try:
            proc = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **subprocess_priority_kwargs(low_priority=True),
            )
            with _JOB_PROC_LOCK:
                if job_id in _CANCELLED_JOB_IDS:
                    proc.kill()
                    raise FFmpegCancelledError(f"{binary_label} aborted: render cancelled by user.")
                _ACTIVE_JOB_PROCS.setdefault(job_id, set()).add(proc)

            stdout_s, stderr_s = proc.communicate(timeout=timeout)
            completed = subprocess.CompletedProcess(
                command, proc.returncode or 0, stdout_s, stderr_s
            )
        except FFmpegCancelledError:
            raise
        except subprocess.TimeoutExpired as exc:
            if proc is not None:
                try:
                    proc.kill()
                    proc.communicate(timeout=1.0)
                except Exception:
                    pass
            raise FFmpegExecutionError(
                f"Failed to run {binary_label}: {exc}",
                command=command,
            ) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            raise FFmpegExecutionError(
                f"Failed to run {binary_label}: {exc}",
                command=command,
            ) from exc
        finally:
            if proc is not None:
                with _JOB_PROC_LOCK:
                    bucket = _ACTIVE_JOB_PROCS.get(job_id)
                    if bucket is not None:
                        bucket.discard(proc)
                        if not bucket:
                            _ACTIVE_JOB_PROCS.pop(job_id, None)

        if is_render_job_cancelled(job_id):
            raise FFmpegCancelledError(f"{binary_label} aborted: render cancelled by user.")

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


@lru_cache(maxsize=4)
def detect_hw_encoder(codec: str = "h264") -> str:
    """Auto-detect the best available hardware encoder for ``codec`` (``h264``/``h265``).

    Checks NVENC (NVIDIA), QSV (Intel), AMF (AMD) in priority order.
    Falls back to ``libx264`` / ``libx265`` (CPU) if no GPU encoder is available.
    The result is cached per codec for the process lifetime.
    """
    logger = _get_ffmpeg_logger()
    ffmpeg_path = str(resolve_ffmpeg().path)
    norm_codec = (codec or "h264").strip().lower()
    is_hevc = norm_codec in ("h265", "hevc")
    cpu_fallback = "libx265" if is_hevc else "libx264"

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
            **subprocess_priority_kwargs(low_priority=True),
        )
        encoder_list = completed.stdout or ""
    except Exception:
        logger.info("GPU encoder detection: could not list encoders, using %s", cpu_fallback)
        return cpu_fallback

    # Priority order: NVENC > QSV > AMF
    probe_order = (
        ("hevc_nvenc", "hevc_qsv", "hevc_amf")
        if is_hevc
        else ("h264_nvenc", "h264_qsv", "h264_amf")
    )
    candidates = [enc for enc in probe_order if enc in encoder_list]

    if not candidates:
        logger.info("GPU encoder detection: no hardware encoders found, using %s", cpu_fallback)
        return cpu_fallback

    # Test each candidate with representative encoder flags (256x256 satisfies AMD AMF minimum surface size)
    for enc in candidates:
        probe_extra = (
            ["-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "20", "-spatial-aq", "1", "-pix_fmt", "yuv420p"]
            if enc in ("h264_nvenc", "hevc_nvenc")
            else []
        )
        try:
            test_result = subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "nullsrc=s=256x256:d=0.1",
                    "-c:v", enc, *probe_extra, "-f", "null", "-",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                check=False,
                **subprocess_priority_kwargs(low_priority=True),
            )
            if test_result.returncode == 0:
                logger.info("GPU encoder detection: using %s (hardware accelerated)", enc)
                return enc
        except Exception:
            continue

    logger.info("GPU encoder detection: hardware encoders found but tests failed, using %s", cpu_fallback)
    return cpu_fallback


@lru_cache(maxsize=1)
def detect_hw_decoder() -> str | None:
    """Auto-detect a working GPU hardware decode backend (e.g. ``d3d11va`` on Windows).

    Returns the ``-hwaccel`` method name or ``None`` when only CPU decode is available.
    """
    logger = _get_ffmpeg_logger()
    ffmpeg_path = str(resolve_ffmpeg().path)
    try:
        completed = subprocess.run(
            [ffmpeg_path, "-hide_banner", "-hwaccels"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10.0,
            check=False,
            **subprocess_priority_kwargs(low_priority=True),
        )
        hwaccels = {line.strip().lower() for line in (completed.stdout or "").splitlines() if line.strip()}
    except Exception:
        return None

    for method in ("d3d11va", "dxva2", "cuda", "qsv", "vaapi"):
        if method not in hwaccels:
            continue
        try:
            # Verify the hardware device actually initializes on this machine's GPU/driver
            probe = subprocess.run(
                [
                    ffmpeg_path,
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-init_hw_device", f"{method}=hw0",
                    "-f", "lavfi", "-i", "nullsrc=s=256x256:d=0.05",
                    "-f", "null", "-",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10.0,
                check=False,
                **subprocess_priority_kwargs(low_priority=True),
            )
            if probe.returncode == 0:
                logger.info("GPU decoder detection: using -hwaccel %s", method)
                return method
        except Exception:
            continue
    return None


def get_hw_decoder_args(*, enabled: bool = True) -> list[str]:
    """Return FFmpeg input flags to offload video decoding to GPU when available."""
    if not enabled:
        return []
    method = detect_hw_decoder()
    if not method:
        return []
    return ["-hwaccel", method]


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

    nvenc_preset = "p4" if preset in ("ultrafast", "veryfast", "fast", "medium") else "p5"
    if use_enc == "h264_nvenc":
        return [
            "-c:v", "h264_nvenc",
            "-preset", nvenc_preset,
            "-tune", "hq",
            "-rc", "vbr",
            "-cq", str(crf),
            "-spatial-aq", "1",
            "-profile:v", "high",
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "hevc_nvenc":
        return [
            "-c:v", "hevc_nvenc",
            "-preset", nvenc_preset,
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
        amf_quality = "balanced" if preset in ("ultrafast", "veryfast", "medium") else "quality"
        qp_b = min(51, int(crf) + 2)
        return [
            "-c:v", "h264_amf",
            "-usage", "transcoding",
            "-quality", amf_quality,
            "-rc", "cqp",
            "-qp_i", str(crf),
            "-qp_p", str(crf),
            "-qp_b", str(qp_b),
            "-pix_fmt", "yuv420p",
        ]
    if use_enc == "hevc_amf":
        amf_quality = "balanced" if preset in ("ultrafast", "veryfast", "medium") else "quality"
        return [
            "-c:v", "hevc_amf",
            "-usage", "transcoding",
            "-quality", amf_quality,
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


def get_clean_mp4_metadata_args(*, with_audio: bool = True, bitexact: bool = True) -> list[str]:
    """Return FFmpeg args that strip container/stream/chapter metadata and tool/encoder tags."""
    args = [
        "-map_metadata", "-1",
        "-map_chapters", "-1",
        "-metadata", "encoder=",
        "-metadata", "creation_time=",
        "-metadata:s:v:0", "encoder=",
        "-metadata:s:v:0", "handler_name=VideoHandler",
    ]
    if with_audio:
        args += [
            "-metadata:s:a:0", "encoder=",
            "-metadata:s:a:0", "handler_name=SoundHandler",
        ]
    if bitexact:
        args += ["-fflags", "+bitexact", "-flags:v", "+bitexact"]
        if with_audio:
            args += ["-flags:a", "+bitexact"]
    return args
