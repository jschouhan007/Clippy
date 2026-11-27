# SupoClip — Technical Inspection & Port Analysis

> Research deliverable for the ClipForge AI / **Vir** project.
> Source inspected: [`reference_repos/supoclip/`](../reference_repos/supoclip/) (read-only).
> Companion document: [`docs/analysis-existing-project.md`](analysis-existing-project.md) (the `viralcut` baseline).
>
> **Scope note:** This is a *study* document. No SupoClip source was modified and nothing was ported. It records
> repo metadata, architecture, the database schema, the worker/API surface, and — in depth — the **Dynamic Edits
> FX engine**, then ranks port candidates against our `AGENTS.md` non-negotiables.

---

## 1. Repository Metadata

| Field | Value |
|---|---|
| Origin URL | `https://github.com/FujiwaraChoki/supoclip.git` |
| Default branch | `main` |
| HEAD commit | `9e11c3d3e5e2751e49a0234e7ee86fff46e776b4` |
| Clone provenance | `.git/logs/HEAD` shows the local clone was made by `jschouhan007 <jscofficially@gmail.com>` |
| License | **SupoClip Noncommercial Source License v1.1** (dated Nov 19, 2026), Licensor **Shiori LLC** (see [`LICENSE`](../reference_repos/supoclip/LICENSE), 96 lines). Earlier releases were **AGPL-3.0**. |
| Docker images/services | 6 (frontend, backend API, video worker, ai-worker, PostgreSQL, Redis) |
| Backend language | Python 3.11+ (FastAPI, ARQ, uv-managed) |
| Frontend language | TypeScript / React 19 (Next.js 15, pnpm) |
| FX runtime language | TypeScript (Deno / `@napi-rs/canvas`) |

**License caution (important for porting).** The current license is **noncommercial**: self-hosting and forks are
allowed for noncommercial use with attribution; an *Individual Creator* may monetize their own channels without
asking, but **companies, agencies, teams, client work and paid hosting require written permission**. The earlier
tag/release history was AGPL-3.0. Before porting *code* (as opposed to ideas/patterns) into Vir, the license must be
cleared — this is the single biggest legal blocker and is called out again in the port-candidate section.

---

## 2. What SupoClip Is

SupoClip is a **self-hostable, open-source, AI-powered alternative to OpusClip**. It ingests a long video (podcast,
talk, stream VOD, or an upload) and produces **vertical 9:16 clips** featuring:

- **AI clip selection** with virality scoring (hook / engagement / value / shareability sub-scores),
- **Face-centered smart cropping** (subject tracking to vertical),
- **Word-synced animated subtitles** (multiple styles + intensity looks),
- **Hook titles** generated and styled,
- **Optional B-roll** inserts and an inline **clip editor**,
- A full **"Dynamic Edits" FX engine** (zooms, accents, transitions, SFX, music beds, bleeps, grades, retention
  mechanics) driven by an LLM "beat tagging" pass plus a **deterministic resolver**,
- **Direct publishing** to YouTube / TikTok / Instagram with OAuth, scheduling and metrics,
- **Real-time progress over SSE**, REST API keys, and an **MCP server**.

It is a *product*, not a library: it ships auth (Better Auth), billing (Stripe + RevenueCat), teams, feature flags,
affiliate/creator programs, feedback inbox, and cancellation reviews. Only a subset of that is relevant to a
local-first, zero-cost clip maker.

---

## 3. Tech Stack & Component Map

### 3.1 Stack
| Layer | Technology |
|---|---|
| API | Python 3.11+, **FastAPI**, uvicorn, `sse-starlette` |
| Queue / workers | **ARQ** (asyncio Redis queue) + Redis; separate queues for video, AI and cron |
| Persistence | **PostgreSQL 15**; SQLAlchemy + **asyncpg**, repository layer uses **raw SQL `text()`** (not ORM); Alembic + bootstrapped `init.sql` |
| AI / LLM | **pydantic-ai** (provider-agnostic), provider default inferred from env (OpenAI / OpenRouter / Anthropic / Google / Ollama) |
| Transcription | **AssemblyAI** (default) / **openai-whisper** / **Soniox** |
| Vision | **opencv-python** (YuNet face detection, PP-HumanSeg person matte), ONNX models shipped in-tree |
| Download | **yt-dlp** / **apify-client**; dedicated Twitch & Kick providers |
| Storage | local disk or **S3** (boto3), with fallback buckets |
| Packaging | **uv** (`backend/pyproject.toml`), pytest with a coverage gate (`--cov-fail-under=65`) |
| Frontend | Next.js 15, React 19, TailwindCSS v4, ShadCN UI, **Better Auth** + Prisma, pnpm |
| FX runtime | TypeScript compiled with esbuild, executed by **Deno** (`fx_runtime/main.ts`), raster via `@napi-rs/canvas` |
| Packaging/ops | Docker + docker-compose (6 services), Makefile, Playwright e2e |

### 3.2 Component / data-flow map

