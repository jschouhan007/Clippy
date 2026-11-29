"""Video download from YouTube and other video hosting platforms via yt-dlp.

Downloads video content locally in zero-cost mode without external paid APIs,
merging video/audio streams into standard MP4 format for pipeline processing.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from viralcut.core.config import Settings, get_settings
from viralcut.core.ffmpeg import resolve_ffmpeg
from viralcut.core.logging import get_logger

_logger = get_logger("ingest.downloader")

#: Set once the OS trust store has been injected into ``ssl`` (see
#: :func:`activate_os_trust_store`).
_TRUST_STORE_ACTIVE = False

__all__ = [
    "DownloadedVideo",
    "DownloaderError",
    "activate_os_trust_store",
    "build_ydl_ssl_opts",
    "download_video",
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


def download_video(
    url: str,
    output_dir: Path,
    *,
    max_height: int = 1080,
    prefix: str = "source",
    settings: Settings | None = None,
    ca_bundle: Path | str | None = None,
    insecure: bool | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> DownloadedVideo:
    """Download a video from a supported URL (YouTube, Vimeo, etc.) into `output_dir`.

    Args:
        url: Direct link to the video or YouTube watch/shorts URL.
        output_dir: Destination folder where MP4 file will be stored.
        max_height: Maximum vertical resolution to fetch (default 1080p).
        prefix: Prefix for the output filename (default 'source').

    Returns:
        DownloadedVideo with local Path and video metadata.

    Raises:
        DownloaderError: If download fails, URL is invalid, or yt-dlp raises an error.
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
                progress_callback(0.85, "Merging video & audio streams...")
        except Exception:
            pass

    def _postprocessor_hook(d: dict[str, Any]) -> None:
        if progress_callback is not None and d.get("status") == "started":
            try:
                progress_callback(0.87, "Finalizing MP4 container...")
            except Exception:
                pass

    ydl_opts: dict[str, Any] = {
        # Prefer H.264/MP4 up to max_height (fast decode/proxy/scrubbing) with broad fallback
        "format": (
            f"bestvideo[height<={max_height}][ext=mp4][vcodec^=avc1]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={max_height}]+bestaudio/best[height<={max_height}]/best"
        ),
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
    }
    if progress_callback is not None:
        ydl_opts["progress_hooks"] = [_progress_hook]
        ydl_opts["postprocessor_hooks"] = [_postprocessor_hook]
    if ffmpeg_dir:
        ydl_opts["ffmpeg_location"] = ffmpeg_dir
    ydl_opts.update(ssl_opts)

    _logger.info(
        "Downloading video from URL",
        extra={"url": clean_url, "target_dir": str(output_dir)},
    )

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            # Extract info first without downloading if possible or download directly
            info = ydl.extract_info(clean_url, download=True)
            if not info:
                raise DownloaderError(f"Could not extract metadata from '{clean_url}'")

            # Determine downloaded file path
            video_id = info.get("id", "video")
            title = info.get("title") or f"Downloaded Video {video_id}"
            duration = float(info.get("duration") or 0.0) or None
            uploader = info.get("uploader")

            # Look for created file matching pattern
            expected_path = output_dir / f"{prefix}_{video_id}.mp4"
            if not expected_path.exists():
                # Check if file has another extension (e.g. mkv, webm) or was sanitized
                matches = list(output_dir.glob(f"{prefix}_{video_id}.*"))
                if matches:
                    expected_path = matches[0]
                else:
                    # Look for newest file in output_dir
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
                },
            )

            return DownloadedVideo(
                file_path=expected_path,
                title=title,
                duration=duration,
                source_url=clean_url,
                video_id=video_id,
                uploader=uploader,
            )

    except yt_dlp.utils.DownloadError as exc:
        _logger.error("yt-dlp download failed", extra={"error": str(exc)})
        raise DownloaderError(f"Failed to download video: {exc}") from exc
    except Exception as exc:
        _logger.error("Unexpected error during video download", extra={"error": str(exc)})
        raise DownloaderError(f"Unexpected error downloading video: {exc}") from exc
