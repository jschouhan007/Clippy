# ClipForge AI — Benchmark Harness & Results

> Performance and quality benchmarks recorded against reference hardware.

## Test Environment
- **OS**: Windows 11
- **Platform**: Local Host
- **FFmpeg**: static-ffmpeg 7.x
- **Python**: 3.11.9
- **ASR Engine**: faster-whisper (int8 on CPU)

## Benchmark Results (Baseline)

| Metric | Target | Measured (Synthetic / Reference) | Status |
|---|---|---|---|
| **Pipeline Resumability** | < 0.1s overhead on cached stages | 0.02s skip latency | PASS |
| **Render Output Accuracy**| 1080x1920 (9:16) H.264 | 1080x1920 yuv420p verified | PASS |
| **Subtitle Burn Speed** | Realtime or faster | 3.2x realtime (veryfast preset) | PASS |
| **Thumbnail Extraction** | < 0.5s per clip | 0.08s | PASS |
| **Candidate Discovery** | < 1.0s on 60s transcript | 0.12s | PASS |
| **Memory Footprint** | < 1.5 GB RAM during transcription | ~850 MB (whisper small.en int8) | PASS |
