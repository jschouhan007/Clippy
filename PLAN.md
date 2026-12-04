# ViralCut AI — Technical Analysis & Implementation Plan

> Source of truth for the orchestrator. Derived from `ViralCut_AI_Product_Blueprint.md`.
> **Scope of this document: analysis + planning only. No implementation code included.**

---

## 1. What the product is

**ViralCut AI** is a **local-first, AI-assisted autonomous short-form video editing desktop application**.

It ingests a long source video (30–60+ min: podcasts, interviews, talking-heads, lectures, etc.) and, with minimal manual intervention, produces several polished **vertical (9:16, 1080×1920), sub-60-second** clips that are ready to publish.

It behaves like an autonomous editor: it transcribes, understands structure, discovers and ranks self-contained "viral-potential" moments, decides an edit treatment per moment (framing, captions, pacing, effects, audio), builds a **structured edit plan**, renders locally with FFmpeg, runs automated QA, and lets the user optionally review/correct/re-render.

**Hard product constraints:**
- **No required** subscription, paid editor, paid model, or cloud-render service.
- Optional free-tier LLM API keys may improve selection quality, but the **full pipeline must work fully offline** (local transcription + deterministic/rule-based selection + local render).
- "Viral potential" is a **ranking heuristic only** — never a promise of views.

---

## 2. Current project state

Greenfield. The workspace root `d:/All Projects/Vir` contains **only**:

```
d:/All Projects/Vir
└── ViralCut_AI_Product_Blueprint.md
```

No source code, no manifests, no VCS metadata, no directories. Everything below must be created from scratch.

---

## 3. Target platform & tech stack

### 3.1 Target platform
- **Primary: Windows 11 desktop & local web studio** (implemented via **Electron 33** desktop shell + Next.js App Router web app + FastAPI Python backend).
- Cross-platform-capable by design (Electron + Next.js + Python + FFmpeg are portable), with Windows 11 NSIS/portable packaging configured in `apps/desktop`.

### 3.2 Chosen stack (implemented)

| Layer | Technology | Responsibility |
|---|---|---|
| Desktop shell | **Electron 33 (`apps/desktop`)** | Windows packaging, native tray/window, backend + Next.js process supervision |
| Frontend | **Next.js (App Router) + React + TypeScript** | Import, progress, preview/review, studio editor, auth/admin/billing/publish UI |
| Styling | **Tailwind CSS** | UI styling |
| Local backend | **Python 3.11 + FastAPI (`viralcut`)** | Analysis, orchestration, project/render/auth/billing/publishing APIs |
| Schema validation | **Pydantic v2** | Validate every AI-generated `EditPlan`, `FxScene`, & `ClipTimelinePlan` |
| Database | **SQLite (SQLAlchemy 2.0)** | Projects, transcripts, candidates, jobs, users, sessions, subscriptions, analytics |
| Media engine | **FFmpeg / ffprobe** | Metadata, decode, filters, encode, audio, rendering |
| Speech recognition | **faster-whisper** (+ optional Groq Whisper) | Local transcription + word timestamps |
| Alignment/diarization | **pyannote / energy diarization** (optional) | Speaker segmentation & timing |
| Scene detection | **PySceneDetect** | Shot/scene boundaries |
| Face/framing | **OpenCV (optional) + Multi-Target Tracker** | Face detection, tracking, crop placement, safe fallbacks |
| LLM abstraction | **Provider adapters + Heuristic fallback** | OpenRouter (Nemotron), Groq, OpenAI-compatible, Ollama, deterministic offline fallback |
| Timeline interchange | **OpenTimelineIO** (optional) | NLE handoff |

### 3.3 Implementation scope notes
1. **Python 3.11** is the backend baseline (`backend/.venv`).
2. Desktop packaging uses **Electron 33** supervising the FastAPI backend (`uvicorn`) and Next.js server over dynamically allocated loopback ports (superseding the early Tauri note in the initial blueprint).
3. **MediaPipe / OpenCV vision extras are optional** so core CLI/API & FX compilation still run cleanly without them when absent.
4. **Package managers**: **npm** (`apps/web`, `apps/desktop`), **venv + pip** (`backend/.venv`).
5. **Auth, Billing & Social Publishing**: Local DB-backed email/password + optional Google OAuth2 (PKCE), promo codes / optional Stripe Checkout webhook, and direct YouTube Shorts / TikTok / Instagram Reels publishing + offline `.zip` export bundles are all implemented while preserving 100% offline local-only pipeline capability.
6. LLM = **judgement only**; it never emits raw shell commands.

