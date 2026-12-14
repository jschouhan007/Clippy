"""Proxy video generator for smooth browser playback and scrubbing.

Converts high-bitrate or 4K/60fps master videos into lightweight 720p MP4 proxies
with faststart enabled so web clients can seek and preview instantly.
"""

from __future__ import annotations

import os
from pathlib import Path

from viralcut.core.ffmpeg import detect_hw_decoder, detect_hw_encoder, get_hw_decoder_args, run_ffmpeg
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_ffmpeg_thread_cap
from viralcut.ingest.probe import probe_media

__all__ = ["generate_proxy_video"]

_logger = get_logger("ingest.proxy")


def _compute_even_scaled_dims(src_w: int, src_h: int, target_height: int) -> tuple[int, int]:
    """Compute even integer output dimensions preserving aspect ratio up to ``target_height``."""
    scaled_h = min(int(src_h), int(target_height))
    scaled_h = max(2, scaled_h - (scaled_h % 2))
    scaled_w = int(round((float(src_w) * float(scaled_h) / float(src_h)) / 2.0) * 2)
    return max(2, scaled_w), scaled_h


def generate_proxy_video(
    source_path: Path | str,
    output_path: Path | str,
    *,
    target_height: int = 720,
    video_bitrate: str = "1200k",
    audio_bitrate: str = "96k",
    overwrite: bool = False,
    source_width: int | None = None,
    source_height: int | None = None,
    source_rotation: int = 0,
) -> Path:
    """Generate a lightweight web-friendly 720p proxy video with faststart.

    Uses zero-copy ``d3d11va -> scale_d3d11(nv12) -> h264_amf`` when AMD D3D11/AMF
    is available so 4K/1080p decoding, downscaling, and encoding stay on the iGPU.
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

    thread_cap = get_ffmpeg_thread_cap()

    hw_enc = "libx264"
    try:
        hw_enc = detect_hw_encoder()
    except Exception:
        hw_enc = "libx264"

    hw_dec: str | None = None
    try:
        hw_dec = detect_hw_decoder()
    except Exception:
        hw_dec = None

    src_w, src_h, rot = source_width, source_height, int(source_rotation or 0)
    if (not src_w or not src_h) and hw_enc == "h264_amf" and hw_dec == "d3d11va":
        try:
            probed = probe_media(src)
            src_w = probed.width
            src_h = probed.height
            rot = int(probed.rotation or 0)
        except Exception:
            pass

    def _build_proxy_cmd(video_args: list[str], *, use_hw_decode: bool = True) -> list[str]:
        hw_dec_args = get_hw_decoder_args(enabled=use_hw_decode)
        return [
            "-y",
            "-threads",
            str(thread_cap),
            "-filter_threads",
            str(thread_cap),
            *hw_dec_args,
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

    if hw_enc == "h264_amf":
        hw_video_args = [
            "-c:v", "h264_amf", "-usage", "transcoding", "-quality", "speed",
            "-rc", "cqp", "-qp_i", "26", "-qp_p", "26",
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
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-maxrate", maxrate, "-bufsize", bufsize, "-threads", str(thread_cap),
    ]

    _logger.info(
        "Generating proxy video: %s -> %s (encoder=%s, hw_dec=%s)",
        src.name,
        dst.name,
        hw_enc,
        hw_dec or "cpu",
    )
    try:
        zero_copy_done = False
        if (
            hw_enc == "h264_amf"
            and hw_dec == "d3d11va"
            and src_w
            and src_h
            and src_w > 0
            and src_h > 0
            and rot == 0
        ):
            scaled_w, scaled_h = _compute_even_scaled_dims(src_w, src_h, target_height)
            zero_copy_cmd = [
                "-y",
                "-threads",
                str(thread_cap),
                "-hwaccel",
                "d3d11va",
                "-hwaccel_output_format",
                "d3d11",
                "-i",
                str(src),
                "-vf",
                f"scale_d3d11=width={scaled_w}:height={scaled_h}:format=nv12",
                *hw_video_args,
                "-g",
                "60",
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
            try:
                run_ffmpeg(zero_copy_cmd)
                zero_copy_done = True
                _logger.debug("Proxy generated via zero-copy D3D11->scale_d3d11->AMF GPU pipeline")
            except Exception as zc_exc:
                _logger.warning("Zero-copy D3D11 proxy failed (%s); falling back to hybrid GPU encode", zc_exc)
                if part_dst.exists():
                    part_dst.unlink(missing_ok=True)

        if not zero_copy_done:
            if hw_video_args:
                try:
                    run_ffmpeg(_build_proxy_cmd(hw_video_args, use_hw_decode=True))
                except Exception as exc:
                    _logger.warning("Hardware proxy encode (%s) failed, falling back to libx264: %s", hw_enc, exc)
                    if part_dst.exists():
                        part_dst.unlink(missing_ok=True)
                    run_ffmpeg(_build_proxy_cmd(cpu_video_args, use_hw_decode=False))
            else:
                run_ffmpeg(_build_proxy_cmd(cpu_video_args, use_hw_decode=False))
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
