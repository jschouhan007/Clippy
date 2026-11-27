# ClipForge AI / ViralCut — Analysis of the Existing Project

> Research deliverable for the orchestrated project whose end goal is:
> *"make the best AI-based clip maker (ClipForge AI / Vir) by studying and porting capabilities from the supoclip repo."*
>
> This document is **research only**. No source code was modified. It captures the *as-implemented* state of the repository at `d:/All Projects/Vir`.

---

## 1. Project Purpose and Architecture Summary

### 1.1 What the project is

**ClipForge AI** (internal package codename **`viralcut`**, version `0.1.0`, schema version `1.0.0`) is a **local-first, zero-cost, Windows 11-first** AI short-form video maker.

Its purpose: turn a single long source video (podcast, lecture, interview, YouTube download) into **N vertical 9:16 clips** (`1080x1920`, sub-60s) that are ready for TikTok / Reels / Shorts — with intelligent moment selection, smart speaker tracking, burned captions, social metadata, and automated quality checks.

### 1.2 Product principles (from `AGENTS.md`, non-negotiable)

1. **Zero-Cost First** — no required paid APIs, subscription services, or cloud GPUs.
2. **Never Overwrite Source** — source video is never re-encoded in place or altered.
3. **Engine-Independent Edit Plan** — AI decisions serialize to a Pydantic `EditPlan`, never raw shell strings.
4. **Resumable Operations** — every pipeline stage checks `StageCache` and skips completed work.
5. **Windows 11 Compatibility** — FFmpeg paths properly escaped via `escape_ffmpeg_filter_path`.
6. **No Mocking in Production** — tests may mock external services; production paths execute real logic.

### 1.3 Technology stack

| Layer | Technology |
|---|---|
| Backend language | Python 3.11+ |
| Backend framework | FastAPI + Uvicorn |
| Contracts / validation | Pydantic v2 (`extra="forbid"` on pipeline models) |
| Persistence | SQLAlchemy 2 ORM + SQLite |
| Media engine | FFmpeg / ffprobe via `static-ffmpeg` |
| Speech-to-text | faster-whisper (local) + Groq Cloud Whisper (optional) |
| LLM | provider-neutral router (OpenAI-compatible / Ollama / OpenRouter) |
| Vision | OpenCV (cv2) Haar-cascade face detection |
| Frontend | Next.js 14 App Router + React 18 + TypeScript + Tailwind CSS |
| Frontend API glue | Next.js rewrites `/api/v1/*` → `http://127.0.0.1:8000/api/v1/*` |

### 1.4 High-level architecture

```mermaid
flowchart TB
    subgraph Frontend[Next.js apps/web]
        UI[Workspace UI pages and components]
        APICLIENT[lib/api.ts typed client]
        AIRT[api/ai/nemotron route]
    end

    subgraph Backend[FastAPI backend src/viralcut]
        API[api routes: projects clips renders system health]
        ORCH[autopilot orchestrator]
        CLI[cli.py run and doctor]
        subgraph Stages[Resumable Pipeline Stages]
            ING[IngestStage]
            TRX[TranscriptionStage]
            CAND[CandidateStage]
            RANK[RankStage]
            REND[RenderStage]
            QA[QAStage]
        end
        CORE[core: schemas config cache hashing ffmpeg paths logging]
        DB[projects/db.py SQLAlchemy SQLite]
    end

    FFMPEG[FFmpeg and ffprobe]
    WHISPER[faster-whisper or Groq]
    LLM[LLM provider or heuristic fallback]

    UI --> APICLIENT --> API
    UI --> AIRT
    API --> ORCH --> Stages
    CLI --> Stages
    Stages --> CORE
    Stages --> DB
    REND --> FFMPEG
    TRX --> WHISPER
    RANK --> LLM
```

### 1.5 Component / module map

```mermaid
flowchart LR
    subgraph core
        schemas
        config
        cache
        hashing
        paths
        ffmpeg
        logging
        doctor
    end
    subgraph ingest
        probe
        audio
        downloader
        proxy
        ingest_stage[stage]
    end
    transcribe[transcription] --> whisper
    transcribe --> groq
    transcribe --> tstage[stage]
    subgraph intelligence
        segmenter
        candidates
        scoring
        scoring_rules
        llm
        diversity
        metadata
        istage[stage]
    end
    subgraph vision
        face_tracker
    end
    subgraph editing
        plan
        render
        captions
        punch_in
        tightener
        emojis
        estage[stage]
    end
    subgraph quality
        validator
        qstage[stage]
    end
    subgraph projects
        db
    end
    subgraph api
        app
        routes
    end
    workers --> queue
    workers --> wstage[stage]
```

---

## 2. Detailed Module-by-Module Breakdown

Status legend: **Implemented** = real logic, exercised by tests; **Partial** = works but has unwired options or missing integrations; **Stub** = placeholder / not consumed by any caller; **Stale docs** = docstrings/README disagree with reality.

### 2.1 `backend/src/viralcut/__init__.py`

- **Responsibility:** Package root; exposes `__version__ = "0.1.0"` and `SCHEMA_VERSION = "1.0.0"`.
- **Status:** Implemented. **Stale docs** — module docstring implies stages are "implemented in later subtasks", which is no longer true.

