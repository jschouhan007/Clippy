"""Video download from YouTube and other video hosting platforms via yt-dlp.

Downloads video content locally in zero-cost mode without external paid APIs,
merging video/audio streams into standard MP4 format for pipeline processing.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from viralcut.core.config import Settings, get_settings
from viralcut.core.ffmpeg import resolve_ffmpeg
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_ffmpeg_thread_cap, subprocess_priority_kwargs

_logger = get_logger("ingest.downloader")

#: Set once the OS trust store has been injected into ``ssl`` (see
#: :func:`activate_os_trust_store`).
_TRUST_STORE_ACTIVE = False

__all__ = [
    "DownloadedVideo",
    "DownloaderError",
    "ProbedVideoUrl",
    "activate_os_trust_store",
    "build_ydl_ssl_opts",
    "download_video",
    "probe_video_url",
    "validate_video_url",
]

_URL_PATTERN = re.compile(
    r"^(https?://)?"
    r"((www\.|m\.)?(youtube\.com/(watch\?.*v=|shorts/|embed/)|youtu\.be/)|"
    r"([a-zA-Z0-9-]+\.)+[a-zA-Z]{2,})"
    r"(/.*)?$",
    re.IGNORECASE,
)


class DownloaderError(RuntimeError):
    """Raised when video downloading or metadata extraction fails."""


@dataclass(frozen=True)
class DownloadedVideo:
    """Metadata and local file path of a downloaded video."""

    file_path: Path
    title: str
    duration: float | None
    source_url: str
    video_id: str | None = None
    uploader: str | None = None
    width: int | None = None
    height: int | None = None
    is_range_trimmed: bool = False


@dataclass(frozen=True)
class ProbedVideoUrl:
    """Lightweight pre-download metadata for URL preview and pre-trimming."""

    url: str
    title: str
    duration: float | None
    thumbnail: str | None = None
    uploader: str | None = None
    video_id: str | None = None
    max_width: int | None = None
    max_height: int | None = None
    available_heights: tuple[int, ...] = ()
    best_quality_label: str = "Highest available"
    preview_url: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "duration": self.duration,
            "thumbnail": self.thumbnail,
            "uploader": self.uploader,
            "video_id": self.video_id,
            "max_width": self.max_width,
            "max_height": self.max_height,
            "available_heights": list(self.available_heights),
            "best_quality_label": self.best_quality_label,
            "preview_url": self.preview_url,
        }


def build_ydl_ssl_opts(
    settings: Settings | None = None,
    *,
    ca_bundle: Path | str | None = None,
    insecure: bool | None = None,
    trust_store_active: bool = False,
    certifi_fallback: bool = True,
) -> dict[str, Any]:
    """Build the yt-dlp options that govern TLS/CA certificate verification.

    Resolution precedence (first match wins):

    1. ``insecure`` truthy -> disable verification (``nocheckcertificate``).
    2. An explicit/settings CA bundle that exists on disk -> ``ca_certs``.
    3. ``trust_store_active`` -> no option needed (the OS trust store was
       already injected, e.g. via the ``truststore`` package).
    4. ``certifi_fallback`` -> ``ca_certs`` pointing at certifi's bundle.
    5. Otherwise an empty mapping (yt-dlp/OpenSSL defaults apply).

    Args:
        settings: Optional settings providing ``ytdlp_ca_bundle`` /
            ``ytdlp_insecure`` when the explicit kwargs are ``None``.
        ca_bundle: Explicit PEM bundle path overriding ``settings``.
        insecure: Explicit insecure flag overriding ``settings``.
        trust_store_active: True when the OS trust store was already injected.
        certifi_fallback: Whether to fall back to certifi's CA bundle.

    Returns:
        A mapping suitable for ``ydl_opts.update(...)``.
    """
    resolved_insecure = insecure
    if resolved_insecure is None and settings is not None:
        resolved_insecure = bool(settings.ytdlp_insecure)
    if resolved_insecure:
        return {"nocheckcertificate": True}

    resolved_bundle = ca_bundle
    if resolved_bundle is None and settings is not None:
        resolved_bundle = settings.ytdlp_ca_bundle
    if resolved_bundle:
        bundle_path = Path(resolved_bundle)
        if bundle_path.is_file():
            return {"ca_certs": str(bundle_path)}
        _logger.warning("Configured yt-dlp CA bundle does not exist: %s", bundle_path)

    if trust_store_active:
        return {}

    if certifi_fallback:
        try:
            import certifi

            return {"ca_certs": certifi.where()}
        except Exception as exc:  # pragma: no cover - defensive
            _logger.debug("certifi fallback unavailable: %s", exc)

    return {}


def activate_os_trust_store() -> bool:
    """Inject the OS trust store into Python's ``ssl`` (via ``truststore``).

    On Windows this makes OpenSSL trust the Windows certificate store, which
    already contains corporate/AV root CAs -- fixing
    ``CERTIFICATE_VERIFY_FAILED: self signed certificate in certificate chain``
    without disabling verification. Returns ``True`` when the trust store is
    active (now or previously).
    """
    global _TRUST_STORE_ACTIVE
    if _TRUST_STORE_ACTIVE:
        return True
    try:
        import truststore
    except ImportError:
        return False
    try:
        truststore.inject_into_ssl()
    except Exception as exc:
        _logger.warning("Could not inject OS trust store for TLS: %s", exc)
        return False
    _TRUST_STORE_ACTIVE = True
    _logger.info("Using OS certificate store for yt-dlp TLS verification (truststore)")
    return True


def validate_video_url(url: str) -> bool:
    """Check if URL looks like a plausible video or web URL."""
    if not url or not isinstance(url, str):
        return False
    stripped = url.strip()
    return bool(_URL_PATTERN.match(stripped))


def _resolve_ydl_tls_opts(
    *,
    settings: Settings | None = None,
    ca_bundle: Path | str | None = None,
    insecure: bool | None = None,
) -> dict[str, Any]:
    resolved_settings = settings if settings is not None else get_settings()
    resolved_ca_bundle = (
        ca_bundle if ca_bundle is not None else resolved_settings.ytdlp_ca_bundle
    )
    resolved_insecure = (
        insecure if insecure is not None else bool(resolved_settings.ytdlp_insecure)
    )
    trust_store_active = False
    if not resolved_insecure and not resolved_ca_bundle:
        trust_store_active = activate_os_trust_store()

    ssl_opts = build_ydl_ssl_opts(
        resolved_settings,
        ca_bundle=resolved_ca_bundle,
        insecure=resolved_insecure,
        trust_store_active=trust_store_active,
    )
    if ssl_opts.get("nocheckcertificate"):
        _logger.warning(
            "yt-dlp TLS certificate verification is DISABLED (ytdlp_insecure=True); "
            "connections are not authenticated"
        )
    ca_certs = ssl_opts.get("ca_certs")
    if ca_certs:
        os.environ.setdefault("SSL_CERT_FILE", str(ca_certs))
        os.environ.setdefault("REQUESTS_CA_BUNDLE", str(ca_certs))
    return ssl_opts


def _quality_label_for_height(height: int | None) -> str:
    if not height:
        return "Highest available"
    if height >= 2160:
        return f"{height}p (4K Ultra HD)"
    if height >= 1440:
        return f"{height}p (2K QHD)"
    if height >= 1080:
        return f"{height}p Full HD"
    return f"{height}p"


def probe_video_url(
    url: str,
    *,
    settings: Settings | None = None,
    ca_bundle: Path | str | None = None,
    insecure: bool | None = None,
) -> ProbedVideoUrl:
    """Inspect a YouTube/video URL without downloading media files."""
    clean_url = url.strip()
    if not validate_video_url(clean_url):
        raise DownloaderError(f"Invalid video URL: '{url}'")

    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloaderError(
            "yt-dlp is not installed in the Python environment. Please install yt-dlp."
        ) from exc

    ssl_opts = _resolve_ydl_tls_opts(
        settings=settings, ca_bundle=ca_bundle, insecure=insecure
    )
    ydl_opts: dict[str, Any] = {
        "skip_download": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        **ssl_opts,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloaderError(f"Failed to probe video URL: {exc}") from exc
    except Exception as exc:
        raise DownloaderError(f"Unexpected error probing video URL: {exc}") from exc

    if not info:
        raise DownloaderError(f"Could not extract metadata from '{clean_url}'")

    formats = info.get("formats") or []
    heights: set[int] = set()
    max_w: int | None = None
    max_h: int | None = None
    best_preview_url: str | None = None
    best_preview_h = -1

    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        vcodec = str(fmt.get("vcodec") or "none").lower()
        acodec = str(fmt.get("acodec") or "none").lower()
        h = fmt.get("height")
        w = fmt.get("width")
        if vcodec != "none" and isinstance(h, (int, float)) and h > 0:
            hi = int(h)
            heights.add(hi)
            if max_h is None or hi > max_h:
                max_h = hi
                if isinstance(w, (int, float)) and w > 0:
                    max_w = int(w)
        # Progressive MP4 stream with audio+video for lightweight browser preview if accessible
        if (
            vcodec != "none"
            and acodec != "none"
            and str(fmt.get("ext") or "").lower() == "mp4"
            and fmt.get("url")
        ):
            hi = int(h) if isinstance(h, (int, float)) else 0
            if hi <= 720 and hi >= best_preview_h:
                best_preview_h = hi
                best_preview_url = str(fmt["url"])

    if max_h is None and info.get("height"):
        max_h = int(info["height"])
        heights.add(max_h)
    if max_w is None and info.get("width"):
        max_w = int(info["width"])

    sorted_heights = tuple(sorted(heights, reverse=True))
    video_id = info.get("id")
    return ProbedVideoUrl(
        url=clean_url,
        title=str(info.get("title") or f"Video {video_id or ''}").strip(),
        duration=float(info.get("duration") or 0.0) or None,
        thumbnail=info.get("thumbnail"),
        uploader=info.get("uploader"),
        video_id=str(video_id) if video_id else None,
        max_width=max_w,
        max_height=max_h,
        available_heights=sorted_heights,
        best_quality_label=_quality_label_for_height(max_h),
        preview_url=best_preview_url,
    )


_MP4_VIDEO_CODECS = ("avc", "h264", "hevc", "hvc", "hev", "mp4v", "av01")
_MP4_AUDIO_CODECS = ("mp4a", "aac", "mp3", "ac-3", "ec-3")


def _pick_stream_copy_ext(selected_formats: list[dict[str, Any]]) -> str:
    """Choose a lossless stream-copy container compatible with the selected streams."""
    for fmt in selected_formats:
        vcodec = str(fmt.get("vcodec") or "").lower()
        acodec = str(fmt.get("acodec") or "").lower()
        ext = str(fmt.get("ext") or "").lower()
        if vcodec and vcodec != "none" and not any(vcodec.startswith(p) for p in _MP4_VIDEO_CODECS):
            return ".mkv"
        if acodec and acodec != "none" and not any(acodec.startswith(p) for p in _MP4_AUDIO_CODECS):
            return ".mkv"
        if not vcodec and not acodec and ext not in ("mp4", "m4a", "m4v", "mov", ""):
            return ".mkv"
    return ".mp4"


def _extract_direct_range_streams(info: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Return stream descriptors if FFmpeg can HTTP-range seek directly on them."""
    candidates = info.get("requested_formats") or ([info] if info.get("url") else [])
    if not candidates:
        return None
    streams: list[dict[str, Any]] = []
    for fmt in candidates:
        if not isinstance(fmt, dict):
            return None
        stream_url = str(fmt.get("url") or "")
        if not stream_url.startswith(("http://", "https://")):
            return None
        proto = str(fmt.get("protocol") or "https").lower()
        if proto not in ("http", "https", "m3u8", "m3u8_native", ""):
            return None
        if fmt.get("fragments") and proto not in ("m3u8", "m3u8_native"):
            return None
        streams.append(fmt)
    return streams