```mermaid
flowchart TD
    Browser[Browser Next.js Frontend] --> FEAPI[Frontend API routes / BFF]
    FEAPI --> API[Backend FastAPI]
    API --> DB[(PostgreSQL)]
    API --> RQ[(Redis queue)]
    RQ --> VW[ARQ video worker]
    RQ --> AW[ARQ ai worker]
    RQ --> CW[ARQ cron worker]
    VW --> MEDIA[Local disk or S3]
    VW --> FX[FX chain P1 ffmpeg to P2 deno to P3 ffmpeg]
    AW --> LLM[LLM beat tagging]
    CW --> Maint[Media cleanup, social dispatch, metrics]
    API --> SSE[SSE progress to browser]
    VW --> SSE
```

### 3.3 Annotated top-level tree
```
supoclip/
├─ README.md QUICKSTART.md CHANGELOG.md CONTRIBUTING.md CLAUDE.md Makefile docker-compose.yml
├─ init.sql                      # full PostgreSQL bootstrap schema (722 lines)
├─ LICENSE                       # Noncommercial Source License v1.1 (Shiori LLC)
├─ shared/fx/                    # THE FX CONTRACT: JSON Schemas + golden/fixture assets
├─ backend/
│  ├─ pyproject.toml             # uv-managed deps (fastapi, arq, pydantic-ai, opencv, yt-dlp, ...)
│  ├─ fonts/                     # bundled caption font stems
│  ├─ fx_library/                # drop-in SFX / music beds (FX_LIBRARY_DIR)
│  └─ src/
│     ├─ main.py config.py ai.py video_utils.py clip_editor.py caption_templates.py
│     ├─ editor_document.py editor_state.py broll.py font_registry.py feature_flags.py
│     ├─ api/                    # FastAPI routers
│     ├─ services/               # task_service, video_service, social/*
│     ├─ repositories/           # raw-SQL data access
│     ├─ workers/                # tasks.py ai_worker.py cron_worker.py job_queue.py progress.py
│     ├─ edit_fx/                # contracts beats_llm beats resolver caption_groups censor rng warp env
│     ├─ media/                  # fx_chain fx_audio fx_analysis reframing face_detection plus layout modules
│     ├─ fx_runtime/             # protocol.ts main.ts host.ts (P2 deno runner)
│     ├─ fx_assets/              # emoji atlas, sfx wav, manifest.json, SOURCES-CC0.txt
│     ├─ workflows/              # series / topic / recap / trailer
│     ├─ social/ cloud/ feedback/ cancellation_reviews/
│     └─ migrations/sql/         # dated migration files (through 2026-11-21)
├─ frontend/                     # Next.js 15 app + src/lib/fx/core (the shared TS renderer)
└─ docs/                         # ~35 design docs (architecture, dynamic-edits, automatic-framing, ...)
```

---

## 4. Database Schema (`init.sql`, 722 lines)

SupoClip's schema is **SaaS-shaped**. Key tables and their purpose:

**Identity / billing**
- `users` — auth + plan/subscription/Stripe/RevenueCat fields, `default_font_*`, `default_clip_length`
  (`auto|short|medium|long`).
- `session` / `account` / `verification` — Better Auth tables.
- `stripe_webhook_events`, `revenuecat_webhook_events`, `stripe_account_migrations` — billing plumbing.
- `task_idempotency_keys`, `email_change_*` — idempotency & account flows.

**Core pipeline**
- `sources` — `type` in `youtube | video_url | twitch | kick`.
- `tasks` — the unit of work: `status`, `progress`, `progress_message`, `source_duration_seconds`,
  `font_family/size/color`, `caption_template`, `include_broll`, `processing_mode`, `workflow`
  (`highlights | series | topic | recap | trailer`), `workflow_options`/`workflow_plan` JSONB,
  **`edit_style` JSONB (NULL == off)**, `share_token`.
- `generated_clips` — `start_time`/`end_time` (`MM:SS`), `duration`, `text`, `relevance_score`, `reasoning`,
  `clip_order`, `virality_score` + `hook_score`/`engagement_score`/`value_score`/`shareability_score`,
  `hook_type`, `hook_title`, `workflow_role`, `part_number`, `workflow_meta`, and critically
  **`fx_meta` JSONB `{fx_level, timing, intensity, template}` NULL = legacy render**.
- `processing_cache` — reuse of intermediate work.

**Product / growth**
- `app_settings`, `feature_flags` (seeds: `workflows`, `tiktok_publishing`, `dynamic_edits`,
  `instagram_publishing`; columns `web_enabled`/`ios_enabled`/`admins_bypass`).
- `api_keys` (SHA-256 `key_hash`, `key_prefix`), `mcp_oauth_clients`.
- `plans` / `minute_usage_events` / `ai_edit_usage_events` — metering.
- `teams` / `team_members` / `team_invitations`.
- `social_accounts` / `social_oauth_states` / `social_posts` / `social_post_metrics` — publishing & analytics.
- `affiliates`, `user_acquisition`, `announcements`, `user_feature_tours`, `service_statuses`,
  `email_deliveries`, `feedback`-related tables.