### 2.2 `core/` — cross-cutting foundations

#### `core/schemas.py` (302 lines) — *the engine-independent contracts*
- **Responsibility:** All versioned Pydantic models shared across stages.
- **Key symbols:** `StrictModelConfig = ConfigDict(extra="forbid")`; constants `DEFAULT_ASPECT_RATIO="9:16"`, `DEFAULT_WIDTH=1080`, `DEFAULT_HEIGHT=1920`, `DEFAULT_MAX_DURATION=180.0`, `DEFAULT_CAPTION_STYLE_REF="default"`; `Seconds = Annotated[float, Field(ge=0.0)]`.
- **Models:** `CropStrategy(StrEnum)` = CENTER/PAD/SMART_FACE/AUTO; `MediaInfo`; `TranscriptWord`; `TranscriptSegment`; `Transcript`; `Scene`; `CandidateClip`; `CropBox`; `CropKeyframe`; `ClipEditInstruction`; `EditPlan`; `RenderStatus(StrEnum)` = PENDING/RUNNING/DONE/FAILED/CANCELLED; `RenderJob`; `QACheck`; `QAReport`; `AspectRatio = Literal["9:16","1:1","4:5"]`.
- **Status:** Implemented.

#### `core/config.py` — *strongly-typed runtime settings*
- **Responsibility:** Pydantic-Settings config, env prefix `VIRALCUT_`, `.env` file, `extra="ignore"`.
- **Key symbols:** `Settings`; validators `_normalise_log_level`, `_strip_whitespace`, `_expand_path`; resolvers `resolved_app_data_dir` / `resolved_cache_dir` / `resolved_temp_dir` / `resolved_log_dir` / `resolved_projects_dir` / `resolved_exports_dir` / `resolved_whisper_model_dir` (= `cache/whisper`) / `resolved_database_url` (= `appdata/viralcut.db`); `get_settings()` (`lru_cache`); `reset_settings_cache()`.
- **Notable defaults:** `local_only=True`; `whisper_provider="auto"` (`auto`/`faster-whisper`/`groq`); `whisper_model_size="small"`; `llm_provider="none"`; `llm_weight=0.45`; `openrouter_model="nvidia/nemotron-3-ultra-550b-a55b:free"`; `clip_count=5`; `clip_min_duration=15.0`; `clip_max_duration=50.0`; `clip_max_overlap_ratio=0.25`; `clip_similarity_threshold=0.6`.
- **Status:** Implemented.

#### `core/cache.py` — *content-addressed stage cache*
- **Responsibility:** Deterministic JSON artifact cache keyed by pipeline identity.
- **Key symbols:** `CacheKey` (frozen: `source_hash`, `stage_name`, `stage_version`, `params_hash`) with `from_params` (canonical JSON hash), `digest()`, `as_dict()`, `relative_path()`; `StageCache(dir)` with `get`/`set`/`exists`/`delete`/`clear`.
- **Status:** Implemented.

#### `core/hashing.py`
- **Key symbols:** `hash_file`, `hash_bytes`, `hash_text`, `hash_dict` (order-independent), `hash_payload`.
- **Status:** Implemented.

#### `core/paths.py` — *Windows-safe path handling*
- **Key symbols:** `default_paths()`, `AppPaths`, `resolve_paths`, `sanitize_name` (strips illegal chars, neutralises Windows reserved names like `CON`→`_CON`, strips leading dots to defuse `../`), `project_dir`, `ensure_project_dir`, `project_artifact_path`.
- **Status:** Implemented.

#### `core/ffmpeg.py` — *binary resolution + runners*
- **Responsibility:** Locate FFmpeg/ffprobe (env → PATH → static-ffmpeg), run them with captured stderr.
- **Key symbols:** `ResolvedBinary`, `FFmpegTools`, `FFmpegNotFoundError`, `FFmpegExecutionError` (keeps `returncode`, `stderr`), `resolve_ffmpeg`, `resolve_ffprobe`, `run_ffmpeg`, `run_ffprobe`, `clear_ffmpeg_cache`.
- **Status:** Implemented.

#### `core/logging.py`
- **Key symbols:** `configure_logging(settings=None, *, force=False, log_dir=None)` (idempotent), console + `RotatingFileHandler` (`viralcut.log`, 5 MB, 3 backups); `get_logger(name)`.
- **Status:** Implemented.

#### `core/doctor.py`
- **Responsibility:** Environment diagnostics (used by `viralcut doctor`).
- **Status:** Implemented.

### 2.3 `workers/` — pipeline scaffolding

#### `workers/stage.py`
- **Responsibility:** Base abstractions for resumable stages.
- **Key symbols:** `PipelineContext(project_id, source_path, source_hash, cache, settings=field(default_factory=get_settings), artifacts={}, database_url=None)`; `Stage(Protocol)`; `PipelineStage(ABC)` with `name="stage"`, `version="0.0.1"`, `cache_params(ctx)`, `cache_key(ctx)` = `CacheKey.from_params(...)`, abstract `run(ctx)`. **Stale docs** — docstring calls these "thin foundation stubs".
- **Status:** Implemented.