def _build_stream_input_args(
    fmt: dict[str, Any],
    *,
    info: dict[str, Any],
    t_s: float,
    target_dur: float | None,
    cookiejar: Any | None,
) -> list[str]:
    """Build HTTP reconnect, header/cookie, and input-seek (-ss/-t) flags for one stream."""
    args: list[str] = []
    stream_url = str(fmt["url"])
    proto = str(fmt.get("protocol") or "https").lower()
    if proto in ("http", "https", ""):
        args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]

    if cookiejar is not None:
        try:
            cookies = cookiejar.get_cookies_for_url(stream_url)
            if cookies:
                cookie_blob = "".join(
                    f"{c.name}={c.value}; path={c.path}; domain={c.domain};\r\n"
                    for c in cookies
                )
                args += ["-cookies", cookie_blob]
        except Exception:
            pass

    http_headers = fmt.get("http_headers") or info.get("http_headers")
    if isinstance(http_headers, dict) and http_headers:
        header_blob = "".join(f"{k}: {v}\r\n" for k, v in http_headers.items())
        args += ["-headers", header_blob]

    if t_s > 0.0:
        args += ["-ss", f"{t_s:.3f}"]
    if target_dur is not None:
        args += ["-t", f"{target_dur:.3f}"]
    args += ["-i", stream_url]
    return args


