# AI Clip Maker — Master Product, Architecture & Agent Execution Plan (v2.0)

> **Working codename:** ClipForge AI
> **Document purpose:** Single source of truth for the agent team (or solo developer) building a zero-cost AI video clip, Reels and Shorts maker.
> **Project status:** Planning / implementation kickoff
> **Primary workflow:** Claude-based coding agents (Claude Code, Genspark GenTeam, or equivalent) research, plan, implement, test, review and document. The plan is tool-agnostic: it must work with any single capable coding agent too.
> **Version:** 2.0 — see Appendix A for the changelog from v1.

---

## 0. Executive direction

Build a polished, AI-assisted web application that turns **long videos (30–60+ minutes) into ready-to-post short-form videos (~30–90 s)** with as little manual work as possible, while keeping every edit reviewable and adjustable.

Headline capability (new in v2): **Autopilot mode** — drop in one long video, get N finished, captioned, reframed shorts with titles, descriptions and thumbnails. Manual editing is the fallback and refinement path, not the only path.

The product combines:

- Open-source software and models, run locally.
- Optional free-tier hosted APIs supplied by the owner (Groq, DeepSeek-compatible, etc.), never required.
- A provider-independent AI layer so any provider can be swapped or removed.
- A deterministic editing/rendering pipeline built on FFmpeg and validated edit instructions.
- **A no-LLM heuristic path** so clip ranking still works with zero API quota and zero internet.
- An adjustable editor: AI proposes, user reviews and changes.

**This is not just a subtitle generator.** It is an AI-first editing studio that automates repetitive editing while keeping output controllable.

---

## 1. Non-negotiable project constraints

### 1.1 Zero-cost requirement

1. No paid APIs, subscriptions, hosted GPUs, paid stock footage, fonts, music or SaaS as **required** components.
2. Prefer open-source libraries/models usable without a licence fee; check exact licence and use restrictions before integration (including *non-commercial* clauses).
3. Groq, DeepSeek or other hosted APIs are **optional providers**, enabled only when the exact key/account/route has a confirmed free quota.
4. Free tiers are limited and change. Never describe them as unlimited or permanent.
5. Core functions must have a local/fallback path. Quota exhaustion must never lock project files.
6. Never activate billing, buy credits, deploy to paid instances or accept paid plans on the owner's behalf.
7. Before adding any dependency/service, record: free?, licence/terms, limitations, offline alternative (in `docs/dependency-and-license-audit.md`).
8. No hidden metered calls. The UI shows which provider is used and whether processing is local or remote.
9. Cloud deployment is optional; local development/rendering is the baseline. Verify current limits of any free host before proposing it.
10. If a feature cannot be delivered at zero cost, mark it **optional / deferred**; never silently add a paid dependency.
11. Treat the development-agent platform as possibly metered. Verify the owner's plan and included usage before assigning cloud agents; stop or switch to an included/local workflow before any paid usage. "The app has no paid dependencies" ≠ "the agent platform is free".
12. **(New) Cost ledger:** maintain `docs/cost-ledger.md` listing every external service touched, the free limit as documented on the date checked, and a "last verified" date. Stale (>90 days) entries must be re-verified before use.

### 1.2 API key and privacy rules

- Keys live only in backend env vars or a secure secrets mechanism. Never in frontend code, Git, logs, screenshots, fixtures or docs.
- Ship `.env.example` with placeholders only; `.env`, media and render outputs are Git-ignored.
- Remote AI processing is explicit and disclosed. Media/audio is not sent to an external provider unless the selected feature requires it and the user has opted in.
- Prefer sending transcript excerpts + minimal metadata to text models, not full media.
- Do not upload private media to public demos, random inference endpoints or unverified repos.
- Provide project/media deletion and temp cleanup.
- **(New)** Per-project **Privacy Mode: Local-only** toggle that hard-blocks all outbound AI calls (enforced in the provider router, not just the UI).
- **(New)** A "What was sent where" panel per project showing every remote call (provider, operation, data category, size) — never the content itself.

### 1.3 Engineering integrity

- Do not claim a feature works until implemented and tested.
- No fake UI controls or mock processing results in production paths.
- Do not swallow exceptions and return success-shaped fake data.
- Do not hard-code one AI provider/model into business logic.
- Do not blindly clone GitHub projects; inspect source, maintenance, licence, dependencies and security first.
- Modular monolith first; add infrastructure only when justified.
- Every major feature has acceptance criteria and tests.
- **(New)** Every user-visible performance claim must be backed by a benchmark run recorded in `docs/benchmarks.md`.

---

## 2. Product vision and target users

### 2.1 Primary users

- YouTube creators and podcast channels.
- Instagram Reels / YouTube Shorts creators.
- Educators and course creators (lectures, tutorials, screen recordings).
- Interview, webinar and event editors.
- Small businesses and social-media managers.
- **(New)** Indian-language and code-switching creators (Hindi, Hinglish, regional languages) — a deliberate differentiator, since many tools handle these poorly.

### 2.2 Main user journeys

**Journey A — Autopilot (new):**
1. Create project, upload a long video (or choose a local file path in local mode).
2. Pick preset: *Podcast shorts*, *Lecture highlights*, *Gaming/commentary*, *Interview*, *Custom*.
3. App probes, transcribes, detects silence/scenes/audio energy, ranks candidates.
4. App renders top N candidates (default 5) with captions, 9:16 reframe, loudness normalization.
5. User reviews a gallery: approve / tweak / reject / re-render. Titles, descriptions, hashtags and thumbnail options included.
6. Export individually or as a batch ZIP.

**Journey B — Guided/manual:** the original ten-step flow (probe → pick start/end → trim → reframe → captions → effects → render → reopen later). Retained in full.

### 2.3 Core product principles

- **AI-assisted, not AI-obscured:** explain important edit decisions; allow correction.
- **Fast feedback:** progress for long jobs; low-res previews before full export.
- **Non-destructive:** preserve source media; store edit decisions separately.
- **Modular providers:** survive an unavailable API or depleted quota.
- **Local-first baseline:** core video operations run locally.
- **Quality over random effects:** effects support story and speaker.
- **(New) Graceful degradation ladder:** every AI feature has tiers — *hosted LLM → local LLM → heuristics → manual*. The UI always shows the active tier.
- **(New) Resumable by default:** long jobs checkpoint; a crash or closed laptop never costs more than the current stage.

---

## 3. Product scope and feature priorities

### 3.1 MVP — first usable release

Complete only when this journey works with a real video file:

- Create project; upload supported video; FFprobe metadata; preview source.
- Select start/end manually; trim accurately.
- Convert to 9:16, 16:9, 1:1 with safe crop/fit mode.
- Generate or import subtitles with timestamps (SRT/VTT); burn into video.
- Export MP4 and download; save/reopen project; actionable errors.

MVP also includes a basic AI path:

- Transcribe audio (local model or available provider), time-aligned segments.
- Optional LLM suggests self-contained clips from transcript segments.
- Validate boundaries against media duration; user previews/edits suggestions.
- **(New)** Heuristic (no-LLM) clip suggestions as the guaranteed fallback.

### 3.2 Release 2 — AI clip intelligence

- Hook/highlight detection from transcript context.
- Ranking with explainable factors.
- Self-contained moments: avoid starting mid-sentence or ending before the thought completes (snap boundaries to sentence/pause edges).
- Multiple candidate lengths and aspect ratios.
- Suggested titles, opening hook text, **descriptions and hashtags (new)**.
- Detect/merge overlapping or near-duplicate candidates (transcript similarity + time overlap).
- Optional speaker diarization if an accessible model is available.
- **(New) Heuristic scoring engine** (see §3.7) used alone or blended with LLM scores.
- **(New) Auto-chapters** for the full video (also exportable as YouTube chapter text).