#### `workers/queue.py`
- **Responsibility:** Persistent per-stage status for resume skip-if-done.
- **Key symbols:** `StageState(StrEnum)` = PENDING/RUNNING/DONE/FAILED; `StageRecord`; `StageQueue(project_id, source_hash, database_url)` with `status`, `should_run`, `is_done`, `mark_running`/`mark_done`/`mark_failed`, `reset(stage_name=None)`, `all_records`.
- **Status:** Implemented.

### 2.4 `ingest/` — source acquisition + probing

| File | Responsibility | Key symbols | Status |
|---|---|---|---|
| `ingest/probe.py` | Parse ffprobe JSON → `MediaInfo` | `_parse_fraction`, `_resolve_duration`, `_extract_rotation`, `_detect_vfr`, `parse_probe_json`, `probe_media_json`, `probe_media`, `ProbeError` | Implemented |
| `ingest/audio.py` | Extract mono 16 kHz PCM audio | `build_extract_args`, `extract_audio`, `has_audio_stream`, `copy_source`, `NoAudioTrackError` | Implemented |
| `ingest/downloader.py` | Download source via yt-dlp | `DownloadedVideo`, `validate_video_url`, `download_video`, `DownloaderError` | Implemented (dep **undeclared**) |
| `ingest/proxy.py` | 720p faststart web proxy | `generate_proxy_video(src, dst)` | Implemented |
| `ingest/stage.py` | Resumable ingest orchestrator | `IngestResult(media, audio_path, skipped=False)`, `IngestStage` | Implemented |

### 2.5 `transcription/`

| File | Responsibility | Key symbols | Status |
|---|---|---|---|
| `transcription/whisper.py` | Local faster-whisper wrapper | `WhisperConfig.from_settings`, `_cuda_available`, `resolve_device_and_compute_type`, `load_whisper_model`, `build_transcript` (normalises inverted word timing, drops blanks), `transcribe_audio(..., model_factory=...)` (VAD + word timestamps), `TranscriptionError` | Implemented |
| `transcription/groq.py` | Groq Cloud Whisper adapter | `transcribe_audio_groq(audio, *, api_key, model, source_hash)` via httpx multipart | Implemented |
| `transcription/stage.py` | Resumable transcription stage | `TranscriptResult` (`as_dict`/`from_dict`), `TranscriptionStage` | Implemented |

### 2.6 `intelligence/` — moment discovery + scoring

| File | Responsibility | Key symbols | Status |
|---|---|---|---|
| `intelligence/segmenter.py` | Deterministic sentence/unit segmentation | `WordToken`, `TextUnit`, `SegmentationConfig`, `SegmentationResult`, `segment_transcript`, `_split_sentences`, `_build_units`, `_merge_tiny_units`, `flatten_words` | Implemented |
| `intelligence/candidates.py` | Candidate window generation with word snap | `HARD_MAX_DURATION=180.0`, `CandidateConfig`, `CandidateWindow`, `_stable_id` (`cand-<hash12>`), `snap_to_words`, `generate_candidates`, `windows_to_clips` (scores empty) | Implemented |
| `intelligence/scoring_rules.py` | Transparent deterministic rule scorer | `RuleWeights`, `RuleScore`, `_Features`, `RuleScorer`, `TEXT_FEATURE_NAMES`, `score_candidates` | Implemented |
| `intelligence/scoring.py` | Blends rules + optional LLM judgement | `ScoringPath`, `ScoringOutcome`, `CandidateScorer` (LLM cached by candidate-set hash) | Implemented |
| `intelligence/llm.py` | Provider-neutral LLM router | `LLMCandidateScore`, `LLMJudgement`, `LLMClient` (Protocol), `CandidateExcerpt`, `build_request`, `candidate_set_hash`, `_extract_json`, `_OpenAICompatibleClient`, `_OllamaClient`, `LLMRouter` (`from_settings`, `is_remote`, `unavailability_reason`, `_resolve_client`, `judge` never raises) | Implemented |
| `intelligence/diversity.py` | Temporal/text overlap filtering | `DiversityConfig`, `DiversityResult`, `jaccard_similarity`, `overlap_ratio`, `select_diverse` | Implemented |
| `intelligence/metadata.py` | Social metadata generation | `SocialMetadata`, `_heuristic_metadata` (model `heuristic-fallback`), `generate_social_metadata` | Implemented |
| `intelligence/stage.py` | Candidate + rank stages | `CandidateResult`, `RankResult`, `CandidateStage`, `RankStage`, `_persist_candidates` | Implemented |

**LLM degradation ladder** (provider → local → deterministic → manual):

```mermaid
flowchart TD
    A[RankStage] --> B{LLM available}
    B -->|yes| C[LLM judgement]
    B -->|no| D[Rule scorer]
    C --> E[Blend with weights llm_weight 0.45]
    D --> F[final score = rule]
    E --> G[Diversity select]
    F --> G
```

### 2.7 `vision/`

