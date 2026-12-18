"""Creator Studio No. 2 endpoints — AI Narration, 3-Voice TTS & Trending Reels."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    get_current_settings,
    get_db,
    require_owned_project,
    require_subscribed_user,
)
from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.ffmpeg import FFmpegCancelledError, active_render_job, is_render_job_cancelled
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.logging import get_logger
from viralcut.core.resources import low_priority_worker_context
from viralcut.core.schemas import MediaInfo
from viralcut.ingest.probe import probe_media
from viralcut.ingest.stage import IngestStage
from viralcut.narration.renderer import render_narrated_clip
from viralcut.narration.schemas import (
    NarrationPlan,
    NarrationStyle,
    NarratedRenderConfig,
    NarratorVoiceId,
    NarratorVoiceSpec,
    SupportedLanguage,
    TTSEngineChoice,
)
from viralcut.narration.scriptwriter import generate_narration_plan
from viralcut.narration.tts import (
    NARRATOR_VOICES,
    list_narrator_voices,
    synthesize_speech_with_timings,
)
from viralcut.projects import db as db_ops
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.stage import PipelineContext

_logger = get_logger("api.studio2")

router = APIRouter(tags=["studio2"])


class Studio2GenerateRequest(BaseModel):
    style: NarrationStyle = "viral_storyteller"
    language: SupportedLanguage = "en"
    voice_id: NarratorVoiceId = "male_deep"
    target_duration_sec: float = Field(default=45.0, ge=15.0, le=180.0)
    voice_speed: float = Field(default=1.06, ge=0.75, le=1.50)
    skip_transcription: bool = False


class Studio2PlanResponse(BaseModel):
    available: bool = False
    plan: NarrationPlan | None = None


class Studio2RenderRequest(NarratedRenderConfig):
    plan: NarrationPlan | None = None


@router.get("/studio2/engines")
def get_studio2_engines(
    settings: Settings = Depends(get_current_settings),
) -> list[dict[str, Any]]:
    """List selectable AI TTS voice model engines (Auto, Fish S3 Pro, HeyGen Voice Turbo, Local) without secrets."""
    from viralcut.providers.health import build_provider_registry

    reg = build_provider_registry(settings)
    fish = reg["fish_audio"].as_dict()
    heygen = reg["heygen_openrouter"].as_dict()
    kokoro = reg["kokoro_local"].as_dict()
    win = reg["windows_local"].as_dict()

    return [
        {
            "id": "auto",
            "name": "Auto Priority Chain",
            "model_id": "Fish S3 Pro → HeyGen Turbo → Local",
            "tagline": "Automatically uses fastest available free cloud voice with local fallback",
            "is_remote": not settings.local_only,
            "configured": True,
            "state": "available" if not settings.local_only else "configured",
        },
        {
            "id": "fish_audio",
            "name": "Fish Audio · S3 Pro (free)",
            "model_id": fish["model_id"],
            "tagline": "Flagship low-latency neural speech via Fish / OpenRouter free tier",
            "is_remote": True,
            "configured": fish["configured"],
            "state": fish["state"],
        },
        {
            "id": "heygen_openrouter",
            "name": "HeyGen · Voice Turbo (free)",
            "model_id": heygen["model_id"],
            "tagline": "Expressive natural voice via OpenRouter with exact word timestamps",
            "is_remote": True,
            "configured": heygen["configured"],
            "state": heygen["state"],
        },
        {
            "id": "kokoro_local",
            "name": "Kokoro-82M Neural (Offline)",
            "model_id": kokoro["model_id"],
            "tagline": "100% local CPU ONNX voice (if installed)",
            "is_remote": False,
            "configured": kokoro["configured"],
            "state": kokoro["state"],
        },
        {
            "id": "windows_local",
            "name": "Windows Speech (Offline)",
            "model_id": win["model_id"],
            "tagline": "Built-in Windows WinRT / SAPI5 offline voice",
            "is_remote": False,
            "configured": win["configured"],
            "state": win["state"],
        },
    ]


@router.get("/studio2/voices", response_model=list[NarratorVoiceSpec])
def get_studio2_voices() -> list[NarratorVoiceSpec]:
    """List the 6 built-in narrator speaker profiles (4 male, 2 female)."""
    return list_narrator_voices()


@router.post("/studio2/voices/{voice_id}/preview")
def preview_studio2_voice(
    voice_id: NarratorVoiceId,
    text: str | None = Query(default=None, max_length=280),
    language: SupportedLanguage = Query(default="en"),
    speed: float = Query(default=1.06, ge=0.75, le=1.50),
    tts_provider: TTSEngineChoice = Query(default="auto"),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Synthesize and return a cached WAV sample for one of the narrator voices (EN / HI)."""
    spec = NARRATOR_VOICES.get(voice_id)
    if not spec:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown narrator voice")
    default_sample = (spec.sample_text_hi or spec.sample_text) if language == "hi" else spec.sample_text
    sample = (text or "").strip() or default_sample
    cache_dir = settings.resolved_cache_dir()
    preview_dir = cache_dir / "tts_previews"
    preview_dir.mkdir(parents=True, exist_ok=True)
    key = short_hash(
        hash_dict(
            {
                "voice": voice_id,
                "lang": language,
                "text": sample,
                "speed": round(speed, 2),
                "eng": tts_provider,
                "ver": "tts-v4",
            }
        ),
        length=10,
    )
    wav_path = preview_dir / f"preview_v4_{language}_{tts_provider}_{voice_id}_{key}.wav"

    syn = synthesize_speech_with_timings(
        sample,
        wav_path,
        voice_id=voice_id,
        language=language,
        speed=speed,
        cache_dir=cache_dir,
        settings=settings,
        preferred_provider=tts_provider,
    )
    if not syn.wav_path.is_file():
        raise HTTPException(status_code=500, detail="Failed to synthesize voice preview")
    return FileResponse(
        path=str(syn.wav_path),
        media_type="audio/wav",
        filename=syn.wav_path.name,
        headers={
            "X-Clippy-TTS-Provider": syn.provider_id,
            "X-Clippy-TTS-Model": syn.model_id,
            "X-Clippy-Timing-Kind": syn.timing_kind,
            "Access-Control-Expose-Headers": "X-Clippy-TTS-Provider, X-Clippy-TTS-Model, X-Clippy-Timing-Kind",
        },
    )


