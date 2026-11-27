# ViralCut AI — Backend

Local-first backend for **ViralCut AI**. The full local pipeline is implemented on
top of the foundation (config, logging, paths, versioned Pydantic schemas, SQLite
persistence, content hashing + stage cache, a resumable stage queue): **ingest**
(local files *and* URL downloads), **transcription** (faster-whisper / Groq),
**vision** (face-aware crop), **intelligence** (candidate generation + ranking +
optional LLM judgement), **editing** (edit plan, captions, punch-in, tightener,
FFmpeg render), **quality/QA** and the **FastAPI** service that orchestrates them.

## Requirements

- Python **3.11+**
- **No manual FFmpeg install required** — `ffmpeg`/`ffprobe` are resolved from
  the `static-ffmpeg` pip dependency when not present on `PATH`.
- Runs on **Windows 11** via `cmd.exe` (cross-platform code paths included)

## Quickstart (Windows `cmd.exe`)

```cmd
cd backend
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -e ".[dev]"

:: lint + type-check + tests
ruff check .
mypy src\viralcut
python -m pytest

:: CLI
viralcut --version
viralcut doctor
viralcut run some_video.mp4
```

On POSIX shells, activate with `source .venv/bin/activate`.

## FFmpeg resolution

`ffmpeg` and `ffprobe` are resolved (and cached) by
`viralcut.core.ffmpeg` in this order:

1. Explicit override: `VIRALCUT_FFMPEG_PATH` / `VIRALCUT_FFPROBE_PATH`.
2. An executable on `PATH`.
3. The binaries bundled by the **`static-ffmpeg`** pip package (ships *both*
   `ffmpeg` and `ffprobe` for win64/macOS/Linux).

`viralcut doctor` reports the resolved path, source and version for both
binaries. All invocations use `shell=False` with an absolute executable path.

## Transcription & model weights

`viralcut.transcription` wraps [`faster-whisper`](https://github.com/SYSTRAN/faster-whisper)
with **VAD filtering** and **word-level timestamps** enabled. Language is
auto-detected by default (EN/HI/Hinglish); override with
`VIRALCUT_DEFAULT_LANGUAGE` (e.g. `en`, `hi`).

> **First run downloads model weights.** The default model is `small`
> (configurable via `VIRALCUT_WHISPER_MODEL_SIZE`). Weights are written under the
> app **cache** directory (`VIRALCUT_WHISPER_MODEL_DIR`, default
> `<app_cache>/whisper`) — never into the repository. Model files are
> git-ignored. Device defaults to CPU (`compute_type=int8`); CUDA is used
> automatically when available (`VIRALCUT_WHISPER_DEVICE=auto`).

The weight download uses the OS certificate store (via the `truststore`
package) so TLS-intercepting proxies/AV are handled without disabling
verification. If a root CA is still untrusted (e.g.
`... is not trusted by the trust provider`) or `truststore` is unavailable,
point `VIRALCUT_YTDLP_CA_BUNDLE` at your root CA (PEM) — it is exported to
`SSL_CERT_FILE`/`HF_HUB_CA_BUNDLE` for the download. Transient dropped
connections are retried automatically. If an earlier download was interrupted
and left an **incomplete** cache (e.g. `model.bin` present but `config.json`
missing), the partial entry is cleared and re-downloaded cleanly. For a fully
offline/air-gapped run, pre-download the weights into the cache and set
`VIRALCUT_WHISPER_LOCAL_FILES_ONLY=true`. Use `VIRALCUT_WHISPER_MODEL_ID` to
pin an explicit Hugging Face repo id (overrides the size shorthand).

## CLI

| Command | Behaviour |
|---|---|
| `viralcut --version` | Prints the package version. |
| `viralcut doctor` | Prints resolved ffmpeg/ffprobe (path/source/version), other tools and directories. |
| `viralcut run <video>` | Runs ingest → transcribe, printing media info, language, segment/word counts and artifact locations. Candidates, ranking and FFmpeg clip rendering are available through the HTTP API (`/projects/{id}/autopilot`, `/projects/{id}/renders/batch`). Exits `0`. |

Re-running `viralcut run` on the same source **skips completed stages** via the
stage cache + SQLite stage queue.

## Layout

```
backend/
  pyproject.toml
  src/viralcut/
    core/         config, logging, paths, hashing, cache, schemas, ffmpeg, exceptions
    ingest/       probe.py (ffprobe → MediaInfo), audio.py (mono 16k WAV), downloader.py (yt-dlp), stage.py
    transcription/whisper.py (faster-whisper wrapper), groq.py, stage.py
    vision/       face detection + tracking, adaptive vertical crop
    intelligence/ candidates, scoring, LLM router, edit director
    editing/      edit plan, crop, caption presets, punch_in, tightener, render, stage
    quality/      QA validators + stage
    projects/     SQLite models + repository + database
    workers/      resumable stage queue + pipeline stage interface
    api/          FastAPI routes (projects, renders, health)
  tests/
```

## Configuration

Settings load from environment variables prefixed with `VIRALCUT_` and an
optional `.env` file. See the repository-root [`.env.example`](../.env.example).

| Variable | Purpose |
|---|---|
| `VIRALCUT_FFMPEG_PATH` / `VIRALCUT_FFPROBE_PATH` | Optional explicit binary overrides. |
| `VIRALCUT_WHISPER_MODEL_SIZE` | Model id/size (default `small`). |
| `VIRALCUT_WHISPER_DEVICE` | `auto` \| `cpu` \| `cuda`. |
| `VIRALCUT_WHISPER_COMPUTE_TYPE` | ctranslate2 compute type (default `auto`). |
| `VIRALCUT_DEFAULT_LANGUAGE` | `auto` (detect) or a language code. |
| `VIRALCUT_WHISPER_MODEL_DIR` | Model cache directory (defaults under app cache). |
| `VIRALCUT_OPENROUTER_API_KEY` | Optional OpenRouter key for hosted Nemotron judgement; unset ⇒ local-only. |

> **Vision extras:** `opencv-python` is optional (`pip install -e ".[vision]"`).
> Face tracking degrades gracefully to a centre crop when it is absent.
> `yt-dlp` is a core dependency that powers URL ingestion.

## Testing

The default suite is fast and offline: the whisper model is mocked and tests
that pair with a real model are marked `integration` and skipped unless
`VIRALCUT_RUN_WHISPER_INTEGRATION=1` (they download weights and run inference).
Tests that need a real `ffmpeg` are skipped gracefully when none resolves.

```cmd
python -m pytest                     :: offline/mocked suite
set VIRALCUT_RUN_WHISPER_INTEGRATION=1 && python -m pytest -m integration
```

## Design notes

- **Resumability:** every stage is keyed by
  `(source_hash, stage_name, stage_version, params_hash)`; output is cached as
  JSON and stage status is persisted in SQLite so a failed later stage never
  forces re-transcription.
- **Source immutability:** ingest only ever *reads* the source media.
- **Local-only:** `VIRALCUT_LOCAL_ONLY=true` by default; the analysis pipeline
  makes no network calls. The only network activity is the one-time model
  download on first transcription.