#### `vision/face_tracker.py`
- **Responsibility:** Smart 9:16 crop tracking of the active speaker.
- **Key symbols:** `FaceBox`, `FaceTrackResult`, `_get_cascade` (cv2 Haar), `detect_faces_in_frame` (downscale 640 wide, `scaleFactor=1.08`, `minNeighbors=4`, `minSize 24x24`), `_resolve_speaker_focal_x` (bi-modal cluster lock — deliberately never mid-point), `_clamp_crop_x`, `track_face_crop_keyframes` (cut threshold `max(90, width*0.08)`, deadband 18, `sample_rate_fps=4.0`, `smoothing=0.80`), `track_face_crop_box` (median static box).
- **Status:** Implemented. cv2 optional (graceful `[]` / centre fallback). Dependency `opencv-python` **undeclared**.

### 2.8 `editing/` — plan + render

| File | Responsibility | Key symbols | Status |
|---|---|---|---|
| `editing/plan.py` | Compose + validate `EditPlan` | `PlanConfig`, `DURATION_TOLERANCE=0.5`, `resolve_crop_strategy`, `compute_crop_box`, `_effective_strategy_and_box`, `build_edit_plan`, `validate_plan`, `EditPlanError` | Implemented |
| `editing/render.py` | FFmpeg render engine | `VISUAL_EFFECTS`, `RenderConfig`, `ClipRenderRequest`, `ClipRenderResult`, `compute_output_paths`, `_simplify_keyframes`, `build_dynamic_crop_filter`, `build_video_filter`, `_build_command`, `render_clip` (atomic `.part` → `os.replace`), `extract_thumbnail` | Implemented |
| `editing/captions.py` | SRT/ASS caption generation | `CaptionConfig`, `CAPTION_PRESETS` (default, karaoke_yellow, karaoke_green, hormozi, mrbeast, clean_white, minimal), `build_caption_track`, `render_srt`, `render_ass`, `escape_ffmpeg_filter_path` | Implemented |
| `editing/punch_in.py` | Dynamic punch-in zoom | `PunchInConfig(zoom=1.10, start=2.5, duration=3.0, ease_duration=0.35)`, `build_punch_in_crop_filter` | Implemented (partial wiring) |
| `editing/tightener.py` | Silence/filler trimming | `FILLER_WORDS`, `FILLER_SEQS`, `plan_tightened_cuts`, `remap_words_to_tightened`, `build_ffmpeg_select_expression` | **Stub wiring** — not invoked by any stage |
| `editing/emojis.py` | Emoji annotation | `EMOJI_KEYWORD_MAP`, `POWER_WORDS`, `normalize_word_token`, `is_power_word`, `annotate_words_with_emojis` | Implemented (used by caption presets) |
| `editing/stage.py` | Resumable render stage | `RenderedClip`, `RenderResult`, `RenderStage`, `_write_caption_sidecars`, `_render_one` | Implemented |

### 2.9 `quality/`

| File | Responsibility | Key symbols | Status |
|---|---|---|---|
| `quality/validator.py` | Automated QA checks | `QASpec`, `measure_mean_volume`, `validate_clip` → `QAReport` | Implemented |
| `quality/stage.py` | Resumable QA stage | `QAClipSummary`, `QAResult`, `QAStage` (writes `qa_report.json`) | Implemented |

**QA checks (in order):** file_exists, decodable, video_codec (h264), resolution, aspect_ratio, duration, audio_present (fatal), audio_not_silent (configurable fatal), captions_present (non-fatal warning).

### 2.10 `projects/db.py` (702 lines)

- **Responsibility:** SQLAlchemy 2 ORM models + repository helpers on SQLite.
- **Tables/models:** `Project` (`projects`), `TranscriptSegment`, `Scene`, `Speaker`, `CandidateClip`, `EditPlanRecord` (`edit_plans`), `RenderJob` (`render_jobs`), `StylePack`, `UserPreference`, `StageStatus` (`stage_status`) — all with cascade deletes.
- **Engine helpers:** `get_engine` (memoised, sqlite `check_same_thread=False`), `get_session_factory`, `init_db`, `session_scope`, `reset_engine`.
- **Repository:** `create_project`, `get_project`, `get_project_by_source_hash`, `delete_project`, `update_project_media`, `get_project_ingest`, `save_transcript`, `save_scenes`, `save_candidates` (re-scopes colliding ids as `cand-<project_id[:8]>-...`), `get_candidates`, `save_edit_plan`, `get_latest_edit_plan`, `create_render_job`, `get_render_job`, `update_render_job`, `save_user_preference`.
- **Status:** Implemented.

### 2.11 `api/`

| File | Responsibility | Status |
|---|---|---|
| `api/app.py` | `create_app()` FastAPI factory, lifespan `init_db`, CORS `localhost:3000`; module-level `app` | Implemented |
| `api/deps.py` | `get_db()` session generator; `get_current_settings()` | Implemented |
| `api/routes/__init__.py` | `api_router = APIRouter(prefix="/api/v1")` aggregating health/projects/clips/renders/system | Implemented |
| `api/routes/health.py` | `GET /health` | Implemented |
| `api/routes/system.py` | `GET /diagnostics`, `GET /providers/status` | Implemented |
| `api/routes/projects.py` | Project CRUD, `/from-url`, `/{id}/assets`, `/{id}/probe`, `/{id}/proxy` | Implemented |
| `api/routes/clips.py` | `GET /clips`, `POST /clips/suggest`, `POST /clips/{id}/metadata` | Implemented |
| `api/routes/renders.py` | Autopilot orchestration + render status/download/batch | Partial (see gaps) |

