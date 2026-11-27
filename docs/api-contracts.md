# ClipForge AI — API Contracts & Endpoints Specification

> Single source of truth for the local REST API (`/api/v1`).

## Base URL
`http://127.0.0.1:8000/api/v1`

## Endpoints

### System & Health
* `GET /health`
  * Response: `{"status": "ok", "service": "viralcut-api", "version": "0.1.0"}`
* `GET /diagnostics`
  * Response: System diagnostics, tool presence (FFmpeg, ffprobe), directory paths.
* `GET /providers/status`
  * Response: Active provider tier, local_only mode flag, Whisper configuration.

### Projects
* `GET /projects`
  * Response: `ProjectResponse[]`
* `POST /projects`
  * Body: `{"name": string, "source_path": string, "settings": object}`
  * Response: `ProjectResponse` (status 201)
* `GET /projects/{id}`
  * Response: `ProjectResponse` (or 404)
* `DELETE /projects/{id}`
  * Response: 204 No Content
* `POST /projects/{id}/assets`
  * Form-data: `file: UploadFile` (mp4, mov, mkv, webm)
  * Response: `ProjectResponse` with probed duration, resolution, codec, and source_hash
* `POST /projects/{id}/probe`
  * Trigger / re-run media probing on source asset.

### Clips
* `GET /projects/{id}/clips`
  * Response: `CandidateClipResponse[]` (start, end, duration, score, text, rationale)
* `POST /projects/{id}/clips/suggest?count=5`
  * Executes ASR transcription, candidate segment generation, and hybrid scoring.

### Renders & Autopilot
* `POST /projects/{id}/autopilot?clips=5&captions=true&thumbnail=true`
  * Response: `RenderJobResponse` (status 202 Accepted, executes end-to-end pipeline in background)
* `GET /renders/{job_id}`
  * Response: `RenderJobResponse` (status, progress 0..1, output_paths, error)
* `GET /renders/{job_id}/download?index=0`
  * Response: Binary stream (`video/mp4`) of the rendered short.
