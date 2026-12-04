"""API routes for Effects Registry, 15 Content Profiles, Beat Analysis, Keyframe Timelines & Exact Preview Renders."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    get_current_settings,
    get_current_user,
    get_db,
    require_owned_project,
    require_subscribed_user,
)
from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.schemas import CandidateClip
from viralcut.editing.captions import (
    CAPTION_PRESETS,
    build_caption_track,
    caption_config_for_platform,
    write_ass,
)
from viralcut.intelligence.segmenter import flatten_words
from viralcut.editing.render import (
    ClipRenderRequest,
    RenderConfig,
    render_clip,
    resolve_platform_dimensions,
)
from viralcut.fx.ai_director import ClipTimelinePlan, ai_direct_clip
from viralcut.fx.audio_analysis import AudioAnalysisResult, analyze_wav_beats
from viralcut.fx.profiles import list_profiles
from viralcut.fx.registry import check_effect_compatibility, list_effects, validate_effect_params
from viralcut.ingest.audio import extract_audio
from viralcut.intelligence.retention import evaluate_clip_retention
from viralcut.projects import db as db_ops
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.stage import PipelineContext

router = APIRouter(tags=["effects"])


def _safe_slug(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", raw.strip())[:64] or "item"


def _load_candidate(db: Session, project_id: str, clip_id: str) -> Any:
    cands = db_ops.get_candidates(db, project_id)
    for c in cands:
        if c.id == clip_id:
            return c
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Candidate clip '{clip_id}' not found in project '{project_id}'.",
    )


def _load_transcript_words(
    project: db_ops.Project,
    settings: Settings,
) -> tuple[list[Any], str]:
    cache = StageCache(settings.resolved_cache_dir())
    ctx = PipelineContext(
        project_id=project.id,
        source_path=Path(project.source_path or "source.mp4"),
        source_hash=project.source_hash or "",
        cache=cache,
        database_url=settings.resolved_database_url(),
        settings=settings,
    )
    stage = TranscriptionStage(cache=cache, settings=settings, database_url=settings.resolved_database_url())
    cached = cache.get(stage.cache_key(ctx))
    if isinstance(cached, dict) and cached.get("transcript"):
        tr = TranscriptResult.from_dict(cached).transcript
        return flatten_words(tr), (getattr(tr, "language", "en") or "en")
    return [], "en"


def _ensure_audio_wav(project: db_ops.Project, settings: Settings) -> Path | None:
    if not project.source_path or not Path(project.source_path).is_file():
        return None
    wav_dir = settings.resolved_cache_dir() / "audio_analysis"
    wav_dir.mkdir(parents=True, exist_ok=True)
    sig = project.source_hash or hashlib.sha256(project.source_path.encode("utf-8")).hexdigest()[:16]
    wav_path = wav_dir / f"{sig[:16]}.wav"
    if wav_path.is_file() and wav_path.stat().st_size > 1024:
        return wav_path
    try:
        return extract_audio(Path(project.source_path), wav_path)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Publicly authenticated library & profiles discovery
# ---------------------------------------------------------------------------
@router.get("/effects")
def get_effects_library(
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    profile: str | None = Query(default=None),
    ai_auto_only: bool = Query(default=False),
    _user: db_ops.User = Depends(require_subscribed_user),
) -> list[dict[str, Any]]:
    """Return all registered effects with schemas, constraints & AI applicability rules."""
    return [
        e.model_dump(mode="json")
        for e in list_effects(category=category, query=q, profile=profile, ai_auto_only=ai_auto_only)
    ]


@router.get("/profiles")
def get_editing_profiles(
    _user: db_ops.User = Depends(require_subscribed_user),
) -> list[dict[str, Any]]:
    """Return all 15 built-in content-aware editing profiles."""
    return [p.model_dump(mode="json") for p in list_profiles()]


# ---------------------------------------------------------------------------
# Audio Beat Detection & Manual Markers
# ---------------------------------------------------------------------------
@router.post("/projects/{project_id}/clips/{clip_id}/beats")
def analyze_clip_beats(
    project_id: str,
    clip_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Detect acoustic beats, BPM, energy peaks, and bass transients for a clip."""
    project = require_owned_project(db, project_id, user)
    cand = _load_candidate(db, project_id, clip_id)
    wav_path = _ensure_audio_wav(project, settings)
    if wav_path is None:
        return AudioAnalysisResult(duration=max(0.0, cand.end - cand.start)).model_dump(mode="json")
    result = analyze_wav_beats(wav_path, start=cand.start, end=cand.end)
    return result.model_dump(mode="json")