### 2.12 `cli.py`

- **Responsibility:** `viralcut doctor`, `viralcut run <source>`.
- **Key symbols:** `_build_parser`, `_cmd_doctor`, `_cmd_run` (full pipeline ingest→transcribe→candidates→rank→render→QA; reuses project by `source_hash`; prints verbose report; returns 0 if QA passed else 1; missing file → exit 2), `main`.
- **Status:** Implemented.

---

## 3. Data Model (as implemented)

All pipeline contracts share `StrictModelConfig = ConfigDict(extra="forbid")` — unknown fields are rejected, which is the primary prompt-injection / schema-drift defence.

### 3.1 Core media + transcript

- **`MediaInfo`** — `schema_version`, `path`, `duration`, `fps`, `width`, `height`, `codec`, `has_video=True`, `has_audio=False`, `audio_codec`, `audio_channels`, `channel_layout`, `rotation=0`, `is_vfr=False`.
- **`TranscriptWord`** — `text`, `start`, `end`, `confidence` (0..1).
- **`TranscriptSegment`** — `id`, `start`, `end`, `text`, `words: list[TranscriptWord]`.
- **`Transcript`** — `language`, `segments`, `model`, `version`, `source_hash`.
- **`Scene`** — `index`, `start`, `end`.

### 3.2 Candidate + scoring

- **`CandidateClip`** — `id`, `start`, `end`, `text`, `scores: dict[str, float] = {}`, `rationale`.
  - Score keys used downstream: `rule` (deterministic), `llm` (judgement), `final` (blend; `select_diverse` prefers `final`, falls back to `rule`).

### 3.3 Editing / render contracts

- **`CropStrategy`** — `CENTER` / `PAD` / `SMART_FACE` / `AUTO`.
- **`CropBox`** — `x`, `y`, `width`, `height`.
- **`CropKeyframe`** — `t`, `crop_x`, `crop_y=0`, `focal_x=0.0`, `face_detected=False`, `is_cut=False`.
- **`ClipEditInstruction`** — `clip_id`, `in_point`, `out_point`, `crop_box`, `crop_keyframes`, `crop_strategy=AUTO`, `caption_style_ref`, `caption_file`, `visual_effect="none"`.

### 3.4 The canonical `EditPlan`

```mermaid
classDiagram
    class EditPlan {
        +schema_version
        +version = 1
        +source_hash
        +aspect_ratio = 9:16
        +width = 1080
        +height = 1920
        +clips: ClipEditInstruction[]
    }
    class ClipEditInstruction {
        +clip_id
        +in_point
        +out_point
        +crop_box: CropBox
        +crop_keyframes: CropKeyframe[]
        +crop_strategy: CropStrategy
        +caption_style_ref
        +caption_file
        +visual_effect
    }
    EditPlan "1" --> "*" ClipEditInstruction
    ClipEditInstruction --> CropBox
    ClipEditInstruction --> CropKeyframe
```

`validate_plan` enforces invariants: non-empty `source_hash`, non-empty clips, positive dimensions, unique clip ids, `in_point >= 0`, `out_point > in_point`, `out_point <= media_duration + 0.5` tolerance, clip duration within `[min, max] + tolerance`, and `crop_box` fully inside source bounds. Violations raise `EditPlanError`.

### 3.5 Render + QA contracts

- **`RenderStatus`** — `PENDING` / `RUNNING` / `DONE` / `FAILED` / `CANCELLED`.
- **`RenderJob`** — `id`, `project_id`, `status`, `progress` (0..1), `output_paths`, `error`.
- **`QACheck`** — `name`, `passed`, `message`, `expected`, `measured`, `fatal=True`.
- **`QAReport`** — `checks`, `passed=False`, `details`.

### 3.6 Persistence vs. contract duality

The Pydantic schemas are the **engine-independent transport**; the SQLAlchemy ORM (`projects/db.py`) is the **persistence** layer. Overlap includes `CandidateClip`, `EditPlanRecord`, `RenderJob`. `save_candidates` mutates ids on collision, so DB rows and contract ids can diverge for the same logical clip.

---

## 4. Pipeline Stages and Composition

### 4.1 Stage identity + caching

Each `PipelineStage` declares `name`, `version`, `cache_params(ctx)`. The cache key is:

```
CacheKey(source_hash, stage_name, stage_version, params_hash)
```

`params_hash` is the canonical-JSON hash of `cache_params`. Changing any of these invalidates the cached artifact. `StageQueue` (backed by `stage_status` in SQLite) tracks `PENDING/RUNNING/DONE/FAILED`, so re-running a project skips completed stages.

### 4.2 The six stages in order

```mermaid
flowchart LR
    I[Ingest<br/>probe plus extract audio] --> T[Transcribe<br/>whisper or groq]
    T --> C[Candidates<br/>segmenter plus snap windows]
    C --> R[Rank<br/>rules plus LLM plus diversity]
    R --> D[Render<br/>plan plus ffmpeg plus captions]
    D --> Q[QA<br/>validator plus report]
```

