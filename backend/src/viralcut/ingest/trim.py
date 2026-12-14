"""Pre-processing non-destructive video range trimmer.

Extracts a user-selected ``[start_time, end_time]`` sub-range into a project
working file before transcription/analysis/clipping. The original source video
is strictly read-only and never modified.

Strategy:
1. Try fast lossless stream-copy (``-c copy``) first — takes <1s with near-zero
   CPU/GPU load.
2. If container/codec constraints prevent stream-copy, fall back to GPU-accelerated
   transcoding (``d3d11va`` + ``h264_amf`` / detected HW encoder) with capped CPU
   threads and below-normal OS priority.
"""

from __future__ import annotations

import os
from pathlib import Path

from viralcut.core.ffmpeg import (
    FFmpegExecutionError,
    detect_hw_encoder,
    get_hw_decoder_args,
    get_hw_encoder_args,
    run_ffmpeg,
)
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_ffmpeg_thread_cap

__all__ = ["trim_video_segment"]

_logger = get_logger("ingest.trim")


def trim_video_segment(
    source_path: Path | str,
    output_path: Path | str,
    *,
    start_time: float,
    end_time: float,
    hwaccel: bool = True,
) -> Path:
    """Create a non-destructive trimmed working copy of ``[start_time, end_time]``."""
    src = Path(source_path).resolve()
    dst = Path(output_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source media not found: {src}")

    start = max(0.0, float(start_time))
    end = float(end_time)
    if end <= start + 0.1:
        raise ValueError(f"Invalid trim range: start={start:.2f}s, end={end:.2f}s")

    duration = end - start
    dst.parent.mkdir(parents=True, exist_ok=True)
    part_path = dst.with_name(f"{dst.stem}.part{dst.suffix}")

    thread_cap = get_ffmpeg_thread_cap()
    faststart_args = ["-movflags", "+faststart"] if dst.suffix.lower() in {".mp4", ".mov", ".m4v"} else []
    copy_args = [
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        str(thread_cap),
        "-ss",
        f"{start:.3f}",
        "-i",
        str(src),
        "-t",
        f"{duration:.3f}",
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        *faststart_args,
        str(part_path),
    ]

    try:
        try:
            _logger.info(
                "Trimming source %s [%.2fs -> %.2fs] via fast stream-copy -> %s",
                src.name,
                start,
                end,
                dst.name,
            )
            run_ffmpeg(copy_args, timeout=300.0)
        except FFmpegExecutionError as copy_exc:
            _logger.warning(
                "Stream-copy trim failed (%s); falling back to GPU-accelerated trim",
                copy_exc,
            )
            if part_path.exists():
                part_path.unlink(missing_ok=True)

            hw_dec = get_hw_decoder_args(enabled=hwaccel)
            enc = detect_hw_encoder("h264")
            enc_args = get_hw_encoder_args(enc, crf=18, preset="medium", video_codec="h264")
            mp4_part = dst.with_name(f"{dst.stem}.part.mp4")
            part_path = mp4_part

            def _build_reencode_args(*, zero_copy_d3d11: bool) -> list[str]:
                dec = (
                    ["-hwaccel", "d3d11va", "-hwaccel_output_format", "d3d11"]
                    if zero_copy_d3d11
                    else hw_dec
                )
                # Keep native D3D11 NV12 surfaces on GPU without CPU -pix_fmt yuv420p download
                v_args = (
                    [arg for i, arg in enumerate(enc_args) if arg != "-pix_fmt" and (i == 0 or enc_args[i - 1] != "-pix_fmt")]
                    if zero_copy_d3d11
                    else enc_args
                )
                return [
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-threads",
                    str(thread_cap),
                    "-filter_threads",
                    str(thread_cap),
                    *dec,
                    "-ss",
                    f"{start:.3f}",
                    "-accurate_seek",
                    "-i",
                    str(src),
                    "-t",
                    f"{duration:.3f}",
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    *v_args,
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-movflags",
                    "+faststart",
                    "-f",
                    "mp4",
                    str(mp4_part),
                ]

            if hwaccel and hw_dec == ["-hwaccel", "d3d11va"] and enc == "h264_amf":
                try:
                    run_ffmpeg(_build_reencode_args(zero_copy_d3d11=True), timeout=1800.0)
                except FFmpegExecutionError:
                    if mp4_part.exists():
                        mp4_part.unlink(missing_ok=True)
                    run_ffmpeg(_build_reencode_args(zero_copy_d3d11=False), timeout=1800.0)
            else:
                run_ffmpeg(_build_reencode_args(zero_copy_d3d11=False), timeout=1800.0)

        if not part_path.is_file() or part_path.stat().st_size == 0:
            raise RuntimeError(f"Trim produced empty file: {part_path}")

        os.replace(part_path, dst)
        return dst
    finally:
        if part_path.exists():
            part_path.unlink(missing_ok=True)