# ---------------------------------------------------------------------------
# Persistent Clip EditPlan (Effects + Keyframes + Transitions + Profile)
# ---------------------------------------------------------------------------
class AiSuggestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile_id: str | None = Field(default=None, max_length=64)
    save: bool = False


def _save_clip_timeline_to_project(db: Session, project: db_ops.Project, plan: ClipTimelinePlan) -> None:
    cur = dict(project.settings_json or {})
    timelines = dict(cur.get("clip_timelines") or {})
    timelines[plan.clip_id] = plan.model_dump(mode="json")
    cur["clip_timelines"] = timelines
    cur["profile_id"] = plan.profile_id
    project.settings_json = cur
    db.commit()


@router.get("/projects/{project_id}/clips/{clip_id}/edit-plan")
def get_clip_edit_plan(
    project_id: str,
    clip_id: str,
    profile_id: str | None = Query(default=None),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return the persisted ClipTimelinePlan + retention diagnostics (or AI initial draft)."""
    project = require_owned_project(db, project_id, user)
    cand = _load_candidate(db, project_id, clip_id)
    words, _lang = _load_transcript_words(project, settings)
    saved_map = (project.settings_json or {}).get("clip_timelines") or {}

    wav_path = _ensure_audio_wav(project, settings)
    audio_res = analyze_wav_beats(wav_path, start=cand.start, end=cand.end) if wav_path else None

    if clip_id in saved_map and not profile_id:
        plan = ClipTimelinePlan.model_validate(saved_map[clip_id])
        source = "saved"
    else:
        clip_words = [w for w in words if w.end > cand.start and w.start < cand.end]
        clip_text = cand.text or " ".join(w.text for w in clip_words)
        plan = ai_direct_clip(
            clip_id=clip_id,
            clip_start=cand.start,
            clip_end=cand.end,
            words=clip_words,
            transcript_text=clip_text,
            audio_analysis=audio_res,
            profile_override=profile_id,
        )
        source = "ai_draft"

    ret = evaluate_clip_retention(
        start=cand.start,
        end=cand.end,
        words=words,
        rule_scores=cand.scores_json or {},
        audio_analysis=audio_res,
    )
    return {
        "source": source,
        "plan": plan.model_dump(mode="json"),
        "retention": ret.model_dump(mode="json"),
    }


@router.put("/projects/{project_id}/clips/{clip_id}/edit-plan")
def save_clip_edit_plan(
    project_id: str,
    clip_id: str,
    payload: ClipTimelinePlan,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Validate effect params/compatibility and persist ClipTimelinePlan on the project."""
    project = require_owned_project(db, project_id, user)
    _load_candidate(db, project_id, clip_id)

    active_ids: list[str] = []
    cleaned_events = []
    for ev in payload.events:
        try:
            validated_params = validate_effect_params(ev.effect_id, {**ev.params, "intensity": ev.intensity})
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if ev.enabled:
            ok, why = check_effect_compatibility(ev.effect_id, active_ids, payload.profile_id)
            if not ok:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=why or "Incompatible effect stack.")
            active_ids.append(ev.effect_id)
        cleaned_events.append(ev.model_copy(update={"params": validated_params}))

    final_plan = payload.model_copy(
        update={
            "clip_id": clip_id,
            "events": cleaned_events,
            "version": max(1, int(payload.version)),
        }
    )
    _save_clip_timeline_to_project(db, project, final_plan)
    return {"saved": True, "plan": final_plan.model_dump(mode="json")}