| # | Stage | Class (`editing/stage.py` etc.) | Inputs | Outputs | Resumable |
|---|---|---|---|---|---|
| 1 | Ingest | `IngestStage` | source path | `MediaInfo`, `audio.wav` | yes |
| 2 | Transcribe | `TranscriptionStage` | audio (or source) | `Transcript` | yes |
| 3 | Candidates | `CandidateStage` | transcript | `CandidateClip[]` (unscored) | yes |
| 4 | Rank | `RankStage` | candidates | `CandidateClip[]` (scored + diverse top-N) | yes |
| 5 | Render | `RenderStage` | ranked + plan + transcript | `clip_NN_<hash8>.mp4` + `.jpg` + caption sidecars | yes (skip-if-done + per-clip) |
| 6 | QA | `QAStage` | rendered clips | `qa_report.json` + pass/fail | yes |

### 4.3 Determinism and safety mechanisms

- **Word-boundary snapping:** `snap_to_words` keeps padding bounded so a boundary never crosses a neighbouring word; `_stable_id` yields deterministic `cand-<hash12>` ids.
- **Rule scoring weights:** `RuleWeights(hook=0.20, completeness=0.20, emotion=0.15, information=0.15, clarity=0.10, delivery=0.10, length_fit=0.05, filler=0.6, repetition=0.6, ideal_speech_rate=2.4, speech_rate_sigma=1.3, ideal_duration=30.0, duration_sigma=20.0)`. `additive_total() == 0.95` — the remaining **0.05 visual weight is reserved for a future vision-based scoring stage**.
- **Diversity selection:** `DiversityConfig(top_n=5, max_overlap_ratio=0.25, similarity_threshold=0.6, min_temporal_gap_seconds=0.0, max_per_time_bin=0, time_bin_seconds=300.0)`.
- **Atomic renders:** write to `.part.mp4` then `os.replace` — a crash never yields a half-written clip in the exports dir.
- **Source immutability:** stages only read the source; outputs go to project/exports dirs.
- **Caption path safety:** `escape_ffmpeg_filter_path` converts to forward slashes and escapes `\`, `:`, `'`, then wraps in quotes (critical on Windows).
- **Atomicity of the retry loop:** `_run_autopilot_task` resets the candidates/rank/render queue entries before re-running so autopilot is safely repeatable.

### 4.4 Orchestration wiring

Both entrypoints run the identical six-stage sequence:

- **CLI:** `cli.py::_cmd_run` (lines 146–381).
- **API:** `api/routes/renders.py::_run_autopilot_task` (lines 55–207), progress 0.1 → 0.25 → 0.45 → 0.60 → 0.85 → 1.0, then sets `project.status = "completed"`.

```mermaid
sequenceDiagram
    participant UI as Workspace UI
    participant API as renders route
    participant BG as BackgroundTask
    participant DB as SQLite
    UI->>API: POST autopilot
    API->>DB: create RenderJob PENDING
    API-->>UI: 202 Accepted job
    API->>BG: _run_autopilot_task
    BG->>DB: reset queues then run stages
    loop every 2s
        UI->>API: GET renders job_id
        API-->>UI: progress and output_paths
    end
```

---

## 5. Frontend Capabilities and API Surface

### 5.1 Pages

- **Dashboard** (`src/app/page.tsx`) — lists projects, delete action, empty-state CTA.
- **New project** (`src/app/projects/new/page.tsx`) — create via file upload or URL.
- **Workspace** (`src/app/projects/[id]/page.tsx`, 777 lines) — the main control surface.

### 5.2 Workspace controls

| Control | Options | Wired? |
|---|---|---|
| Target duration | auto / 30 / 45 / 60 / 90 | Forwarded to autopilot |
| Clip count | 1 / 3 / 5 / 8 / 10 | Forwarded |
| Visual effect | none/cinematic/vibrant/... | Forwarded |
| Caption style | default/hormozi/mrbeast/... | Forwarded |
| Discover Moments | — | `POST /clips/suggest` |
| Run Autopilot | — | `POST /projects/{id}/autopilot` |
| Render single clip | — | `batchRender` with one clip id |
| AI Viral Pack | per clip | `POST /clips/{id}/metadata` |
| AI engine selector | Nemotron / Groq | select only (see gap) |
| Metadata modal | titles, hook overlay, description, hashtags, critique | Implemented |
| Proxy preview modal | — | Implemented |
| Job polling | every 2s | Implemented |

### 5.3 Frontend library + types

- **`src/lib/api.ts`** — typed client. `API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api/v1"`. Methods: `listProjects`, `getProject`, `createProject`, `createProjectFromUrl`, `deleteProject`, `uploadAsset`, `getClips`, `suggestClips`, `getClipMetadata`, `askNemotron` (→ `/api/ai/nemotron`), `startAutopilot`, `batchRender`, `getJobStatus`, `getLatestJob`, `getDownloadUrl`, `createProxy`, `getProxyUrl`, `getProviderStatus`, `getDiagnostics`.
- **`src/lib/openrouter.ts`** — OpenRouter helper with `NEMOTRON_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"`. **Contains a hardcoded fallback API key.**
- **`src/types/index.ts`** — `Project`, `CandidateClip`, `RenderJob`, `ProviderStatus`, `SocialMetadata`.
- **`src/app/api/ai/nemotron/route.ts`** — Next.js route proxy to the LLM.
- **UI primitives** — `Button` (primary/secondary/danger/ghost), `Card`, `Progress` (normalises 0..1 or 0..max).
- **`Header`** shows a "Local Engine" badge — **contradicts** the OpenRouter key usage.

