"""Rendering and autopilot orchestration endpoints."""

from __future__ import annotations

import json
import threading
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, cast

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    get_current_settings,
    get_current_user,
    get_db,
    require_owned_project,
    require_subscribed_user,
    resolve_user_entitlement,
)
from viralcut.core.cache import StageCache
from viralcut.core.config import Settings, get_settings
from viralcut.core.ffmpeg import (
    FFmpegCancelledError,
    active_render_job,
    cancel_render_job_processes,
    detect_hw_encoder,
    is_render_job_cancelled,
)
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_ffmpeg_thread_cap, low_priority_worker_context
from viralcut.editing.captions import CAPTION_PRESETS
from viralcut.editing.plan import PlanConfig
from viralcut.editing.presets import get_all_presets
from viralcut.editing.punch_in import PunchInConfig
from viralcut.editing.quality_profiles import (
    resolve_export_dimensions,
    resolve_quality_tier,
    resolve_target_fps,
)
from viralcut.editing.render import RenderConfig, resolve_platform_dimensions
from viralcut.editing.stage import RenderStage
from viralcut.editing.tightener import plan_tightened_cuts
from viralcut.ingest.stage import IngestStage
from viralcut.intelligence.stage import CandidateStage, RankStage
from viralcut.projects import db as db_ops
from viralcut.projects.db import session_scope
from viralcut.quality.stage import QAStage
from viralcut.transcription.stage import TranscriptionStage
from viralcut.workers import scheduler as jobs
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext
from viralcut.workers.worker_loop import get_handler, register_handler

_logger = get_logger("api.renders")

router = APIRouter(tags=["renders"])

#: Stage name under which autopilot/batch renders are queued.
JOB_STAGE_RENDER = "render"


class RenderJobResponse(BaseModel):
    id: str
    project_id: str
    status: str
    progress: float
    output_paths: list[str] = Field(default_factory=list)
    error: str | None = None
    stage_message: str | None = None
    manifest: dict[str, Any] | None = None
    created_at: str | None = None


def _parse_job_logs(raw: str | None) -> tuple[str | None, dict[str, Any] | None]:
    if not raw:
        return None, None
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data.get("stage_message"), data
    except Exception:
        pass
    return raw, None


def _format_job(job: db_ops.RenderJob) -> dict[str, Any]:
    msg, manifest = _parse_job_logs(getattr(job, "logs", None))
    return {
        "id": job.id,
        "project_id": job.project_id,
        "status": job.status,
        "progress": job.progress,
        "output_paths": job.output_paths_json or [],
        "error": job.error,
        "stage_message": msg,
        "manifest": manifest,
        "created_at": job.created_at.isoformat() if job.created_at else None,
    }


