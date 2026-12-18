# Studio 3: Manhwa Story Studio — Phase 0 Architecture & Implementation Plan (`STUDIO_3_PLAN.md`)

Generated after inspecting the existing repository (`backend/src/viralcut`, `apps/web/src`, `SendToPhone/`) and verifying local `.venv` packages & hardware (`h264_amf` detected).

---

## 1. Current Repository Audit

### 1.1 How Existing Studios Are Structured
- **Backend (`backend/src/viralcut/`)**: FastAPI (`api/app.py`, mounted under `/api/v1` in `api/routes/__init__.py`) + SQLAlchemy SQLite database (`projects/db.py`, `%LOCALAPPDATA%\ViralCut\viralcut.db`) + SQLite/asyncio background worker loop (`workers/worker_loop.py`, `workers/scheduler.py`) + disk stage caching (`core/cache.py`).
  - **Studio 1** (Video Clipping): `ingest/` → `transcription/` → `intelligence/` → `vision/` → `editing/render.py` & `fx/` → API routes in `api/routes/{projects,clips,renders,effects,face_trainer,analytics,system}.py`.
  - **Studio 2** (AI Narrator Reels): Self-contained `viralcut/narration/` package (`schemas.py`, `scriptwriter.py`, `tts.py`, `renderer.py`, `providers/`) + `api/routes/studio2.py`. Produces a beat-based `NarrationPlan`, synthesizes per-beat WAV audio with word timings, renders multi-cut vertical MP4s via FFmpeg (`xfade`, SFX, music bed, progress bar, ASS subtitles), and tracks jobs in SQLite `RenderJob`.
- **Frontend (`apps/web/src/`)**: Next.js 14 App Router (`app/`), shared top nav in `components/layout/header.tsx` (`Studio 1`, `Studio 2`, `Face Trainer`, `Presets`, `Analytics`), centralized API client (`lib/api.ts`) & types (`types/index.ts`), and shared studio components (`ExportBundlePanel.tsx`, `SendToPhoneModal.tsx`, `TimelineBar.tsx`, `EffectsMotionStudio.tsx`, `ScrollControls.tsx`).
- **Publishing Note**: Direct social publishing / OAuth / Stripe routes were stripped in the offline refactor (`api/routes/__init__.py` has no `publishing` route). Sharing to mobile goes exclusively through the **SendToPhone** PWA.

### 1.2 Reusable Models, Voice Clients & Engines
| Capability | Existing Implementation to Reuse | Notes / Extension for Studio 3 |
|---|---|---|
| **Text LLM** | `LLMRouter`, `_OpenAICompatibleClient`, `_OllamaClient` (`intelligence/llm.py`) + `Settings` (`core/config.py`) | Supports Groq (`llama-3.3-70b-versatile`), OpenRouter (`nvidia/nemotron-3.5-super-vl:free`), Ollama, respecting `local_only` & `allow_paid_models=False`. Extract/reuse JSON completion helpers for story synthesis, hook generation, and per-line script regeneration. |
| **Vision LLM** | `OpenRouterNemotronVisionClient` (`intelligence/providers/openrouter_vision.py`) + `providers/health.py` | Reuse batching, retry/backoff, `ProviderError` state tracking, and Pydantic validation. Add dedicated `ManhwaVisionClient` prompt/schema (no real-person identity ban — comics need character names/speakers/actions/emotions), and query live `/models` before Phase 2 coding. |
| **Voice / TTS** | `synthesize_speech_with_timings()`, `NARRATOR_VOICES`, providers (`fish_audio`, `heygen_openrouter`, `kokoro_local`, `windows_local`) (`narration/tts.py`) | Already caches per-line WAVs, handles rate limits/chunking, and returns word timings. Wrap behind Studio 3's unified `synthesize(text, voice, speed, emotion, pitch)` interface + add pronunciation dictionary pre-processing & language-filtered voice lists. |
| **Word Timing** | `faster-whisper` (`transcription/whisper.py`) + Groq Whisper (`transcription/groq.py`) | Both `faster_whisper` and `httpx` are verified installed. Run word alignment when a TTS provider returns `timing_kind == "estimated"`. |
| **Subtitles & Video Render** | `editing/captions.py`, `fx/{transitions,color_grading,music_gen,overlays,audio_bus}.py`, `core/ffmpeg.py`, `core/resources.py` | Reuse `h264_amf` GPU encoding, `low_priority_worker_context`, CPU thread caps, `escape_ffmpeg_filter_path`, `Nirmala UI` Devanagari support, `XFADE_TRANSITION_MAP`, `BUILTIN_MUSIC_TRACKS`, `BUILTIN_SFX_NAMES`, and FFmpeg cancellation (`active_render_job` / `cancel_render_job_processes`). |