**Relevance to Vir:** the parts worth mirroring are `tasks`/`generated_clips` shape (especially the
`fx_meta` and `edit_style` JSONB columns and the `source.start_seconds/end_seconds` range handling), and the
`generated_clips` virality sub-scores. The billing/teams/social tables are out of scope for a local-first tool.

---

## 5. Backend Architecture

### 5.1 Layering
`backend/src/main.py` builds the app with a `create_app()` factory. Lifespan does `init_db()`, loads runtime
settings, registers feedback webhooks and the **ARQ JobQueue**. Middleware assigns/propagates a **trace id**
(`TRACE_HEADER`) and logs requests; dedicated handlers format `HTTPException`, `RequestValidationError` and
unhandled errors. Health endpoints exist for `/health`, `/health/db`, `/health/redis`, `/health/worker`
(ARQ heartbeat, not just Redis ping) and `/health/storage` (reads cached worker probes only — no public writes).

Layering is strict: **routes → services → repositories → workers**. Repositories issue raw SQL via
`text()` on an `AsyncSession` (asyncpg), e.g. `TaskRepository.get_task_by_id(...)`.

### 5.2 Config surface (`backend/src/config.py`, 642 lines)
A single `Config` class reads env with helpers (`_get_bool_env`, `_get_positive_float_env`, `_get_csv_env`, …),
exposes runtime settings (`as_runtime_settings`) and plan-limit helpers
(`max_youtube_video_duration_for_plan`, `max_upload_bytes_for_plan`, `team_minute_limit_for_seats`). It normalises
provider choices (transcription, YouTube download/metadata) and infers a default LLM/proxy base URL. `get_config()`
is the accessor.

### 5.3 API surface
Frontend proxies to the backend. Notable routes (from [`docs/api-reference.md`](../reference_repos/supoclip/docs/api-reference.md)):
- Task lifecycle: create / list / get / **progress (SSE)** / cancel / resume / delete.
- Clip ops: trim, split, merge, captions, export, zip.
- `/edit-styles`, `/workflows`.
- Clip-length presets (`auto|short|medium|long`) and long-video range (`source.start_seconds`/`end_seconds`).
- API keys `sk_...` (SHA-256 hashed), MCP OAuth.

### 5.4 Worker / job system
`run_workers.py` launches the **video worker** and (by default) an **embedded cron worker**; the `cron` compose
profile runs cron standalone. Queues:
- **video**: `process_video_task` (admission control via `admit_video_job`, upload-hold, CPU-slot release,
  dead-letter after `max_tries`), `publish_social_post`.
- **`supoclip_ai`**: AI worker (beat tagging / LLM).
- **`supoclip_cron`**: scheduled maintenance — `check_media_storage`, `replicate_pending_media`,
  `cleanup_media`, `sweep_orphaned_media`, `copy_pending_uploads`, `dispatch_scheduled_social_posts`,
  `refresh_social_metrics`, `process_cancellation_reviews`, `deliver_feedback_webhooks`. Each cron uses a stable
  `job_id` + `unique=True` so a busy worker never accumulates duplicate schedule copies.

`ProgressTracker` writes progress to Redis and emits SSE events (`clip_ready_callback`, `should_cancel`).

---

## 6. The Dynamic Edits FX System (centerpiece)

This is SupoClip's most valuable and most portable asset. The stated design principle:

> **Python decides WHAT happens WHEN (beats, resolver, warp, audio); fx-core (TypeScript) decides HOW IT LOOKS.**

### 6.1 Three clocks
- **S** = clip/source seconds,
- **E** = edit seconds (after cuts; **== S** for a generated clip),
- **F** = final output seconds (after speed-warp / freeze).

### 6.2 Data model — [`backend/src/edit_fx/contracts.py`](../reference_repos/supoclip/backend/src/edit_fx/contracts.py) (512 lines)
Pure, import-safe Pydantic models (no I/O, no ffmpeg/cv2 imports), **mirrored** by
`frontend/src/lib/fx/core/types.ts`:

- `EditStyle` — user choice: `intensity` (`off|subtle|bold|max`), toggles (`sfx`, `music`, `music_mood`,
  `zooms`, `shake`, `transitions`, `speed`, `censor`, `grade`, `grain`, `progress_bar`, `loop_ending`,
  `wait_for_it`, `reactions`). Serialises to `tasks.edit_style` (non-default keys only; `{}` == off) and has a
  `fingerprint()`.
- `Beat` / `EditBeats` — LLM/heuristic tagged moments. Beats use **word ids, never timestamps** (code derives
  times from the word list). Includes `mood`, `sensitivity`, `timing`, `hook_end`, up to 200 beats, reaction ideas.
- Cue taxonomy (`FxCue` discriminated union on `kind`): **AccentCue, ZoomCue, ShakeCue, FlashCue, GlitchCue,
  DesaturateCue, TransitionCue, SfxCue, BleepCue, SpeedCue, FreezeCue, StickerCue, ReactionCue**.
  `INSTANT_KINDS = {sfx, freeze, transition}` (start == end).