### 5.4 Backend API surface (`/api/v1`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness |
| GET | `/diagnostics` | tools, platform, directories, local_only |
| GET | `/providers/status` | LLM/whisper provider + active tier |
| GET | `/projects` | list |
| POST | `/projects` | create |
| POST | `/projects/from-url` | create + download |
| GET | `/projects/{id}` | detail |
| DELETE | `/projects/{id}` | delete |
| POST | `/projects/{id}/assets` | upload (mp4/mov/mkv/webm/avi/m4v) |
| POST | `/projects/{id}/probe` | reprobe |
| POST/GET | `/projects/{id}/proxy` | generate/stream 720p proxy |
| GET | `/projects/{id}/clips` | candidates |
| POST | `/projects/{id}/clips/suggest` | ingest→transcribe→candidate→rank |
| POST | `/projects/{id}/clips/{clip_id}/metadata` | social metadata |
| POST | `/projects/{id}/autopilot` | full pipeline render |
| GET | `/projects/{id}/renders/latest` | latest job |
| GET | `/renders/{job_id}` | job status |
| GET | `/renders/{job_id}/download?index=` | download clip |
| POST | `/projects/{id}/renders/batch` | batch render |

---

## 6. Test Coverage Summary

24 test modules plus `conftest.py`. Fixtures: `_isolate_settings` (autouse), `ffmpeg_available`, `synthetic_video`, `synthetic_video_no_audio`.

| Test file | Covers | Notes |
|---|---|---|
| `test_cli_and_schemas.py` | paths sanitisation, schema invariants, CLI version/doctor/run-missing | fast |
| `test_cache.py` | cache round-trip, collisions, determinism, delete/clear | fast |
| `test_hashing.py` | deterministic hashing, file streaming | fast |
| `test_config.py` | default local-only, env override, DB URL resolution | fast |
| `test_workers.py` | queue resume semantics, stage cache key/context | fast |
| `test_api.py` | health, diagnostics, providers, projects CRUD | integration |
| `test_db.py` | init, CRUD, transcript replace, candidates, edit plans, render lifecycle | integration |
| `test_ingest_probe.py` | ffprobe JSON parsing (rotation, VFR, 4K, no-audio) | fast |
| `test_ingest_audio.py` | extract args, probe/extract, stage resume, no-audio failure | mostly fast |
| `test_transcription.py` | whisper conversion, inverted timing, stage persistence/resume, real integration opt-in | mocked + opt-in |
| `test_groq_whisper.py` | Groq adapter (httpx mocked) | mocked |
| `test_intelligence.py` | segmentation, snapping, candidate determinism, rule scorer bounds, diversity, LLM router, scoring cache, stages | large (641 lines) |
| `test_editing_plan.py` | crop resolve, crop box, plan build/order/serialise, invariant rejections | fast |
| `test_captions.py` | rebasing, clamping, SRT/ASS writers, escape paths, karaoke, presets | fast |
| `test_render.py` | filter builders, output paths, atomic cleanup, real vertical render, caption burn, stage resume | real FFmpeg |
| `test_quality.py` | validator pass/fail matrix, volume measure, QA stage report/resume | real FFmpeg |
| `test_face_tracker.py` | face box, synthetic frame detect, fallbacks, dynamic crop filter, speaker clustering | real cv2 |
| `test_viral_features.py` | emojis, tightener, hook banner, hormozi/mrbeast presets, 2-speaker clustering | fast |
| `test_punch_in_and_proxy.py` | punch-in validation/filter, proxy, API proxy + batch | mocked |
| `test_social_metadata.py` | offline heuristic fallback, LLM path (httpx mocked) | mocked |
| `test_downloader.py` | URL validation, yt-dlp mocked, API from-url | mocked |
| `test_cli_run_smoke.py` | full pipeline with render+QA real, resume on 2nd run | real FFmpeg |

**Coverage strengths:** the render engine, QA validator, edit-plan invariants, face/dynamic crop, intelligence scoring, and stage resume semantics are all exercised by real or high-fidelity tests. Idempotent settings isolation and synthetic media fixtures make the suite reliable.

**Coverage gaps:** no tests for `metadata.py` heuristic quality, no integration test for the OpenRouter fallback path, no tests for the `batch` punch-in/tighten options actually taking effect, and no frontend tests.

---

## 7. Gaps, TODOs, Stubs, and Weak Areas

Ordered roughly by risk / value. This is the list that supoclip may help fill.

### 7.1 Security / correctness

