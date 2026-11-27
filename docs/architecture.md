# ClipForge AI (ViralCut) — Architecture & System Design

> Master architecture documentation for ClipForge AI (v2.0).

## 1. High-Level Flow

```text
Browser UI (Next.js / React)            CLI / watch-folder (viralcut CLI)
        |                                        |
        +-------------------+--------------------+
                            v
                  Backend API (FastAPI)
                            |
        +-------------------+---------------------------------+
        |                   |                                 |
 Project & Media      Job manager (checkpointed,        AI provider router
 service (SQLite)     resumable, stage cache)            |-- Groq adapter (optional)
                            |                            |-- DeepSeek adapter (optional)
                            |                            |-- Local LLM (Ollama)
                            |                            |-- Heuristic engine (offline)
                            v
                  Media Analysis Pipeline
                    |-- FFprobe (container, streams, VFR, rotation)
                    |-- Audio extraction (16kHz mono WAV)
                    |-- faster-whisper ASR (word timestamps + VAD)
                    |-- Segmentation (topic/sentence units)
                    |-- Candidate generation + boundary snapping
                    |-- Ranking (hybrid: heuristics + optional LLM)
                            |
                            v
                  Editing & Render Engine
                    |-- Validated Edit Plan (Pydantic v2)
                    |-- Smart crop / centering to 9:16 (1080x1920)
                    |-- Styled burned-in captions (ASS subtitles)
                    |-- FFmpeg accurate seek + x264/AAC encode
                    |-- Atomic output rename (.part.mp4 -> .mp4)
                    |-- Representative thumbnail extraction
                            |
                            v
                  Automated QA Validator
                    |-- 7-point QA check (decodable, duration, audio, resolution)
                    |-- JSON report generation
```

## 2. Core Architectural Principles

1. **Local-First & Zero-Cost**: Runs fully offline with zero required API keys or subscriptions.
2. **Resumable Staged Pipeline**: Every stage is content-hash cached (`StageCache`). Re-runs skip completed stages.
3. **Immutability of Source Media**: Source video files are only ever read, never modified or overwritten.
4. **Strict Schema Validation**: Edit decisions are expressed as engine-independent Pydantic models. Raw commands are never executed.
5. **Atomic Renders**: Output writes to a `.part.mp4` temp file and atomically renames on completion.