def _run_ffmpeg_progress_subprocess(
    cmd: list[str],
    *,
    timeout_sec: float,
    target_dur: float | None,
    on_progress: Callable[[float, int], None] | None = None,
) -> None:
    """Execute a low-priority FFmpeg subprocess while streaming ``-progress pipe:1`` updates."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **subprocess_priority_kwargs(low_priority=True),
    )
    stderr_lines: list[str] = []

    def _drain_stderr() -> None:
        if proc.stderr is None:
            return
        try:
            stderr_lines.append(proc.stderr.read())
        except Exception:
            pass

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()

    assert proc.stdout is not None
    started_at = time.monotonic()
    last_report = 0.0
    out_time_us = 0
    total_size = 0

    while True:
        if (time.monotonic() - started_at) > timeout_sec:
            proc.kill()
            raise RuntimeError(f"FFmpeg range download timed out after {timeout_sec:.0f}s")
        line = proc.stdout.readline()
        if not line:
            if proc.poll() is not None:
                break
            continue
        stripped = line.strip()
        if "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        if key == "out_time_us" and val.isdigit():
            out_time_us = int(val)
        elif key == "total_size" and val.isdigit():
            total_size = int(val)
        elif key == "progress" and on_progress is not None:
            now = time.monotonic()
            if val == "end" or (now - last_report) >= 0.4:
                last_report = now
                out_sec = max(0.0, out_time_us / 1_000_000.0)
                if val == "end" and target_dur and target_dur > 0:
                    out_sec = target_dur
                on_progress(out_sec, total_size)

    returncode = proc.wait(timeout=30.0)
    stderr_thread.join(timeout=2.0)
    stderr_text = "".join(stderr_lines)
    if returncode != 0:
        raise RuntimeError(
            f"FFmpeg range download exited {returncode}: {stderr_text[-800:].strip()}"
        )


def _download_trimmed_range_via_ffmpeg(
    selected_formats: list[dict[str, Any]],
    *,
    info: dict[str, Any],
    output_dir: Path,
    prefix: str,
    video_id: str,
    trim_start: float,
    trim_end: float | None,
    cookiejar: Any | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> Path:
    """Download ONLY ``[trim_start, trim_end]`` via FFmpeg input-seeking & ``-c copy``.

    When separate video and audio streams are returned (e.g. YouTube 1080p/1440p/4K),
    fetches both HTTP Byte-Range streams concurrently in parallel and muxes locally
    with zero re-encoding so network wait is ``max(T_video, T_audio)`` at ~1% CPU.
    """
    ffmpeg_bin = resolve_ffmpeg()
    thread_cap = get_ffmpeg_thread_cap()
    out_ext = _pick_stream_copy_ext(selected_formats)
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(video_id or "video"))[:64] or "video"
    final_path = output_dir / f"{prefix}_{safe_id}{out_ext}"
    part_path = output_dir / f"{prefix}_{safe_id}.part{out_ext}"

    total_dur = float(info.get("duration") or 0.0) or None
    t_s = max(0.0, float(trim_start))
    t_e = float(trim_end) if trim_end is not None else total_dur
    if total_dur is not None and t_e is not None:
        t_e = min(t_e, total_dur)
    target_dur = (t_e - t_s) if (t_e is not None and t_e > t_s) else None
    timeout_sec = max(600.0, (target_dur * 4.0) if target_dur else 1200.0)

    if progress_callback is not None:
        progress_callback(0.05, "Seeking remote stream to selected start time...")

    temp_parts: list[Path] = [part_path]
    stream_sizes: dict[int, int] = {}
    stream_secs: dict[int, float] = {}
    progress_lock = threading.Lock()

    def _emit_combined_progress(stream_idx: int, out_sec: float, size_bytes: int) -> None:
        if progress_callback is None:
            return
        with progress_lock:
            stream_sizes[stream_idx] = size_bytes
            stream_secs[stream_idx] = out_sec
            total_mb = sum(stream_sizes.values()) / (1024.0 * 1024.0)
            # Track video stream primarily (index 0) for accurate ETA
            lead_sec = stream_secs.get(0, out_sec)
        if target_dur and target_dur > 0:
            frac = min(0.83, max(0.05, (lead_sec / target_dur) * 0.82))
            progress_callback(
                frac,
                f"Downloading trimmed range ({lead_sec:.0f}s / {target_dur:.0f}s · {total_mb:.1f} MB)...",
            )
        else:
            progress_callback(0.45, f"Downloading trimmed range ({lead_sec:.0f}s · {total_mb:.1f} MB)...")

    try:
        if len(selected_formats) > 1:
            # Parallel split-stream HTTP Byte-Range fetch + near-instant local remux
            part_files: list[Path] = []
            for idx in range(len(selected_formats)):
                sp = output_dir / f"{prefix}_{safe_id}.part.s{idx}.mkv"
                part_files.append(sp)
                temp_parts.append(sp)

            def _fetch_one(idx: int, fmt: dict[str, Any]) -> None:
                stream_idx = int(fmt.get("manifest_stream_number") or 0)
                cmd = [
                    str(ffmpeg_bin.path),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-threads",
                    "1",
                    "-progress",
                    "pipe:1",
                    "-nostats",
                    *_build_stream_input_args(
                        fmt,
                        info=info,
                        t_s=t_s,
                        target_dur=target_dur,
                        cookiejar=cookiejar,
                    ),
                    "-map",
                    f"0:{stream_idx}",
                    "-c",
                    "copy",
                    "-f",
                    "matroska",
                    str(part_files[idx]),
                ]
                _run_ffmpeg_progress_subprocess(
                    cmd,
                    timeout_sec=timeout_sec,
                    target_dur=target_dur,
                    on_progress=lambda sec, sz, i=idx: _emit_combined_progress(i, sec, sz),
                )

            with ThreadPoolExecutor(max_workers=min(2, len(selected_formats)), thread_name_prefix="clipcat-dl-stream") as pool:
                futures = [pool.submit(_fetch_one, idx, fmt) for idx, fmt in enumerate(selected_formats)]
                for fut in futures:
                    fut.result()

            for sp in part_files:
                if not sp.is_file() or sp.stat().st_size == 0:
                    raise RuntimeError(f"Empty stream range file: {sp}")

            if progress_callback is not None:
                progress_callback(0.84, "Muxing highest-quality video & audio tracks...")

            mux_cmd: list[str] = [
                str(ffmpeg_bin.path),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-threads",
                str(thread_cap),
                "-progress",
                "pipe:1",
                "-nostats",
            ]
            for sp in part_files:
                mux_cmd += ["-i", str(sp)]
            for idx in range(len(part_files)):
                mux_cmd += ["-map", f"{idx}:0"]
            mux_cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
            if out_ext == ".mp4":
                mux_cmd += ["-movflags", "+faststart", "-f", "mp4"]
            else:
                mux_cmd += ["-f", "matroska"]
            mux_cmd.append(str(part_path))
            _run_ffmpeg_progress_subprocess(mux_cmd, timeout_sec=300.0, target_dur=None)
        else:
            fmt = selected_formats[0]
            stream_idx = int(fmt.get("manifest_stream_number") or 0)
            cmd = [
                str(ffmpeg_bin.path),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-threads",
                str(thread_cap),
                "-progress",
                "pipe:1",
                "-nostats",
                *_build_stream_input_args(
                    fmt,
                    info=info,
                    t_s=t_s,
                    target_dur=target_dur,
                    cookiejar=cookiejar,
                ),
                "-map",
                f"0:{stream_idx}",
                "-c",
                "copy",
                "-avoid_negative_ts",
                "make_zero",
            ]
            if out_ext == ".mp4":
                cmd += ["-movflags", "+faststart", "-f", "mp4"]
            else:
                cmd += ["-f", "matroska"]
            cmd.append(str(part_path))
            _run_ffmpeg_progress_subprocess(
                cmd,
                timeout_sec=timeout_sec,
                target_dur=target_dur,
                on_progress=lambda sec, sz: _emit_combined_progress(0, sec, sz),
            )

        if not part_path.is_file() or part_path.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg range download produced empty file: {part_path}")

        os.replace(part_path, final_path)
        if progress_callback is not None:
            progress_callback(0.85, "Trimmed stream download complete.")
        return final_path
    finally:
        for tp in temp_parts:
            if tp.exists():
                tp.unlink(missing_ok=True)


def download_video(
    url: str,
    output_dir: Path,
    *,
    max_height: int | None = None,
    trim_start: float | None = None,
    trim_end: float | None = None,
    prefix: str = "source",
    settings: Settings | None = None,
    ca_bundle: Path | str | None = None,
    insecure: bool | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> DownloadedVideo:
    """Download a video from a supported URL (YouTube, Vimeo, etc.) into `output_dir`.

    When ``max_height`` is ``None`` (default), fetches the highest resolution &
    bitrate available (e.g. 4K/2160p, 1440p, 1080p) via ``bestvideo+bestaudio/best``.
    When ``trim_start`` / ``trim_end`` are specified, fetches ONLY that selected
    time section via direct FFmpeg HTTP-range input seeking (``-ss`` before ``-i``
    + ``-c copy``), falling back to yt-dlp ``download_ranges`` before any full download.
    """
    clean_url = url.strip()
    if not validate_video_url(clean_url):
        raise DownloaderError(f"Invalid video URL: '{url}'")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        import yt_dlp
    except ImportError as exc:
        raise DownloaderError(
            "yt-dlp is not installed in the Python environment. Please install yt-dlp."
        ) from exc

    # Target template: <output_dir>/<prefix>_%(id)s.%(ext)s
    outtmpl = str(output_dir / f"{prefix}_%(id)s.%(ext)s")

    ffmpeg_dir: str | None = None
    try:
        ffmpeg_bin = resolve_ffmpeg()
        ffmpeg_dir = str(ffmpeg_bin.path.parent)
    except Exception as exc:
        _logger.warning("Could not pre-resolve ffmpeg binary: %s", exc)

    # Resolve TLS/CA verification options (corporate proxy / AV interceptors).
    ssl_opts = _resolve_ydl_tls_opts(
        settings=settings, ca_bundle=ca_bundle, insecure=insecure
    )

    def _progress_hook(d: dict[str, Any]) -> None:
        if progress_callback is None:
            return
        try:
            st = d.get("status")
            if st == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                dl = d.get("downloaded_bytes") or 0
                pct = min(0.84, max(0.02, (float(dl) / float(total)) * 0.84)) if total > 0 else 0.15
                mb_dl = dl / (1024 * 1024)
                mb_tot = total / (1024 * 1024)
                speed = d.get("speed")
                spd_str = f" · {speed / (1024 * 1024):.1f} MB/s" if speed else ""
                if total > 0:
                    progress_callback(pct, f"Downloading video ({mb_dl:.1f} / {mb_tot:.1f} MB{spd_str})...")
                else:
                    progress_callback(pct, f"Downloading video ({mb_dl:.1f} MB{spd_str})...")
            elif st == "finished":
                progress_callback(0.85, "Merging highest-quality video & audio streams...")
        except Exception:
            pass

    def _postprocessor_hook(d: dict[str, Any]) -> None:
        if progress_callback is not None and d.get("status") == "started":
            try:
                progress_callback(0.87, "Finalizing container...")
            except Exception:
                pass

    has_trim = (
        trim_start is not None
        or trim_end is not None
    ) and (trim_end is None or float(trim_end) > float(trim_start or 0.0))

    fmt_spec = (
        f"bestvideo[height<={int(max_height)}]+bestaudio/best[height<={int(max_height)}]/best"
        if max_height is not None and int(max_height) > 0
        else "bestvideo+bestaudio/best"
    )

    thread_cap = get_ffmpeg_thread_cap()
    ydl_opts: dict[str, Any] = {
        "format": fmt_spec,
        "outtmpl": outtmpl,
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
        "http_chunk_size": 10 * 1024 * 1024,
        "windowsfilenames": True,
        "external_downloader_args": {
            "ffmpeg_i": ["-threads", str(thread_cap), "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"],
        },
        "postprocessor_args": {
            "merger": ["-threads", str(thread_cap)],
        },
    }
    if progress_callback is not None:
        ydl_opts["progress_hooks"] = [_progress_hook]
        ydl_opts["postprocessor_hooks"] = [_postprocessor_hook]
    if ffmpeg_dir:
        ydl_opts["ffmpeg_location"] = ffmpeg_dir
    ydl_opts.update(ssl_opts)

    _logger.info(
        "Downloading video from URL (max_height=%s, trim=%s..%s)",
        max_height or "highest",
        trim_start,
        trim_end,
        extra={"url": clean_url, "target_dir": str(output_dir)},
    )

    # Tier 1 for trimmed URL downloads: extract direct stream URLs (0 video bytes)
    # and run FFmpeg HTTP byte-range input seeking (-ss before -i) with -c copy.
    if has_trim:
        try:
            extract_opts = {
                "format": fmt_spec,
                "skip_download": True,
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                **ssl_opts,
            }
            with yt_dlp.YoutubeDL(extract_opts) as ydl:
                resolved_info = ydl.extract_info(clean_url, download=False)
                cookiejar = getattr(ydl, "cookiejar", None)
            if isinstance(resolved_info, dict):
                direct_streams = _extract_direct_range_streams(resolved_info)
                if direct_streams:
                    video_id = str(resolved_info.get("id") or "video")
                    title = str(resolved_info.get("title") or f"Downloaded Video {video_id}")
                    orig_dur = float(resolved_info.get("duration") or 0.0) or None
                    uploader = resolved_info.get("uploader")
                    v_width = int(resolved_info["width"]) if resolved_info.get("width") else None
                    v_height = int(resolved_info["height"]) if resolved_info.get("height") else None
                    range_path = _download_trimmed_range_via_ffmpeg(
                        direct_streams,
                        info=resolved_info,
                        output_dir=output_dir,
                        prefix=prefix,
                        video_id=video_id,
                        trim_start=float(trim_start or 0.0),
                        trim_end=trim_end,
                        cookiejar=cookiejar,
                        progress_callback=progress_callback,
                    )
                    return DownloadedVideo(
                        file_path=range_path,
                        title=title,
                        duration=orig_dur,
                        source_url=clean_url,
                        video_id=video_id,
                        uploader=uploader,
                        width=v_width,
                        height=v_height,
                        is_range_trimmed=True,
                    )
        except Exception as direct_exc:
            _logger.warning(
                "Direct HTTP-range FFmpeg trim failed (%s); falling back to yt-dlp range downloader",
                direct_exc,
            )

    if has_trim and hasattr(yt_dlp, "utils") and hasattr(yt_dlp.utils, "download_range_func"):
        t_s = max(0.0, float(trim_start or 0.0))
        t_e = float(trim_end) if trim_end is not None else float("inf")
        if t_e > t_s:
            ydl_opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(t_s, t_e)])
            # Keep False so yt-dlp FFmpegFD uses lossless -c copy instead of unthrottled CPU re-encoding.
            ydl_opts["force_keyframes_at_cuts"] = False
            # Let yt-dlp merge into mkv when VP9+Opus are chosen at 1440p/4K so -c copy doesn't fail on mp4 container.
            ydl_opts["merge_output_format"] = "mkv"

    range_trimmed_by_ydlp = False
    try:
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=True)
            range_trimmed_by_ydlp = bool("download_ranges" in ydl_opts)
        except Exception as dl_exc:
            # Some non-YouTube extractors disallow download_ranges; retry full download and trim locally
            if "download_ranges" in ydl_opts:
                _logger.warning("Range download failed (%s); falling back to full highest-quality download", dl_exc)
                fallback_opts = {
                    k: v
                    for k, v in ydl_opts.items()
                    if k not in ("download_ranges", "force_keyframes_at_cuts")
                }
                with yt_dlp.YoutubeDL(fallback_opts) as ydl:
                    info = ydl.extract_info(clean_url, download=True)
                range_trimmed_by_ydlp = False
            else:
                raise
        if not info:
            raise DownloaderError(f"Could not extract metadata from '{clean_url}'")

        video_id = info.get("id", "video")
        title = info.get("title") or f"Downloaded Video {video_id}"
        duration = float(info.get("duration") or 0.0) or None
        uploader = info.get("uploader")
        v_width = int(info["width"]) if info.get("width") else None
        v_height = int(info["height"]) if info.get("height") else None

        expected_path = output_dir / f"{prefix}_{video_id}.mp4"
        if not expected_path.exists():
            matches = list(output_dir.glob(f"{prefix}_{video_id}.*"))
            if matches:
                expected_path = matches[0]
            else:
                all_files = sorted(output_dir.glob(f"{prefix}_*"), key=lambda p: p.stat().st_mtime, reverse=True)
                if all_files:
                    expected_path = all_files[0]
                else:
                    raise DownloaderError(f"Downloaded file not found in {output_dir}")

        _logger.info(
            "Video downloaded successfully",
            extra={
                "path": str(expected_path),
                "title": title,
                "duration": duration,
                "resolution": f"{v_width}x{v_height}",
                "is_range_trimmed": range_trimmed_by_ydlp,
            },
        )

        return DownloadedVideo(
            file_path=expected_path,
            title=title,
            duration=duration,
            source_url=clean_url,
            video_id=video_id,
            uploader=uploader,
            width=v_width,
            height=v_height,
            is_range_trimmed=range_trimmed_by_ydlp,
        )

    except yt_dlp.utils.DownloadError as exc:
        _logger.error("yt-dlp download failed", extra={"error": str(exc)})
        raise DownloaderError(f"Failed to download video: {exc}") from exc
    except Exception as exc:
        _logger.error("Unexpected error during video download", extra={"error": str(exc)})
        raise DownloaderError(f"Unexpected error downloading video: {exc}") from exc