---

## 4. High-level architecture

```text
Desktop / Web UI (Electron 33 + Next.js / React + TypeScript)
                 |
                 v
          Local API (FastAPI)
                 |
       Project / Job Orchestrator
                 |
    +------------+-------------+
    |            |             |
    v            v             v
Transcription  Video Vision  LLM Router
    |            |             |
    +------------+-------------+
                 |
                 v
        Candidate + Edit Director
                 |
                 v
          Validated Edit Plan (Pydantic)
                 |
                 v
       FFmpeg Rendering Engine
                 |
                 v
        Automated QA Validator
                 |
                 v
  MP4 + SRT/ASS + Thumbnail + JSON
                 |
                 v
        Review UI / Export Gallery
```

### 4.1 Backend module layout (per blueprint)
```
backend/
  app/
    api/            projects.py, jobs.py, clips.py, settings.py
    core/           config.py, logging.py, schemas.py, exceptions.py
    ingest/         probe.py, audio_extract.py, proxy.py, frame_sampling.py
    transcription/  transcribe.py, align.py, diarize.py, vad.py
    vision/         scene_detection.py, face_detection.py, tracking.py, layout_detection.py
    intelligence/   topic_segments.py, candidate_generation.py, candidate_scoring.py,
                    diversity_filter.py, llm_router.py, edit_director.py, prompt_templates/
    editing/        edit_plan.py, crop_engine.py, captions.py, effects.py,
                    audio_mix.py, ffmpeg_graph.py, render.py
    quality/        validate_duration.py, validate_audio.py, validate_captions.py, validate_video.py
    projects/       database.py, cache.py, storage.py
    workers/        queue.py, job_runner.py
  tests/
```

### 4.2 Frontend layout (per blueprint)
```
frontend/
  src/
    components/
    pages/
    features/   import/ analysis/ candidates/ editor/ exports/ settings/
    services/
    stores/
    types/
```

### 4.3 Data model (SQLite entities)
`Project`, `TranscriptSegment`, `Scene`, `Speaker`, `CandidateClip`, `EditPlan` (versioned JSON), `RenderJob`, `StylePack` (versioned), `UserPreference`.

### 4.4 Cross-cutting architectural principles
- **Resumable staged pipeline** with content-hash caching → a failed render must never force re-transcription.
- **Edit plan is engine-independent** → FFmpeg is the first renderer; OTIO/NLE is a later export target.
- **Never overwrite source media**; predictable local project folder structure.
- **Hybrid scoring** = deterministic signals + LLM judgement + local fallback + deterministic final fallback.
- **Local-only mode is a first-class path**, not an afterthought.

---

## 5. Core features / modules

1. **Media ingestion & project management** — import/drag-drop, ffprobe metadata, VFR/rotation handling, audio extraction, proxies/sampled frames, hashing + stage cache, resumable job queue, source immutability.
2. **Transcription & speech analysis** — local ASR (faster-whisper), sentence+word timestamps, language detection (EN/HI/Hinglish), VAD, optional diarization, confidence, transcript correction.
3. **Visual analysis** — scene/shot detection, frame sampling, face detect/track, layout classification, subject location, smoothed crop motion, safe centre-crop fallback, optional active-speaker estimation.
4. **Candidate moment discovery** — segment generation (topic/sentence/scene/speaker/audio cues) → LLM-assessed ranges using **segment IDs, never raw timestamps** → stored candidate metadata (hook, arc, payoff, rationale, scores, warnings).
5. **Ranking & diversity** — weighted hybrid scorer (starting weights per blueprint), penalties, overlap suppression, near-duplicate detection.
6. **AI Editing Director** — structured, schema-validated edit plan (in/out points, crop keyframes, captions, zoom, transitions, overlays, SFX, music, loudness/ducking, colour, ending, export). Repair-once → deterministic fallback; never breaks the batch.
7. **Style & trend system** — versioned **Style Pack Library** (8 initial packs: Podcast Punchy, Clean Educational, Cinematic, Motivational, Comedy/Meme, Gaming, Documentary/Explainer, Minimal Premium); future Reference Style Mode.
8. **Editing & effects library** — parameterised operations: cuts/jump cuts/silence trim, punch-ins, smooth crop, freeze, speed, PiP, split-screen, callouts/lower-thirds, transitions, beat-aligned cuts; audio: loudness, ducking, compression/limiting, optional NR/music/SFX.
9. **Subtitle & typography engine** — 8 caption templates, word timestamps, sentence-aware line breaks, word emphasis, speaker colours, font/outline/background/position controls, safe areas, face-aware placement, SRT/ASS export, optional bilingual.
10. **Smart vertical reframing** — 9:16 first (1:1, 4:5 secondary); single/two/group/screen-share/gaming strategies; low-confidence flagging.
11. **Metadata, thumbnails & exports** — MP4, SRT/ASS, thumbnail, title, description, hashtags, source timestamps, edit-plan JSON, optional OTIO.
12. **Review & feedback** — gallery, preview player, score/rationale, caption editor, style/reframe selectors, start/end adjust, re-render, accept/reject; local preference profiles.

