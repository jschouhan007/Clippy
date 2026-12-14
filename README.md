# Clippy

Local-first AI short-form video studio (FastAPI backend + Next.js 14 frontend + Electron desktop wrapper) with optional free-tier cloud AI providers and full offline fallbacks.

## Key Capabilities
- **Local Media Pipeline**: FFmpeg hardware-probed encode/decode, `faster-whisper` / CTranslate2 offline ASR, OpenCV face tracking + non-degrading local Smart Face Trainer, automated QA, and `StageCache` resumability.
- **Studio 1 & Studio 2**: High-retention highlight clipping + AI-narrated viral Reels (6 narrator voice profiles, rapid visual cuts, word-level ASS captions).
- **Optional Free Cloud Providers** (disabled when `VIRALCUT_LOCAL_ONLY=true`):
  - **Visual & Text Reasoning**: NVIDIA Nemotron 3.5 Super VL Free (`nvidia/nemotron-3.5-super-vl:free`) via OpenRouter, protected by strict project-level consent and a local non-face frame privacy gate.
  - **TTS Orchestrator**: Fish Audio S3 Pro Free (`s3-pro-free` / `fish-audio/s3-pro:free`) → HeyGen Voice Turbo Free (`heygen/heygen-voice-1-turbo:free`) → Kokoro ONNX int8 → Windows WinRT/SAPI5.
  - **Groq LPU** (optional): fast `whisper-large-v3-turbo` ASR and text reasoning when enabled.

## Configuration
Copy `.env.example` to `.env` (already gitignored) and configure keys backend-side only:
- `VIRALCUT_LOCAL_ONLY=true` forces 100% offline execution (disables every cloud AI, visual, and TTS call).
- `VIRALCUT_OPENROUTER_API_KEY=...` enables OpenRouter Nemotron + HeyGen/Fish free routes when `VIRALCUT_LOCAL_ONLY=false`.
- `VIRALCUT_CLOUD_VISUAL_ENABLED=false` keeps visual uploads disabled by default; even when `true`, each project requires explicit disclosure consent before any non-face frame leaves the machine.
- To rotate/revoke keys, update or clear values in `.env` and restart the backend; never place keys in `NEXT_PUBLIC_*` variables.

## Running Locally (Loopback-Only)
1. Windows one-click launch: run `start_clipcat.bat` (binds FastAPI on `127.0.0.1:8000` and Next.js on `127.0.0.1:3000`).
2. Or manually:
   - Backend: `cd backend && .venv\Scripts\python.exe -m uvicorn viralcut.api.app:app --host 127.0.0.1 --port 8000`
   - Frontend: `cd apps/web && pnpm run dev` (starts `next dev -H 127.0.0.1`)

## Verification Commands
- Backend tests (offline suite):
  ```powershell
  backend\.venv\Scripts\python.exe -m pytest -v --tb=short -m "not integration" backend\tests
  ```
- Frontend typecheck & production build:
  ```powershell
  pnpm --dir apps/web exec tsc --noEmit
  pnpm --dir apps/web run build
  ```