### 1.3 Verified Local Environment Check
- **FFmpeg HW Encoder**: `h264_amf` (AMD Radeon iGPU hardware-accelerated H.264 confirmed working).
- **Installed in `backend/.venv`**: `cv2`, `kokoro_onnx`, `faster_whisper`, `httpx`, `yt_dlp`.
- **Missing in `backend/.venv` (all zero-cost FOSS, to install when needed)**:
  - Phase 1: `pillow`, `beautifulsoup4`, `lxml`, `playwright` (+ Chromium), `pypdf` (for PDF fallback).
  - Phase 2: `rapidocr-onnxruntime` (lightweight ~15 MB CPU OCR ideal for 8 GB RAM / Ryzen 3 5300U).

### 1.4 How `SendToPhone` PWA Transfer Works
1. **Localhost Proxy (`apps/web/src/app/api/send-to-phone/*`)**: Reads `SEND_TO_PHONE_PWA_URL` and `SEND_TO_PHONE_SECRET` from root `.env` / `apps/web/.env.local` via `sendToPhoneServer.ts`.
2. **Pre-upload Storage Check**: Probes `/api/storage` on Vercel (900 MB guard on 1 GB Blob limit); offers 1-click cleanup of oldest clips if near limit.
3. **Direct Zero-Transcoding Upload (`SendToPhoneModal.tsx`)**: Computes MP4 `SHA-256` in browser, fetches a short-lived upload token via `/api/send-to-phone/upload-token`, and uploads the untouched MP4 directly to Vercel Blob (`multipart: true` over 100 MB).
4. **Manifest Registration**: Calls `/api/send-to-phone/register` → `SendToPhone/src/app/api/clips/register/route.ts` → writes `manifests/<id>.json` (`ClipManifest`). Daily Vercel cron (`/api/cron/cleanup` at `0 3 * * *` UTC) deletes clips & manifests older than `CLIP_TTL_DAYS` (7 days).
5. **Android PWA (`PhoneClipClient.tsx`)**: Passcode-unlocked (`HttpOnly` cookie), downloads untouched MP4 on demand, verifies `SHA-256`, and shares natively via `navigator.share({ files })` (with caption copy & manual delete).

---

## 2. What Will Be Reused vs. Built New

### 2.1 Reused (Unchanged or Minimal Backward-Compatible Extensions)
- `viralcut/core/{config,cache,ffmpeg,hashing,logging,paths,resources}.py`
- `viralcut/providers/{errors,health}.py`
- `viralcut/intelligence/llm.py` (`LLMRouter` / OpenRouter & Groq HTTP patterns)
- `viralcut/narration/tts.py` & `viralcut/narration/providers/*`
- `viralcut/transcription/{whisper,groq}.py`
- `viralcut/editing/{captions,quality_profiles}.py` & `viralcut/fx/{transitions,color_grading,music_gen,overlays,audio_bus}.py`
- `apps/web/src/components/studio/SendToPhoneModal.tsx` (generalize `target` to accept any MP4 stream URL + optional `sourceStudio`, `coverUrl`, `postPack`)
- `SendToPhone/` (`ClipManifest` optional metadata fields, keeping 7-day cron & zero-transcoding flow)

