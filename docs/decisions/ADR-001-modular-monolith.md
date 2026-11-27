# Architecture Decision Record: ADR-001
# Title: Modular Monolith Architecture with Engine-Independent Edit Plan

## Status
Accepted

## Context
ClipForge AI is an autonomous, local-first short-form video creation studio designed to run on Windows 11 desktop environments without requiring cloud GPUs, paid subscriptions, or complex distributed systems (such as Celery/Redis).

The system must satisfy:
1. Complete offline functionality.
2. Fast iteration and resilient local execution.
3. Separation of AI judgment from video rendering commands.

## Decision
1. **Modular Monolith**: We adopt a single backend repository partitioned strictly by responsibility:
   - `core`: Configuration, schemas, hashing, caching, FFmpeg wrappers.
   - `ingest`: Media probing and audio extraction.
   - `transcription`: Local speech recognition (faster-whisper).
   - `intelligence`: Topic segmentation, candidate discovery, heuristic and LLM scoring.
   - `editing`: Engine-independent edit plans, caption generation, FFmpeg rendering.
   - `quality`: Automated multi-point QA validation.
   - `projects`: SQLite database repository.
   - `api`: FastAPI HTTP service.

2. **Engine-Independent Edit Plan**:
   - The AI editing director outputs a validated Pydantic `EditPlan` model containing abstract instructions (in/out timestamps, crop strategy, captions).
   - The render engine translates validated schemas into safe argument vectors without shell execution.

3. **Content-Hash Checkpointed Caching**:
   - Every pipeline stage produces an idempotent cache entry addressed by `(source_hash, stage_name, stage_version, params_hash)`.
   - Interruptions or re-runs skip completed stages.

## Consequences
- Fast, local, reliable development without container or network overhead.
- Simple deployment as a Tauri sidecar or standalone local server.
- High testability: pure units test logic without invoking FFmpeg or Whisper models.
