# Clippy — Architecture & System Design

## 1. High-Level Flow

```text
Desktop (Electron) / Browser (Next.js 14 on 127.0.0.1)     CLI (viralcut)
        |                                                       |
        +---------------------------+---------------------------+
                                    v
             Backend API (FastAPI on 127.0.0.1, loopback-guarded)
                                    |
        +---------------------------+----------------------------------+
        |                           |                                  |
 Local Project Storage        Job Scheduler &                    AI Provider Adapters
 (SQLite, no SaaS auth)       StageCache (resumable)             |-- OpenRouter Text & Vision (Nemotron 3.5 VL free)
                                    |                            |-- Fish Audio S3 Pro Free / HeyGen Voice Turbo Free
                                    |                            |-- Groq Whisper/LLM (optional) + Ollama (local)
                                    v                            |-- Kokoro ONNX / Windows WinRT+SAPI5 / Rule Scorer
                          Media Analysis Pipeline
                            |-- FFprobe + Audio extraction (16kHz mono WAV)
                            |-- faster-whisper local ASR (+ optional Groq Whisper)
                            |-- VisualAnalysisStage (opt-in consent + local face privacy gate)
                            |-- Segmentation, Candidate generation & Ranking (Rule + optional LLM/Visual)
                                    |
                                    v
                          Editing, Studio 2 & Render Engine
                            |-- Validated EditPlan, FxScene & NarrationPlan (Pydantic v2)
                            |-- Local OpenCV face tracker & non-degrading local FaceAdapter
                            |-- FFmpeg accurate seek + probed HW/CPU encode + ASS/SRT captions
                            |-- Canonical stereo 48kHz PCM WAV TTS normalization + provenance
                            |-- Atomic .part.mp4 rename + Automated 7-point QA validation
```

## 2. Core Architectural Principles

1. **Local-First Reliability & Offline Kill Switch**: Runs completely offline when `VIRALCUT_LOCAL_ONLY=true`; cloud visual analysis stays disabled by default and requires explicit per-project consent plus local non-face filtering.
2. **Backend-Only Secrets & Loopback Binding**: API keys live strictly in ignored backend `.env` / environment variables, never in frontend bundles, SQLite, cache keys, or logs (`redact_secrets`). Default launchers bind explicitly to `127.0.0.1`, and FastAPI blocks non-loopback `Host`/`Origin`/`X-Forwarded-*` requests in desktop mode.
3. **Resumable Staged Pipeline**: Stages use content-addressed `StageCache` keys (`source_hash`, prompt/config versions, transcript hash, consent hash) so modified media cleanly invalidates stale analysis.
4. **Immutability of Source Media**: Source videos are read-only and never overwritten.
5. **Typed Provider Fail-Safe**: Cloud failures (`401`, `408`, `429`, `5xx`, malformed payloads) fail safely to local engines without blocking renders or claiming heuristic/diagnostic tones as neural speech.
