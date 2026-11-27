"""Automated quality-assurance checks for rendered clips.

:func:`validate_clip` probes a rendered MP4 and produces a
:class:`~viralcut.core.schemas.QAReport` covering, at minimum:

* the file exists and is non-empty (fatal);
* the container/stream is decodable (ffprobe succeeds) and the video codec is
  sane (fatal);
* the resolution is exactly the vertical target (fatal);
* the aspect ratio matches the target within tolerance (fatal);
* the duration matches the edit plan within tolerance (fatal);
* audio is present when expected (fatal) and not silent (fatal, configurable);
* the caption sidecar exists when captions were requested (non-fatal warning);
* **reframe quality** (empty-face spans, cut-off faces, excessive crop motion)
  when the caller supplies the face samples / crop path — see
  :mod:`viralcut.quality.reframe_check`.

Each check records an ``expected`` vs ``measured`` string for a human-readable
report. ``QAReport.passed`` is ``True`` only when **every fatal check passes**;
non-fatal failures are surfaced as warnings without failing the run.

The reframe checks are **opt-in by data**: they only run when face samples or a
crop path are supplied *and* :attr:`QASpec.reframe_checks` is left ``True``, so
existing callers (which pass none) see a byte-for-byte unchanged ``QAReport``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.logging import get_logger
from viralcut.core.schemas import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    MediaInfo,
    QACheck,
    QAReport,
)
from viralcut.quality.reframe_check import ReframeCheckConfig, check_reframe

__all__ = [
    "QASpec",
    "measure_mean_volume",
    "validate_clip",
]

_logger = get_logger("quality.validator")

ProbeFn = Callable[[Path], MediaInfo]
RunFn = Callable[..., Any]

_MEAN_VOLUME_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")


@dataclass(frozen=True)
class QASpec:
    """Expected properties a rendered clip is validated against."""

    clip_id: str = "clip"
    expected_width: int = DEFAULT_WIDTH
    expected_height: int = DEFAULT_HEIGHT
    #: Allowed absolute deviation of the measured aspect ratio from the target.
    aspect_tolerance: float = 0.01
    #: Expected clip duration in seconds (from the edit plan); ``None`` skips it.
    expected_duration: float | None = None
    duration_tolerance: float = 0.5
    require_audio: bool = True
    require_captions: bool = False
    caption_path: str | None = None
    #: Mean volume (dBFS) below which audio is treated as effectively silent.
    silence_db_threshold: float = -50.0
    #: Whether a silent-but-present audio track fails the clip.
    silence_is_fatal: bool = True
    #: Whether to run the reframe checks when face/crop data is supplied. When no
    #: face or crop data is provided the reframe checks are skipped regardless.
    reframe_checks: bool = True

    @property
    def target_aspect(self) -> float:
        if self.expected_height <= 0:  # pragma: no cover - defensive
            return 0.0
        return self.expected_width / self.expected_height


def measure_mean_volume(path: Path, *, run: RunFn | None = None) -> float | None:
    """Return the clip's mean volume in dBFS, or ``None`` if unavailable.

    Uses ffmpeg's ``volumedetect`` filter, which prints ``mean_volume`` to
    stderr. Any failure (missing filter, unreadable file) yields ``None`` so the
    caller can degrade gracefully rather than fail the QA run.
    """
    runner = run or run_ffmpeg
    args = [
        "-hide_banner",
        "-nostats",
        "-i",
        str(path),
        "-af",
        "volumedetect",
        "-f",
        "null",
        "-",
    ]
    try:
        completed = runner(args)
    except Exception as exc:  # pragma: no cover - best-effort measurement
        _logger.debug("volumedetect failed for %s: %s", path.name, exc)
        return None
    stderr = getattr(completed, "stderr", "") or ""
    match = _MEAN_VOLUME_RE.search(stderr)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:  # pragma: no cover - defensive
        return None


def _check(
    name: str,
    passed: bool,
    *,
    message: str | None = None,
    expected: str | None = None,
    measured: str | None = None,
    fatal: bool = True,
) -> QACheck:
    return QACheck(
        name=name,
        passed=passed,
        message=message,
        expected=expected,
        measured=measured,
        fatal=fatal,
    )


def _finalise(checks: list[QACheck], details: dict[str, str]) -> QAReport:
    passed = all(check.passed for check in checks if check.fatal)
    return QAReport(checks=checks, passed=passed, details=details)


def validate_clip(
    path: Path | str,
    *,
    spec: QASpec | None = None,
    probe: ProbeFn | None = None,
    run: RunFn | None = None,
    faces: Any = None,
    crop_keyframes: Any = None,
    crop_box: Any = None,
    crop_width: float | None = None,
    reframe_config: ReframeCheckConfig | None = None,
) -> QAReport:
    """Validate a rendered clip and return a :class:`QAReport`.

    ``probe`` and ``run`` are injectable for testing; they default to
    :func:`viralcut.ingest.probe.probe_media` and
    :func:`viralcut.core.ffmpeg.run_ffmpeg`.

    The optional ``faces`` / ``crop_keyframes`` / ``crop_box`` / ``crop_width``
    arguments feed the reframe checks (:func:`check_reframe`). They are all
    optional and permissive (pydantic objects, dataclasses or dicts); when none
    are supplied — as in every existing caller — no reframe checks are added and
    the report is unchanged.
    """
    resolved = spec or QASpec()
    clip_path = Path(path)
    details: dict[str, str] = {"clip_id": resolved.clip_id, "path": str(clip_path)}

    # 1. Existence / non-empty (fatal, short-circuits everything else).
    exists = clip_path.is_file()
    size = clip_path.stat().st_size if exists else 0
    checks: list[QACheck] = [
        _check(
            "file_exists",
            exists and size > 0,
            message=None if exists and size > 0 else "File missing or zero-length.",
            expected="non-empty file",
            measured=f"{size} bytes" if exists else "missing",
        )
    ]
    if not (exists and size > 0):
        return _finalise(checks, details)

    # 2. Decodable container / sane video codec (fatal).
    probe_fn = probe or _default_probe
    try:
        media = probe_fn(clip_path)
    except Exception as exc:
        checks.append(
            _check(
                "decodable",
                False,
                message=f"ffprobe failed: {exc}",
                expected="readable MP4",
                measured="unreadable",
            )
        )
        return _finalise(checks, details)

    checks.append(
        _check(
            "decodable",
            True,
            expected="readable MP4",
            measured=media.codec or "unknown",
        )
    )
    if media.codec:
        details["video_codec"] = media.codec
    codec_ok = (media.codec or "").lower() in {"h264", "avc1"}
    checks.append(
        _check(
            "video_codec",
            codec_ok,
            message=None if codec_ok else "Unexpected video codec.",
            expected="h264",
            measured=media.codec or "unknown",
        )
    )

    width = media.width or 0
    height = media.height or 0
    details["resolution"] = f"{width}x{height}"

    # 3. Resolution exactly the vertical target (fatal).
    checks.append(
        _check(
            "resolution",
            width == resolved.expected_width and height == resolved.expected_height,
            expected=f"{resolved.expected_width}x{resolved.expected_height}",
            measured=f"{width}x{height}",
        )
    )

    # 4. Aspect ratio within tolerance (fatal).
    measured_aspect = (width / height) if height else 0.0
    target_aspect = resolved.target_aspect
    aspect_ok = (
        height > 0 and abs(measured_aspect - target_aspect) <= resolved.aspect_tolerance
    )
    checks.append(
        _check(
            "aspect_ratio",
            aspect_ok,
            expected=f"{target_aspect:.4f}",
            measured=f"{measured_aspect:.4f}",
        )
    )

    # 5. Duration matches the plan within tolerance (fatal, when known).
    if resolved.expected_duration is not None:
        delta = abs(media.duration - resolved.expected_duration)
        expected_duration = (
            f"{resolved.expected_duration:.2f}s "
            f"(+/-{resolved.duration_tolerance:.2f})"
        )
        checks.append(
            _check(
                "duration",
                delta <= resolved.duration_tolerance,
                expected=expected_duration,
                measured=f"{media.duration:.2f}s",
            )
        )
    details["duration"] = f"{media.duration:.2f}"

    # 6. Audio present when expected (fatal) + not silent (fatal, configurable).
    if resolved.require_audio:
        checks.append(
            _check(
                "audio_present",
                media.has_audio,
                expected="audio track",
                measured=media.audio_codec or ("present" if media.has_audio else "none"),
            )
        )
        if media.has_audio:
            mean_volume = measure_mean_volume(clip_path, run=run)
            if mean_volume is None:
                checks.append(
                    _check(
                        "audio_not_silent",
                        True,
                        message="Loudness unavailable; check skipped.",
                        expected=f"> {resolved.silence_db_threshold:.0f} dBFS",
                        measured="unavailable",
                        fatal=False,
                    )
                )
            else:
                details["mean_volume_db"] = f"{mean_volume:.1f}"
                checks.append(
                    _check(
                        "audio_not_silent",
                        mean_volume > resolved.silence_db_threshold,
                        expected=f"> {resolved.silence_db_threshold:.0f} dBFS",
                        measured=f"{mean_volume:.1f} dBFS",
                        fatal=resolved.silence_is_fatal,
                    )
                )
    elif media.has_audio:
        details["audio_codec"] = media.audio_codec or "present"

    # 7. Caption sidecar present when requested (non-fatal warning).
    if resolved.require_captions:
        caption_path = resolved.caption_path
        caption_ok = caption_path is not None and Path(caption_path).is_file()
        checks.append(
            _check(
                "captions_present",
                caption_ok,
                message=None if caption_ok else "Requested caption sidecar not found.",
                expected="caption file",
                measured=str(resolved.caption_path) if resolved.caption_path else "none",
                fatal=False,
            )
        )

    # 8. Reframe quality (opt-in: only when face/crop data was supplied).
    if resolved.reframe_checks and (
        faces is not None or crop_keyframes is not None or crop_box is not None
    ):
        reframe_checks = check_reframe(
            clip=None,
            faces=faces,
            crop_path=crop_keyframes,
            crop_box=crop_box,
            crop_width=crop_width,
            config=reframe_config,
        )
        checks.extend(reframe_checks)
        details["reframe_checks"] = str(len(reframe_checks))

    return _finalise(checks, details)


def _default_probe(path: Path) -> MediaInfo:
    from viralcut.ingest.probe import probe_media

    return probe_media(path)