**Important:** AI may estimate hook strength, clarity, emotional intensity, novelty and pacing. It must not claim to predict virality or guarantee views.

### 3.3 Release 3 — captions and visual polish

- Word- or phrase-level highlighting where reliable timestamps exist.
- Caption presets (clean, bold, karaoke, highlighted keyword, minimal, podcast).
- Font, size, colour, outline, shadow, background, position controls.
- Auto line breaks and **platform-specific safe areas** (Shorts/Reels/TikTok UI overlays).
- Speaker-specific styles if identities are available.
- Emoji/emphasis suggestions — editable, off by default.
- Animated text that stays readable and renders deterministically.
- Context-aware zoom/punch-in with easing and limits.
- Basic transitions and colour/filter presets.
- Music ducking and audio normalization (user-supplied or explicitly licensed audio only).
- **(New)** Devanagari/Indic script rendering with bundled OFL fonts (e.g. Noto family — verify per-font licence); correct shaping verified in ASS renders (libass + HarfBuzz).
- **(New)** Hinglish handling: option to display Hindi as Devanagari, Roman transliteration, or original mixed output.
- **(New)** Caption translation (offline via Argos Translate or similar; verify model licences) with bilingual/dual-line caption option.
- **(New)** Profanity/filler-word **bleep or mute** option and caption masking.
- **(New)** Progress bar overlay, hook-title card (first 2–3 s), "part 1/2" labels, and branded lower-third/watermark (user's own logo only).

### 3.4 Release 4 — advanced editing

- Active-speaker tracking and smart vertical reframing.
- Face/object tracking and optional subject emphasis.
- Two-person split-screen/podcast layouts.
- B-roll recommendations from user-owned assets or a verified licence-compatible library.
- Optional image/video generation only if a genuinely free, licence-compatible route exists; otherwise defer.
- Motion-graphics templates.
- Multi-clip batch export.
- Reusable brand kits and style presets.
- **(New) Screen-recording / lecture mode:** detect cursor/typing/slide changes and auto-zoom to the active region; slide-change detection as clip boundaries.
- **(New) Gaming/commentary mode:** audio-energy spikes + loud-reaction detection as highlight signals.
- **(New) Silence & filler removal ("tighten"):** remove long pauses and (optionally) filler words ("um", "uh", "you know", Hindi fillers such as "matlab", "basically", "yaani" — configurable per language), with crossfades to avoid audible clicks and a before/after duration preview.
- **(New) Auto-dedupe of retakes/stumbles** (detect repeated phrases within a short window; suggest keeping the last take).
- **(New) Smart thumbnail picker:** choose sharp, well-exposed, face-visible frames (OpenCV Laplacian variance + face detection + eyes-open heuristic), overlay editable title text with preset templates.
- **(New) Seamless looping** option for very short clips (end frame blends to start).

### 3.5 Release 5 — full editing studio

- Multi-track timeline (video, audio, captions, overlays).
- Manual trim/split/move; undo/redo; autosave.
- AI assistant applying natural-language edit instructions to the project (output = validated EDL patch, never raw commands).
- Export presets for Shorts, Reels, TikTok, standard landscape.
- Project duplication, archive, deletion.
- **(New)** Project **export/import bundle** (`.clipforge.zip`: EDL, transcript, captions, thumbnails, optionally media) for portability and backup.
- **(New)** Keyboard shortcuts (J/K/L, I/O, space, arrow frame-step), command palette, dark/light theme.
- **(New)** Local **PWA/offline-capable** UI where practical.

### 3.6 Release 6 — ecosystem & automation (all optional, all free)

- **CLI / headless mode:** `clipforge run input.mp4 --preset podcast --count 5 --out ./shorts` for scripting and CI; same engine as the web app.
- **Watch-folder mode:** drop a video in a folder → shorts appear in an output folder.
- **Local REST API + OpenAPI docs** for third-party scripts.
- **Plugin interface** for caption presets, scoring signals and render presets (declarative JSON/YAML, no arbitrary code execution from untrusted plugins).
- **Metadata export:** title/description/hashtags/chapters as TXT/CSV/JSON per clip.
- **Posting schedule helper:** generates a CSV/calendar (.ics) posting plan. **No auto-posting** in v1 (platform APIs add OAuth, review and policy complexity — deferred until a free, ToS-compliant route is verified).
- **Optional free-compute offload recipes:** documented notebooks for ASR on free notebook tiers (e.g. Colab/Kaggle) *only as opt-in, user-initiated, privacy-disclosed* workflows; free GPU access is limited and may change.
- **Optional URL import** via yt-dlp for the user's *own* or permitted content, with an explicit rights acknowledgement in the UI; never download-and-redistribute others' content. Verify platform terms before shipping.

### 3.7 Heuristic clip-scoring engine (new, no LLM required)

Signals computed locally and combined into a transparent, documented score. Each signal is stored per candidate so the UI can show *why* a clip ranked highly.

| Signal | Method (examples) | Notes |
|---|---|---|
| Speech density / pacing | words per second from ASR timestamps | Penalise dead air; reward steady energy |
| Audio energy & dynamics | FFmpeg `astats`/`ebur128`, librosa RMS | Spikes may indicate emphasis/laughter/applause |
| Laughter/applause (optional) | lightweight audio classifier (e.g. YAMNet via TFLite — verify licence) | Optional; must be benchmarked on real samples |
| Question/answer structure | punctuation + interrogative patterns, multilingual rules | "Question then answer" makes a strong short |
| Hook phrases | configurable lexicon per language (e.g. "the secret is", "here's why", Hindi equivalents) | User-editable; not a virality claim |
| Sentiment/emphasis | small local model or lexicon | Optional |
| Self-containedness | starts at sentence boundary; few dangling pronouns/anaphora at start; ends on terminal punctuation + pause | Heavily weighted |
| Novelty/diversity | embedding or TF-IDF distance vs already-selected clips | Prevents N near-identical shorts |
| Visual change/energy | scene-cut rate, motion magnitude (OpenCV) | Optional |
| Duration fit | closeness to target length | Configurable |

Rules: weights live in a versioned config; scores are normalised and documented; the UI labels the result "suggestion score (heuristic)", never "virality score".

---

## 4. Recommended architecture

### 4.1 High-level flow

```text
Browser UI (Next.js / React)            CLI / watch-folder (same core)
        |                                        |
        +-------------------+--------------------+
                            v
                  Backend API (FastAPI)
                            |
        +-------------------+---------------------------------+
        |                   |                                 |
 Project / Media      Job manager (checkpointed,        AI provider router
 service              resumable, cancellable)            |-- Groq adapter (optional)
                            |                            |-- DeepSeek-compatible (optional)
                            |                            |-- Local LLM adapter (Ollama / llama.cpp)
                            |                            |-- Heuristic engine (always available)
                            v
                  Media analysis
                    |-- FFprobe / FFmpeg
                    |-- Audio extraction + chunking (long files)
                    |-- ASR (local first; optional hosted)
                    |-- Forced alignment (word timestamps, optional)
                    |-- VAD / silence / filler detection
                    |-- Scene / slide-change detection
                    |-- Audio-energy features
                    |-- Optional visual analysis (faces, motion)
                            |
                            v
                  Edit Decision Engine
                    |-- Validated EDL JSON (versioned)
                    |-- Clip boundaries / snapping
                    |-- Caption styling / reframing / effects
                            |
                            v
                  Render engine (FFmpeg + ASS subtitles)
                            |
                            v
          Local storage (projects, proxies, caches, exports)
```

### 4.2 Architecture rules

- Modular monolith: separate modules by responsibility, not deployments.
- Frontend independent of provider-specific details; all AI via backend adapters.
- AI decisions live in a validated schema. Never pass model-generated shell/FFmpeg strings to the renderer.
- Renderer translates validated edit instructions into a controlled filter graph and argv array.
- Expensive tasks are background jobs with status/progress.
- Separate directories for source media, generated assets, project data, caches and exports.
- SQLite for metadata (WAL mode); filesystem/object-storage adapter for media.
- Never overwrite original media.
- **(New) Checkpointing:** each pipeline stage (probe → audio extract → ASR → analysis → rank → render) writes an idempotent, content-hashed artifact. Re-running skips completed stages; cache key = hash(input media + stage params + tool/model version).
- **(New) Proxy media:** generate a low-res, keyframe-dense proxy (e.g. 540p, short GOP) for smooth preview/scrubbing; final renders always come from the original.
- **(New) Long-video strategy:** chunk audio (e.g. 5–10 min with small overlaps) for ASR to bound memory and to fit hosted-API file-size limits; merge with timestamp offsets and de-duplicate overlap text; verify against hosted limits at implementation time.
- **(New) Concurrency limits:** configurable max parallel renders/ASR jobs (default conservative) to avoid exhausting RAM on typical student/creator laptops.
- **(New) Hardware tiers:** detect CPU/RAM/GPU at startup and pick defaults (model size, preset, encoder). Hardware encoders (NVENC/QSV/AMF/VideoToolbox) are optional accelerators; software x264 remains the guaranteed path.
- **(New) Observability (local only):** structured JSON logs with correlation IDs per job, a "Diagnostics" page (versions, FFmpeg build flags, hardware, last errors) and a one-click redacted diagnostic bundle. No telemetry leaves the machine.

### 4.3 Recommended stack

| Layer | Preferred choice | Notes |
|---|---|---|
| Frontend | Next.js + React + TypeScript | Web-first editor UI |
| Styling | Tailwind CSS | Responsive, consistent |
| Backend | Python + FastAPI | API, orchestration, media services |
| Video | FFmpeg + FFprobe | Decode, trim, crop, filters, subtitles, encode |
| Vision | OpenCV; MediaPipe or OpenCV-Zoo face detectors | Only where needed; verify model licences |
| Scene detection | PySceneDetect | Helper, not a quality model |
| ASR | faster-whisper or whisper.cpp; optional hosted ASR | Pick by measured speed/accuracy/licence |
| Forced alignment | stable-ts / WhisperX-style alignment (verify licences, deps) | Word timings optional |
| VAD | Silero VAD or FFmpeg filters | Compare on real audio |
| Audio features | librosa / FFmpeg `astats`, `ebur128`, `loudnorm` | Local |
| Denoise | FFmpeg `afftdn`/`arnndn` (RNNoise models — verify) | Optional |
| Captions | SRT/VTT interchange; ASS for styled/animated | ASS gives rendering control |
| Fonts | Bundled OFL fonts only (verify each) | Include Indic coverage |
| Text similarity | rapidfuzz / scikit-learn TF-IDF; optional small local embeddings | For dedupe + novelty |
| Translation | Argos Translate or similar offline engine | Verify model licences; some popular models are non-commercial |
| Database | SQLite first | PostgreSQL only if multi-user hosting needed |
| Jobs | Simple in-process job abstraction first; RQ/Celery later | No Redis until needed |
| API models | Groq and DeepSeek-compatible adapters | Optional, quota-limited |
| Local LLM | Ollama / llama.cpp | Optional; small models for JSON titles/ranking; verify model licence |
| CLI | Typer | Shares the service layer |
| Testing | Pytest; Vitest/Playwright; golden-file media tests | Include media integration tests |

Do not pin model IDs or claim a model is free based only on a blog post. Verify availability, endpoint compatibility, quota, terms and features against official documentation at implementation time.

---

## 5. AI provider strategy

### 5.1 Provider-independent interface

```python
class LLMProvider:
    async def generate_json(self, *, system_prompt: str, user_prompt: str,
                            response_schema: dict, model: str | None = None) -> dict:
        """Return schema-valid JSON or raise a typed provider error."""
```

Separate interfaces for transcription, embeddings (optional) and vision (optional). Do not assume every endpoint accepts video. For clip selection, send timestamped transcript segments to a text model. Add visual context only as frame descriptions/images when the provider explicitly supports it.

### 5.2 Provider order (the degradation ladder)

1. **Groq adapter** — only models/endpoints currently shown as available to the owner's account; stay within free quota/rate limits.
2. **DeepSeek-compatible adapter** — configurable OpenAI-compatible base URL/model ID; enable only after verifying the owner's route is free. Official public API may be usage-priced; third-party "free" routes need independent checks of source, quota, privacy and terms.
3. **Local LLM adapter** — Ollama/llama.cpp small model; optional, hardware-dependent.
4. **Heuristic engine (§3.7)** — always available; transparent ranking; no fabricated "AI" output.
5. **Manual mode** — trim, captions, render always work.

### 5.3 Transcription strategy

- Local ASR is the default baseline for privacy and zero quota risk; hosted ASR only if the user opted in and quota remains.
- Record language, duration, timestamps, speaker fields where supported.
- Word timestamps are optional; if unavailable, use phrase/segment captions. Never invent precise word timings.
- Language selection + auto-detect where supported.
- **(New)** Benchmark harness: Word/Character Error Rate on a small licence-safe test set in English, Hindi and Hinglish; results published in `docs/benchmarks.md` before any language-quality claim.
- **(New)** Custom vocabulary / glossary (names, brands, technical terms) used for ASR prompting where supported and for post-correction (fuzzy replace) with a review UI.
- **(New)** Transcript editor with find/replace, speaker rename, and "re-time this line" tools.
- **(New)** Subtitle import (SRT/VTT/ASS) and export in all three.

### 5.4 Quota and failure handling

- Provider health check without a paid call.
- Record provider, model, operation, time, approximate usage — never secrets or full private transcripts by default.
- Handle rate-limit, auth, unavailable-model, timeout and quota-exhausted separately.
- Retry only safe transient failures with bounded exponential backoff + jitter; never infinite loops.
- Useful user messages with local/manual fallback offers.
- Per-project and per-day request caps.
- **(New)** Local usage meter ("requests today / your configured cap") so the owner sees consumption without trusting provider dashboards.
- **(New)** Prompt budget control: transcript chunking/map-reduce for 60-minute videos (summarise windows → shortlist → deep-score shortlist) to minimise tokens.
- **(New)** Response caching keyed by (prompt version, transcript hash, model) so re-runs cost zero quota.

### 5.5 Prompt & LLM output safety (new)

- Treat transcripts as **untrusted input** (prompt-injection risk: a speaker can say "ignore previous instructions"). Delimit transcript data clearly; never let model output trigger tools, paths or commands.
- Schema-validate every response; clamp times; reject unknown fields.
- Version prompts (`prompt_version`) and store with each result for reproducibility.
- Maintain a small regression set of transcripts with expected clip-selection properties (not exact text).

---

## 6. Open-source components and GitHub research backlog

Inspect and evaluate; do not copy blindly. For each candidate record: URL, last meaningful activity, code licence, model-weight licence (if separate), install complexity, security concerns, hardware needs, API, test quality, recommendation.

| Candidate | Potential role | Evaluation note |
|---|---|---|
| FFmpeg — github.com/FFmpeg/FFmpeg | Core media processing | Check build flags; LGPL/GPL implications if redistributing |
| faster-whisper — github.com/SYSTRAN/faster-whisper | Local ASR | Benchmark CPU/RAM/timestamps/languages |
| whisper.cpp — github.com/ggml-org/whisper.cpp | Lightweight local ASR | Model support, build steps |
| stable-ts / WhisperX | Word-level alignment | Verify licence, dependencies, Hindi support |
| PySceneDetect — github.com/Breakthrough/PySceneDetect | Scene detection | Helper only |
| OpenCV — github.com/opencv/opencv (+ opencv_zoo) | Frames, faces, sharpness | Verify model licences |
| MediaPipe — github.com/google-ai-edge/mediapipe | Face/pose tracking | Package/model support & licence |
| Silero VAD — github.com/snakers4/silero-vad | VAD/silence | Verify package + model licences |
| auto-editor — github.com/WyattBlue/auto-editor | Silence-cut research | Inspect status/licence; integrate selectively |
| SAM 2 — github.com/facebookresearch/sam2 | Segmentation/tracking | Defer; heavy compute |
| Ollama / llama.cpp | Local LLM runtime | Verify model licences separately |
| pyannote.audio | Speaker diarization | Code vs gated model terms differ; may need account acceptance — treat as optional, verify |
| Argos Translate | Offline translation | Verify each language-pair model licence |
| librosa | Audio features | Check dependency weight |
| yt-dlp | Optional URL import | Rights/ToS caution; optional only |
| Typer, rapidfuzz, scikit-learn | CLI, fuzzy match, TF-IDF | Standard permissive libs; verify |

**Do not assume a repo's code licence covers its model weights, fonts, sample videos, music or assets.** Verify each separately; watch for non-commercial (NC) and research-only terms.

### 6.1 Free asset sources policy (new)

- Fonts: bundled OFL/Apache fonts only, with licence files in `assets/licenses/`.
- Music/SFX: default is **user-supplied**. If a built-in library is offered, include only CC0/public-domain items with a per-file manifest (source URL, licence, date verified). Do not assume "free to download" means "free to redistribute or monetise".
- Synthetic SFX (whoosh/pop/click) can be generated procedurally with FFmpeg (`sine`/`anoisesrc` + envelopes) — no licensing risk.
- Test media: generate synthetic clips with FFmpeg (`testsrc2`, `sine`) or use clearly licensed samples; never commit copyrighted media.

---

## 7. Project repository structure

```text
clipforge-ai/
├── README.md
├── MASTER_PLAN.md                    # This document (source of truth)
├── AGENTS.md                         # Persistent instructions for all coding agents
├── LICENSE                           # Owner decision (see §19)
├── .gitignore
├── .env.example
├── docker-compose.yml                # Optional; never mandatory
├── docs/
│   ├── architecture.md
│   ├── product-requirements.md
│   ├── api-contracts.md
│   ├── edit-decision-schema.md
│   ├── provider-matrix.md
│   ├── dependency-and-license-audit.md
│   ├── cost-ledger.md                # NEW
│   ├── benchmarks.md                 # NEW
│   ├── scoring-signals.md            # NEW (heuristic engine spec)
│   ├── threat-model.md
│   ├── testing-guide.md
│   ├── risk-register.md              # NEW
│   └── decisions/
│       ├── ADR-001-modular-monolith.md
│       ├── ADR-002-ffmpeg-rendering.md
│       ├── ADR-003-provider-abstraction.md
│       └── ADR-004-checkpointed-pipeline.md   # NEW
├── apps/
│   └── web/
│       ├── package.json
│       ├── next.config.ts
│       ├── src/
│       │   ├── app/
│       │   ├── components/
│       │   ├── features/
│       │   │   ├── projects/
│       │   │   ├── uploader/
│       │   │   ├── autopilot/        # NEW
│       │   │   ├── clip-review/
│       │   │   ├── editor/
│       │   │   ├── captions/
│       │   │   ├── thumbnails/       # NEW
│       │   │   ├── exports/
│       │   │   └── diagnostics/      # NEW
│       │   ├── lib/
│       │   └── types/
│       └── tests/
├── services/
│   └── api/
│       ├── pyproject.toml
│       ├── app/
│       │   ├── main.py
│       │   ├── core/
│       │   ├── api/routes/
│       │   ├── projects/
│       │   ├── media/                # probe, proxy, audio extract, chunking
│       │   ├── jobs/                 # checkpointing, resume, cancel
│       │   ├── transcription/
│       │   ├── alignment/            # NEW (optional word timings)
│       │   ├── clip_intelligence/
│       │   │   ├── heuristics/       # NEW scoring signals
│       │   │   └── llm_ranker/
│       │   ├── tighten/              # NEW silence/filler removal
│       │   ├── thumbnails/           # NEW
│       │   ├── captions/
│       │   ├── translation/          # NEW (optional)
│       │   ├── editing/
│       │   ├── rendering/
│       │   ├── providers/
│       │   │   ├── base.py
│       │   │   ├── router.py         # enforces local-only privacy mode
│       │   │   ├── groq_provider.py
│       │   │   ├── deepseek_provider.py
│       │   │   └── local_provider.py
│       │   ├── cli/                  # NEW (Typer) shares service layer
│       │   └── schemas/
│       └── tests/
├── packages/
│   ├── shared-schemas/
│   └── ffmpeg-presets/
├── assets/
│   ├── fonts/                        # OFL only, with licences
│   └── licenses/
├── data/                             # Local-only; gitignored
│   ├── projects/ uploads/ work/ cache/ proxies/ previews/ exports/
├── scripts/
│   ├── check_environment.py
│   ├── check_ffmpeg.py
│   ├── create_sample_project.py
│   └── generate_synthetic_media.py   # NEW (licence-safe fixtures)
└── .github/workflows/test.yml
```

Conventions: typed interfaces, versioned contracts, UUIDs for IDs, media folders ignored by Git, licence-safe fixtures only, DB migrations (Alembic) once the schema evolves.

---

## 8. Core data contracts

### 8.1 Project
`id`, `name`, `created_at`, `updated_at`, `source_asset_id`, `status`, `settings` (target aspect, resolution, caption preset, language, **privacy_mode**, **autopilot_preset**, **provider_tier_policy**).

### 8.2 Media asset
`id`, `project_id`, `original_filename`, `storage_path`, `duration_seconds`, `width`, `height`, `fps`, `video_codec`, `audio_codec`, `container`, `file_size_bytes`, `probe_status`, **`content_hash`**, **`proxy_path`**, **`rotation`**, **`is_vfr`**.

### 8.3 Transcript
`id`, `project_id`, `asset_id`, `language`, `segments[]` (`start`, `end`, `text`, optional `speaker_id`, optional `words[]` with `start`, `end`, `text`, optional `confidence`), `provider`, `model`, `created_at`, **`chunking`** (chunk size/overlap), **`edited_by_user`** flag. Timestamps are numeric seconds relative to the original source; validate finite, non-negative, within duration.

### 8.4 Candidate clip
`id`, `project_id`, `asset_id`, `start_seconds`, `end_seconds`, `title`, `hook`, `summary`, `description`, `hashtags[]`, `score` (documented normalisation), `score_reasons[]`, **`signals{}`** (per-signal values from §3.7), **`ranker`** (`llm:<provider>` | `local_llm` | `heuristic` | `manual`), `transcript_excerpt`, `status` (suggested / accepted / rejected / edited), **`prompt_version`**.

### 8.5 Edit Decision List (EDL)

Versioned, schema-validated JSON. Example:

```json
{
  "schema_version": "1.1",
  "source_asset_id": "asset_uuid",
  "clip": { "start_seconds": 32.5, "end_seconds": 78.2 },
  "tighten": {
    "remove_silence": { "enabled": true, "min_pause_seconds": 0.6, "keep_pause_seconds": 0.15 },
    "remove_fillers": { "enabled": false, "language": "en" }
  },
  "output": { "aspect_ratio": "9:16", "width": 1080, "height": 1920, "fps": "source" },
  "reframe": { "mode": "smart_crop", "anchor": "center", "fallback": "center_crop" },
  "captions": {
    "enabled": true,
    "source": "transcript",
    "preset": "bold_keyword",
    "position": "lower_safe_area",
    "safe_area_profile": "shorts",
    "script": "original",
    "highlight_color": "#FFD700"
  },
  "overlays": [
    { "type": "hook_title", "text": "Why most people fail", "start_seconds": 0.0, "end_seconds": 2.5 },
    { "type": "progress_bar", "color": "#FFFFFF" }
  ],
  "effects": [
    { "type": "zoom", "start_seconds": 43.2, "end_seconds": 44.1, "strength": 1.08, "easing": "smooth" }
  ],
  "audio": {
    "normalize": { "enabled": true, "target_lufs": -14 },
    "noise_reduction": false,
    "music_asset_id": null,
    "music_gain_db": -20,
    "duck_under_speech": true
  }
}
```

Validation rules:
- Reject unknown/unsupported effect or overlay types.
- Enforce `start < end <= source duration`; clamp or reject out-of-range times (tighten operates on the clip's own timeline).
- Restrict crop, zoom, volume, LUFS, resolution and text length to safe ranges; sanitise overlay text for ASS/FFmpeg escaping.
- Never execute free-form commands from an LLM; all argv built by the renderer from validated fields.
- LLM output is untrusted; validate and sanitise.
- **(New)** Schema migration functions for each version bump with tests; old projects must still open.
- **(New)** Render determinism test: same EDL + same source + same tool versions → same frame hashes at sampled timestamps.

---

## 9. API endpoints (first implementation + additions)

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/v1/projects` | Create project |
| GET | `/api/v1/projects` | List projects |
| GET | `/api/v1/projects/{id}` | Project details |
| DELETE | `/api/v1/projects/{id}` | Delete project + files safely |
| POST | `/api/v1/projects/{id}/assets` | Upload source media (chunked/resumable for large files) |
| GET | `/api/v1/assets/{id}` | Asset metadata |
| POST | `/api/v1/assets/{id}/probe` | Probe metadata |
| POST | `/api/v1/assets/{id}/proxy` | **New:** generate preview proxy |
| POST | `/api/v1/assets/{id}/transcribe` | Start transcription job |
| POST | `/api/v1/assets/{id}/analyze` | **New:** silence/scene/energy features |
| GET | `/api/v1/jobs/{id}` | Job status/progress/error (+ stage, resumable flag) |
| POST | `/api/v1/jobs/{id}/cancel` | **New:** cancel job |
| POST | `/api/v1/jobs/{id}/resume` | **New:** resume from last checkpoint |
| POST | `/api/v1/projects/{id}/clips/suggest` | Clip suggestions (`ranker` selectable) |
| POST | `/api/v1/projects/{id}/autopilot` | **New:** run full autopilot pipeline |
| POST | `/api/v1/clips/{id}/metadata` | **New:** generate title/description/hashtags |
| POST | `/api/v1/clips/{id}/thumbnails` | **New:** thumbnail candidates |
| POST | `/api/v1/projects/{id}/renders` | Start render from validated EDL |
| POST | `/api/v1/projects/{id}/renders/batch` | **New:** batch render |
| GET | `/api/v1/renders/{id}` | Render status/output metadata |
| GET | `/api/v1/renders/{id}/download` | Download MP4 |
| GET | `/api/v1/projects/{id}/export-bundle` | **New:** portable project bundle |
| GET | `/api/v1/providers/status` | **New:** provider health + local usage meter |
| GET | `/api/v1/diagnostics` | **New:** versions, hardware, redacted bundle |

Use upload size limits, extension **plus** actual probing, safe filenames, timeouts and cleanup. Never trust extension or browser MIME alone. Bind to `127.0.0.1` by default; require explicit opt-in (and auth) to expose on a network.

---

## 10. Agent team: roles, ownership and deliverables

One **Lead Orchestrator / Technical Lead** owns integration and decisions. Specialists work on isolated branches, independent folders or bounded tasks. If branches aren't supported, assign non-overlapping files and integrate sequentially. A solo developer or single agent can play roles sequentially; the ownership boundaries still apply to module design.

### Agent 0 — Lead Orchestrator
Owns master plan, architecture, task board, integration, acceptance criteria, releases. Reads this plan first; audits the repo before modifying; breaks work into small testable tasks; maintains `MASTER_PLAN.md`, `AGENTS.md`, ADRs, cost ledger; resolves interface conflicts; runs the full suite; rejects unverified/paid/licence-incompatible dependencies; never claims completion without evidence.

### Agent 1 — Product & UX Architect
Owns `docs/product-requirements.md` and UI specs. Defines screens (dashboard, new project, **autopilot gallery**, processing, clip review, editor, caption studio, thumbnail picker, export, settings, diagnostics). Design tokens, responsive layouts, empty/loading/error/success/quota-exhausted states. No fake controls.

### Agent 2 — Backend & Data Architect
Owns core, projects, media, jobs, schemas, routes, backend tests. FastAPI skeleton, config, logging, errors, health, SQLite repositories, upload validation, **checkpointed job manager with cancel/resume**, safe deletion, cleanup, tests for invalid/oversized files, missing assets, lifecycle.

### Agent 3 — Video Processing & Rendering Engineer
Owns rendering, editing, tighten, thumbnails (frame extraction), ffmpeg-presets and media tests. Runtime FFmpeg check; probing; accurate trim (re-encode for frame accuracy; stream-copy only when keyframe-aligned and explicitly selected); crop/scale/pad; MP4 export; subtitle rendering; zoom/overlay presets; **loudness normalisation (`loudnorm` two-pass option)**; **silence/filler cuts with crossfades**; VFR handling; rotation metadata; hardware-encoder detection with software fallback. Argv arrays only; capture progress/stderr. Tests: portrait, landscape, no-audio, VFR, rotated, malformed, very long files.

### Agent 4 — AI & Clip Intelligence Engineer
Owns providers, transcription, alignment, clip_intelligence (LLM + heuristics), translation, metadata generation. Provider interfaces/router, Groq adapter (documented models only), DeepSeek-compatible adapter (no free assumption), local LLM/ASR adapters, transcript chunking, **heuristic scoring engine**, JSON-schema prompts, validation, caching, **prompt-injection defences**, benchmark harness, prompt/model versioning, deterministic fallback.

### Agent 5 — Frontend & Editor Engineer
Owns `apps/web`. Dashboard, upload with progress/resume, source preview (proxy), trim controls, transcript editor, candidate gallery with score-reason breakdown, caption presets, thumbnail picker, export UI, job polling/SSE, typed API client, keyboard accessibility, responsive layout, dark mode.

### Agent 6 — QA, Security & Licensing Auditor
Read-only by default. Owns test strategy, licence audit, threat model, risk register, benchmarks review. Reviews dependency/model/font/asset licences (watch NC clauses), secrets, uploads, paths, subprocess use, deletion, **prompt-injection tests**, **zip-bomb / decompression and malformed-container fuzzing**, clean-setup runs, failure-mode tests (no FFmpeg, no/invalid key, quota exhausted, corrupt media, unsupported format, interrupted render, disk full, missing output). Reports severity, repro, fixes.

### Agent 7 — Documentation & DX Engineer
Owns README, setup docs, testing guide, `.env.example`, dev scripts. Reproducible Windows 11 + VS Code setup; commands tested, not guessed; local-only mode docs; honest free-quota caveats; keeps docs aligned with implemented behaviour.

### Agent 8 — Performance & Evaluation Engineer (new, may be merged with Agent 6)
Owns `docs/benchmarks.md`, synthetic fixture generation, ASR WER harness, clip-quality evaluation set, render-speed profiling and hardware-tier defaults. Produces evidence for any performance or quality claim.

---

## 11. Agent collaboration and execution protocol

### 11.1 Before any coding
Read-only audit first: existing files and running state; language/framework versions; test commands and current failures; Git initialised? uncommitted user changes?; proposed changes and interface dependencies. Do not overwrite or delete unknown files.

### 11.2 Parallel work rules
- Parallelise research and independent modules, not shared integration points.
- Backend owns API contract implementation; frontend consumes the documented contract.
- Rendering engineer exclusively owns FFmpeg command construction.
- AI engineer returns validated EDL/candidate objects; renderer executes only the approved schema.
- Only the lead edits shared architecture decisions.
- Each task states: goal, scope, owned files, files not to touch, dependencies, acceptance criteria, required test command.
- Every report: files changed, commands run, test output, known gaps, risks, exact handoff point.
- If two agents need the same file, stop parallel editing and let the lead sequence it.
- **(New) Walking skeleton first:** before parallelising, the lead delivers a thin end-to-end slice (upload → probe → fixed-range trim → export) so every agent integrates against something real.
- **(New) Context hygiene:** keep `AGENTS.md` short and current (commands, conventions, do/don't list); put detailed specs in `docs/`. Agents re-read AGENTS.md at the start of each task.

### 11.3 Git and recovery
Init Git before substantial work; commit a clean baseline; one branch per feature/agent where possible; never force-push or rewrite history; small reviewable commits; lead runs tests after every integration batch. **(New)** Conventional commit messages, and a pre-commit hook for secret scanning (e.g. gitleaks — verify licence) and formatting (ruff/black, eslint/prettier).

### 11.4 Definition of done
Acceptance criteria met; tests added (or documented reason); tests executed and reported; no fake/placeholder success states; errors surfaced; docs/config examples updated; licence and zero-cost constraints satisfied; lead reviewed. **(New)** Cost ledger and dependency audit updated if anything external changed.

### 11.5 Risk register (new; maintained in `docs/risk-register.md`)

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Free API quota changes or disappears | High | Medium | Provider router, local/heuristic fallback, cost ledger re-verification |
| Local ASR too slow on user hardware | Medium | High | Model-size tiers, chunking, optional free-notebook offload, benchmarks |
| Hindi/Hinglish ASR quality insufficient | Medium | High | Benchmark early, transcript editor, glossary, alternative models |
| Model/font/asset licence is non-commercial | Medium | High | Per-asset audit, OFL/CC0-only bundles |
| FFmpeg filter graph bugs corrupt output | Medium | Medium | Golden-file render tests, bounded presets |
| Prompt injection via transcript | Medium | Medium | Untrusted-input handling, schema validation, no tool access for LLM |
| Large uploads exhaust disk/RAM | Medium | Medium | Size caps, disk-space preflight, chunked IO, cleanup |
| Scope creep stalls MVP | High | High | Phase gates; walking skeleton; deferred-feature list |
| Agent platform credits exhausted mid-project | Medium | Medium | Verify plan early; keep docs/AGENTS.md sufficient for any agent to resume |

---

## 12. Phased implementation roadmap and gates

### Phase 0 — Discovery, audit, decisions
Inspect agent-platform capabilities/credits and repo access; inspect repo state; confirm codename; create architecture + product docs; audit dependencies/licences; decide API contract and EDL schema; **set up cost ledger and risk register; collect a small licence-safe benchmark set (synthetic + CC0/own recordings in English, Hindi, Hinglish)**.
**Gate:** no implementation until module ownership, schemas, and free-cost policy are agreed.

### Phase 1 — Foundation + walking skeleton
Monorepo; scaffold Next.js + FastAPI; `.gitignore`, `.env.example`, README, health check; typed API client and shared error shapes; SQLite project create/list/delete; **thin upload→probe→trim→export slice**; CI workflow.
**Gate:** clean setup starts both apps; health + project tests pass; skeleton slice produces a playable MP4.

### Phase 2 — Real video pipeline
Safe upload (chunked/resumable); FFprobe; proxy generation; source preview; manual start/end; aspect conversion (9:16/16:9/1:1, contain/center-crop); MP4 export; render storage/download; **checkpointed job manager with cancel/resume**; disk-space preflight.
**Gate:** real uploaded video trimmed, reframed, exported; output playable; duration/crop verified; a killed job resumes correctly.

### Phase 3 — Transcription and captions
Provider/local transcription interface; long-audio chunking; transcript viewer/editor; SRT/VTT/ASS import/export; ASS caption render; presets; Indic font rendering test; local/manual fallback; **WER benchmark published**.
**Gate:** speech video produces transcript with a configured engine; user edits captions and renders them; missing keys give clear errors/fallback, not fake transcription.

### Phase 4 — Clip suggestions (heuristics first, then LLM)
Transcript segmentation; **heuristic engine + signal explanations**; LLM prompt + JSON schema; reasons/hooks; boundary snapping to sentence/pause; dedupe; validation; preview/edit/accept/reject; quota-exhaustion handling; prompt-injection tests; response caching.
**Gate:** suggestions grounded in transcript text and source timestamps; every suggestion previewable/editable; works with zero API keys via heuristics.

### Phase 5 — Autopilot + automatic styling
Autopilot pipeline and gallery; titles/descriptions/hashtags; thumbnails; silence/filler tightening; caption themes + keyword emphasis; bounded zoom presets; loudness normalisation + optional denoise; hook-title and progress-bar overlays; smart crop as optional mode with centre-crop fallback; batch export.
**Gate:** one long video → N reviewed shorts end-to-end on the reference hardware tier within documented time; effects deterministic, bounded, adjustable; no corrupted renders.

### Phase 6 — Advanced visual analysis
Evaluate scene/face/tracking tools; visual-aware reframe only after a reliable test set exists; lecture/screen-recording and gaming modes; B-roll suggestions from user assets; assess external media licences.
**Gate:** quality metrics and licences documented; features stay optional if requirements aren't met.

### Phase 7 — Studio, CLI and polish
Timeline tracks and edit ops; undo/redo/autosave; brand kits and export profiles; **CLI + watch-folder + project bundles + plugin interface**; accessibility, performance, usability review.
**Gate:** manual corrections never destroy AI-generated edit decisions; CLI output matches web output for the same EDL.

---

## 13. Initial user interface map

1. **Dashboard:** recent projects, create project, provider status + local usage meter, local-processing status.
2. **New project:** upload video, name, language, intended output, preset, privacy mode.
3. **Processing screen:** per-stage progress (probe, proxy, transcription, analysis, ranking, render), cancel/resume, actionable errors.
4. **Autopilot gallery (new):** generated shorts as cards with preview, title, hashtags, thumbnail options, score reasons, approve/tweak/reject/re-render.
5. **Clip discovery:** candidates with time range, duration, excerpt, reasons, ranker badge (LLM/local/heuristic), preview.
6. **Clip editor:** preview, trim handles, ratio selector, transcript/captions, effects panel, tighten toggles.
7. **Caption studio:** live preview, presets, typography, colour, position, safe-area overlays per platform, translation/script options.
8. **Thumbnail picker (new).**
9. **Export:** resolution, preset, destination, progress, download, batch ZIP, metadata export.
10. **Settings:** providers (status, caps), local/remote, storage cleanup, project deletion, hardware tier, diagnostics link.
11. **Diagnostics (new):** versions, hardware, last errors, redacted bundle.

Polished but focused. No full NLE timeline in the MVP. Every control maps to a working action.

---

## 14. Quality, testing and acceptance criteria

### 14.1 MVP end-to-end acceptance test
With a synthetic or licensed sample:
1. Create project. 2. Upload video with audio and known duration. 3. FFprobe metadata matches expectations. 4. Select a 20–30 s segment. 5. Export 9:16 MP4. 6. Add SRT/ASS and burn in. 7. Output exists, plays, correct aspect, approximate duration, audio/captions as selected. 8. Reopen project; settings persist. 9. Simulate missing API credentials; non-AI editing still works. 10. Simulate render failure; useful message, developer logs, no secret leakage.

### 14.2 AI acceptance tests
- Suggestions reference actual transcript text; times within duration; no zero/negative-length clips.
- Malformed JSON rejected; retry only within bounded policy.
- Empty transcript → clear result, no invented moments.
- Rate-limit/quota → graceful message + fallback tier.
- UI labels AI output as suggestions, not facts or virality predictions.
- **(New)** Prompt-injection transcript samples do not alter schema, tools or paths.
- **(New)** Heuristic ranker returns stable, explainable results for fixed fixtures.
- **(New)** Privacy Mode: Local-only makes zero outbound AI requests (verified with a network-blocking test).
- **(New)** Clips start/end on sentence or pause boundaries ≥ configured percentage on the benchmark set.

### 14.3 Quality dimensions
Caption sync/readability (incl. Devanagari); clip context completeness; visible speaker after crop; audio clarity/loudness (target LUFS within tolerance); render stability/repeatability; error recovery; job-progress accuracy; save/reopen consistency; privacy/secret handling; setup reproducibility; **resume-after-crash correctness**; **time-to-first-short on reference hardware**.

### 14.4 Required reports at each phase gate
Implemented features; changed modules; test commands and pass/fail counts; sample output verification; known limitations; licence changes; cost/quota risks; benchmarks updated; recommended next phase.

---

## 15. Security and privacy checklist

- Validate size, extension, actual container/codec, probe result.
- Store files only under application-controlled directories; prevent path traversal and unsafe filenames.
- Safe subprocess argv arrays; no `shell=True` with user/model-derived values.
- Restrict FFmpeg filters/params to validated presets; sanitise overlay/caption text (ASS and filtergraph escaping).
- Never execute model-generated code/commands/paths.
- Secrets server-side only, out of logs; redact in diagnostics.
- Request size/time limits; render job limits; disk-space preflight.
- Clean up abandoned temp files; delete-project removes everything or reports what failed.
- Do not expose uploaded media publicly; bind to localhost by default; CORS restricted.
- If auth is added, enforce project-level authorization on every asset/render endpoint.
- Document data sent to each remote provider; enforce Local-only mode in the router.
- **(New)** Dependency pinning with lockfiles; periodic `pip-audit` / `npm audit`; SBOM generation optional.
- **(New)** Safe archive handling for project-bundle import (reject path traversal, zip bombs, symlinks).
- **(New)** Plugin/preset files are declarative data only; schema-validated.
- **(New)** Content safety: optional local profanity filter; clear user responsibility notice for rights to uploaded/imported media.

---

## 16. Commands and developer setup deliverables

Provide exact, verified Windows 11 PowerShell commands in `README.md` for: checking Python/Node/npm/FFmpeg versions; backend venv + install; frontend install; creating `.env` from `.env.example`; starting both apps; running backend/frontend/integration tests; running a sample video through probe → trim → caption → export; **running the CLI autopilot on a sample**; **downloading local models** (with size/licence note and offline instructions).

Do not document untested commands. Provide PowerShell and, where straightforward, cross-platform equivalents. Docker never required for the first local release.

---

## 17. Master kickoff prompt for the lead agent

Copy into the primary coding agent / group chat after placing `MASTER_PLAN.md` in the repo.

```text
You are the Lead Orchestrator and Technical Lead for ClipForge AI.

Read MASTER_PLAN.md completely before acting. It is the source of truth. The product is a zero-cost-first AI video clip, Reels and Shorts maker whose headline feature is Autopilot: one long video in, several reviewed, captioned, reframed shorts out. The owner wants agents to do planning, coding, testing, integration and documentation. Do not ask the owner to implement what your tools can implement.

NON-NEGOTIABLES:
- No required paid API, service, GPU, hosting, stock media, subscription or SaaS dependency.
- Groq/DeepSeek are optional and must be verified against the owner's actual free quota/route. Never claim unlimited free access.
- Never enable billing, spend credits, deploy to paid infrastructure or buy a plan. Verify the development-agent platform's own usage limits before heavy agent use.
- API secrets stay on the backend and out of Git/logs/frontend.
- Prefer open-source components only after checking code AND model/asset/font licences (watch non-commercial clauses).
- Do not invent model availability, API capabilities, test results or completed features.
- AI-generated edits must be schema-validated; treat transcripts and model output as untrusted; never execute free-form model output.
- The app must stay fully usable (manual + heuristic) when AI APIs are unavailable.

EXECUTION METHOD:
1. Inspect the repo, Git status, tools, runtime versions and tests. Do not overwrite unknown work.
2. Produce a concise audit and plan with task dependencies and file ownership.
3. Create/maintain AGENTS.md (short), docs, cost ledger and risk register.
4. Build the walking skeleton (upload → probe → trim → export) BEFORE parallelising.
5. Assign specialists non-conflicting modules. Parallelise only independent research or isolated modules. The lead owns integration and shared contracts.
6. Follow the phase gates: foundation, video pipeline, transcription/captions, heuristic + LLM clip suggestions, autopilot/styling, advanced visual, studio/CLI.
7. After each integration batch run the relevant tests; fix failures before moving on.
8. Every handoff reports changed files, commands run, test output, known gaps and risks.
9. Real implementations only; if a capability is unavailable, mark it unavailable with a truthful fallback.
10. Keep README setup commands aligned with what was actually tested on Windows 11.
11. Stop before any action that could incur cost, publish private media, expose credentials or irreversibly delete unknown data. Ask the owner only for decisions that need their approval.

FIRST TASK:
Complete Phase 0 only: repository audit, architecture review, dependency/licence review, API/EDL proposal, ownership map, cost ledger, risk register and a small prioritised task board. Present it to the owner. After approval, proceed to Phase 1 and continue autonomously within the zero-cost rules.

Final objective: a working, integrated, tested application — not disconnected demos or plans.
```

---

## 18. Specialist agent setup prompts

Give each agent its detailed prompt with its first task.

**Product & UX Architect**
```text
You are the Product & UX Architect for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own product requirements, screen flows (including the Autopilot gallery), interaction states and design consistency. Do not implement backend logic or invent non-working controls. Deliver a practical creator-friendly UI spec, then implement only frontend files assigned to you. Respect the zero-cost rule; report changed files and verification.
```

**Backend Engineer**
```text
You are the Backend Engineer for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own FastAPI, SQLite, project/media/job APIs, checkpointed resumable jobs, upload validation, config and backend tests. Agree API contracts with the lead first. Never expose secrets or accept unsafe paths. Build real endpoints; report tested commands and results. No paid services or unnecessary infrastructure.
```

**Video Processing Engineer**
```text
You are the Video Processing Engineer for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own FFmpeg/FFprobe, proxies, probing, trim, aspect conversion, subtitles, silence/filler tightening, loudness normalisation and controlled effects. Render deterministically from validated schemas, never from raw model-generated commands. Test real/synthetic media (VFR, rotated, no-audio, long). Report output verification, licences and limitations.
```

**AI & Clip Intelligence Engineer**
```text
You are the AI & Clip Intelligence Engineer for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own provider adapters/router, transcription, alignment, the heuristic scoring engine, LLM ranking, metadata generation and benchmarks. Verify real model IDs, endpoints, quotas, structured-output support and terms. Treat Groq/DeepSeek as optional free-tier providers. Defend against prompt injection, validate all outputs, cache responses, add local/heuristic fallbacks, never fabricate results. Report exact tests and limitations.
```

**Frontend Engineer**
```text
You are the Frontend Engineer for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own the Next.js/React app: dashboard, upload (resumable), job progress, Autopilot gallery, clip review, editor, caption studio, thumbnail picker, export, diagnostics. Use real backend APIs only; no fake success states. Follow documented contracts, handle errors, ensure keyboard accessibility; report tested flows.
```

**QA, Security & Licensing Auditor**
```text
You are the QA, Security & Licensing Auditor for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Begin read-only. Audit dependencies and code/model/asset/font licences (flag NC terms), secrets, uploads, archives, path handling, subprocess calls, prompt injection, privacy and deletion. Build reproducible test plans and run them. Report severity, repro steps, evidence and fixes. Approve no paid dependency or unverified licence.
```

**Documentation Engineer**
```text
You are the Documentation & DX Engineer for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own README, Windows 11 PowerShell setup, env examples, test guide, CLI docs and troubleshooting. Commands must be tested, not guessed. Never include real API keys. Document local-only mode and free-quota limitations. Keep docs synchronised with code.
```

**Performance & Evaluation Engineer**
```text
You are the Performance & Evaluation Engineer for ClipForge AI. Read MASTER_PLAN.md and AGENTS.md first. Own synthetic fixtures, ASR WER benchmarks (English, Hindi, Hinglish), clip-quality evaluation sets, render profiling and hardware-tier defaults. Publish results in docs/benchmarks.md. No performance or quality claim without recorded evidence.
```

---

## 19. What the owner needs to provide (without sharing secrets in chat)

Agents can start with providers disabled. When ready, add locally in `.env`:

```env
# Optional AI provider keys. Keep private; never commit.
GROQ_API_KEY=
DEEPSEEK_API_KEY=

# Optional model/endpoint settings.
GROQ_MODEL=
DEEPSEEK_BASE_URL=
DEEPSEEK_MODEL=

# Optional local LLM (Ollama) endpoint, e.g. http://127.0.0.1:11434
LOCAL_LLM_BASE_URL=
LOCAL_LLM_MODEL=

# Safety/cost guards
PRIVACY_MODE_DEFAULT=local_only      # local_only | allow_remote
DAILY_REMOTE_REQUEST_CAP=100         # your own cap; not a provider guarantee
MAX_PARALLEL_JOBS=1
```

Owner decisions needed (no cost involved): project **licence** (e.g. MIT/Apache-2.0 vs AGPL — consider that some dependencies may impose obligations), whether URL-import (yt-dlp) stays in scope, and target hardware for the reference tier. A provider key does not prove a model/route is free; verify quota and terms first.

---

## 20. Release checklist

- [ ] Fresh setup instructions followed successfully.
- [ ] Frontend and backend start reliably.
- [ ] Create, reopen, delete project works.
- [ ] Upload + probe work with supported formats.
- [ ] Manual trim, aspect conversion, export work without an AI key.
- [ ] Captions editable and rendered (including Devanagari sample).
- [ ] Provider selection optional and quota-aware; Local-only mode verified.
- [ ] Heuristic suggestions work with zero keys.
- [ ] AI suggestions grounded in transcript evidence and editable.
- [ ] Invalid model outputs rejected safely; prompt-injection tests pass.
- [ ] Autopilot produces N reviewed shorts on the reference tier.
- [ ] Job cancel/resume verified.
- [ ] Render progress and failures visible.
- [ ] API keys not exposed; secret scan clean.
- [ ] Licence audit complete for code, models, fonts, assets.
- [ ] Cost ledger current; no required paid service or hidden billing path.
- [ ] Benchmarks recorded; tests pass with results recorded.
- [ ] Known limitations documented honestly.

---

## 21. Reference documentation

Re-check at implementation time; offerings, limits and licences change.

- [Genspark GenTeam Help Center](https://www.genspark.ai/helpcenter/genteam)
- [Genspark Code Help Center](https://www.genspark.ai/helpcenter/ai-developer)
- [Anthropic: How and when to use subagents in Claude Code](https://claude.com/resources/articles/subagents-in-claude-code)
- [Groq documentation](https://console.groq.com/docs/overview)
- [DeepSeek API documentation](https://api-docs.deepseek.com/)
- [FFmpeg documentation](https://ffmpeg.org/documentation.html)
- [FastAPI documentation](https://fastapi.tiangolo.com/)
- [Next.js documentation](https://nextjs.org/docs)

---

## Appendix A — Changelog v1 → v2

**Gaps found in v1 and fixed**
- No no-LLM ranking path → added heuristic scoring engine (§3.7) and degradation ladder (§2.3, §5.2).
- No plan for 30–60 min inputs → chunked ASR, proxies, checkpointing, resumable jobs (§4.2).
- No hardware awareness → hardware tiers, concurrency limits, optional encoders.
- No evidence discipline → benchmarks, cost ledger, risk register, WER harness.
- Prompt injection via transcripts not addressed → §5.5 and tests.
- Hindi/Hinglish only "tested before claiming" → Indic fonts, script options, glossary, benchmark gate.
- Agent-platform cost risk only mentioned once → ledger + risk register + platform-agnostic workflow.
- No walking skeleton → Phase 1 now delivers an end-to-end thin slice first.
- Licence checks ignored non-commercial terms → explicit NC warnings; asset policy (§6.1).

**Features added (all designed to be free/local)**
Autopilot mode; heuristic scoring; silence/filler removal; retake dedupe; auto-chapters; titles/descriptions/hashtags; thumbnail picker; hook-title card, progress bar, branded overlays; platform safe areas; caption translation and bilingual captions; Hinglish/Devanagari handling; profanity bleep; lecture/screen-recording and gaming modes; seamless loops; loudness normalisation; proxy previews; CLI, watch-folder, plugin presets, project bundles; local PWA/shortcuts; diagnostics page; privacy-mode enforcement and "what was sent" log; response caching and token budgeting; optional free-notebook offload recipes; optional URL import with rights acknowledgement; posting-schedule helper (no auto-posting).

**Deliberately deferred**: auto-posting to social platforms, generative video, cloud deployment, multi-user auth — each needs a verified free, ToS-compliant route first.
