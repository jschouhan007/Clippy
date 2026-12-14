"""End-to-end APU benchmark verifying speedup and memory efficiency on AMD Ryzen + Vega iGPU.

Run from backend/:
    .\\.venv\\Scripts\\python.exe benchmarks/bench_apu_pipeline.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import tracemalloc
import wave
from pathlib import Path

import numpy as np

# Ensure editable package import if invoked directly
BACKEND_SRC = Path(__file__).resolve().parents[1] / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from viralcut.core.ffmpeg import detect_hw_decoder, detect_hw_encoder, resolve_ffmpeg
from viralcut.core.resources import (
    configure_compute_env,
    get_cpu_thread_budget,
    probe_igpu_opencl,
)
from viralcut.fx.audio_analysis import analyze_wav_beats
from viralcut.fx.framing import blurred_fit_filter
from viralcut.fx.visual_fx import _render_particle_frames
from viralcut.vision.character_scanner import descriptor_similarity
from viralcut.vision.face_tracker import inspect_clip_framing


def _legacy_analyze_wav_beats_baseline(wav_path: Path) -> int:
    """Reference scalar Python-loop STFT baseline prior to vectorization."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate() or 16000
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    hop = max(128, int(round(sr * 0.02)))
    win = max(256, int(round(sr * 0.04)))
    n_hops = max(1, (len(samples) - win) // hop + 1)
    hann = np.hanning(win).astype(np.float32)
    flux = np.zeros(n_hops, dtype=np.float32)
    prev_mag = None
    for idx in range(n_hops):
        seg = samples[idx * hop : idx * hop + win]
        mag = np.abs(np.fft.rfft(seg * hann))
        if prev_mag is not None:
            flux[idx] = float(np.sum(np.maximum(0.0, mag - prev_mag)))
        prev_mag = mag
    return n_hops


def _legacy_descriptor_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(float(x) * float(y) for x, y in zip(a, b, strict=False))
    na = float(np.sqrt(sum(float(x) * float(x) for x in a)))
    nb = float(np.sqrt(sum(float(y) * float(y) for y in b)))
    return max(0.0, min(1.0, dot / (na * nb)))


def main() -> None:
    configure_compute_env()
    ff = str(resolve_ffmpeg().path)
    hw_enc = detect_hw_encoder("h264")
    hw_dec = detect_hw_decoder()
    ocl = probe_igpu_opencl()

    print("=== Hardware & Compute Configuration ===")
    print(f"Logical CPUs      : {os.cpu_count()}")
    print(f"CPU Thread Budget : {get_cpu_thread_budget()}")
    print(f"OpenCL iGPU       : {ocl}")
    print(f"FFmpeg VCN Enc/Dec: {hw_enc} / {hw_dec}")
    print()

    with tempfile.TemporaryDirectory(prefix="vc_apu_bench_") as tmp_str:
        tmp_dir = Path(tmp_str)
        wav_path = tmp_dir / "bench_60s.wav"
        mp4_path = tmp_dir / "bench_1080p.mp4"

        # 1. Create 60s 16 kHz mono PCM WAV
        rng = np.random.default_rng(17)
        t = np.arange(16000 * 60, dtype=np.float32) / 16000.0
        sig = (0.45 * np.sin(2.0 * np.pi * 110.0 * t) + 0.08 * rng.standard_normal(t.size)).astype(np.float32)
        pcm = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(pcm.tobytes())

        # Warmup NumPy/FFT caches cleanly
        _ = analyze_wav_beats(wav_path, start=0.0, end=2.0)

        t0 = time.perf_counter()
        _legacy_analyze_wav_beats_baseline(wav_path)
        t_stft_old = time.perf_counter() - t0

        t0 = time.perf_counter()
        _ = analyze_wav_beats(wav_path)
        t_stft_new = time.perf_counter() - t0
        print(
            f"[1] 60s STFT Beat Analysis : baseline={t_stft_old*1000:.1f} ms | "
            f"optimized={t_stft_new*1000:.1f} ms | speedup={t_stft_old/max(1e-6, t_stft_new):.2f}x"
        )

        # 2. Vectorized Descriptor Similarity (5,000 cosine pairs)
        va = rng.random(144, dtype=np.float32).tolist()
        vb = rng.random(144, dtype=np.float32).tolist()
        t0 = time.perf_counter()
        for _ in range(5000):
            _legacy_descriptor_similarity(va, vb)
        t_desc_old = time.perf_counter() - t0

        t0 = time.perf_counter()
        for _ in range(5000):
            descriptor_similarity(va, vb)
        t_desc_new = time.perf_counter() - t0
        print(
            f"[2] 5k Cosine Descriptors  : baseline={t_desc_old*1000:.1f} ms | "
            f"optimized={t_desc_new*1000:.1f} ms | speedup={t_desc_old/max(1e-6, t_desc_new):.2f}x"
        )

        # 3. Particle frame generation
        t0 = time.perf_counter()
        _render_particle_frames("confetti", 360, 640, fps=12, seconds=2.0)
        t_part = time.perf_counter() - t0
        print(f"[3] Particle Confetti 2s   : {t_part*1000:.1f} ms")

        # 4. Create 4s 1080p MP4 via VCN/CPU to test streaming framing + blurred_fit render
        subprocess.run(
            [
                ff, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=4",
                "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=4",
                "-c:v", hw_enc,
                "-c:a", "aac", "-b:a", "128k",
                str(mp4_path),
            ],
            check=True,
        )

        # Streaming face tracking peak Python memory + WAV reuse timing
        tracemalloc.start()
        t0 = time.perf_counter()
        insp = inspect_clip_framing(
            mp4_path,
            in_point=0.0,
            out_point=4.0,
            source_width=1920,
            source_height=1080,
            target_width=1080,
            target_height=1920,
            sample_rate_fps=4.0,
            audio_wav_path=wav_path,
        )
        t_track = time.perf_counter() - t0
        _cur_mem, peak_mem = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        print(
            f"[4] Streaming Framing 1080p: {t_track*1000:.1f} ms | "
            f"samples={len(insp.observations)} | traced peak RAM={peak_mem/(1024*1024):.2f} MB"
        )

        # 5. Blurred Fit filtergraph render (1080x1920): downscale_blur=1 (orig) vs downscale_blur=4 (opt)
        fg_orig = blurred_fit_filter(1080, 1920, downscale_blur=1)
        fg_opt = blurred_fit_filter(1080, 1920, downscale_blur=4)
        dec_args = ["-hwaccel", hw_dec] if hw_dec else []

        t0 = time.perf_counter()
        subprocess.run(
            [
                ff, "-hide_banner", "-loglevel", "error", "-y",
                "-threads", str(get_cpu_thread_budget()),
                *dec_args, "-i", str(mp4_path),
                "-filter_complex", fg_orig, "-map", "[vout]",
                "-c:v", hw_enc, str(tmp_dir / "blur_orig.mp4"),
            ],
            check=True,
        )
        t_blur_orig = time.perf_counter() - t0

        t0 = time.perf_counter()
        subprocess.run(
            [
                ff, "-hide_banner", "-loglevel", "error", "-y",
                "-threads", str(get_cpu_thread_budget()),
                *dec_args, "-i", str(mp4_path),
                "-filter_complex", fg_opt, "-map", "[vout]",
                "-c:v", hw_enc, str(tmp_dir / "blur_opt.mp4"),
            ],
            check=True,
        )
        t_blur_opt = time.perf_counter() - t0
        print(
            f"[5] Blurred-Fit Render 4s  : baseline={t_blur_orig:.2f}s | "
            f"optimized={t_blur_opt:.2f}s | speedup={t_blur_orig/max(1e-6, t_blur_opt):.2f}x"
        )


if __name__ == "__main__":
    main()