- `MusicBed` — mood, asset bed id, gain/duck/attack/release/offset/fades.
- `FxPlan` — resolved per-clip plan (sidecar `edit_fx`): style, template, seed, `edit_duration`, `mood`,
  `cues`, `music`, `grade`, `grain`, `progress_bar`, `loop_ending`, `hook_title_suppressed`. Convenience
  properties `draws`, `needs_face`, `needs_matte`, `has_warp`, `has_audio` gate the render stages.
- `FaceTrack` (YuNet, normalised boxes, ≤2 faces, ≤30 fps), `CaptionPlacement`, `CaptionRow` (`caption_row_y`
  step function), `FxCaptionStyle`, `FxHookTitle`, `FxWord`, `WarpPieceJson`, `MatteWindow`.
- `FxScene` — the single contract the **P2 deno stage and the browser** both consume: width/height,
  `edit_duration`, `out_duration`, `warp`, `template`, `cues`, `words`, `caption`, `grade`, `grain`,
  `progress_bar`, `loop_ending`, `hook_window`, `hook`, `face_track`, `broll_windows`, `matte_windows`, `seed`.
- **LLM output schema** is deliberately *minimal* (no numeric constraints) to keep the grammar small:
  `BeatTagLLM(kind, first_word, last_word, strength, tone, emoji, label)`, `ReactionLLM`,
  `EditPlanLLM(mood, sensitivity, hook_last_word, beats, reactions)`. Code clamps everything.

Version constants: `EDIT_FX_VERSION="fx-v2"`, `BEATS_VERSION="beats-v3"`, `FX_SCENE_VERSION=1`, `FPS=30`.
Dictionaries: `INTENSITIES`, `MOODS` (hype, chill, dramatic, funny, inspiring, dark, aggressive),
`GRADES` (none, punchy, warm, teal_orange, noir, vhs, dream), `CENSOR` (off, bleep, bleep_bar, bleep_pixelate),
`SOUND_IDS` (whoosh, impact, pop, riser, record_scratch, boom, cash_register, ticker, slap, stamp, glitch,
tape_stop), `TransitionStyle` (whip, flash, glitch, zoom_through, spin, light_leak), `AccentVariant`
(circle, underline, strike, arrow, highlight, emoji, emoji_burst, slam, behind, counter, decode, kinetic, doodle),
`DoodleKind` (sparkles, arrows, sweat, horns, bang, heart, anger), `Tone` (10 values), `BeatKind`
(hook, emphasis, number, punchline, swear, emotional_turn, payoff, build).

### 6.3 JSON Schemas — [`shared/fx/`](../reference_repos/supoclip/shared/fx/)
- [`fx_cue.schema.json`](../reference_repos/supoclip/shared/fx/fx_cue.schema.json) (1058 lines) — the 13 cue
  `$defs` + a `discriminator` on `kind` mapping to each def.
- [`fx_scene.schema.json`](../reference_repos/supoclip/shared/fx/fx_scene.schema.json) (1675 lines) — adds
  `CaptionPlacement`, `CaptionRow`, `FaceTrack`, `FxCaptionStyle`, `FxHookTitle`, `FxWord`, `WarpPieceJson`,
  `MatteWindow`, and the full `FxScene` object with required fields `version, width, height, edit_duration,
  out_duration, ...`.

### 6.4 FX catalogue (what the engine can draw)
Derived from the cue union + resolver + caption templates + docs/dynamic-edits.md:

- **Reframes / zooms** — `ZoomCue` (`punch` hard hold, `push`/`pull` eased ramp, `nudge` 11-frame eased push;
  scale 1.0–1.6; anchor `face`/`center`).
- **Shake** — `ShakeCue` (amp ≤40 px @1080, freq 4–30 Hz).
- **Flashes** — `FlashCue` (hex colour, peak 0–1).
- **Glitch** — `GlitchCue` (slice displacement + RGB split).
- **Desaturate / dim** — `DesaturateCue`.
- **Transitions** — `TransitionCue` with styles whip, flash, glitch, zoom_through, spin, light_leak
  (half-window table `TRANSITION_HALF`). Auto-placed styles are only `flash` and `light_leak`.
- **Accents** (graphics over the speaker): circle, underline, strike, arrow, highlight, emoji, emoji_burst,
  slam, **behind** (needs person matte), **counter** (number count-up), **decode**, **kinetic**, **doodle**
  (needs face) — doodle kinds sparkles/arrows/sweat/horns/bang/heart/anger.
- **Sound effects** — `SfxCue` over `SOUND_IDS` (12 built-in SFX), with variant + gain.
- **Bleeps / censor** — `BleepCue` (tone on/off; cover `none|bar|pixelate`), plus text censoring
  (`f***`-style) via `edit_fx/censor.py`.
- **Speed ramp / freeze** — `SpeedCue` (0.25–4.0×) and `FreezeCue` (hold 0.2–2.5 s + label). These are the
  only cues that create a **time warp** (`has_warp`).