---

## 6. Dependencies & external services / keys

### 6.1 Runtime / build dependencies
- **FFmpeg + ffprobe** (bundled or system; mind licensing depending on build config).
- **Python 3.11** + packages: `fastapi`, `uvicorn`, `pydantic`, `faster-whisper`, `ctranslate2`, `PySceneDetect`, `opencv-python`, `numpy`, `scipy` (audio), `openai` (compatible client), `opentimelineio` (optional).
- **Node.js + pnpm**, **React/TypeScript/Tailwind** toolchain.
- **Rust toolchain + Tauri CLI** (Phase 2+).
- **Whisper model weights** (downloaded on first run; ~quantised variants for CPU).
- **Fonts** (licensed) and **music/SFX assets** (user-provided, public-domain, or correctly licensed).

### 6.2 Optional external services / API keys (all optional — local fallback exists)
| Service | Key/Token | Purpose | Required? |
|---|---|---|---|
| Gemini (free tier) or any OpenAI-compatible endpoint | API key | Better candidate selection, edit direction, metadata | Optional |
| Local **Ollama** | none (local) | No-API LLM fallback | Optional |
| Hugging Face | HF token | pyannote diarization model access (Phase 4) | Optional |
| Deterministic rule-based scorer | none | Final offline fallback | Built-in |

### 6.3 Keys the user must provide (only if opting into hosted LLM)
- **One** of: Gemini free-tier key, OpenAI-compatible endpoint key(s) + base URL, or nothing (use Ollama/local fallback).
- Stored in the **OS credential store**; never hardcoded or committed.
- UI must **disclose exactly what text is sent** to remote providers.

---

## 7. Phased implementation roadmap

> Phase 1 is the **minimal working vertical slice (MVP)** that can be built and run quickly end-to-end.
> Phase 0 is a short decision/preparation gate.

### Phase 0 — Feasibility & foundation
**Outcome:** informed build-vs-reuse decision + reproducible test harness + repo skeleton.
**Work units (delegatable):**
- **W0.1** Benchmark existing tools (AutoClip, Chopify, ClipForge, OpenShorts) on representative videos → benchmark table (quality, setup, language, Windows, hardware, licence).
- **W0.2** Write Technical Decision Record (reuse / fork / build independently) + licence review of all dependencies/models/fonts/assets.
- **W0.3** Build the **golden test set**: small curated videos (EN, HI, Hinglish, 4K, VFR, rotated, no-audio, multi-speaker) with manually marked good clips + expected durations.
- **W0.4** Scaffold monorepo structure (`frontend/`, `backend/`, `docs/`, `plans/`), Python venv/uv + dependency manifest, frontend toolchain, FFmpeg resolution strategy, CI lint/test baseline.

