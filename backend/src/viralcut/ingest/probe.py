"""ffprobe-based media probing.

Runs ``ffprobe`` against a source file and maps its JSON output onto the shared
:class:`~viralcut.core.schemas.MediaInfo` schema. Parsing is deliberately
defensive: real samples may lack an audio track, carry rotation metadata inside
a display-matrix side-data block, be variable frame rate (VFR) or be 4K.

Two layers are exposed so the parsing logic is unit-testable without ffprobe:

* :func:`parse_probe_json` — pure mapping from an ffprobe JSON ``dict``.
* :func:`probe_media` — runs ``ffprobe`` (via the resolution layer) then parses.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from viralcut.core.ffmpeg import run_ffprobe
from viralcut.core.schemas import MediaInfo

__all__ = ["ProbeError", "parse_probe_json", "probe_media", "probe_media_json"]

#: Tolerance for the r_frame_rate vs avg_frame_rate VFR heuristic.
_VFR_RATE_TOLERANCE = 0.01


class ProbeError(RuntimeError):
    """Raised when ffprobe output is missing required information."""


def _parse_fraction(value: Any) -> float | None:
    """Parse an ffprobe rational like ``"30000/1001"`` to a float."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"0/0", "N/A"}:
        return None
    if "/" in text:
        numerator, _, denominator = text.partition("/")
        try:
            num = float(numerator)
            den = float(denominator)
        except ValueError:
            return None
        if den == 0:
            return None
        return num / den
    try:
        return float(text)
    except ValueError:
        return None


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _streams(data: dict[str, Any]) -> list[dict[str, Any]]:
    streams = data.get("streams")
    if isinstance(streams, list):
        return [s for s in streams if isinstance(s, dict)]
    return []


def _video_stream(data: dict[str, Any]) -> dict[str, Any] | None:
    for stream in _streams(data):
        if stream.get("codec_type") == "video":
            return stream
    return None


def _audio_stream(data: dict[str, Any]) -> dict[str, Any] | None:
    for stream in _streams(data):
        if stream.get("codec_type") == "audio":
            return stream
    return None


def _normalize_rotation(raw_degrees: int) -> int:
    """Normalize clockwise rotation degrees (including negative display-matrix values) to {0, 90, 180, 270}."""
    folded = raw_degrees % 360
    snapped = (round(folded / 90) * 90) % 360
    return int(snapped)


def _extract_rotation(stream: dict[str, Any]) -> int:
    """Return normalized clockwise rotation in {0, 90, 180, 270} from tags or display-matrix."""
    # Legacy container tag.
    tags = stream.get("tags")
    if isinstance(tags, dict):
        rotate = _as_int(tags.get("rotate"))
        if rotate is not None:
            return _normalize_rotation(rotate)

    # Modern display-matrix side data (often negative degrees like -90 -> 270).
    side_data = stream.get("side_data_list")
    if isinstance(side_data, list):
        for entry in side_data:
            if not isinstance(entry, dict):
                continue
            side_type = str(entry.get("side_data_type", "")).lower()
            if "display matrix" in side_type or "rotation" in side_type:
                rotation = _as_int(entry.get("rotation"))
                if rotation is not None:
                    return _normalize_rotation(rotation)
    return 0


def _detect_vfr(stream: dict[str, Any]) -> bool:
    """Heuristically detect variable frame rate from frame-rate fields.

    Compares ``avg_frame_rate`` (the true average) with ``r_frame_rate`` (the
    nominal/rounded rate). A meaningful divergence implies VFR. When either is
    unknown we conservatively report ``False``.
    """
    avg = _parse_fraction(stream.get("avg_frame_rate"))
    nominal = _parse_fraction(stream.get("r_frame_rate"))
    if not avg or not nominal:
        return False
    return abs(nominal - avg) / nominal > _VFR_RATE_TOLERANCE


def _resolve_duration(data: dict[str, Any]) -> float:
    fmt = data.get("format")
    if isinstance(fmt, dict):
        duration = _as_float(fmt.get("duration"))
        if duration is not None and duration > 0:
            return duration

    durations = [
        value
        for value in (_as_float(stream.get("duration")) for stream in _streams(data))
        if value is not None and value > 0
    ]
    if durations:
        return max(durations)
    return 0.0


