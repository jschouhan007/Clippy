# ClipCat AI — Repo Audit for Manual Panel Picker & Synced Narration

## 1. Stack & Folder Layout
- **Frontend**: Next.js 14 (App Router) + React 18 + TypeScript + Tailwind CSS in [`apps/web/`](file:///d:/All%20Projects/Vir/apps/web/package.json), served locally at `http://localhost:3000` (and wrapped optionally by Electron in [`apps/desktop/`](file:///d:/All%20Projects/Vir/apps/desktop/main.js)).
- **Backend**: FastAPI + Pydantic v2 + SQLAlchemy + FFmpeg (`static-ffmpeg` / `h264_amf` + `d3d11va` on AMD Radeon Graphics) in [`backend/src/viralcut/`](file:///d:/All%20Projects/Vir/backend/src/viralcut), served locally at `http://localhost:8000` (`/api/v1/...`).
- **Mobile Handoff**: Standalone Vercel PWA in [`SendToPhone/`](file:///d:/All%20Projects/Vir/SendToPhone) paired with [`SendToPhoneModal.tsx`](file:///d:/All%20Projects/Vir/apps/web/src/components/studio/SendToPhoneModal.tsx) and `/api/send-to-phone/*` Next.js routes.

## 2. How Chapter Link → Scrape → Panel Download Works Today
- [`backend/src/viralcut/studio3/fetcher.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/fetcher.py) validates URLs (SSRF guard, no CAPTCHA/anti-bot bypass), extracts image URLs via `MangakAdapter` or `GenericChapterAdapter` (BeautifulSoup/JSON hydration with headless Playwright lazy-scroll fallback), filters ad/logo/duplicate URLs, caches downloads in `cache/studio3_downloads/`, and saves raw pages into `raw/` + initial `PanelRecord` entries in `job.json`.
- [`backend/src/viralcut/studio3/panels.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/panels.py) stitches sliced vertical strips across page breaks, splits gutters, trims margins, computes face/visual focal points, and saves working images in `panels/`.

## 3. Existing Storage, OCR, LLM, TTS & Renderer
- **Storage**: [`backend/src/viralcut/studio3/storage.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/storage.py) persists per-job state atomically under `%LOCALAPPDATA%\ViralCut\studio3_jobs\{job_id}\`: `job.json`, `raw/`, `panels/`, `analysis.json`, `story.json`, `script.json`, `audio/`, `timeline.json`, and `output/`.
- **OCR**: [`run_rapidocr_on_image`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/analyzer.py) runs local `rapidocr-onnxruntime` (CPU or DirectML when enabled).
- **LLM**: Groq free tier (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`) + OpenRouter free multimodal fallback (`nvidia/nemotron-3.5-super-vl:free`).
- **TTS**: [`backend/src/viralcut/studio3/voice.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/voice.py) & [`backend/src/viralcut/narration/tts.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/narration/tts.py) wrap Fish Audio S3 Pro, HeyGen Voice Turbo, local Kokoro-82M ONNX, and Windows TTS, returning `word_timings` + `audio_duration`.
- **Render & Captions**: [`backend/src/viralcut/studio3/renderer.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/renderer.py) + [`captions_ass.py`](file:///d:/All%20Projects/Vir/backend/src/viralcut/studio3/captions_ass.py) compile ASS/SRT subtitles, motion filters, transitions, ducked music/SFX, and `-14 LUFS` H.264/AAC MP4 via AMD `h264_amf`.

## 4. Plan Adaptations / Deviations
1. **Route & Storage Reuse**: Instead of creating a duplicate top-level `/api/projects` tree (which already serves Video Studio 1/2), the Manual Panel Picker endpoints live under Studio 3's namespace (`/api/v1/studio3/jobs/{job_id}/panels`, `/ocr/run`, `/selection`, `/selection/narration`, `/selection/{panel_id}`, `/selection/tts`, `/selection/preview`, `/selection/render`) and store `selection.json` cleanly inside `Studio3JobDirs`.
2. **Cohesive Studio 3 Integration**: The Studio 3 workspace (`/studio-3/[jobId]`) gains a dedicated **`Panel Picker` view/tab** featuring the fixed `9:16` scrollable picker frame, `IntersectionObserver` active-panel tracker, keyboard shortcuts (`Enter`/`Space`, `↑`/`↓`, `Esc`), persistent bottom selection strip, full-context / selected-only JSON narration, exact per-panel audio-driven sync (`contain_blur`, `fit_width`, `cover`, `pan_down`), in-browser + `540×960` preview, and `1080×1920` MP4 render.
3. **100% Free Stack Preserved**: Local RapidOCR + Kokoro/Windows/Edge-compatible TTS + Groq/OpenRouter free tiers + FFmpeg; zero paid dependencies added.