@router.post("/projects/{project_id}/clips/{clip_id}/ai-suggest-effects")
def ai_suggest_clip_effects(
    project_id: str,
    clip_id: str,
    payload: AiSuggestRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Run the autonomous AI Director + Retention diagnostics on one clip."""
    project = require_owned_project(db, project_id, user)
    cand = _load_candidate(db, project_id, clip_id)
    words, _lang = _load_transcript_words(project, settings)
    wav_path = _ensure_audio_wav(project, settings)
    audio_res = analyze_wav_beats(wav_path, start=cand.start, end=cand.end) if wav_path else None
    clip_words = [w for w in words if w.end > cand.start and w.start < cand.end]
    clip_text = cand.text or " ".join(w.text for w in clip_words)

    plan = ai_direct_clip(
        clip_id=clip_id,
        clip_start=cand.start,
        clip_end=cand.end,
        words=clip_words,
        transcript_text=clip_text,
        audio_analysis=audio_res,
        profile_override=payload.profile_id,
    )
    if payload.save:
        _save_clip_timeline_to_project(db, project, plan)

    ret = evaluate_clip_retention(
        start=cand.start,
        end=cand.end,
        words=words,
        rule_scores=cand.scores_json or {},
        audio_analysis=audio_res,
    )
    return {
        "saved": payload.save,
        "plan": plan.model_dump(mode="json"),
        "retention": ret.model_dump(mode="json"),
    }


# ---------------------------------------------------------------------------
# Fast 480p Exact Before/After Preview Render (Preview <-> Export Parity)
# ---------------------------------------------------------------------------
class PreviewRenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str = Field(default="after", pattern="^(before|after)$")
    platform: str = "tiktok"
    caption_style: str = "hormozi"
    burn_captions: bool = True
    caption_font_size: int | None = Field(default=None, ge=24, le=120)
    plan: ClipTimelinePlan | None = None


def _preview_video_path(settings: Settings, project_id: str, clip_id: str, mode: str) -> Path:
    d = settings.resolved_cache_dir() / "preview_renders" / _safe_slug(project_id)
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_safe_slug(clip_id)}_{mode}.mp4"


@router.post("/projects/{project_id}/clips/{clip_id}/preview-render")
def render_clip_exact_preview(
    project_id: str,
    clip_id: str,
    payload: PreviewRenderRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Render a fast 480p preview clip using the exact production FFmpeg graph."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path or not Path(project.source_path).is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source video file missing.")
    cand = _load_candidate(db, project_id, clip_id)

    full_w, full_h, _ar = resolve_platform_dimensions(payload.platform)
    if full_w < full_h:
        pw, ph = 480, 854
    elif full_w > full_h:
        pw, ph = 854, 480
    else:
        pw, ph = 480, 480

    out_path = _preview_video_path(settings, project_id, clip_id, payload.mode)
    saved_map = (project.settings_json or {}).get("clip_timelines") or {}
    tl_plan: ClipTimelinePlan | None = None
    ass_path: Path | None = None

    if payload.mode == "after":
        if payload.plan is not None:
            tl_plan = payload.plan.model_copy(update={"clip_id": clip_id})
        elif clip_id in saved_map:
            tl_plan = ClipTimelinePlan.model_validate(saved_map[clip_id])

        if payload.burn_captions and payload.caption_style != "none":
            words, _ = _load_transcript_words(project, settings)
            base_cfg = CAPTION_PRESETS.get(payload.caption_style)
            cap_cfg = caption_config_for_platform(
                base_cfg,
                pw,
                ph,
                font_size_override=(
                    int(round(payload.caption_font_size * (pw / float(full_w))))
                    if payload.caption_font_size
                    else None
                ),
            )
            track = build_caption_track(words, cand.start, cand.end, config=cap_cfg)
            ass_path = out_path.with_suffix(".ass")
            write_ass(ass_path, track, config=cap_cfg)

    r_cfg = RenderConfig(
        width=pw,
        height=ph,
        fps=30.0,
        crf=27,
        preset="ultrafast",
        platform=payload.platform,
        burn_captions=(payload.mode == "after" and payload.burn_captions and ass_path is not None),
        thumbnail=False,
    )
    req = ClipRenderRequest(
        clip_id=clip_id,
        index=0,
        source_path=Path(project.source_path),
        in_point=float(cand.start),
        out_point=float(cand.end),
        caption_ass_path=ass_path,
        output_path=out_path,
        has_audio=bool(project.has_audio) if project.has_audio is not None else True,
        timeline_plan=tl_plan if payload.mode == "after" else None,
        cache_dir=settings.resolved_cache_dir(),
    )
    res = render_clip(req, config=r_cfg)
    return {
        "ready": True,
        "mode": payload.mode,
        "duration": res.duration,
        "video_url": f"/api/v1/projects/{project_id}/clips/{clip_id}/preview-render?mode={payload.mode}&t={hashlib.md5(str(res.duration).encode()).hexdigest()[:6]}",
    }


@router.get("/projects/{project_id}/clips/{clip_id}/preview-render")
def get_clip_exact_preview(
    project_id: str,
    clip_id: str,
    mode: str = Query(default="after", pattern="^(before|after)$"),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Stream cached 480p before/after preview MP4."""
    require_owned_project(db, project_id, user)
    p = _preview_video_path(settings, project_id, clip_id, mode)
    if not p.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Preview video ({mode}) has not been rendered yet.",
        )
    return FileResponse(path=str(p), media_type="video/mp4", filename=p.name)