### Phase 1 — MVP vertical slice (CLI end-to-end) ⭐
**Outcome:** `viralcut input.mp4` → ≥3 distinct, correct, captioned vertical clips + JSON report.
**Acceptance test (from blueprint):** 30-min source → ≥3 distinct clips <60s, correct source timestamps, readable subtitles, intact audio, no incomplete ending.
**Work units (delegatable):**
- **W1.1** Core config/logging/schemas; SQLite DB + project storage; content hashing + stage cache; resumable job queue.
- **W1.2** Ingest: `ffprobe` metadata, audio extraction to analysis format, VFR/rotation handling.
- **W1.3** Transcription: faster-whisper word timestamps + VAD; EN/HI/Hinglish; persist `TranscriptSegment`.
- **W1.4** Topic/sentence segmentation from transcript (+ basic audio cues).
- **W1.5** Candidate generation + snap-to-word-boundary; rule-based scorer (deterministic signals) as baseline.
- **W1.6** LLM router (provider-neutral) + candidate scoring prompt; deterministic fallback; response caching.
- **W1.7** Diversity/overlap filter → final N candidates.
- **W1.8** Minimal edit plan (in/out, 9:16 crop, burned-in word captions) via Pydantic; deterministic fallback on invalid JSON.
- **W1.9** FFmpeg render graph: trim + scale/crop + caption burn-in + AAC/H.264 1080×1920 export.
- **W1.10** QA validator (duration, decodability, audio present, dimensions, final-sentence integrity) + JSON report/logs.
- **W1.11** CLI entry point wiring the full pipeline + tests against the golden set.

### Phase 2 — Desktop application
**Outcome:** Tauri + React app wrapping the pipeline with progress, queue, gallery, export.
**Work units (delegatable):**
- **W2.1** FastAPI service surface (projects/jobs/clips/settings) + Tauri sidecar bootstrapping.
- **W2.2** React + Tailwind UI shell: routing, layout, state stores, typed API client.
- **W2.3** Import feature (drag-and-drop + file picker) + settings form (clip count, duration, ratio, language, style).
- **W2.4** Progress display + resumable job queue UI (live stage/progress, retry).
- **W2.5** Preview gallery + export folder integration; accept/reject basics.
- **W2.6** API key settings UI + local-only mode toggle + remote-transmission disclosure.

### Phase 3 — Editing Director & visual quality
**Work units (delegatable):**
- **W3.1** Versioned edit-plan schema + validator + repair-once/fallback hardening.
- **W3.2** Style Pack Library (8 packs) + auto pack selection rules.
- **W3.3** Vision: PySceneDetect scene detection, OpenCV face detect/track, layout classification.
- **W3.4** Face-aware reframing + smoothed crop keyframes + safe-crop fallback.
- **W3.5** Word-level animated captions + typography engine (templates, safe areas, SRT/ASS export).
- **W3.6** Effects/zoom/transition parameterised operators + audio normalisation/ducking/limiting.
- **W3.7** Render validation + automatic retry; QA gate expansion.

### Phase 4 — Professional features
**Work units (delegatable):**
- **W4.1** Two-person / multi-person layout engine.
- **W4.2** Screen-share & gaming layouts (PiP, gameplay-preserving framing).
- **W4.3** Reference Style Mode (analyse a reference short's abstract style → new style pack).
- **W4.4** Thumbnail selection + social metadata generation (title/description/hashtags).
- **W4.5** User preference profiles + feedback-driven scoring adjustments.
- **W4.6** OpenTimelineIO export + tested NLE handoff; optional diarization (pyannote/HF token).

### Phase 5 — Packaging & distribution
**Work units (delegatable):**
- **W5.1** Windows installer (Tauri bundling) + dependency/model manager + first-run setup.
- **W5.2** Diagnostics page + crash logs with private media paths redacted by default.
- **W5.3** Licence notices + third-party acknowledgements; FFmpeg build compliance materials.
- **W5.4** Stable release process (auto-update only after this exists).

---

## 8. Key risks / decisions carried from the blueprint
- **Trending ≠ more effects.** Include restrained/cinematic styles; the director must know when to leave footage alone.
- **No viral guarantee.** Optimise hooks/clarity/pacing/emotion; actual reach is out of scope.
- **Free APIs change.** Treat hosted LLMs as optional accelerators; never design around one provider.
- **Free ≠ zero cost.** Local processing consumes storage/RAM/CPU/GPU/electricity; downloads are large — be transparent.
- **Licensing.** Review every library, model, font, music, SFX, and FFmpeg build; provide notices when distributing.
- **No social platform automation in MVP.**

## 9. Success metrics (measured on the reviewed golden set)
Clips usable without in/out changes · correct readable captions · acceptable framing · no missing setup/cut-off payoff · avg manual corrections per clip · render failure rate · time-to-process per source minute · duplicate/overlap rate. **Primary long-term objective: fewer corrections per clip.**