@router.get("/projects/{project_id}/studio2/plan", response_model=Studio2PlanResponse)
def get_studio2_plan(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return the saved NarrationPlan for a project, if present."""
    project = require_owned_project(db, project_id, user)
    raw = (project.settings_json or {}).get("studio2_plan")
    if isinstance(raw, dict):
        try:
            plan = NarrationPlan.model_validate(raw)
            return {"available": True, "plan": plan}
        except Exception:
            pass
    return {"available": False, "plan": None}


@router.put("/projects/{project_id}/studio2/plan", response_model=NarrationPlan)
def save_studio2_plan(
    project_id: str,
    payload: NarrationPlan,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> NarrationPlan:
    """Persist edits to the project's Studio 2 narration beats & effects."""
    project = require_owned_project(db, project_id, user)
    validated = payload.model_copy(update={"project_id": project_id})
    next_settings = dict(project.settings_json or {})
    next_settings["studio2_plan"] = validated.model_dump(mode="json")
    project.settings_json = next_settings
    db.commit()
    return validated


@router.post("/projects/{project_id}/studio2/generate-script", response_model=NarrationPlan)
def generate_studio2_script(
    project_id: str,
    payload: Studio2GenerateRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> NarrationPlan:
    """Understand spoken video dialogues & generate a captivating Studio 2 NarrationPlan."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=404, detail="Project source media missing.")
    source = Path(project.source_path)
    if not source.is_file():
        raise HTTPException(status_code=404, detail=f"Source video '{source}' not found on disk.")

    cache = StageCache(settings.resolved_cache_dir())
    database_url = settings.resolved_database_url()
    saved_spoken = (project.settings_json or {}).get("spoken_language")
    effective_settings = (
        settings.model_copy(update={"default_language": saved_spoken})
        if isinstance(saved_spoken, str) and saved_spoken in {"auto", "en", "hi"}
        else settings
    )
    ctx = PipelineContext(
        project_id=project_id,
        source_path=source,
        source_hash=project.source_hash or "",
        cache=cache,
        database_url=database_url,
        settings=effective_settings,
    )

    try:
        with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
            ingest_res = IngestStage().run(ctx)
            if payload.skip_transcription:
                from viralcut.core.schemas import Transcript

                transcript = Transcript(language=payload.language, segments=[])
            else:
                trans_stage = TranscriptionStage()
                trans_res = trans_stage.run(ctx)
                if isinstance(trans_res, TranscriptResult):
                    transcript = trans_res.transcript
                else:
                    raise RuntimeError("Transcription failed to produce transcript.")

            media_dur = float(ingest_res.media.duration or project.duration or 30.0)
            plan = generate_narration_plan(
                project_id=project_id,
                source_hash=project.source_hash or "",
                project_name=project.name,
                transcript=transcript,
                media_duration=media_dur,
                style=payload.style,
                language=payload.language,
                voice_id=payload.voice_id,
                target_duration_sec=payload.target_duration_sec,
                voice_speed=payload.voice_speed,
                settings=effective_settings,
            )

        next_settings = dict(project.settings_json or {})
        next_settings["studio2_plan"] = plan.model_dump(mode="json")
        project.settings_json = next_settings
        db.commit()
        return plan
    except Exception as exc:
        _logger.exception("Studio 2 script generation failed for %s: %s", project_id, exc)
        raise HTTPException(status_code=500, detail=f"Studio 2 script generation failed: {exc}") from exc


def _run_studio2_render_job(
    project_id: str,
    job_id: str,
    plan: NarrationPlan,
    config: NarratedRenderConfig,
    settings: Settings,
) -> None:
    """Background worker executing Studio 2 narrated reel synthesis & rendering."""
    from viralcut.api.routes.renders import _check_cancelled, _set_job_progress
    from viralcut.projects.db import get_project, get_session_factory, update_render_job

    session_factory = get_session_factory(settings.resolved_database_url())
    with (
        low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))),
        active_render_job(job_id),
        session_factory() as session,
    ):
        if _check_cancelled(session, job_id) or is_render_job_cancelled(job_id):
            return
        project = get_project(session, project_id)
        if not project or not project.source_path:
            update_render_job(session, job_id, status="failed", error="Project or source missing.")
            session.commit()
            return
        source = Path(project.source_path)
        if not source.is_file():
            update_render_job(session, job_id, status="failed", error="Source file missing on disk.")
            session.commit()
            return

        _set_job_progress(
            session,
            job_id,
            status="running",
            progress=0.06,
            stage_message="Preparing source media for Creator Studio 2...",
        )

        try:
            cache_dir = settings.resolved_cache_dir()
            media: MediaInfo | None = None
            if project.duration and project.width and project.height:
                media = MediaInfo(
                    path=str(source),
                    duration=float(project.duration),
                    width=int(project.width),
                    height=int(project.height),
                    fps=float(project.fps) if project.fps else None,
                    codec=project.codec,
                    has_video=True,
                    has_audio=bool(project.has_audio),
                )
            else:
                media = probe_media(source)

            exports_dir = settings.resolved_exports_dir() / project_id / "studio2"
            exports_dir.mkdir(parents=True, exist_ok=True)
            tag = uuid.uuid4().hex[:8]
            out_mp4 = exports_dir / f"narrated_{config.voice_id}_{tag}.mp4"

            def _on_prog(pct: float, msg: str) -> None:
                if _check_cancelled(session, job_id):
                    raise RuntimeError("Job cancelled by user")
                _set_job_progress(
                    session,
                    job_id,
                    progress=max(0.08, min(0.96, float(pct))),
                    stage_message=msg,
                )

            result = render_narrated_clip(
                source_path=source,
                media_info=media,
                plan=plan,
                config=config,
                output_path=out_mp4,
                cache_dir=cache_dir,
                settings=settings,
                progress_callback=_on_prog,
            )

            if _check_cancelled(session, job_id) or is_render_job_cancelled(job_id):
                return

            manifest = {
                "kind": "studio2_narrated",
                "platform": config.platform,
                "voice_id": result.voice_id,
                "tts_provider": result.tts_provider,
                "tts_model": result.tts_model,
                "timing_kind": result.timing_kind,
                "encoder": result.encoder,
                "transition_pack": config.transition_pack,
                "caption_style": config.caption_style,
                "caption_animation": config.caption_animation,
                "clips": [
                    {
                        "index": 0,
                        "clip_id": f"studio2_{tag}",
                        "label": plan.title or "Studio 2 Narrated Reel",
                        "duration": result.duration,
                        "qa_passed": True,
                        "tracking_mode": f"narrator:{result.voice_id}",
                        "beat_count": result.beat_count,
                        "visual_cut_count": result.visual_cut_count,
                        "word_count": result.word_count,
                    }
                ],
                "stage_message": (
                    f"Rendered narrated reel ({result.visual_cut_count} visual cuts, "
                    f"{result.word_count} TTS words) via {result.encoder}"
                ),
            }
            update_render_job(
                session,
                job_id,
                status="done",
                progress=1.0,
                output_paths=[result.output_path],
                logs=json.dumps(manifest),
            )
            session.commit()
        except FFmpegCancelledError:
            _logger.info("Studio 2 render cancelled cleanly by user for job %s", job_id)
            update_render_job(
                session,
                job_id,
                status="cancelled",
                logs=json.dumps({"stage_message": "Studio 2 render cancelled by user"}),
            )
            session.commit()
        except Exception as exc:
            if _check_cancelled(session, job_id) or is_render_job_cancelled(job_id) or "cancel" in str(exc).lower():
                _logger.info("Studio 2 render cancelled for job %s: %s", job_id, exc)
                update_render_job(
                    session,
                    job_id,
                    status="cancelled",
                    logs=json.dumps({"stage_message": "Studio 2 render cancelled by user"}),
                )
                session.commit()
                return
            _logger.exception("Studio 2 render failed for %s: %s", project_id, exc)
            update_render_job(
                session,
                job_id,
                status="failed",
                error=str(exc),
                logs=json.dumps({"stage_message": f"Studio 2 render failed: {exc}"}),
            )
            session.commit()


@router.post("/projects/{project_id}/studio2/render", status_code=status.HTTP_202_ACCEPTED)
def start_studio2_render(
    project_id: str,
    payload: Studio2RenderRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Queue and render a Studio 2 narrated viral reel with TTS + transitions + jumpy captions."""
    from viralcut.api.routes.renders import (
        _format_job,
        _get_render_executor,
        _track_render_future,
    )

    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=404, detail="Project source media missing.")

    plan = payload.plan
    if plan is None:
        raw_saved = (project.settings_json or {}).get("studio2_plan")
        if isinstance(raw_saved, dict):
            plan = NarrationPlan.model_validate(raw_saved)
    if plan is None or not plan.beats:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No narration script beats ready. Generate a Studio 2 script first.",
        )

    config_data = payload.model_dump(exclude={"plan"})
    config = NarratedRenderConfig.model_validate(config_data)
    synced_plan = plan.model_copy(
        update={
            "project_id": project_id,
            "voice_id": config.voice_id,
            "language": config.language,
        }
    )

    # Save latest plan cleanly alongside job creation
    next_settings = dict(project.settings_json or {})
    next_settings["studio2_plan"] = synced_plan.model_dump(mode="json")
    project.settings_json = next_settings

    job = db_ops.create_render_job(db, project_id)
    db.commit()

    fut = _get_render_executor(settings).submit(
        _run_studio2_render_job,
        project_id,
        job.id,
        synced_plan,
        config,
        settings,
    )
    _track_render_future(fut)
    return _format_job(job)
