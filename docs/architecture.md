# ClipCat AI (ViralCut) — Architecture & System Design

> Master architecture documentation for ClipCat AI (v2.0).

## 1. High-Level Flow

```text
Desktop (Electron 33) / Browser (Next.js / React)   CLI / watch-folder (viralcut CLI)
        |                                                     |
        +--------------------------+--------------------------+
                                   v
                         Backend API (FastAPI)
                                   |
        +--------------------------+----------------------------------+
        |                          |                                  |
 Project, Auth, Billing &   Job Scheduler + Bounded            AI Provider Router
 Social Publishing (SQLite) Render Workers (StageCache)          |-- OpenRouter / NVIDIA Nemotron (optional hosted)
                                   |                             |-- Groq / Gemini / OpenAI-compat (optional)
                                   |                             |-- Local LLM (Ollama)
                                   |                             |-- Heuristic / AI Director Engine (always-on offline fallback)
                                   v
                         Media Analysis Pipeline
                           |-- FFprobe (container, streams, VFR, rotation, HDR)
                           |-- Audio extraction (16kHz mono WAV)
                           |-- faster-whisper ASR (+ optional Groq Whisper)
                           |-- Segmentation (topic/sentence units)
                           |-- Candidate generation (up to 180s / strict <60s) + boundary snapping
                           |-- Ranking (hybrid: rule scorer + analytics boost + optional LLM)
                                   |
                                   v
                         Editing, FX & Render Engine
                           |-- Validated EditPlan, FxScene & ClipTimelinePlan (Pydantic v2)
                           |-- Smart framing (face-tracked vertical 9:16, blurred-fit, split-screen)
                           |-- Styled burned-in captions (ASS/SRT subtitles, zero unwanted auto-hook banners)
                           |-- Acoustic beats, speed-ramps/freezes, ducked music & SFX audio bus
                           |-- FFmpeg accurate seek + quality-preserving x264/HEVC/NVENC/AAC encode
                           |-- Atomic output rename (.part.mp4 -> .mp4) & 480p before/after preview
                                   |
                                   v
                         Automated QA & Distribution
                           |-- 7-point QA check (decodable, duration, audio, resolution)
                           |-- ZIP bundle + optional YouTube Shorts / TikTok / Instagram Reels publishing
```

## 2. Core Architectural Principles

1. **Local-First & Zero-Cost**: Runs fully offline with zero required API keys or subscriptions.
2. **Resumable Staged Pipeline**: Every stage is content-hash cached (`StageCache`). Re-runs skip completed stages.
3. **Immutability of Source Media**: Source video files are only ever read, never modified or overwritten.
4. **Strict Schema Validation**: Edit decisions are expressed as engine-independent Pydantic models. Raw commands are never executed.
5. **Atomic Renders**: Output writes to a `.part.mp4` temp file and atomically renames on completion.