- **Stickers** — `StickerCue` (`wait_for_it`, `text`).
- **Reactions** — `ReactionCue` (Giphy provider, opt-in, needs `REACTIONS_PROVIDER` + key).
- **Music bed** — `MusicBed` (53 CC0 beds across 7 moods, ducked under speech).
- **Grades** — punchy, warm, teal_orange, noir, vhs, dream.
- **Grain**, **progress bar** (retention), **loop ending** (crossfade), **hook title** (Stack/Outline looks),
  **retention mechanics** (progress / loop / wait-for-it).

**Intensity budgets.** `resolver.py` defines per-family `BUDGETS` as `("rate", per-60-s, min-gap)` or
`("count", n, 0)` per tier (style/subtle/bold/max). Notably in **fx-v2** the families the 26 studied reference
clips never used — shake, hits, time warp, emoji bursts, slow pushes — have **no automatic budget**: they only
render if the user places them. Automatic placement therefore centres on **reframes, nudges, keyword accents,
emoji, behind-the-head words, SFX on visual events only, transitions at real cuts, music, grade, grain, retention
and the hook band**.

### 6.5 Rendering chain — [`backend/src/media/fx_chain.py`](../reference_repos/supoclip/backend/src/media/fx_chain.py) (1165 lines)
A single-encode, three-process pipeline orchestrated in Python:
- **P1 — ffmpeg**: decodes input through the caller's picture graph (framing head; full studio graph through
  B-roll), adds B-roll + reaction PiP, converts to **RGBA with the source's explicit colour matrix** at 30 fps,
  and optionally carries the **person matte** in the alpha channel. Raw frames → stdout. E clock.
- **P2 — deno (`fx_runtime/main.ts`)**: reads raw RGBA on stdin, **fx-core draws every visual effect**, writes
  exactly `outFrames` frames on the **F clock** (freezes repeat frames, speed pieces skip them). The protocol
  lives in [`fx_runtime/protocol.ts`](../reference_repos/supoclip/backend/src/fx_runtime/protocol.ts):
  `parseJob`, `editTimeAt` (F→E warp), `inputIndexFor`, `sceneHasMatte`, `extractAlpha`, `FrameReader`.
- **P3 — ffmpeg**: burns the **ASS** layer (hook title fallback, point labels, *legacy*-template captions) on top,
  converts to BT.709 limited range with explicit tags, **mixes voice with `fxbus.wav`** (bleep mutes, warp
  pieces, static gain, **limiter**), then encodes with the caller's args. Loudness target **−14 LUFS**, −1 dBTP.

`mode="safe"` bypasses deno entirely: P1 pipes straight into P3 (identity warp, no picture FX, audio bus kept).
`FxResult` reports `ok/width/height/level/out_duration/face_track/applied_warp/timings/error`; the module
**never raises** for a failed render and prefixes `error` with the failing stage
(`analysis|bus|p1|p2|p3|q|output|timeout|cancelled|setup`) so callers can pick a fallback (e.g. retry without
B-roll). Private scratch dir per render; label prefixes `fxp_`/`fxv_`/`fxa_` avoid collisions with `[v] [r] [b]
[a] [face] [top]` (AR-m1). Colour-matrix map handles bt709/smpte170m/bt470bg/fcc/smpte240m/bt2020nc/bt2020.

**One renderer, two consumers.** The same TypeScript `frontend/src/lib/fx/core` (bundled with esbuild to
`fx-core.js`) powers the **studio preview in the browser** *and* the **server-side P2 worker**. This is the
key architectural insight: WYSIWYG without divergent render paths.

### 6.6 Resolver — [`backend/src/edit_fx/resolver.py`](../reference_repos/supoclip/backend/src/edit_fx/resolver.py) (1551 lines)
Pure function of `(words, beats, intensity, template)` → `FxPlan`. **Every random choice is
`hash01(cue_seed(seed, beat_id, purpose), n)`**, so the same input always yields the same plan and removing one
beat never mutates another cue. Cue ids are `<beat>.<purpose>` / `g.<purpose>` / `kb<n>` / `u<n>` (`@k` suffix
after mapping). Work order (fx-v2): user cues → bleeps (ignore budgets, compliance) → reactions (exclude
other FX in their window) → transitions at real cuts only → look templates (one keyword per phrase group;
behind-the-head words land on reframes; emoji under keywords) → reframes (hard punch-ins that hold, alternating,
on beat keywords and sentence starts) then eased `nudge` zooms → hidden-template accents + "wait for it" →
SFX on visual events only → music/grade/grain/retention/hook band.

`caption_groups.py` supplies phrase grouping (`LOOK_LEAD`, `LOOK_MAX_WORDS`, `grouped_words`, `phrase_groups`);
`rng.py` supplies `cue_seed`/`hash01`; `warp.py` supplies `build_warp`/`quantize`/`identity_warp`.

### 6.7 Caption templates — [`backend/src/caption_templates.py`](../reference_repos/supoclip/backend/src/caption_templates.py) (545 lines)
- **Legacy (ASS-drawn)**: `default`, `hormozi`, `mrbeast`, `minimal`, `tiktok`, `neon`, `podcast`.
- **Animated (fx-core-drawn, `fx: true`)**: `highlighter_swipe`, `emoji_drop`, `behind_head` (all listed),
  plus **hidden** ones — `marker_circle`, `slam`, `stat_counter`, `kinetic_stack`, `decode_glitch`,
  `face_doodles` — still resolvable for stored tasks but never offered in pickers.