### 2.2 New Backend Module: `backend/src/viralcut/studio3/`
Isolated package so Studio 1 & Studio 2 stay untouched:
- `models_config.py` — centralized task-routing model config (`ocr`, `panel_vision`, `story_script`, `tts`, `word_timing`) + provider `.env`/settings lookup (no hardcoded keys).
- `schemas.py` — Pydantic schemas matching section 2 pipeline artifacts: `Studio3Job`, `PanelRecord`, `PanelAnalysis`, `StorySummary`, `SeriesBible`, `ScriptBeat`, `NarrationScript`, `TimelineEdit`, `Studio3PresetPack`, `PostPack`, `PerformanceEntry`.
- `storage.py` — file-backed resumable stage artifacts under `%LOCALAPPDATA%\ViralCut\studio3_jobs\<job_id>/` (`job.json`, `raw/`, `panels/`, `analysis.json`, `story.json`, `script.json`, `audio/`, `timeline.json`, `output/`) + per-title `series_bible.json` + cancellation flags & background runner.
- `fetcher.py` — HTTP/HTTPS validator, rate-limited cache, generic HTML extractor + site-adapter registry + Playwright JS/lazy-load adapter, explicit anti-bot/CAPTCHA/paywall block detector (stops cleanly, never bypasses), plus manual upload handler (images, folder, ZIP, PDF).
- `panels.py` — memory-bounded vertical strip stitcher + gutter detector (white/black/gradient backgrounds), tall-panel splitter/pan-tagger, YuNet/OpenCV face + speech-bubble/SFX box detector, smart 9:16 crop/blur-pad framing, optional OpenCV inpainting/upscaling, and manual panel edit ops (crop, split, merge, reorder, delete, hero flag).
- `analyzer.py` — RapidOCR text extraction + `ManhwaVisionClient` (OpenRouter Nemotron / Groq vision with live model lookup, prompt-injection hardening, strict JSON validation, retry-once, low-confidence flagging) + `story.json` & series bible synthesis.
- `scriptwriter.py` — 7 presets (`recap_narrator`, `pov`, `villain`, `hype`, `emotional`, `comedy`, `mystery`), 3–5 hook generator, EN/HI/Hinglish length-budgeted script linked to `panel_id`s, single-line regeneration, loop ending, series recap helper, long-chapter splitter.
- `voice.py` — unified `synthesize(text, voice, speed, emotion, pitch)` wrapper around `narration.tts` + pronunciation dictionary + Whisper word-alignment fallback + per-line cache.
- `renderer.py` — `timeline.json` compiler & FFmpeg/ASS renderer targeting 1080×1920 (and 1:1 / 16:9), `h264_amf`, -14 LUFS audio normalization (`loudnorm`), Ken Burns/pan/punch-zoom/shake/2.5D-lite motion, transitions, VFX overlays, auto-ducked BGM + emotion-triggered SFX, JSON preset packs (`preset_packs/*.json`), low-res fast preview renderer, A/B hook export, cover maker, `post.txt`, retention checker.
- `api/routes/studio3.py` — mounted onto `api_router` (`/api/v1/studio3/*`) for project/job CRUD, chapter fetch & manual upload, panel edit/reorder, analyze, script/hook editing, TTS audition & line synthesis, preview/final render, cancel/resume, preset packs, series bibles, and performance log.

### 2.3 New Frontend Routes & Components (`apps/web/src/`)
- `app/studio-3/page.tsx` — Studio 3 hub (URL/upload quick start, Auto vs Studio mode, Batch queue, Series selector, saved Studio 3 projects & performance analytics).
- `app/studio-3/[jobId]/page.tsx` — Studio 3 editor matching spec §9:
  - Top bar: URL/upload bar, preset pack, length, Auto/Studio toggle, Generate/Render/Cancel.
  - Left tray: draggable/reorderable panel thumbnails, low-confidence badges, crop/split/merge/hero controls.
  - Center: 9:16 preview player with TikTok/Reels/Shorts safe-zone overlay + low-res timeline preview.
  - Right tabs: Story & Series Bible, Script & Hooks (per-line regen), Voice & Pronunciation, Captions & Effects + Cover / Post Pack / Retention Check.
  - Bottom: multi-track timeline (`panels`, `voice`, `captions`, `music`, `SFX`) + Export / Send to Phone.
- `components/layout/header.tsx` — add `Studio 3` nav tab (`BookOpen` / `Layers` icon).
- `lib/api.ts`, `types/index.ts` — typed Studio 3 endpoints and models.
- `SendToPhone` (`SendToPhone/src/lib/types.ts`, `api/clips/register/route.ts`, `components/PhoneClipClient.tsx`) — add optional `sourceStudio`, `coverUrl`, `postPack` and render a **Studio 3** badge, cover preview, copy-post-pack, and Android share.

---

## 3. Files to Touch & Create

| Scope | Files |
|---|---|
| **New Backend** | `backend/src/viralcut/studio3/{__init__,models_config,schemas,storage,fetcher,panels,analyzer,scriptwriter,voice,renderer}.py`, `backend/src/viralcut/studio3/preset_packs/*.json`, `backend/src/viralcut/api/routes/studio3.py` |
| **Touched Backend (Minimal)** | `backend/src/viralcut/api/routes/__init__.py` (include `studio3_router`), `backend/pyproject.toml` (optional `[studio3]` / dependency additions), `.env.example` (optional Studio 3 model override docs) |
| **New Frontend** | `apps/web/src/app/studio-3/page.tsx`, `apps/web/src/app/studio-3/[jobId]/page.tsx`, `apps/web/src/components/studio3/*` |
| **Touched Frontend (Minimal)** | `apps/web/src/components/layout/header.tsx`, `apps/web/src/lib/api.ts`, `apps/web/src/types/index.ts`, `apps/web/src/components/studio/SendToPhoneModal.tsx`, `apps/web/src/app/api/send-to-phone/register/route.ts` |
| **Touched PWA (`SendToPhone/`)** | `SendToPhone/src/lib/types.ts`, `SendToPhone/src/app/api/clips/register/route.ts`, `SendToPhone/src/components/PhoneClipClient.tsx` (+ upload cover asset in `SendToPhoneModal.tsx`) |
| **Tests** | `backend/tests/test_studio3_*.py` (per-phase unit & integration tests) |

