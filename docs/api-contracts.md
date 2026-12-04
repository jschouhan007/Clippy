# ClipCat AI — API Contracts & Endpoints Specification

> Single source of truth for the REST API (`/api/v1`).
> Note: Protected project/clip/render/analytics/publishing routes require an authenticated session cookie (`clipcat_session`) or `Authorization: Bearer <token>`; Admin routes require `is_admin=True`.

## Base URL
`http://127.0.0.1:8000/api/v1` (or `NEXT_PUBLIC_API_BASE_URL` in `apps/web`)

## Endpoints

### System & Health
* `GET /health` — Service liveness check (`status`, `service`, `version`)
* `GET /diagnostics` — FFmpeg/ffprobe availability, hardware encoders, directory paths
* `GET /providers/status` — Active LLM/Whisper provider tier, `local_only` flag, Whisper configuration
* `GET /platforms` — Supported export aspect ratios/resolutions (`youtube_shorts`, `tiktok`, `instagram_reels`, etc.)
* `GET /translation/status` — Offline/LLM subtitle translation readiness
* `GET /audio/library` — Built-in offline SFX & procedural background music catalog
* `GET /audio/library/{track_id}` — Stream/download a built-in music or SFX WAV asset
* `GET /presets`, `GET /presets/{preset_id}`, `POST /presets`, `DELETE /presets/{preset_id}` — Custom caption & style preset CRUD

### Public & Landing Showcase
* `GET /public/landing` — Landing page plans & published showcase clips
* `GET /public/showcase/{clip_id}/video` — Stream published showcase clip MP4
* `GET /public/showcase/{clip_id}/thumbnail` — Stream published showcase clip thumbnail

### Authentication (`/auth`)
* `POST /auth/register` — Create user account and issue HttpOnly session cookie (rate-limited)
* `POST /auth/login` — Email/password authentication and session issuance (rate-limited)
* `POST /auth/logout` — Revoke server session (cookie or `Bearer` token) and clear cookie
* `POST /auth/change-password` — Verify current password, update scrypt hash, and rotate sessions
* `GET /auth/me` — Current authenticated user profile, entitlement summary, and Google OAuth status
* `GET /auth/google/start`, `GET /auth/google/callback` — Google OAuth 2.0 Authorization Code + PKCE flow

### Billing & Subscriptions (`/billing`)
* `GET /billing/plans` — List active subscription plans
* `GET /billing/my-subscription` — Current user entitlement state and Stripe/manual mode
* `POST /billing/checkout` — Start Stripe Checkout session or create pending manual approval request
* `POST /billing/redeem-code` — Redeem a single-use/bounded promo activation code
* `POST /billing/webhook/stripe` — HMAC-SHA256 verified, idempotent Stripe Checkout webhook

### Admin (`/admin`)
* `GET /admin/overview` — Platform stats (users, projects, renders, active subs)
* `GET /admin/users`, `PATCH /admin/users/{user_id}`, `POST /admin/users/{user_id}/subscription` — User management & manual plan grants
* `GET /admin/admin-accounts`, `POST /admin/admin-accounts`, `DELETE /admin/admin-accounts/{email}` — Google admin allowlist management
* `GET /admin/plans`, `PUT /admin/plans/{plan_id}` — Manage subscription tiers
* `GET /admin/promo-codes`, `POST /admin/promo-codes`, `DELETE /admin/promo-codes/{code_id}` — Manage activation codes
* `GET /admin/site-settings`, `PUT /admin/site-settings` — Configure signup toggle & payment instructions
* `GET /admin/renders` — Inspect recent render jobs across users
* `GET /admin/showcase`, `POST /admin/showcase/from-render`, `POST /admin/showcase/upload`, `PUT /admin/showcase/{clip_id}`, `DELETE /admin/showcase/{clip_id}` — Curate landing showcase clips

### Projects (`/projects`)
* `GET /projects`, `POST /projects` — List or create video projects
* `POST /projects/from-url`, `POST /projects/batch-url` — Download remote URLs via yt-dlp on bounded executor
* `GET /projects/{project_id}`, `DELETE /projects/{project_id}` — Fetch or delete project + artifacts
* `POST /projects/{project_id}/assets` — Atomic upload (temp write + fsync + probe + size limit)
* `POST /projects/{project_id}/probe` — Probe media metadata (resolution, FPS, codec, rotation, audio, HDR)
* `POST /projects/{project_id}/proxy`, `GET /projects/{project_id}/proxy` — Generate/stream 720p web proxy
* `GET /projects/{project_id}/scenes` — Detected scene boundaries
* `GET /projects/{project_id}/branding`, `PUT /projects/{project_id}/branding`, `POST /projects/{project_id}/branding/logo`, `GET /projects/{project_id}/branding/logo`, `POST /projects/{project_id}/branding/music` — Project watermark & background music settings