- Each template declares `needs_face` / `needs_matte` / `ass_fallback` (graceful degradation when the feature is off).
- Styling knobs include `word_pop`, `emoji`, `emphasis_color`, `word_box`/`word_box_color`, `uppercase`,
  `max_words_per_line`, `glow`, `animation` (`none|karaoke|pop|fade|bounce`), `position_y`.
- `caption_look_for(template, intensity, sensitivity)` maps a listed template + intensity to a look
  (`template|subtle|bold|max`); "off" draws the Bold look, serious clips draw Subtle.

### 6.8 Golden fixtures & testing strategy — [`shared/fx/golden/`](../reference_repos/supoclip/shared/fx/golden/) and [`shared/fx/fixtures/`](../reference_repos/supoclip/shared/fx/fixtures/)
- **JSON fixtures** (deterministic inputs): `censor/`, `duck/`, `geometry/` (incl. 1080×1920), `groups/`,
  `mapping/`, `rng/` (fnv/hash01), `rows/`, `scene/`, `warp/`.
- **Golden PNGs** (reference renders) per cue/timestamp: `accent`/`overlay` (bleep bar, bleep pixelate, flash,
  grain, reaction, sticker, sticker_wait_for_it), `grade__{dream,noir,punchy,teal_orange,vhs,warm}`,
  `marker_circle__{arrow,circle,strike,underline}`, `emoji_drop__`, `face_doodles__{arrows,sparkles,sweat,anger,
  bang,heart,horns,noface}`, `kinetic_stack__`, `slam__`, `stat_counter__`, `decode_glitch__`,
  `highlighter_swipe__`, `behind_head__`, `hook_card_bold/max_long`, `hook_outline_neon/slam`,
  `picture__{desaturate,glitch,punch_face,shake,transition_*}`, `polish__{behind_graded,decode_slice,
  doodle_swap}`, `retention__{freeze_label,freeze_rim,loop,progress}`, `looks__sticker__`.
- `Makefile` target **`fx-assets`** regenerates the emoji atlas + manifest (needs ffmpeg + deno + Noto Color
  Emoji). `fx_runtime/main.ts` also ships a **self-test** (`runSelftest`, `selftestCues`, `selftestScene`) and a
  `cssFilterReference` oracle for the CSS-style grade filters.

This is a **golden-image regression harness** for a deterministic renderer — the pattern Vir should adopt: pin
randomness (seeded RNG), snapshot pixels per cue, keep pure contract models as the single source of truth.

### 6.9 FX configuration (env)
From [`docs/dynamic-edits.md`](../reference_repos/supoclip/docs/dynamic-edits.md):
`EDIT_PLAN_LLM`, `FX_RUNTIME` (`off|legacy`), `FX_DENO_BIN`, `FX_WARP`, `FX_LIBRARY_DIR`, `FX_LOUDNORM`,
`FX_CHAIN_MODE` (`pipe|file`), `REACTIONS_PROVIDER`, `GIPHY_API_KEY`. The FX feature is gated by the
`dynamic_edits` feature flag; `generated_clips.fx_meta = NULL` means "legacy render".

---

## 7. Automatic Framing

From [`docs/automatic-framing.md`](../reference_repos/supoclip/docs/automatic-framing.md):
- `vertical` — tracked subject crop to 9:16;
- `vertical_fit` — full frame centred on a blurred 9:16 canvas;
- `original` — untouched.

Decision policy runs a cheap pass (**480 px @ 3 fps**) through **YuNet** (opencv) plus a context analyser — **no
GPU, no paid API**. Interview layouts: pair / single / cover / fit. Gaming mode has its own layout module. A
`validate_reframing.py` harness scores the output.

---

## 8. AI / LLM / Transcription Subsystem

- **Transcription**: AssemblyAI (default) / Whisper / Soniox; produces word-level timings (`api/...` +
  `media/transcription.py`).
- **Beat tagging**: `edit_fx/beats_llm.py` calls a provider-agnostic LLM (pydantic-ai) with the minimal
  `EditPlanLLM` schema; **words are identified by index**, times are derived by code; results cached under
  `BEATS_VERSION`.
- **Clip analysis**: 12-minute windows; virality scoring with the four sub-scores persisted on `generated_clips`.
- **Workflows**: `series`, `topic`, `recap`, `trailer` — each with `assembly`/`contracts`/`llm`/`outline`/
  `partition`/`pipeline` modules, planning JSONB stored on the task.
- **B-roll**: `broll.py` + `media/broll_overlay.py`.
- **Reactions**: Giphy (opt-in only).

---

## 9. Feature Inventory (end-to-end)

