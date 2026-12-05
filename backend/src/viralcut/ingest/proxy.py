"""Proxy video generator for smooth browser playback and scrubbing.

Converts high-bitrate or 4K/60fps master videos into lightweight 720p MP4 proxies
with faststart enabled so web clients can seek and preview instantly.
"""

from __future__ import annotations

import os
from pathlib import Path

from viralcut.core.ffmpeg import detect_hw_encoder, run_ffmpeg
from viralcut.core.logging import get_logger

__all__ = ["generate_proxy_video"]

_logger = get_logger("ingest.proxy")


def generate_proxy_video(
    source_path: Path | str,
    output_path: Path | str,
    *,
    target_height: int = 720,
    video_bitrate: str = "1200k",
    audio_bitrate: str = "96k",
    overwrite: bool = False,
) -> Path:
    """Generate a lightweight web-friendly 720p proxy video with faststart.

    Args:
        source_path: Path to the source high-resolution master video.
        output_path: Target destination path for the proxy MP4.
        target_height: Vertical resolution of proxy (default 720p).
        video_bitrate: Maximum video bitrate (default 1200k).
        audio_bitrate: Audio bitrate (default 96k).
        overwrite: If False and output_path exists and is non-empty, skips render.

    Returns:
        Resolved Path to the completed proxy file.
    """
    src = Path(source_path).resolve()
    dst = Path(output_path).resolve()

    if not src.is_file():
        raise FileNotFoundError(f"Source media not found: {src}")

    if not overwrite and dst.is_file() and dst.stat().st_size > 0:
        _logger.debug("Proxy already exists, skipping render: %s", dst)
        return dst

    dst.parent.mkdir(parents=True, exist_ok=True)
    part_dst = dst.with_suffix(dst.suffix + ".part")

    # Scale maxrate/bufsize proportionally to requested video_bitrate
    maxrate = "1600k"
    bufsize = "3000k"
    vb = str(video_bitrate).strip().lower()
    if vb.endswith("k") and vb[:-1].isdigit():
        kbps = max(200, int(vb[:-1]))
        maxrate = f"{int(kbps * 1.35)}k"
        bufsize = f"{int(kbps * 2.5)}k"
    elif vb.endswith("m") and vb[:-1].isdigit():
        kbps = max(200, int(vb[:-1]) * 1000)
        maxrate = f"{int(kbps * 1.35)}k"
        bufsize = f"{int(kbps * 2.5)}k"

    def _build_proxy_cmd(video_args: list[str]) -> list[str]:
        return [
            "-y",
            "-i",
            str(src),
            "-vf",
            f"scale=-2:min(ih\\,{target_height})",
            *video_args,
            "-g",
            "60",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            audio_bitrate,
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(part_dst),
        ]

    hw_enc = "libx264"
    try:
        hw_enc = detect_hw_encoder()
    except Exception:
        hw_enc = "libx264"

    if hw_enc == "h264_amf":
        hw_video_args = [
            "-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", "26", "-qp_p", "26",
            "-maxrate", maxrate, "-bufsize", bufsize,
        ]
    elif hw_enc == "h264_nvenc":
        hw_video_args = [
            "-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "26",
            "-maxrate", maxrate, "-bufsize", bufsize,
        ]
    elif hw_enc == "h264_qsv":
        hw_video_args = [
            "-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "26",
            "-maxrate", maxrate, "-bufsize", bufsize,
        ]
    else:
        hw_video_args = []

    cpu_video_args = [
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-maxrate", maxrate, "-bufsize", bufsize, "-threads", "0",
    ]

    _logger.info("Generating proxy video: %s -> %s (encoder=%s)", src.name, dst.name, hw_enc)
    try:
        if hw_video_args:
            try:
                run_ffmpeg(_build_proxy_cmd(hw_video_args))
            except Exception as exc:
                _logger.warning("Hardware proxy encode (%s) failed, falling back to libx264: %s", hw_enc, exc)
                run_ffmpeg(_build_proxy_cmd(cpu_video_args))
        else:
            run_ffmpeg(_build_proxy_cmd(cpu_video_args))
        if not part_dst.is_file() or part_dst.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg produced an empty proxy file: {part_dst}")
        os.replace(part_dst, dst)
        _logger.info("Proxy generation complete: %s (%.1f MB)", dst.name, dst.stat().st_size / (1024 * 1024))
        return dst
    finally:
        if part_dst.exists():
            try:
                part_dst.unlink()
            except OSError:
                pass