1. **Hardcoded OpenRouter API key** in `apps/web/src/lib/openrouter.ts` (`sk-or-v1-a96f...`). Must be removed; keys belong in env/secrets only. The frontend also advertises "Local Engine", contradicting cloud LLM usage — a trust/UX inconsistency.
2. **`yt-dlp` and `opencv-python` are undeclared dependencies.** They are imported in `ingest/downloader.py` and `vision/face_tracker.py` but absent from `backend/pyproject.toml`, so a clean install breaks from-url and smart-face paths.
3. **Options accepted but not forwarded.** `POST /renders/batch` (`BatchRenderRequest` with `punch_in`, `tighten_silence`, `platform`) accepts these fields but `_run_autopilot_task` does **not** receive `punch_in` / `tighten_silence` / `platform`. UI toggles silently do nothing.
4. **`editing/tightener.py` is a wiring stub.** Silence/filler cutting logic and tests exist, but no stage invokes it, so tightening never happens in real renders.

### 7.2 Feature completeness

5. **Visual scoring weight (0.05) reserved but unused.** `RuleWeights.additive_total() == 0.95`; there is no vision/AI visual-quality scoring stage yet.
6. **No dedicated `social/` package.** Social metadata lives in `intelligence/metadata.py`; scheduling/cross-posting to platforms is absent.
7. **Scene detection not used in ranking.** `Scene` model + `save_scenes` exist, but scene boundaries do not influence candidate scoring (a natural supoclip-parity improvement).
8. **Speaker diarisation is heuristic only.** `Speaker` table exists; `_resolve_speaker_focal_x` does bi-modal clustering on face positions rather than true diarisation.
9. **No subtitle translation, no B-roll, no multi-track audio ducking, no hook generation from a separate model** — all common in mature clip makers.

### 7.3 Documentation drift (stale)

10. `backend/src/viralcut/__init__.py` docstring says stages arrive "in later subtasks" — false now.
11. `backend/src/viralcut/workers/stage.py` docstring calls the base classes "thin foundation stubs" — they are real.
12. `backend/README.md` claims only ingest+transcription are delivered and lists vision/intelligence/editing/quality/api as "(future)" — all are implemented.
13. `docs/scoring-signals.md` weights differ from the implemented `RuleWeights`.
14. `PLAN.md` describes the project as greenfield, contradicting the mature codebase.

### 7.4 Architecture / robustness

15. **DB vs contract id divergence.** `save_candidates` rewrites ids on collision (`cand-<project_id[:8]>-...`), so persisted ids can differ from the deterministic `cand-<hash12>` contract ids — a source of subtle cross-module mismatch.
16. **Autopilot resets upstream queue entries.** `_run_autopilot_task` resets candidates/rank/render before re-running; safe but wasteful when the transcript is unchanged. Finer-grained invalidation could avoid re-ranking.
17. **Single-process background tasks.** Rendering runs via FastAPI `BackgroundTask` with no worker pool, cancellation, or back-pressure; long videos block a single job at a time.
18. **No pagination / streaming for large candidate lists** in `/clips`.
19. **Error surfacing is coarse.** `RenderJob.error` is a single string; per-stage failure detail lives only in logs.

### 7.5 Frontend

20. **AI engine selector is cosmetic** in places — provider/model selections are not consistently threaded through to backend calls.
21. **No progress granularity per stage** — a single 0..1 progress bar though the backend tracks six stages.
22. **No frontend test suite** and no e2e harness.

### 7.6 Summary gap matrix

```mermaid
flowchart TB
    subgraph High[High priority]
        K1[Remove hardcoded API key]
        K2[Declare yt-dlp and opencv-python]
        K3[Wire punch_in and tighten_silence]
    end
    subgraph Medium[Medium priority]
        M1[Tighten silence in real renders]
        M2[Use scenes in ranking]
        M3[Fix stale docs and README]
        M4[Dedicated social posting package]
        M5[Visual scoring stage 0.05 weight]
    end
    subgraph Low[Lower priority]
        L1[Job progress per stage]
        L2[Frontend tests]
        L3[Worker pool and cancellation]
        L4[Translation and B-roll]
    end
    High --> Medium --> Low
```

---

## Appendix A — Quick file index (implemented core)

```
backend/src/viralcut/
  __init__.py                 version constants
  cli.py                      doctor + run
  core/    schemas config cache hashing paths ffmpeg logging doctor
  workers/ stage queue
  ingest/  probe audio downloader proxy stage
  transcription/ whisper groq stage
  intelligence/ segmenter candidates scoring scoring_rules llm diversity metadata stage
  vision/  face_tracker
  editing/ plan render captions punch_in tightener emojis stage
  quality/ validator stage
  projects/ db
  api/     app deps routes/{health,system,projects,clips,renders}
apps/web/src/
  app/{page, layout, projects/new, projects/[id], api/ai/nemotron}
  components/{layout/header, ui/{button,card,progress}}
  lib/{api, openrouter}
  types/index.ts
```

## Appendix B — Non-negotiables compliance snapshot

| Rule | Status |
|---|---|
| Zero-cost first | ✅ defaults `local_only=True`, `llm_provider="none"`; ⚠️ frontend hardcoded cloud key |
| Never overwrite source | ✅ read-only source, atomic exports |
| Engine-independent `EditPlan` | ✅ Pydantic `EditPlan`, `extra="forbid"` |
| Resumable operations | ✅ `StageCache` + `StageQueue` |
| Windows 11 path escaping | ✅ `escape_ffmpeg_filter_path` |
| No mocking in production | ✅ mocks confined to tests |