| Area | Present in SupoClip |
|---|---|
| Ingest | YouTube, upload, Twitch, Kick; yt-dlp/apify providers; duration/upload limits per plan |
| Transcription | AssemblyAI / Whisper / Soniox (word timings) |
| Selection & scoring | AI clip selection; virality + hook/engagement/value/shareability sub-scores; reasoning text |
| Workflows | highlights / series / topic / recap / trailer |
| Framing | vertical tracked crop; vertical_fit blurred canvas; interview layouts; gaming layout |
| Subtitles | 7 legacy ASS templates + 6 animated (3 listed) fx-core templates; intensity looks |
| Hook titles | LLM hook text + Stack/Outline styling; hook window/suppression |
| Dynamic Edits | 13 cue kinds, 6 grades, 12 SFX, 53 CC0 music beds/7 moods, bleep/censor, transitions, retention, SFX/music mixing at −14 LUFS |
| B-roll | optional inserts + studio graph |
| Editor | inline studio editor (`clip_editor.py`, `editor_document.py`, `editor_state.py`), trim/split/merge/captions/export/zip |
| Rendering | single-encode P1/P2/P3 chain; safe mode; deterministic FX; golden-image tests |
| Progress | SSE streaming + Redis progress + cancellation |
| Reliability | admission control, CPU slots, dead-letter, idempotency keys, resumable-ish retries, media replication/cleanup cron |
| Publishing | YouTube / TikTok / Instagram OAuth, scheduling, metrics refresh |
| Auth/billing | Better Auth, Stripe + RevenueCat, plans, metering |
| Extras | REST API keys, MCP server + MCP OAuth, feature flags/tours, feedback inbox, cancellation reviews, affiliates |
| Storage | local or S3 with fallback buckets |
| Ops | Docker (6 services), health probes, autoscaling doc, observability doc |

---

## 10. Overlap & Gaps vs `viralcut` (see [`analysis-existing-project.md`](analysis-existing-project.md))

**Already covered by viralcut (conceptual overlap):**
Ingest → Transcribe → Candidates → Rank → Render → QA stage pipeline; Pydantic contracts; FFmpeg render;
faster-whisper + Groq transcription; LLM router; OpenCV face tracking; SQLite/SQLAlchemy; squence of "punch-in"
and "tighten silence" edits; StageCache + StageQueue resumability.

**Gaps SupoClip fills that viralcut lacks (high-value):**
1. **A deterministic, seeded FX engine** with a typed cue taxonomy and pure resolver — viralcut has no FX layer.
2. **One shared renderer for preview and server** (fx-core in TS) — eliminates preview/render divergence.
3. **Animated caption templates + intensity looks** driven by measured reference edits.
4. **Music beds with ducking + SFX bus + loudness normalisation (−14 LUFS)**.
5. **Bleep/censor compliance** (audio mute + visual bar/pixelate) with word-level spans.
6. **Time warp** (speed ramps, freezes) mapped through an explicit F-clock.
7. **Hook titles** with styling and hook-window suppression.
8. **Golden-image regression testing** for a deterministic renderer.
9. **Colour-matrix-correct RGBA pipelining** (explicit bt709/bt2020 handling).
10. **Framing policy modules** (interview/gaming layouts, blurred fit) and a re-frame validation harness.
11. **Robust job infra** (separate queues, unique cron jobs, admission control, dead-letter) — viralcut uses
    single-process BackgroundTasks today.
12. **Workflows** (series/topic/recap/trailer) as structured planning beyond single-clip selection.

**Gaps in SupoClip relative to viralcut's constraints (why we cannot copy wholesale):**
- It is **SaaS-and-cloud-oriented** (Postgres+Redis+S3+Stripe+RevenueCat+teams) vs viralcut's **local-first,
  zero-cost** philosophy.
- It **depends on paid/cloud services by default** (AssemblyAI, apify, Giphy, hosted LLM), which violates
  Vir's **zero-cost-first** rule unless re-pointed at local Whisper + Ollama.
- It requires **Deno + esbuild + a TS build step** in the render path.
- Its **license is noncommercial** — code porting needs clearance.

---

## 11. Port Candidates (ranked by value, respecting `AGENTS.md` non-negotiables)

Each candidate is scored for value to Vir and effort/risk. All respect: **zero-cost**, **never overwrite
source**, **engine-independent Pydantic `EditPlan`**, **resumable stages**, **Windows 11 path escaping**, and
**no production mocking**.

### Tier 1 — high value, directly aligned
1. **Port the FX *data model* as an extension of our `EditPlan` (re-implement, do not copy code).**
   Adopt the `FxPlan`/`FxScene`/cue-union idea and the **S/E/F three-clock** concept, expressed as our own
   Pydantic models (engine-independent). This is the single most valuable idea in the repo and slots straight
   into Vir's existing `EditPlan` contract. *Zero-cost, license-safe (ideas, not code).*
2. **Seeded deterministic resolver + golden-fixture testing.**
   Re-implement the `hash01(cue_seed(seed, beat_id, purpose), n)` determinism and cue-id `<beat>.<purpose>`
   scheme, with a golden-image/JSON regression harness. Directly supports Vir's resumable, reproducible renders.
3. **Animated caption templates + intensity looks ("style → subtle/bold/max").**
   Port the *catalogue* and the intensity-look concept, mapping onto Vir's FFmpeg/ASS pipeline first, then a
   richer renderer if warranted. High perceived-quality gain.