def parse_probe_json(data: dict[str, Any], *, path: str) -> MediaInfo:
    """Map an ffprobe JSON payload onto :class:`MediaInfo` (defensive)."""
    video = _video_stream(data)
    audio = _audio_stream(data)

    fps: float | None = None
    if video is not None:
        fps = _parse_fraction(video.get("avg_frame_rate")) or _parse_fraction(
            video.get("r_frame_rate")
        )

    width = _as_int(video.get("width")) if video is not None else None
    height = _as_int(video.get("height")) if video is not None else None
    codec = str(video.get("codec_name")) if video and video.get("codec_name") else None
    pix_fmt = str(video.get("pix_fmt")) if video and video.get("pix_fmt") else None
    bit_depth = _as_int(video.get("bits_per_raw_sample")) if video is not None else None
    if bit_depth is None and pix_fmt:
        if "10" in pix_fmt:
            bit_depth = 10
        elif "12" in pix_fmt:
            bit_depth = 12
        else:
            bit_depth = 8

    color_space = str(video.get("color_space")) if video and video.get("color_space") else None
    color_transfer = str(video.get("color_transfer")) if video and video.get("color_transfer") else None
    color_primaries = str(video.get("color_primaries")) if video and video.get("color_primaries") else None
    color_range = str(video.get("color_range")) if video and video.get("color_range") else None
    is_hdr = bool(
        (color_transfer or "").lower() in {"smpte2084", "arib-std-b67"}
        or (color_space or "").lower().startswith("bt2020")
        or (color_primaries or "").lower() == "bt2020"
    )

    fmt_bitrate = _as_int((data.get("format") or {}).get("bit_rate")) if isinstance(data.get("format"), dict) else None
    video_bitrate = _as_int(video.get("bit_rate")) if video is not None else None
    if video_bitrate is None:
        video_bitrate = fmt_bitrate
    audio_bitrate = _as_int(audio.get("bit_rate")) if audio is not None else None
    audio_sample_rate = _as_int(audio.get("sample_rate")) if audio is not None else None

    rotation = _extract_rotation(video) if video is not None else 0
    is_vfr = _detect_vfr(video) if video is not None else False

    return MediaInfo(
        path=path,
        duration=_resolve_duration(data),
        fps=fps,
        width=width,
        height=height,
        codec=codec,
        has_video=video is not None,
        has_audio=audio is not None,
        audio_codec=str(audio.get("codec_name")) if audio and audio.get("codec_name") else None,
        audio_channels=_as_int(audio.get("channels")) if audio is not None else None,
        channel_layout=(
            str(audio.get("channel_layout")) if audio and audio.get("channel_layout") else None
        ),
        audio_bitrate=audio_bitrate,
        audio_sample_rate=audio_sample_rate,
        video_bitrate=video_bitrate,
        pix_fmt=pix_fmt,
        bit_depth=bit_depth,
        color_space=color_space,
        color_transfer=color_transfer,
        color_primaries=color_primaries,
        color_range=color_range,
        is_hdr=is_hdr,
        rotation=rotation,
        is_vfr=is_vfr,
    )


def probe_media_json(
    path: str | Path,
    *,
    run: Callable[[list[str]], Any] | None = None,
) -> dict[str, Any]:
    """Run ffprobe and return the raw JSON payload as a ``dict``."""
    import json

    runner = run or run_ffprobe
    target = Path(path)
    if not target.is_file():
        raise ProbeError(f"Source media not found: {target}")
    args = [
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(target),
    ]
    try:
        completed = runner(args)
    except Exception as exc:
        if isinstance(exc, ProbeError):
            raise
        raise ProbeError(f"ffprobe failed for {target}: {exc}") from exc
    stdout = completed.stdout or ""
    if not stdout.strip():
        raise ProbeError(f"ffprobe produced no output for {target}")
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive
        raise ProbeError(f"Failed to parse ffprobe JSON for {target}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProbeError(f"Unexpected ffprobe payload type for {target}: {type(payload)!r}")
    return payload


def probe_media(
    path: str | Path,
    *,
    run: Callable[[list[str]], Any] | None = None,
) -> MediaInfo:
    """Probe ``path`` with ffprobe and return a populated :class:`MediaInfo`."""
    payload = probe_media_json(path, run=run)
    return parse_probe_json(payload, path=str(path))