### Clips, Transcripts & Vision (`/projects`)
* `GET /projects/{project_id}/clips` — List discovered candidate clips (scores, rationale, retention)
* `POST /projects/{project_id}/clips/suggest` — Execute ASR transcription, candidate segmentation, and hybrid scoring
* `POST /projects/{project_id}/clips/custom` — Create custom clip from user-selected time range
* `POST /projects/{project_id}/clips/{clip_id}/metadata` — Generate social titles, hook overlay, description, hashtags
* `GET /projects/{project_id}/clips/{clip_id}/thumbnail` — Stream/generate representative JPEG frame
* `GET /projects/{project_id}/transcript`, `PUT /projects/{project_id}/transcript` — Fetch or edit transcript segments (auto-resets stale downstream stages)
* `POST /projects/{project_id}/diarize` — Run speaker diarization
* `GET /projects/{project_id}/clips/{clip_id}/crop-preview`, `GET /projects/{project_id}/clips/{clip_id}/crop-debug-video`, `PUT /projects/{project_id}/clips/{clip_id}/crop-override` — Inspect & override vertical 9:16 subject framing
* `POST /projects/{project_id}/clips/{clip_id}/translate` — Translate clip subtitles (offline Argos / optional LLM)
* `POST /projects/{project_id}/clips/{clip_id}/winner` — Promote winning A/B variant

### Effects & Motion Studio
* `GET /effects` — Effect definitions catalog (`CLIP_EFFECTS`)
* `GET /profiles` — Content profile specs (`podcast`, `gaming`, `documentary`, etc.)
* `POST /projects/{project_id}/clips/{clip_id}/beats` — Acoustic beat & energy peak analysis
* `GET /projects/{project_id}/clips/{clip_id}/edit-plan`, `PUT /projects/{project_id}/clips/{clip_id}/edit-plan` — Load or persist `ClipTimelinePlan`
* `POST /projects/{project_id}/clips/{clip_id}/ai-suggest-effects` — Run deterministic AI Effects Director
* `POST /projects/{project_id}/clips/{clip_id}/preview-render`, `GET /projects/{project_id}/clips/{clip_id}/preview-render` — Render/stream 480p before/after exact preview

### Renders, Autopilot & Export
* `POST /projects/{project_id}/autopilot` — Run end-to-end autopilot render pipeline via bounded render executor/worker
* `POST /projects/{project_id}/renders/batch` — Enqueue selected clips for batch rendering (deduped)
* `GET /projects/{project_id}/renders/fx-preview` — Inspect compiled FFmpeg FX graph summary
* `GET /projects/{project_id}/renders/latest` — Latest render job status for project
* `GET /renders/{job_id}` — Poll job progress (`pending`, `running`, `done`, `failed`, `cancelled`)
* `GET /renders/{job_id}/download` — Stream rendered clip MP4
* `GET /renders/{job_id}/manifest` — Rendered clips + metadata manifest
* `GET /renders/{job_id}/export-zip` — Download bundled MP4 + SRT/ASS + `post_pack.json` ZIP
* `POST /projects/{project_id}/clips/{clip_id}/ab-variants` — Render multi-variant A/B comparison test
* `POST /renders/{job_id}/cancel`, `POST /renders/{job_id}/retry` — Atomic transactional cancel/dead-letter and retry

### Analytics
* `GET /analytics/summary`, `GET /analytics`, `GET /projects/{project_id}/analytics`, `POST /analytics`, `DELETE /analytics/{record_id}` — Post-publish performance feedback loop

### Social Publishing (`/publishing`)
* `GET /publishing/platforms`, `GET /publishing/accounts`, `POST /publishing/accounts`, `DELETE /publishing/accounts/{platform}`, `GET /publishing/history`, `POST /publishing/upload` — Local token storage and direct YouTube Shorts / TikTok / Instagram Reels publishing

### Next.js App API Routes (`apps/web/src/app/api`)
* `POST /api/ai/nemotron` — Optional OpenRouter/NVIDIA Nemotron server proxy (returns HTTP `409` when `VIRALCUT_LOCAL_ONLY=true`; local heuristic fallback lives in backend `intelligence` & `fx` modules)