---

## 4. Phased Delivery Roadmap (Matching Spec §14)

- **Phase 0 (Current)**: Repo audit + `STUDIO_3_PLAN.md` + approval wait.
- **Phase 1**: Studio 3 nav & page, job workspace (`studio3_jobs/`), static + Playwright chapter fetcher + generic/adapter structure + manual drag/drop/ZIP/PDF upload, panel tray display in reading order. Verify against unprotected chapter pages, `mangak.io` test URL, blocked-page behavior, and existing Studio 1 & 2 regression checks.
- **Phase 2**: Strip stitching + gutter panel slicing, RapidOCR + Nemotron/Groq vision (`analysis.json`, `story.json`, `series_bible.json`), manual panel edit controls (crop, split, merge, reorder, delete, hero), UI story viewer/editor with low-confidence flags.
- **Phase 3**: 7 script presets, 3–5 hook generator, EN/HI/Hinglish script generation grounded in panels + single-line regen, unified TTS voice studio + pronunciation dictionary + Whisper word timings + audio playback.
- **Phase 4**: `timeline.json` edit compiler, multi-track timeline preview (low-res), ASS dynamic captions with safe-zones, Ken Burns/pan/zoom/shake motion, FFmpeg `h264_amf` 9:16 render (`-14 LUFS`, `+faststart`, cancel/resume), cover + `post.txt`.
- **Phase 5**: Wire Studio 3 MP4 + cover + post pack into `SendToPhoneModal.tsx` and `SendToPhone` PWA ("Studio 3" label, cover preview, copy caption/post text, share to Instagram).
- **Phase 6**: Preset packs JSON system (`Action Hype`, `Dark Revenge`, `Emotional`, `Clean Recap`, `Comedy`), VFX overlays (speed lines, impact frames, glow, vignette, B&W-to-color), mood-matched auto-ducked music, emotion-triggered SFX, beat sync.
- **Phase 7**: Section 10 extras — Hook A/B renderer, Series mode, Long chapter splitter, Batch queue, Loop ending, Cover maker, Post pack generator, Retention advisor, End card, 1:1 & 16:9 aspect ratios, Performance log.

---

## 5. Risks & Mitigations
1. **Anti-bot / Cloudflare / DRM on chapter sites (including `mangak.io` if protected)**: Never bypass CAPTCHAs/DRM/Cloudflare. Return clear blocked status + one-click switch to manual folder/ZIP/PDF/image drop.
2. **Free-tier Vision rate limits & deprecated model IDs**: Query OpenRouter & Groq `/models` endpoints at Phase 2 start; batch panels concisely, resize longest edge `<= 1024px`, cache `analysis.json`, and back off on HTTP 429.
3. **8 GB RAM / Ryzen 3 5300U CPU & memory ceilings**: Stream/tile strip stitching so single images never exceed safe memory bounds; use `h264_amf` + `low_priority_worker_context` + two-stage FFmpeg clip assembly for long multi-panel timelines; keep optional upscaling/inpainting off by default.
4. **Prompt injection from scraped pages / panel text**: Wrap extracted web & OCR text strictly as quoted untrusted JSON data, validate all LLM outputs with Pydantic, retry once, and flag low-confidence items instead of executing text instructions.
5. **Cross-repo `SendToPhone` sync**: `SendToPhone/` deploys from its own GitHub repo (`SendToPhone-ClipCat`); Phase 5 PWA changes must be committed/pushed there and redeployed on Vercel for end-to-end phone testing.

---

## 6. Open Questions (Please Confirm Before Phase 1)
1. **Hinglish handling**: Studio 1 & 2 strictly limit languages to `en` and Devanagari `hi` (`core/languages.py`). For Studio 3's **Hinglish** option, should captions render in Romanized Hindi+English (e.g., `"Yeh twist bilkul crazy tha"`) while TTS uses the best matching English/Hindi voice?
2. **Optional heavy processing defaults (8 GB RAM PC)**: Should local AI panel upscaling and speech-bubble text removal (inpainting) default to **OFF** (available as opt-in toggles) so Studio 3 stays fast and freeze-free on your Ryzen 3 5300U?
3. **RapidOCR default**: Both `RapidOCR` (`rapidocr-onnxruntime`, lightweight ~15 MB CPU ONNX) and `PaddleOCR` (much heavier) are free & local. Are you good with **RapidOCR** as our primary local OCR engine?
4. **Site protection fallback**: If `mangak.io` or another site uses Cloudflare JS challenges or login gates, are you happy with showing a clear "Site protected — drop images / ZIP / PDF instead" flow rather than attempting any anti-bot bypass?