4. **Loudness-normalised audio bus with music ducking + SFX (CC0 assets).**
   −14 LUFS / −1 dBTP, ducked bed under speech, bleep-mute spans. Zero-cost (bundle CC0 assets + our own SFX).

### Tier 2 — high value, moderate effort
5. **Bleep/censor compliance layer** (word-span audio mute + visual cover). Straightforward, high user value.
6. **Hook titles with hook-window + suppression.**
7. **Time-warp mapping (speed ramps + freezes) via an explicit F-clock.** Implement in FFmpeg filters first.
8. **Framing policy modules** (blurred fit, interview/gaming layouts) built on our existing OpenCV tracker,
   plus a reframe-validation harness.
9. **Job infrastructure upgrade** (real queue, unique cron, admission control, dead-letter) — but using
   free/local components (e.g. SQLite-backed queue or Redis-on-localhost) to respect zero-cost.
10. **Colour-matrix-correct RGBA pipeline notes** (explicit in/out color matrix) folded into our FFmpeg module.

### Tier 3 — study, mostly out of scope
11. **Workflows** (series/topic/recap/trailer) — useful pattern; adopt gradually.
12. **Golden-asset regeneration tooling** (`fx-assets`/manifest) — only if Vir builds a UI renderer.
13. **SaaS surfaces** (auth/billing/teams/publishing/MCP) — **explicitly out of scope** for Vir.

### Candidate implementation guards
- **Windows 11**: every FFmpeg path/filter from these ideas must go through
  `escape_ffmpeg_filter_path`; new filter graphs need Windows-path tests.
- **Never overwrite source**: the FX chain must render to `output/` scratch only (SupoClip's per-render private
  scratch dir is a good model) — mirror that isolation.
- **Resumable**: the resolver is *pure*; persist inputs + seed so a rerun re-derives the same plan; reuse the
  existing `StageCache`.
- **No mocking in production**: golden tests may use synthetic frames; the shipped render path must be real FFmpeg.
- **License**: clear the noncommercial license (or rely on the historical AGPL tags) before importing any *code*;
  prefer clean-room re-implementation of *ideas*.

---

## 12. Non-Negotiables Compliance Summary

| Rule | How SupoClip relates | Action for Vir |
|---|---|---|
| Zero-cost first | SupoClip defaults to paid services (AssemblyAI, apify, Stripe) and hosted LLMs | Keep ideas, re-point to local Whisper + Ollama; bundle CC0/our own SFX/music |
| Never overwrite source | SupoClip renders into private per-render scratch, source untouched | Mirror this isolation in Vir's render stage |
| Engine-independent `EditPlan` | SupoClip's `FxPlan`/`FxScene` are pure Pydantic/TS contracts | Extend Vir's `EditPlan` similarly; keep it serialisable and renderer-agnostic |
| Resumable stages | SupoClip is deterministic (seeded) but SaaS-cache oriented | Adopt seed-based determinism + Vir `StageCache` |
| Windows 11 compat | SupoClip targets Linux (Deno, `fcntl`, POSIX signals) | Re-express any FFmpeg work with `escape_ffmpeg_filter_path`; skip POSIX bits |
| No mocking in production | SupoClip uses golden fixtures for tests | Use synthetic fixtures for tests only; real FFmpeg in prod |

---

## 13. Blockers & Caveats

1. **License** — the current *Noncommercial Source License v1.1* restricts commercial/agency/paid-hosting use;
   code porting requires written permission or clean-room re-implementation. **Resolve before any code import.**
2. **Platform assumptions** — POSIX (`fcntl`, signals), Deno + esbuild + `@napi-rs/canvas` in the render path;
   none of these are Windows-11-native. Porting the *renderer* would need a Windows-compatible re-implementation.
3. **Cloud-first defaults** contradict Vir's zero-cost rule; all paid integrations must be swapped.
4. **Scale of the FX engine** — ~1500-line resolver + ~1165-line chain + TS runtime; treat as a *design reference*
   to re-implement incrementally, not a drop-in.
5. **Repo HEAD inspected** was `9e11c3d` on `main`; the license/feature set may evolve, so re-verify before reuse.

---

## 14. Bottom Line

SupoClip is a mature, product-complete OpusClip alternative whose standout engineering asset is its
**deterministic, contract-first "Dynamic Edits" FX engine**: a pure Pydantic data model (`FxPlan`/`FxScene`),
a seeded resolver that turns LLM beat-tags into typed cues, and a **single TypeScript renderer shared by the
browser preview and the server**, validated by golden-image fixtures. That architecture — **Python decides
*what* and *when*, one shared renderer decides *how it looks*, with every choice seeded and snapshot-tested** —
is the highest-value thing Vir should learn from. Vir should **re-implement the ideas**, not import the code
(license + platform + cloud-dependency blockers), extending its own engine-independent `EditPlan` with the
S/E/F clock model, a seeded resolver, intensity-look caption templates, a loudness-normalised audio bus, and a
golden-fixture test harness — all while obeying the zero-cost, never-overwrite-source, resumable, Windows-11
non-negotiables.