def _set_job_progress(
    session: Session,
    job_id: str,
    *,
    stage_message: str | None = None,
    manifest: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    logs_str: str | None = None
    if manifest is not None or stage_message is not None:
        payload = dict(manifest or {})
        if stage_message is not None:
            payload["stage_message"] = stage_message
        logs_str = json.dumps(payload)
    db_ops.update_render_job(session, job_id, logs=logs_str, **kwargs)
    session.commit()


def _check_cancelled(session: Session, job_id: str) -> bool:
    session.expire_all()
    job = db_ops.get_render_job(session, job_id)
    return bool(job and job.status == "cancelled")


def _run_autopilot_task(
    project_id: str,
    job_id: str,
    clips_count: int,
    burn_captions: bool,
    thumbnail: bool,
    caption_style: str,
    settings: Settings,
    target_duration: float | None = None,
    visual_effect: str = "none",
    selected_clip_ids: list[str] | None = None,
    punch_in: bool = False,
    tighten_silence: bool = False,
    platform: str = "tiktok",
    settings_update: dict[str, Any] | None = None,
    burn_hook: bool = False,
    hook_texts: dict[str, str] | None = None,
    music_track: str | None = None,
    speech_cleanup: bool = False,
    target_language: str | None = None,
    source_language: str | None = None,
    bilingual: bool = False,
    split_two_speakers: bool = False,
    framing_mode: str = "auto",
    preset_id: str | None = None,
    explicit_style: bool = False,
    caption_font_size: int | None = None,
    strict_under_1min: bool = False,
    clickbait_hooks: bool = False,
    profile_id: str | None = None,
    quality_level: str = "high",
    resolution_profile: str = "auto_source",
    fps_mode: str = "source",
    video_codec: str = "h264",
    skip_transcription: bool = False,
) -> None:
    """Background worker executing the complete pipeline cleanly without shell strings."""
    from viralcut.core.schemas import CandidateClip
    from viralcut.fx.music_gen import get_music_track_path, get_sfx_dir
    from viralcut.intelligence.stage import RankResult, build_audio_energy_candidates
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
            update_render_job(session, job_id, status="failed", error="Project or source file missing.")
            session.commit()
            return

        source = Path(project.source_path)
        source_hash = project.source_hash or ""
        database_url = settings.resolved_database_url()
        cache = StageCache(settings.resolved_cache_dir())

        proj_settings = dict(project.settings_json or {})
        branding = dict(proj_settings.get("branding") or {})
        crop_overrides = dict(proj_settings.get("crop_overrides") or {})
        raw_char_focus = proj_settings.get("character_focus")
        character_focus = dict(raw_char_focus) if isinstance(raw_char_focus, dict) else None

        # Apply optional preset defaults when requested
        preset_obj = None
        if preset_id:
            preset_obj = get_all_presets(settings.resolved_app_data_dir()).get(preset_id)
            if preset_obj:
                caption_style = preset_obj.caption_style or caption_style
                visual_effect = preset_obj.visual_effect or visual_effect
                platform = preset_obj.platform or platform
                burn_captions = preset_obj.burn_captions
                punch_in = preset_obj.punch_in
                tighten_silence = preset_obj.tighten_silence
                if caption_font_size is None and getattr(preset_obj, "caption_font_size", None):
                    caption_font_size = preset_obj.caption_font_size
                if not music_track and preset_obj.music_path:
                    music_track = preset_obj.music_path
                settings_update = dict(settings_update or {})
                if not explicit_style and not settings_update.get("explicit_style"):
                    settings_update["fx_style"] = preset_obj.fx_style
                else:
                    settings_update.setdefault("fx_style", preset_obj.fx_style)

        clean_settings_update = (
            {k: v for k, v in settings_update.items() if k != "explicit_style"}
            if settings_update
            else None
        )

        target_width, target_height, target_aspect = resolve_platform_dimensions(platform)

        pipeline_settings_update: dict[str, Any] = {
            "clip_count": clips_count,
            "strict_under_1min": strict_under_1min,
            "clickbait_hooks": clickbait_hooks,
        }
        effective_spoken_lang = source_language or proj_settings.get("spoken_language")
        if effective_spoken_lang:
            from viralcut.editing.translator import ALLOWED_SOURCE_LANGUAGES, normalize_language_code

            norm_spoken = normalize_language_code(str(effective_spoken_lang), allow_auto=True, default="auto")
            if norm_spoken in ALLOWED_SOURCE_LANGUAGES:
                pipeline_settings_update["default_language"] = norm_spoken
        if target_duration:
            pipeline_settings_update["target_clip_duration"] = (
                min(float(target_duration), 55.0) if strict_under_1min else float(target_duration)
            )
        if clean_settings_update:
            pipeline_settings_update.update(clean_settings_update)

        ctx = PipelineContext(
            project_id=project_id,
            source_path=source,
            source_hash=source_hash,
            cache=cache,
            database_url=database_url,
            settings=settings.model_copy(update=pipeline_settings_update),
        )

        _set_job_progress(
            session,
            job_id,
            status="running",
            progress=0.08,
            stage_message="Probing video & extracting normalized audio...",
        )

        # Reset downstream candidate/rank/render only when discovering fresh
        queue = StageQueue(project_id, source_hash, database_url=database_url)
        queue.reset("candidates")
        queue.reset("rank")
        queue.reset("render")

        try:
            # 1. Ingest
            ingest_stage = IngestStage()
            ingest_result = ingest_stage.run(ctx)
            media = ingest_result.media
            target_width, target_height, target_aspect = resolve_export_dimensions(
                platform,
                source_width=media.width,
                source_height=media.height,
                resolution_profile=resolution_profile,
                rotation=media.rotation,
            )
            target_fps, force_cfr = resolve_target_fps(
                media.fps,
                fps_mode=fps_mode,
                is_vfr=bool(getattr(media, "is_vfr", False)),
            )
            preserve_source_fps = not force_cfr
            tier = resolve_quality_tier(quality_level, video_codec=video_codec)
            resolved_codec = "h265" if (video_codec or "h264").strip().lower() in ("h265", "hevc") else "h264"
            tier_crf = tier.crf_h265 if resolved_codec == "h265" else tier.crf_h264
            if _check_cancelled(session, job_id):
                return
            eff_skip_stt = bool(skip_transcription or not burn_captions)
            if eff_skip_stt:
                _set_job_progress(
                    session, job_id, progress=0.40,
                    stage_message="Captions OFF — skipping Whisper speech-to-text for maximum speed...",
                )
            else:
                _set_job_progress(
                    session, job_id, progress=0.22,
                    stage_message="Transcribing speech & timestamps (faster-whisper)...",
                )

                # 2. Transcribe
                transcribe_stage = TranscriptionStage()
                transcribe_stage.run(ctx)
                if _check_cancelled(session, job_id):
                    return
                _set_job_progress(
                    session, job_id, progress=0.45,
                    stage_message="Analyzing viral hooks, topics & speaker turns...",
                )

            # 2b. Optional Privacy-Gated Cloud Visual Analysis (skips automatically if unapproved/disabled)
            try:
                from viralcut.intelligence.visual_stage import VisualAnalysisStage

                VisualAnalysisStage(database_url=database_url).run(ctx)
            except Exception as vis_exc:
                _logger.debug("Optional visual stage skipped/non-fatal: %s", vis_exc)

            # 3 & 4. Candidate selection / filtering
            if selected_clip_ids:
                all_candidates = db_ops.get_candidates(session, project_id)
                selected_set = set(selected_clip_ids)
                matched = [
                    CandidateClip(
                        id=c.id,
                        start=c.start,
                        end=c.end,
                        text=c.text,
                        scores=c.scores_json or {},
                        rationale=c.rationale,
                        hook_caption=getattr(c, "topic", None),
                        retention_highlights=list(getattr(c, "warnings_json", None) or []),
                    )
                    for c in all_candidates
                    if c.id in selected_set
                ]
                if not matched:
                    if eff_skip_stt:
                        matched = build_audio_energy_candidates(
                            ingest_result.audio_path,
                            float(media.duration or 30.0),
                            count=clips_count,
                            target_duration=target_duration,
                            strict_under_1min=strict_under_1min,
                        )
                    else:
                        cand_stage = CandidateStage()
                        cand_stage.run(ctx)
                        rank_stage = RankStage()
                        rank_result = rank_stage.run(ctx)
                        matched = rank_result.candidates[:clips_count]
                if strict_under_1min:
                    matched = [
                        c.model_copy(update={"end": round(c.start + 59.0, 3)})
                        if (c.end - c.start) > 59.0
                        else c
                        for c in matched
                    ]
                ctx.artifacts["rank"] = RankResult(candidates=matched)
            else:
                if eff_skip_stt:
                    final_cands = build_audio_energy_candidates(
                        ingest_result.audio_path,
                        float(media.duration or 30.0),
                        count=clips_count,
                        target_duration=target_duration,
                        strict_under_1min=strict_under_1min,
                    )
                else:
                    cand_stage = CandidateStage()
                    cand_stage.run(ctx)
                    rank_stage = RankStage()
                    rank_result = rank_stage.run(ctx)
                    final_cands = rank_result.candidates
                if character_focus and character_focus.get("filter_clips_by_selected"):
                    from viralcut.vision.character_scanner import filter_candidates_by_characters

                    final_cands = filter_candidates_by_characters(final_cands, character_focus)
                ctx.artifacts["rank"] = RankResult(candidates=final_cands)
                db_ops.save_candidates(session, project_id, final_cands)
                session.commit()

            if _check_cancelled(session, job_id):
                return

            prefer_gpu = bool(getattr(settings, "prefer_gpu_encode", True))
            use_cpu_master = bool(tier.prefer_cpu_quality and not prefer_gpu)
            encoder_label = "GPU"
            if use_cpu_master:
                encoder_label = f"CPU Master ({'libx265' if resolved_codec == 'h265' else 'libx264'})"
                hw = "libx265" if resolved_codec == "h265" else "libx264"
            elif resolved_codec == "h265":
                try:
                    hw = detect_hw_encoder("h265")
                    encoder_label = f"GPU ({hw})" if hw != "libx265" else "CPU (libx265)"
                except Exception:
                    hw = "libx265"
                    encoder_label = "CPU (libx265)"
            else:
                try:
                    hw = detect_hw_encoder("h264")
                    encoder_label = f"GPU ({hw})" if hw != "libx264" else "CPU (libx264)"
                except Exception:
                    hw = "libx264"
                    encoder_label = "CPU (libx264)"

            _set_job_progress(
                session,
                job_id,
                progress=0.58,
                stage_message=f"Tracking active speakers & rendering {platform} ({target_width}x{target_height}) via {encoder_label}...",
            )

            # 5. Render
            exports_dir = settings.resolved_exports_dir()

            effective_music_spec = music_track or branding.get("music_track")
            resolved_music = get_music_track_path(cache.cache_dir, effective_music_spec) or settings.fx_music_path
            resolved_sfx = get_sfx_dir(cache.cache_dir, settings.fx_sfx_dir)
            effective_cleanup = bool(speech_cleanup or branding.get("speech_cleanup", False))

            raw_wm_path = branding.get("watermark_path") or (preset_obj.watermark_path if preset_obj else None)
            wm_path = Path(raw_wm_path) if raw_wm_path and Path(raw_wm_path).is_file() else None
            wm_pos = str(
                branding.get("watermark_position")
                or (preset_obj.watermark_position if preset_obj else "top-right")
            ).replace("_", "-")
            wm_opacity = float(
                branding.get("watermark_opacity")
                if branding.get("watermark_opacity") is not None
                else (preset_obj.watermark_opacity if preset_obj else 0.75)
            )
            wm_scale = float(
                branding.get("watermark_scale")
                if branding.get("watermark_scale") is not None
                else (preset_obj.watermark_scale if preset_obj else 0.14)
            )
            effective_pad_colour = (
                preset_obj.pad_colour
                if (preset_obj and preset_obj.pad_colour)
                else "black"
            )

            resolved_framing_mode = (framing_mode or "auto").strip() or "auto"
            plan_config = PlanConfig(
                width=target_width,
                height=target_height,
                aspect_ratio=target_aspect,
                caption_style_ref=caption_style,
                split_two_speakers=bool(split_two_speakers or resolved_framing_mode == "interview_split"),
                default_framing_mode=resolved_framing_mode,
                character_focus=character_focus,
            )
            render_config = RenderConfig(
                width=target_width,
                height=target_height,
                fps=float(target_fps or 30.0),
                crf=tier_crf,
                preset=tier.cpu_preset,
                audio_bitrate=tier.audio_bitrate,
                video_codec=resolved_codec,
                quality_level=tier.id,
                prefer_cpu_quality=use_cpu_master,
                hwaccel=bool(getattr(settings, "ffmpeg_hwaccel", True)),
                ffmpeg_threads=get_ffmpeg_thread_cap(getattr(settings, "ffmpeg_threads", 0) or None),
                fast_scale=(tier.id != "maximum"),
                preserve_source_fps=preserve_source_fps,
                source_is_hdr=bool(getattr(media, "is_hdr", False)),
                burn_captions=burn_captions,
                thumbnail=thumbnail,
                pad_colour=effective_pad_colour,
                visual_effect=visual_effect,
                punch_in=punch_in,
                punch_in_config=PunchInConfig() if punch_in else None,
                music_path=resolved_music,
                sfx_dir=resolved_sfx,
                speech_cleanup=effective_cleanup,
                watermark_path=wm_path,
                watermark_position=wm_pos,
                watermark_opacity=wm_opacity,
                watermark_scale=wm_scale,
                platform=platform,
                brand_color=branding.get("brand_color"),
                intro_text=branding.get("intro_text"),
                outro_text=branding.get("outro_text"),
                max_duration=59.2 if strict_under_1min else None,
            )
            resolved_profile_id = profile_id or (project.settings_json or {}).get("profile_id")
            clip_timelines = (project.settings_json or {}).get("clip_timelines") or {}
            caption_config = CAPTION_PRESETS.get(caption_style, None)
            render_stage = RenderStage(
                render_config=render_config,
                plan_config=plan_config,
                caption_config=caption_config,
                captions=burn_captions,
                thumbnails=thumbnail,
                visual_effect=visual_effect,
                exports_dir=exports_dir,
                force=True,
                tighten_silence=tighten_silence,
                fx_style=(settings_update or {}).get("fx_style"),
                burn_hook=burn_hook,
                hook_texts=hook_texts,
                crop_overrides=crop_overrides,
                target_language=target_language,
                bilingual=bilingual,
                watch_job_id=job_id,
                caption_font_size=caption_font_size,
                strict_under_1min=strict_under_1min,
                profile_id=resolved_profile_id,
                timeline_plans=clip_timelines,
                character_focus=character_focus,
            )
            render_result = render_stage.run(ctx)
            if _check_cancelled(session, job_id):
                return

            _set_job_progress(
                session, job_id, progress=0.88,
                stage_message="Running automated QA checks (resolution, audio loudness, captions)...",
            )

            # 6. QA
            qa_stage = QAStage(
                render_config=render_config,
                exports_dir=exports_dir,
                require_captions=burn_captions,
                force=True,
            )
            qa_result = qa_stage.run(ctx)

            qa_by_id = {q.clip_id: q for q in qa_result.clips}
            manifest = {
                "kind": "standard",
                "platform": platform,
                "width": target_width,
                "height": target_height,
                "aspect_ratio": target_aspect,
                "fps": render_config.fps,
                "quality_level": tier.id,
                "resolution_profile": resolution_profile,
                "video_codec": resolved_codec,
                "crf": tier_crf,
                "source_hdr_tonemapped": bool(getattr(media, "is_hdr", False)),
                "encoder": hw,
                "stage_message": f"Completed {len(render_result.clips)} {platform} clip(s) ({target_width}x{target_height} @ {render_config.fps:g}fps)",
                "clips": [
                    {
                        "index": c.index,
                        "clip_id": c.clip_id,
                        "duration": c.duration,
                        "tracking_mode": c.tracking_mode,
                        "fallback_reason": c.fallback_reason,
                        "qa_passed": qa_by_id.get(c.clip_id).passed if qa_by_id.get(c.clip_id) else True,
                        "qa_warnings": qa_by_id.get(c.clip_id).warnings if qa_by_id.get(c.clip_id) else [],
                        "qa_details": (
                            dict(qa_by_id[c.clip_id].report.details or {})
                            if qa_by_id.get(c.clip_id) and getattr(qa_by_id[c.clip_id], "report", None)
                            else {}
                        ),
                    }
                    for c in render_result.clips
                ],
            }

            output_paths = [str(c.output_path) for c in render_result.clips]
            _set_job_progress(
                session,
                job_id,
                status="done",
                progress=1.0,
                output_paths=output_paths,
                manifest=manifest,
                stage_message=manifest["stage_message"],
            )
            project.status = "completed"
            if project.user_id:
                owner = db_ops.get_user(session, project.user_id)
                if owner and not owner.is_admin:
                    db_ops.increment_subscription_clip_usage(
                        session, project.user_id, len(render_result.clips)
                    )
            session.commit()

        except FFmpegCancelledError:
            _logger.info("Autopilot pipeline cancelled by user for job %s", job_id)
            return
        except Exception as exc:
            _logger.exception("Autopilot pipeline failed for project %s: %s", project_id, exc)
            session.expire_all()
            j_row = db_ops.get_render_job(session, job_id)
            if (j_row and j_row.status == "cancelled") or is_render_job_cancelled(job_id):
                return
            _set_job_progress(
                session,
                job_id,
                status="failed",
                error=str(exc),
                stage_message=f"Failed: {exc}",
            )


def _enforce_render_quota(db: Session, user: db_ops.User, requested_clips: int) -> None:
    """No-op in 100% offline local mode (unlimited local rendering)."""
    return None


def _render_dedupe_params(payload: dict[str, Any]) -> dict[str, Any]:
    """Exclude volatile per-request ids so identical concurrent renders dedupe cleanly."""
    return {k: v for k, v in payload.items() if k != "render_job_id"}


@router.post("/projects/{project_id}/autopilot", response_model=RenderJobResponse, status_code=status.HTTP_202_ACCEPTED)
def start_autopilot(
    project_id: str,
    background_tasks: BackgroundTasks,
    clips: int = Query(default=5, ge=1, le=20),
    target_duration: float | None = Query(default=None, ge=10.0, le=180.0),
    captions: bool = Query(default=True),
    thumbnail: bool = Query(default=True),
    caption_style: str = Query(default="default"),
    visual_effect: str = Query(default="none"),
    style: str | None = Query(default=None),
    platform: str = Query(default="tiktok"),
    burn_hook: bool = Query(default=False),
    punch_in: bool = Query(default=False),
    music_track: str | None = Query(default=None),
    speech_cleanup: bool = Query(default=False),
    tighten_silence: bool = Query(default=False),
    target_language: str | None = Query(default=None),
    source_language: str | None = Query(default=None),
    bilingual: bool = Query(default=False),
    split_two_speakers: bool = Query(default=False),
    framing_mode: str = Query(default="auto"),
    preset_id: str | None = Query(default=None),
    caption_font_size: int | None = Query(default=None, ge=24, le=120),
    strict_under_1min: bool = Query(default=False),
    clickbait_hooks: bool = Query(default=False),
    profile_id: str | None = Query(default=None),
    quality_level: str = Query(default="high"),
    resolution_profile: str = Query(default="auto_source"),
    fps_mode: str = Query(default="source"),
    video_codec: str = Query(default="h264"),
    skip_transcription: bool = Query(default=False),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Start an end-to-end autopilot short creation job for a project."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )
    _enforce_render_quota(db, user, clips)
    clean_target_lang, clean_source_lang = _validate_render_languages(
        target_language=target_language,
        source_language=source_language,
    )
    if clean_source_lang:
        next_s = dict(project.settings_json or {})
        next_s["spoken_language"] = clean_source_lang
        project.settings_json = next_s

    job = db_ops.create_render_job(db, project_id)

    payload = _build_render_payload(
        render_job_id=job.id,
        settings=settings,
        clips_count=clips,
        burn_captions=captions,
        thumbnail=thumbnail,
        caption_style=caption_style,
        visual_effect=visual_effect,
        target_duration=target_duration,
        punch_in=punch_in,
        tighten_silence=tighten_silence,
        platform=platform,
        style=style,
        burn_hook=burn_hook,
        music_track=music_track,
        speech_cleanup=speech_cleanup,
        target_language=clean_target_lang,
        source_language=clean_source_lang,
        bilingual=bilingual,
        split_two_speakers=split_two_speakers,
        framing_mode=framing_mode,
        preset_id=preset_id,
        caption_font_size=caption_font_size,
        strict_under_1min=strict_under_1min,
        clickbait_hooks=clickbait_hooks,
        profile_id=profile_id,
        quality_level=quality_level,
        resolution_profile=resolution_profile,
        fps_mode=fps_mode,
        video_codec=video_codec,
        skip_transcription=bool(skip_transcription or (not captions) or caption_style == "none"),
    )
    queue_job = jobs.enqueue_job(
        db,
        stage=JOB_STAGE_RENDER,
        project_id=project_id,
        params=_render_dedupe_params(payload),
        payload=payload,
        max_attempts=settings.job_max_attempts,
    )
    db.commit()

    # Dispatch to the dedicated bounded render executor so Starlette's request
    # threadpool stays free for auth/polling/health endpoints even under burst load.
    if not settings.worker_enabled:
        _submit_render_job(queue_job.id, settings)

    return _format_job(job)


# ---------------------------------------------------------------------------
# Lightweight FX preview (read-only, no render side effects)
# ---------------------------------------------------------------------------
class FxCueSummary(BaseModel):
    cue_id: str
    kind: str
    clock: str
    start: float
    end: float | None = None
    intensity: float | None = None


class FxSceneSummary(BaseModel):
    clip_id: str
    scene_id: str
    style: str
    seed: int
    duration_e: float
    duration_f: float
    width: int | None = None
    height: int | None = None
    has_warp: bool = False
    has_hook: bool = False
    cue_kinds: list[str] = Field(default_factory=list)
    cues: list[FxCueSummary] = Field(default_factory=list)


class FxPreviewResponse(BaseModel):
    project_id: str
    style: str
    seed: int
    available: bool = True
    note: str | None = None
    clips: list[FxSceneSummary] = Field(default_factory=list)


def _summarise_scene(scene: Any) -> FxSceneSummary:
    """Convert a resolved :class:`FxScene` into a textual summary for the UI."""
    cues = [
        FxCueSummary(
            cue_id=cue.cue_id,
            kind=cue.kind.value,
            clock=cue.clock,
            start=round(float(cue.start), 3),
            end=round(float(cue.end), 3) if cue.end is not None else None,
            intensity=round(float(cue.intensity), 3),
        )
        for cue in scene.cues
    ]
    return FxSceneSummary(
        clip_id=scene.scene_id.split(".", 1)[0],
        scene_id=scene.scene_id,
        style=scene.style.value,
        seed=int(scene.seed),
        duration_e=round(float(scene.duration_e), 3),
        duration_f=round(float(scene.duration_f), 3),
        width=int(scene.width),
        height=int(scene.height),
        has_warp=scene.warp is not None and not scene.warp.is_identity(),
        has_hook=scene.hook is not None,
        cue_kinds=sorted({cue.kind.value for cue in scene.cues}),
        cues=cues,
    )


@router.get(
    "/projects/{project_id}/renders/fx-preview",
    response_model=FxPreviewResponse,
)
def preview_project_fx(
    project_id: str,
    style: str | None = Query(default=None),
    seed: int | None = Query(default=None),
    clip_ids: str | None = Query(
        default=None,
        description="Optional comma-separated subset of candidate clip ids.",
    ),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Resolve the FX cue list for a project's clips **without rendering**.

    Purely a read: it rehydrates the cached transcript (if the project has been
    transcribed) and runs the deterministic, side-effect-free FX resolver for the
    requested style/seed, returning a textual cue summary per clip. No FFmpeg,
    Whisper or render work happens here. Engine-independent throughout
    (AGENTS.md rules 3 & 4).
    """
    from viralcut.core.schemas import CandidateClip
    from viralcut.editing.plan import build_edit_plan
    from viralcut.fx.contracts import EditStyle
    from viralcut.fx.resolver import resolve_fx_scene
    from viralcut.fx.rng import seed_from
    from viralcut.transcription.stage import TranscriptResult

    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )

    # Resolve the requested style, falling back to the configured default.
    resolved_style_value = _coerce_fx_style(style) or _coerce_fx_style(settings.fx_style) or "clean"
    resolved_style = EditStyle(resolved_style_value)

    source = Path(project.source_path)
    source_hash = project.source_hash or ""
    database_url = settings.resolved_database_url()
    cache = StageCache(settings.resolved_cache_dir())
    ctx = PipelineContext(
        project_id=project_id,
        source_path=source,
        source_hash=source_hash,
        cache=cache,
        database_url=database_url,
        settings=settings,
    )

    # Rehydrate the transcript from the stage cache; never re-run Whisper here.
    transcribe_stage = TranscriptionStage(cache=cache, settings=settings, database_url=database_url)
    cached = cache.get(transcribe_stage.cache_key(ctx))
    transcript = None
    if isinstance(cached, dict) and cached.get("transcript"):
        transcript = TranscriptResult.from_dict(cached).transcript

    if transcript is None:
        return {
            "project_id": project_id,
            "style": resolved_style.value,
            "seed": int(seed) if seed is not None else 0,
            "available": False,
            "note": "No transcript cached yet. Run \"Discover Moments\" first to preview FX.",
            "clips": [],
        }

    wanted = {c.strip() for c in clip_ids.split(",") if c.strip()} if clip_ids else None
    candidates = [
        CandidateClip(
            id=c.id,
            start=c.start,
            end=c.end,
            text=c.text,
            scores=c.scores_json or {},
            rationale=c.rationale,
        )
        for c in db_ops.get_candidates(db, project_id)
        if wanted is None or c.id in wanted
    ]
    if not candidates:
        return {
            "project_id": project_id,
            "style": resolved_style.value,
            "seed": int(seed) if seed is not None else 0,
            "available": False,
            "note": "No candidate clips found for this project.",
            "clips": [],
        }

    # Cheap, deterministic plan build: no media probe and no face tracking.
    plan = build_edit_plan(
        candidates,
        source_hash=source_hash,
        media=None,
        source_path=None,
        enable_face_tracking=False,
    )
    resolved_seed = int(seed) if seed is not None else int(settings.fx_seed)
    scenes = [
        _summarise_scene(
            resolve_fx_scene(plan, instruction, transcript, style=resolved_style, seed=resolved_seed)
        )
        for instruction in plan.clips
    ]

    return {
        "project_id": project_id,
        "style": resolved_style.value,
        "seed": resolved_seed,
        "available": True,
        "note": None,
        "clips": scenes,
    }


@router.get("/projects/{project_id}/renders/latest", response_model=RenderJobResponse | None)
def get_latest_project_render(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any] | None:
    """Get the most recent render or autopilot job for a project."""
    from sqlalchemy import select
    require_owned_project(db, project_id, user)
    jobs = db.scalars(
        select(db_ops.RenderJob)
        .where(db_ops.RenderJob.project_id == project_id)
        .order_by(db_ops.RenderJob.created_at.desc())
        .limit(1)
    ).all()
    if not jobs:
        return None
    return _format_job(jobs[0])


@router.get("/renders/{job_id}", response_model=RenderJobResponse)
def get_render_job_status(
    job_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Get the status, progress, and output paths of a render/autopilot job."""
    job = db_ops.get_render_job(db, job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Render job '{job_id}' not found.",
        )
    require_owned_project(db, job.project_id, user)
    return _format_job(job)


@router.get("/renders/{job_id}/download")
def download_rendered_clip(
    job_id: str,
    index: int = Query(default=0, ge=0),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Download a rendered vertical MP4 clip by job ID and clip index."""
    job = db_ops.get_render_job(db, job_id)
    if not job or job.status != "done":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Completed render job '{job_id}' not found.",
        )
    require_owned_project(db, job.project_id, user)

    output_paths = job.output_paths_json or []
    if index >= len(output_paths):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Clip index {index} out of range (total: {len(output_paths)}).",
        )

    clip_path = Path(output_paths[index])
    if not clip_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Rendered file '{clip_path.name}' not found on disk.",
        )

    return FileResponse(
        path=str(clip_path),
        media_type="video/mp4",
        filename=clip_path.name,
    )


class BatchRenderRequest(BaseModel):
    clip_ids: list[str] = Field(default_factory=list)
    platform: str = "tiktok"
    caption_style: str = "hormozi"
    visual_effect: str = "none"
    burn_captions: bool = True
    punch_in: bool = False
    tighten_silence: bool = False
    target_duration: float | None = Field(default=None, ge=10.0, le=180.0)
    style: str | None = None
    burn_hook: bool = False
    hook_texts: dict[str, str] | None = None
    music_track: str | None = None
    speech_cleanup: bool = False
    target_language: str | None = None
    source_language: str | None = None
    bilingual: bool = False
    split_two_speakers: bool = False
    framing_mode: str = "auto"
    preset_id: str | None = None
    caption_font_size: int | None = Field(default=None, ge=24, le=120)
    strict_under_1min: bool = False
    clickbait_hooks: bool = False
    profile_id: str | None = None
    quality_level: str = "high"
    resolution_profile: str = "auto_source"
    fps_mode: str = "source"
    video_codec: str = "h264"
    skip_transcription: bool = False


@router.post(
    "/projects/{project_id}/renders/batch",
    response_model=RenderJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def batch_render_clips(
    project_id: str,
    payload: BatchRenderRequest,
    background_tasks: BackgroundTasks,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Render a batch of selected candidate clips with platform-specific presets."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )

    clips_count = len(payload.clip_ids) if payload.clip_ids else settings.clip_count
    _enforce_render_quota(db, user, clips_count)
    clean_target_lang, clean_source_lang = _validate_render_languages(
        target_language=payload.target_language,
        source_language=payload.source_language,
    )
    if clean_source_lang:
        next_s = dict(project.settings_json or {})
        next_s["spoken_language"] = clean_source_lang
        project.settings_json = next_s

    job = db_ops.create_render_job(db, project_id)

    render_payload = _build_render_payload(
        render_job_id=job.id,
        settings=settings,
        clips_count=clips_count,
        burn_captions=payload.burn_captions,
        thumbnail=True,
        caption_style=payload.caption_style,
        visual_effect=payload.visual_effect,
        target_duration=payload.target_duration,
        selected_clip_ids=payload.clip_ids if payload.clip_ids else None,
        punch_in=payload.punch_in,
        tighten_silence=payload.tighten_silence,
        platform=payload.platform,
        style=payload.style,
        burn_hook=payload.burn_hook,
        hook_texts=payload.hook_texts,
        music_track=payload.music_track,
        speech_cleanup=payload.speech_cleanup,
        target_language=clean_target_lang,
        source_language=clean_source_lang,
        bilingual=payload.bilingual,
        split_two_speakers=payload.split_two_speakers,
        framing_mode=payload.framing_mode,
        preset_id=payload.preset_id,
        caption_font_size=payload.caption_font_size,
        strict_under_1min=payload.strict_under_1min,
        clickbait_hooks=payload.clickbait_hooks,
        profile_id=payload.profile_id,
        quality_level=payload.quality_level,
        resolution_profile=payload.resolution_profile,
        fps_mode=payload.fps_mode,
        video_codec=payload.video_codec,
        skip_transcription=bool(payload.skip_transcription or (not payload.burn_captions) or payload.caption_style == "none"),
    )
    queue_job = jobs.enqueue_job(
        db,
        stage=JOB_STAGE_RENDER,
        project_id=project_id,
        params=_render_dedupe_params(render_payload),
        payload=render_payload,
        max_attempts=settings.job_max_attempts,
    )
    db.commit()

    if not settings.worker_enabled:
        _submit_render_job(queue_job.id, settings)

    return _format_job(job)


# ---------------------------------------------------------------------------
# Queue integration helpers
# ---------------------------------------------------------------------------
def _coerce_fx_style(style: str | None) -> str | None:
    """Return a validated :class:`EditStyle` value, or ``None`` if absent/invalid.

    Keeps the batch-render payload engine-independent: an unknown style string is
    silently ignored (falling back to the configured default) rather than raising,
    and a valid value is normalised to its canonical lowercase form.
    """
    if style is None:
        return None
    from viralcut.fx.contracts import EditStyle

    try:
        return EditStyle(style).value
    except ValueError:
        return None


def _validate_render_languages(
    *,
    target_language: str | None = None,
    source_language: str | None = None,
) -> tuple[str | None, str | None]:
    from viralcut.editing.translator import (
        ALLOWED_SOURCE_LANGUAGES,
        SUPPORTED_LANGUAGES,
        normalize_language_code,
    )

    clean_target: str | None = None
    if target_language is not None and target_language.strip():
        norm_t = normalize_language_code(target_language, allow_auto=False, default="")
        if norm_t not in SUPPORTED_LANGUAGES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unsupported caption language '{target_language}'. Only 'en' and 'hi' are supported.",
            )
        clean_target = norm_t

    clean_source: str | None = None
    if source_language is not None and source_language.strip():
        norm_s = normalize_language_code(source_language, allow_auto=True, default="")
        if norm_s not in ALLOWED_SOURCE_LANGUAGES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unsupported audio language '{source_language}'. Use 'auto', 'en', or 'hi'.",
            )
        clean_source = norm_s

    return clean_target, clean_source


def _build_render_payload(
    *,
    render_job_id: str,
    settings: Settings,
    clips_count: int,
    burn_captions: bool,
    thumbnail: bool,
    caption_style: str,
    visual_effect: str,
    target_duration: float | None = None,
    selected_clip_ids: list[str] | None = None,
    punch_in: bool = False,
    tighten_silence: bool = False,
    platform: str = "tiktok",
    style: str | None = None,
    burn_hook: bool = False,
    hook_texts: dict[str, str] | None = None,
    music_track: str | None = None,
    speech_cleanup: bool = False,
    target_language: str | None = None,
    source_language: str | None = None,
    bilingual: bool = False,
    split_two_speakers: bool = False,
    framing_mode: str = "auto",
    preset_id: str | None = None,
    caption_font_size: int | None = None,
    strict_under_1min: bool = False,
    clickbait_hooks: bool = False,
    profile_id: str | None = None,
    quality_level: str = "high",
    resolution_profile: str = "auto_source",
    fps_mode: str = "source",
    video_codec: str = "h264",
    skip_transcription: bool = False,
) -> dict[str, Any]:
    """Build the engine-independent JSON payload stored on the queued job."""
    resolved_style = _coerce_fx_style(style) or settings.fx_style
    return {
        "render_job_id": render_job_id,
        "clips_count": clips_count,
        "burn_captions": burn_captions,
        "thumbnail": thumbnail,
        "caption_style": caption_style,
        "visual_effect": visual_effect,
        "target_duration": target_duration,
        "selected_clip_ids": list(selected_clip_ids) if selected_clip_ids else None,
        "punch_in": punch_in,
        "tighten_silence": tighten_silence,
        "platform": platform,
        "burn_hook": burn_hook,
        "hook_texts": hook_texts,
        "music_track": music_track,
        "speech_cleanup": speech_cleanup,
        "target_language": target_language,
        "source_language": source_language,
        "bilingual": bilingual,
        "split_two_speakers": split_two_speakers,
        "framing_mode": framing_mode,
        "preset_id": preset_id,
        "caption_font_size": caption_font_size,
        "strict_under_1min": strict_under_1min,
        "clickbait_hooks": clickbait_hooks,
        "profile_id": profile_id,
        "quality_level": quality_level,
        "resolution_profile": resolution_profile,
        "fps_mode": fps_mode,
        "video_codec": video_codec,
        "skip_transcription": skip_transcription,
        "explicit_style": style is not None,
        "settings_update": {"fx_style": resolved_style},
    }


def _execute_queued_job(payload: dict[str, Any], settings: Settings) -> str | None:
    """Decode a queued render payload and run the autopilot pipeline. Returns RenderJob error if failed."""
    raw_render_job_id = payload.get("render_job_id")
    project_id = payload.get("project_id")
    if raw_render_job_id is None or project_id is None:
        raise ValueError("Queued render job payload is missing 'project_id'/'render_job_id'.")

    _run_autopilot_task(
        project_id=str(project_id),
        job_id=str(raw_render_job_id),
        clips_count=int(payload.get("clips_count", settings.clip_count)),
        burn_captions=bool(payload.get("burn_captions", True)),
        thumbnail=bool(payload.get("thumbnail", True)),
        caption_style=str(payload.get("caption_style", "default")),
        visual_effect=str(payload.get("visual_effect", "none")),
        settings=settings,
        target_duration=payload.get("target_duration"),
        selected_clip_ids=payload.get("selected_clip_ids"),
        punch_in=bool(payload.get("punch_in", False)),
        tighten_silence=bool(payload.get("tighten_silence", False)),
        platform=str(payload.get("platform", "tiktok")),
        settings_update=payload.get("settings_update") or None,
        burn_hook=bool(payload.get("burn_hook", False)),
        hook_texts=payload.get("hook_texts"),
        music_track=payload.get("music_track"),
        speech_cleanup=bool(payload.get("speech_cleanup", False)),
        target_language=payload.get("target_language"),
        source_language=payload.get("source_language"),
        bilingual=bool(payload.get("bilingual", False)),
        split_two_speakers=bool(payload.get("split_two_speakers", False)),
        framing_mode=str(payload.get("framing_mode", "auto")),
        preset_id=payload.get("preset_id"),
        explicit_style=bool(payload.get("explicit_style", False)),
        caption_font_size=payload.get("caption_font_size"),
        strict_under_1min=bool(payload.get("strict_under_1min", False)),
        clickbait_hooks=bool(payload.get("clickbait_hooks", False)),
        profile_id=payload.get("profile_id"),
        quality_level=str(payload.get("quality_level", "high")),
        resolution_profile=str(payload.get("resolution_profile", "auto_source")),
        fps_mode=str(payload.get("fps_mode", "source")),
        video_codec=str(payload.get("video_codec", "h264")),
        skip_transcription=bool(payload.get("skip_transcription", False)),
    )
    from viralcut.projects.db import get_session_factory

    with get_session_factory(settings.resolved_database_url())() as check_sess:
        rj = db_ops.get_render_job(check_sess, str(raw_render_job_id))
        if rj is not None and rj.status == "failed":
            return rj.error or "Render task failed"
    return None


def _run_claimed_render(payload: dict[str, Any], record: Any) -> None:
    """Worker-loop handler: execute a claimed render job with fresh settings."""
    settings = get_settings()
    try:
        render_err = _execute_queued_job(payload, settings)
        if render_err is not None:
            active = jobs.JobScheduler(database_url=settings.resolved_database_url())
            active.fail(record.id, error=render_err, max_attempts=1)
    except ValueError as exc:
        # Poison payload: retrying cannot help, so force the attempts to the max
        # on the very first failure to route it straight to the dead-letter.
        active = jobs.JobScheduler(database_url=settings.resolved_database_url())
        active.fail(record.id, error=str(exc), max_attempts=1)
        return


_RENDER_EXECUTOR_LOCK = threading.Lock()
_RENDER_EXECUTOR: ThreadPoolExecutor | None = None
_RENDER_EXECUTOR_WORKERS: int = 0
_INFLIGHT_RENDER_FUTURES: set[Future[Any]] = set()


def _get_render_executor(settings: Settings) -> ThreadPoolExecutor:
    """Return a bounded ThreadPoolExecutor dedicated solely to render jobs."""
    global _RENDER_EXECUTOR, _RENDER_EXECUTOR_WORKERS
    desired = max(1, int(getattr(settings, "max_concurrent_renders", 1) or 1))
    with _RENDER_EXECUTOR_LOCK:
        if _RENDER_EXECUTOR is None or _RENDER_EXECUTOR_WORKERS != desired:
            if _RENDER_EXECUTOR is not None:
                _RENDER_EXECUTOR.shutdown(wait=False)
            _RENDER_EXECUTOR = ThreadPoolExecutor(
                max_workers=desired,
                thread_name_prefix="clipcat-render",
            )
            _RENDER_EXECUTOR_WORKERS = desired
        return _RENDER_EXECUTOR


def _track_render_future(fut: Future[Any]) -> None:
    with _RENDER_EXECUTOR_LOCK:
        _INFLIGHT_RENDER_FUTURES.add(fut)
    fut.add_done_callback(lambda f: _INFLIGHT_RENDER_FUTURES.discard(f))


def wait_for_render_executor(timeout: float = 5.0) -> None:
    """Wait for currently submitted render executor futures (primarily for tests/shutdown)."""
    from concurrent.futures import wait as _wait_futures

    with _RENDER_EXECUTOR_LOCK:
        pending = list(_INFLIGHT_RENDER_FUTURES)
    if pending:
        _wait_futures(pending, timeout=timeout)


def _submit_render_job(job_id: str, settings: Settings) -> Future[Any]:
    """Queue a specific job onto the bounded render executor without blocking Starlette."""
    fut = _get_render_executor(settings).submit(_dispatch_queued_job, job_id, settings)
    _track_render_future(fut)
    return fut


def _execute_with_heartbeat(job_id: str, payload: dict[str, Any], settings: Settings) -> str | None:
    """Run one queued render while periodically heartbeating ``locked_at``."""
    database_url = settings.resolved_database_url()
    stale_secs = float(getattr(settings, "job_stale_lock_seconds", 3600.0) or 3600.0)
    hb_interval = max(5.0, min(60.0, stale_secs / 4.0))
    stop_hb = threading.Event()

    def _hb_loop() -> None:
        while not stop_hb.wait(hb_interval):
            try:
                with session_scope(database_url) as hb_sess:
                    jobs.heartbeat_job(hb_sess, job_id)
            except Exception:
                _logger.debug("Render job %s heartbeat failed", job_id, exc_info=True)

    hb_thread = threading.Thread(target=_hb_loop, daemon=True, name=f"hb-r-{job_id[:8]}")
    hb_thread.start()
    try:
        return _execute_queued_job(payload, settings)
    finally:
        stop_hb.set()
        hb_thread.join(timeout=0.5)


def _run_next_due_render_once(settings: Settings) -> None:
    """Claim and run at most ONE due pending render job asynchronously on the bounded executor."""
    if settings.worker_enabled:
        return
    database_url = settings.resolved_database_url()
    stale_secs = float(getattr(settings, "job_stale_lock_seconds", 3600.0) or 3600.0)
    with session_scope(database_url) as session:
        next_job = jobs.claim_next_due(
            session,
            max_concurrent=settings.max_concurrent_renders,
            worker_id="dispatch-worker",
            stale_lock_seconds=stale_secs,
        )
        if next_job is None:
            return
        next_id = next_job.id
        payload = dict(next_job.payload_json or {})
        payload.setdefault("project_id", next_job.project_id)

    try:
        render_err = _execute_with_heartbeat(next_id, payload, settings)
        if render_err is not None:
            with session_scope(database_url) as session:
                jobs.fail_job(session, next_id, error=render_err, max_attempts=1)
        else:
            with session_scope(database_url) as session:
                jobs.complete_job(session, next_id)
    except ValueError as exc:
        with session_scope(database_url) as session:
            jobs.fail_job(session, next_id, error=str(exc), max_attempts=1)
    except Exception as exc:  # noqa: BLE001
        _logger.exception("Queued render job %s failed: %s", next_id, exc)
        with session_scope(database_url) as session:
            jobs.fail_job(
                session,
                next_id,
                error=str(exc),
                max_attempts=settings.job_max_attempts,
                backoff_seconds=settings.job_retry_backoff_seconds,
            )
    finally:
        _schedule_next_due_render(settings)


def _schedule_next_due_render(settings: Settings) -> None:
    """If pending due jobs remain, schedule one async claim on the bounded render executor."""
    if settings.worker_enabled:
        return
    database_url = settings.resolved_database_url()
    with session_scope(database_url) as session:
        has_pending = db_ops.count_jobs_by_state(session, jobs.JobState.PENDING.value) > 0
    if has_pending:
        fut = _get_render_executor(settings).submit(_run_next_due_render_once, settings)
        _track_render_future(fut)


def _dispatch_queued_job(job_id: str, settings: Settings) -> None:
    """Claim and run a single queued job on the bounded render executor, then hand off any next item."""
    database_url = settings.resolved_database_url()
    stale_secs = float(getattr(settings, "job_stale_lock_seconds", 3600.0) or 3600.0)
    with session_scope(database_url) as session:
        job = jobs.claim_job(
            session,
            job_id,
            max_concurrent=settings.max_concurrent_renders,
            worker_id="dispatch",
            stale_lock_seconds=stale_secs,
        )
        if job is None:
            _logger.info(
                "Render job %s left queued (admission control saturated).", job_id
            )
            return
        payload = dict(job.payload_json or {})
        payload.setdefault("project_id", job.project_id)

    try:
        render_err = _execute_with_heartbeat(job_id, payload, settings)
        if render_err is not None:
            with session_scope(database_url) as session:
                jobs.fail_job(session, job_id, error=render_err, max_attempts=1)
        else:
            with session_scope(database_url) as session:
                jobs.complete_job(session, job_id)
    except ValueError as exc:
        with session_scope(database_url) as session:
            jobs.fail_job(session, job_id, error=str(exc), max_attempts=1)
    except Exception as exc:  # noqa: BLE001 - mirror _run_autopilot_task failure shape
        _logger.exception("Queued render job %s failed: %s", job_id, exc)
        with session_scope(database_url) as session:
            jobs.fail_job(
                session,
                job_id,
                error=str(exc),
                max_attempts=settings.job_max_attempts,
                backoff_seconds=settings.job_retry_backoff_seconds,
            )
    finally:
        _schedule_next_due_render(settings)


# ---------------------------------------------------------------------------
# Cancel / Retry endpoints
# ---------------------------------------------------------------------------

@router.post("/renders/{job_id}/cancel", response_model=RenderJobResponse)
def cancel_render_job(
    job_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Cancel a running or pending render job."""
    job = db_ops.get_render_job(db, job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Render job '{job_id}' not found.",
        )
    require_owned_project(db, job.project_id, user)
    if job.status in ("done", "cancelled"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel a job with status '{job.status}'.",
        )
    try:
        from sqlalchemy import select
        from viralcut.workers.scheduler import JobQueue

        db_ops.update_render_job(
            db,
            job_id,
            status="cancelled",
            logs=json.dumps({"stage_message": "Render cancelled by user"}),
        )
        pending_rows = db.scalars(
            select(JobQueue).where(
                JobQueue.project_id == job.project_id,
                JobQueue.stage == JOB_STAGE_RENDER,
                JobQueue.state == "pending",
            )
        ).all()
        for q_row in pending_rows:
            if (q_row.payload_json or {}).get("render_job_id") == job_id:
                jobs.dead_letter(db, q_row.id, error="Cancelled by user")
        db.commit()
        killed = cancel_render_job_processes(job_id)
        if killed:
            _logger.info("Cancelled render job %s and terminated %d active FFmpeg process(es)", job_id, killed)
    except Exception as exc:
        db.rollback()
        _logger.exception("Failed to cancel queued render job %s atomically: %s", job_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to cancel render job cleanly: {exc}",
        ) from exc
    db.refresh(job)
    return _format_job(job)


@router.post("/renders/{job_id}/retry", response_model=RenderJobResponse)
def retry_render_job(
    job_id: str,
    background_tasks: BackgroundTasks,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Retry a failed or cancelled render job by re-dispatching it."""
    job = db_ops.get_render_job(db, job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Render job '{job_id}' not found.",
        )
    require_owned_project(db, job.project_id, user)
    _enforce_render_quota(db, user, 1)
    if job.status not in ("failed", "cancelled"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Can only retry failed or cancelled jobs (current: '{job.status}').",
        )

    database_url = settings.resolved_database_url()
    with session_scope(database_url) as session:
        from sqlalchemy import select
        from viralcut.workers.scheduler import JobQueue

        recent_queues = session.scalars(
            select(JobQueue)
            .where(JobQueue.project_id == job.project_id, JobQueue.stage == JOB_STAGE_RENDER)
            .order_by(JobQueue.created_at.desc())
            .limit(10)
        ).all()
        matched_q = next(
            (q for q in recent_queues if (q.payload_json or {}).get("render_job_id") == job_id),
            None,
        ) or (recent_queues[0] if recent_queues else None)
        payload = dict(matched_q.payload_json) if matched_q and matched_q.payload_json else {}

    if not payload:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No queued render payload found for this job; start a new render instead.",
        )

    new_job = db_ops.create_render_job(db, job.project_id)
    db.commit()

    payload["render_job_id"] = new_job.id
    payload["project_id"] = job.project_id
    queue_job = jobs.enqueue_job(
        db,
        stage=JOB_STAGE_RENDER,
        project_id=job.project_id,
        params=_render_dedupe_params(payload),
        payload=payload,
        max_attempts=settings.job_max_attempts,
    )
    db.commit()
    if not settings.worker_enabled:
        _submit_render_job(queue_job.id, settings)

    return _format_job(new_job)


#: Register the render-stage handler for the standalone in-process worker loop.
register_handler(JOB_STAGE_RENDER, _run_claimed_render)


# ---------------------------------------------------------------------------
# A/B Test Variants, Manifest, & Export All ZIP
# ---------------------------------------------------------------------------
class ABVariantSpec(BaseModel):
    label: str
    caption_style: str = "hormozi"
    visual_effect: str = "none"
    style: str = "clean"
    hook_text: str | None = None
    target_face_index: int | None = None


class ABVariantsRequest(BaseModel):
    platform: str = "tiktok"
    variants: list[ABVariantSpec] | None = None


def _run_ab_variants_task(
    project_id: str,
    clip_id: str,
    job_id: str,
    platform: str,
    variants: list[ABVariantSpec],
    settings: Settings,
) -> None:
    """Render 2-3 style variants of the same clip concurrently into a single RenderJob."""
    from viralcut.core.hashing import hash_dict, short_hash
    from viralcut.core.schemas import CandidateClip
    from viralcut.editing.captions import (
        build_caption_track,
        caption_config_for_platform,
        write_ass,
        write_srt,
    )
    from viralcut.editing.plan import build_edit_plan
    from viralcut.editing.render import HookOverlayConfig, render_clip
    from viralcut.fx.contracts import EditStyle
    from viralcut.fx.music_gen import get_music_track_path, get_sfx_dir
    from viralcut.fx.resolver import resolve_fx_scene
    from viralcut.fx.rng import seed_from
    from viralcut.intelligence.segmenter import flatten_words
    from viralcut.projects.db import get_session_factory
    from viralcut.transcription.stage import TranscriptResult

    session_factory = get_session_factory(settings.resolved_database_url())
    with (
        low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))),
        active_render_job(job_id),
        session_factory() as session,
    ):
        if _check_cancelled(session, job_id) or is_render_job_cancelled(job_id):
            return
        project = db_ops.get_project(session, project_id)
        if not project or not project.source_path:
            _set_job_progress(session, job_id, status="failed", error="Project or source missing.")
            return
        cand_row = next((c for c in db_ops.get_candidates(session, project_id) if c.id == clip_id), None)
        if not cand_row:
            _set_job_progress(session, job_id, status="failed", error=f"Clip '{clip_id}' not found.")
            return

        _set_job_progress(
            session,
            job_id,
            status="running",
            progress=0.15,
            stage_message=f"Rendering {len(variants)} A/B style variants in parallel...",
        )

        source = Path(project.source_path)
        source_hash = project.source_hash or ""
        cache = StageCache(settings.resolved_cache_dir())
        database_url = settings.resolved_database_url()
        exports_dir = settings.resolved_exports_dir()
        tw, th, aspect = resolve_platform_dimensions(platform)

        ctx = PipelineContext(
            project_id=project_id,
            source_path=source,
            source_hash=source_hash,
            cache=cache,
            database_url=database_url,
            settings=settings,
        )
        try:
            ingest_res = IngestStage().run(ctx)
            media = ingest_res.media
        except Exception:
            media = None
        if media is not None:
            tw, th, aspect = resolve_export_dimensions(
                platform,
                source_width=media.width,
                source_height=media.height,
                resolution_profile="auto_source",
                rotation=media.rotation,
            )
            ab_fps, ab_force_cfr = resolve_target_fps(
                media.fps,
                fps_mode="source",
                is_vfr=bool(getattr(media, "is_vfr", False)),
            )
            ab_preserve_fps = not ab_force_cfr
        else:
            ab_fps, ab_preserve_fps = 30.0, True

        t_res: TranscriptResult | None = None
        try:
            t_res = TranscriptionStage().run(ctx)
        except Exception:
            pass
        words = flatten_words(t_res.transcript) if t_res else []

        candidate = CandidateClip(
            id=cand_row.id,
            start=cand_row.start,
            end=cand_row.end,
            text=cand_row.text,
            scores=cand_row.scores_json or {},
            rationale=cand_row.rationale,
        )

        proj_settings = dict(project.settings_json or {})
        branding = dict(proj_settings.get("branding") or {})
        raw_wm = branding.get("watermark_path")
        wm_path = Path(raw_wm) if raw_wm and Path(raw_wm).is_file() else None
        wm_pos = str(branding.get("watermark_position") or "top-right").replace("_", "-")
        wm_opacity = float(branding.get("watermark_opacity", 0.75))
        wm_scale = float(branding.get("watermark_scale", 0.14))
        brand_color = branding.get("brand_color")
        resolved_music = get_music_track_path(cache.cache_dir, branding.get("music_track")) or settings.fx_music_path
        resolved_sfx = get_sfx_dir(cache.cache_dir, settings.fx_sfx_dir)
        brand_ass = RenderStage._brand_color_to_ass(brand_color)

        def _render_variant(v_idx: int, spec: ABVariantSpec) -> tuple[int, str, dict[str, Any]]:
            with active_render_job(job_id):
                return _render_variant_inner(v_idx, spec)

        def _render_variant_inner(v_idx: int, spec: ABVariantSpec) -> tuple[int, str, dict[str, Any]]:
            override_map = (
                {clip_id: {"target_face_index": spec.target_face_index}}
                if spec.target_face_index is not None
                else None
            )
            plan = build_edit_plan(
                [candidate],
                source_hash=source_hash,
                source_path=source,
                media=media,
                config=PlanConfig(width=tw, height=th, aspect_ratio=aspect, caption_style_ref=spec.caption_style),
                cache=cache,
                crop_overrides=override_map,
            )
            instr = plan.clips[0]
            out_dir = exports_dir / f"{project_id[:16]}_ab"
            out_dir.mkdir(parents=True, exist_ok=True)
            v_hash = short_hash(hash_dict({"clip": clip_id, "v": v_idx, "label": spec.label}), length=6)
            mp4_path = out_dir / f"ab_{v_idx + 1}_{v_hash}.mp4"
            jpg_path = out_dir / f"ab_{v_idx + 1}_{v_hash}.jpg"
            ass_path = out_dir / f"ab_{v_idx + 1}_{v_hash}.ass"
            srt_path = out_dir / f"ab_{v_idx + 1}_{v_hash}.srt"

            cap_cfg = caption_config_for_platform(
                CAPTION_PRESETS.get(spec.caption_style),
                tw,
                th,
                brand_highlight_ass=brand_ass,
            )
            track = build_caption_track(words, float(instr.in_point), float(instr.out_point), config=cap_cfg)

            try:
                fx_s = EditStyle(spec.style)
            except ValueError:
                fx_s = EditStyle.CLEAN

            fx_scene = None
            if t_res and settings.fx_enabled:
                fx_scene = resolve_fx_scene(
                    plan,
                    instr,
                    t_res.transcript,
                    style=fx_s,
                    seed=seed_from(source_hash, f"{fx_s.value}_{v_idx}"),
                )

            if fx_scene:
                from viralcut.editing.captions import render_srt
                from viralcut.editing.fx_render import build_caption_ass, remap_track_to_f

                ass_path.write_text(
                    build_caption_ass(
                        fx_scene,
                        track,
                        hook_title=spec.hook_text,
                        config_override=cap_cfg,
                        allow_hook=bool(spec.hook_text),
                    ),
                    encoding="utf-8",
                )
                srt_path.write_text(render_srt(remap_track_to_f(track, fx_scene.warp)), encoding="utf-8")
            else:
                write_ass(ass_path, track, config=cap_cfg, hook_title=None)
                write_srt(srt_path, track)

            hook_ov = HookOverlayConfig(text=spec.hook_text) if (spec.hook_text and not fx_scene) else None
            from viralcut.editing.render import ClipRenderRequest, render_clip

            r_cfg = RenderConfig(
                width=tw,
                height=th,
                fps=float(ab_fps or 30.0),
                preserve_source_fps=ab_preserve_fps,
                source_is_hdr=bool(getattr(media, "is_hdr", False)) if media is not None else False,
                burn_captions=True,
                thumbnail=True,
                visual_effect=spec.visual_effect,
                music_path=resolved_music,
                sfx_dir=resolved_sfx,
                speech_cleanup=bool(branding.get("speech_cleanup", False)),
                watermark_path=wm_path,
                watermark_position=wm_pos,
                watermark_opacity=wm_opacity,
                watermark_scale=wm_scale,
                platform=platform,
                brand_color=brand_color,
                intro_text=branding.get("intro_text"),
                outro_text=branding.get("outro_text"),
            )
            req = ClipRenderRequest(
                clip_id=f"{clip_id}_v{v_idx}",
                index=v_idx,
                source_path=source,
                in_point=float(instr.in_point),
                out_point=float(instr.out_point),
                crop_strategy=instr.crop_strategy,
                crop_box=instr.crop_box,
                crop_keyframes=instr.crop_keyframes,
                caption_ass_path=ass_path,
                output_path=mp4_path,
                thumbnail_path=jpg_path,
                visual_effect=spec.visual_effect,
                fx_scene=fx_scene,
                hook_overlay=hook_ov,
                framing_mode=getattr(instr, "framing_mode", "single_speaker"),
                shot_plans=getattr(instr, "shot_plans", None),
            )
            render_clip(req, config=r_cfg)
            meta = {
                "index": v_idx,
                "label": spec.label,
                "caption_style": spec.caption_style,
                "visual_effect": spec.visual_effect,
                "fx_style": spec.style,
                "hook_text": spec.hook_text,
                "tracking_mode": instr.tracking_mode,
                "fallback_reason": instr.fallback_reason,
            }
            return v_idx, str(mp4_path), meta

        try:
            max_w = min(getattr(settings, "max_concurrent_renders", 2), max(1, len(variants)))
            out_map: dict[int, tuple[str, dict[str, Any]]] = {}
            with ThreadPoolExecutor(max_workers=max_w) as ex:
                futs = {ex.submit(_render_variant, i, v): i for i, v in enumerate(variants)}
                done_c = 0
                for fut in as_completed(futs):
                    if _check_cancelled(session, job_id):
                        for pf in futs:
                            pf.cancel()
                        return
                    vi, mp4, meta = fut.result()
                    out_map[vi] = (mp4, meta)
                    done_c += 1
                    _set_job_progress(
                        session,
                        job_id,
                        progress=0.2 + 0.75 * (done_c / len(variants)),
                        stage_message=f"Rendered variant {done_c}/{len(variants)}...",
                    )

            if _check_cancelled(session, job_id):
                return
            outputs = [out_map[i][0] for i in range(len(variants))]
            v_metas = [out_map[i][1] for i in range(len(variants))]
            manifest = {
                "kind": "ab_variants",
                "clip_id": clip_id,
                "platform": platform,
                "width": tw,
                "height": th,
                "variants": v_metas,
                "stage_message": f"Generated {len(variants)} A/B variants ready to compare!",
            }
            _set_job_progress(
                session,
                job_id,
                status="done",
                progress=1.0,
                output_paths=outputs,
                manifest=manifest,
                stage_message=manifest["stage_message"],
            )
        except FFmpegCancelledError:
            _logger.info("A/B variant render cancelled by user for job %s", job_id)
            return
        except Exception as exc:
            _logger.exception("A/B variant generation failed: %s", exc)
            if not _check_cancelled(session, job_id) and not is_render_job_cancelled(job_id):
                _set_job_progress(session, job_id, status="failed", error=str(exc), stage_message=f"Failed: {exc}")


@router.post(
    "/projects/{project_id}/clips/{clip_id}/ab-variants",
    response_model=RenderJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_ab_variants(
    project_id: str,
    clip_id: str,
    background_tasks: BackgroundTasks,
    payload: ABVariantsRequest | None = None,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate 2-3 contrasting style variants of a single clip for A/B comparison."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project or source missing.")
    _enforce_render_quota(db, user, 1)

    req = payload or ABVariantsRequest()
    variants = req.variants or [
        ABVariantSpec(
            label="A · Hormozi Punchy",
            caption_style="hormozi",
            visual_effect="vibrant",
            style="punchy",
            hook_text="WAIT FOR THE END",
        ),
        ABVariantSpec(
            label="B · MrBeast High-Energy",
            caption_style="mrbeast",
            visual_effect="sharpen",
            style="chaotic",
            hook_text="THIS CHANGES EVERYTHING",
        ),
        ABVariantSpec(
            label="C · Cinematic Clean",
            caption_style="clean_white",
            visual_effect="cinematic_vignette",
            style="cinematic",
            hook_text=None,
        ),
    ]

    job = db_ops.create_render_job(db, project_id)
    db.commit()
    background_tasks.add_task(
        _run_ab_variants_task,
        project_id,
        clip_id,
        job.id,
        req.platform,
        variants,
        settings,
    )
    return _format_job(job)


@router.get("/renders/{job_id}/manifest")
def get_render_manifest(
    job_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return variant/clip manifest, tracking fallback reasons, and QA details."""
    job = db_ops.get_render_job(db, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Render job not found.")
    require_owned_project(db, job.project_id, user)
    msg, manifest = _parse_job_logs(getattr(job, "logs", None))
    return {
        "job_id": job.id,
        "status": job.status,
        "stage_message": msg,
        "manifest": manifest or {},
    }


@router.get("/renders/{job_id}/export-zip")
def export_job_zip(
    job_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Download a ZIP archive containing all rendered clips, captions, and metadata."""
    from viralcut.editing.export_bundle import create_export_zip

    job = db_ops.get_render_job(db, job_id)
    if not job or job.status != "done":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Completed render job not found.")
    project = require_owned_project(db, job.project_id, user)
    proj_name = project.name if project else "ClipCat AI Export"
    outputs = list(job.output_paths_json or [])
    _, manifest = _parse_job_logs(getattr(job, "logs", None))

    zip_dir = settings.resolved_exports_dir() / "_bundles"
    zip_path = create_export_zip(
        zip_path=zip_dir / f"clipcat_bundle_{job_id[:10]}.zip",
        project_name=proj_name,
        output_paths=outputs,
        metadata=manifest,
    )
    return FileResponse(
        path=str(zip_path),
        media_type="application/zip",
        filename=f"{proj_name.replace(' ', '_')}_shorts_bundle.zip",
    )
