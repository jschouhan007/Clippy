"""Clip discovery, suggestion, and candidate management endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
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
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.logging import get_logger
from viralcut.core.resources import low_priority_worker_context
from viralcut.core.schemas import CandidateClip
from viralcut.ingest.stage import IngestStage
from viralcut.intelligence.metadata import SocialMetadata, generate_social_metadata
from viralcut.intelligence.stage import (
    CandidateStage,
    RankStage,
    build_audio_energy_candidates,
)
from viralcut.projects import db as db_ops
from viralcut.transcription.stage import TranscriptionStage
from viralcut.vision.character_scanner import filter_candidates_by_characters
from viralcut.workers.stage import PipelineContext

_logger = get_logger("api.clips")

router = APIRouter(prefix="/projects", tags=["clips"])


class CandidateClipResponse(BaseModel):
    id: str
    start: float
    end: float
    duration: float
    text: str | None = None
    scores: dict[str, float] = Field(default_factory=dict)
    rationale: str | None = None
    hook_caption: str | None = None
    retention_highlights: list[str] = Field(default_factory=list)


def _format_candidate(c: db_ops.CandidateClip) -> dict[str, Any]:
    return {
        "id": c.id,
        "start": c.start,
        "end": c.end,
        "duration": round(c.end - c.start, 2),
        "text": c.text,
        "scores": c.scores_json or {},
        "rationale": c.rationale,
        "hook_caption": getattr(c, "topic", None),
        "retention_highlights": list(getattr(c, "warnings_json", None) or []),
    }


@router.get("/{project_id}/clips", response_model=list[CandidateClipResponse])
def get_project_clips(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Return all discovered candidate clips for a project."""
    require_owned_project(db, project_id, user)
    candidates = db_ops.get_candidates(db, project_id)
    return [_format_candidate(c) for c in candidates]


def _validate_target_language(raw: str) -> str:
    from viralcut.editing.translator import SUPPORTED_LANGUAGES, normalize_language_code

    norm = normalize_language_code(raw, allow_auto=False, default="")
    if norm not in SUPPORTED_LANGUAGES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported language '{raw}'. Only English ('en') and Hindi ('hi') are supported.",
        )
    return norm


def _resolve_project_source_lang(
    project: db_ops.Project,
    settings: Settings,
    requested_source_language: str | None = None,
) -> str:
    from viralcut.editing.translator import ALLOWED_SOURCE_LANGUAGES, normalize_language_code

    if requested_source_language is not None and requested_source_language.strip():
        norm = normalize_language_code(requested_source_language, allow_auto=True, default="")
        if norm not in ALLOWED_SOURCE_LANGUAGES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unsupported audio language '{requested_source_language}'. Use 'auto', 'en', or 'hi'.",
            )
        return norm
    saved = (project.settings_json or {}).get("spoken_language")
    if isinstance(saved, str) and saved.strip():
        norm_saved = normalize_language_code(saved, allow_auto=True, default="auto")
        if norm_saved in ALLOWED_SOURCE_LANGUAGES:
            return norm_saved
    return normalize_language_code(settings.default_language, allow_auto=True, default="auto")


@router.post("/{project_id}/clips/suggest", response_model=list[CandidateClipResponse])
def suggest_clips(
    project_id: str,
    count: int = Query(default=5, ge=1, le=20),
    target_duration: float | None = Query(default=None, ge=10.0, le=180.0),
    strict_under_1min: bool = Query(default=False),
    clickbait_hooks: bool = Query(default=False),
    source_language: str | None = Query(default=None),
    filter_by_characters: bool | None = Query(default=None),
    skip_transcription: bool = Query(default=False),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> list[dict[str, Any]]:
    """Run transcription, candidate generation, and ranking stages for the project."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )

    source_path = Path(project.source_path)
    if not source_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source video '{source_path}' does not exist on disk.",
        )

    resolved_src_lang = _resolve_project_source_lang(project, settings, source_language)
    if source_language is not None and source_language.strip():
        next_settings = dict(project.settings_json or {})
        next_settings["spoken_language"] = resolved_src_lang
        project.settings_json = next_settings
        db.commit()

    source_hash = project.source_hash or ""
    database_url = settings.resolved_database_url()
    cache = StageCache(settings.resolved_cache_dir())

    settings_update: dict[str, Any] = {
        "clip_count": count,
        "strict_under_1min": strict_under_1min,
        "clickbait_hooks": clickbait_hooks,
        "default_language": resolved_src_lang,
    }
    if target_duration:
        settings_update["target_clip_duration"] = (
            min(float(target_duration), 55.0) if strict_under_1min else float(target_duration)
        )

    ctx = PipelineContext(
        project_id=project_id,
        source_path=source_path,
        source_hash=source_hash,
        cache=cache,
        database_url=database_url,
        settings=settings.model_copy(update=settings_update),
    )

    try:
        with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
            # 0. Ingest (ensure audio is extracted and media info cached/available)
            ingest_stage = IngestStage()
            ingest_res = ingest_stage.run(ctx)

            if skip_transcription:
                candidates_to_save = build_audio_energy_candidates(
                    ingest_res.audio_path,
                    float(ingest_res.media.duration or project.duration or 30.0),
                    count=count,
                    target_duration=settings_update.get("target_clip_duration") or target_duration,
                    strict_under_1min=strict_under_1min,
                )
            else:
                # 1. Transcribe
                transcribe_stage = TranscriptionStage()
                transcribe_stage.run(ctx)

                # 2. Candidate generation
                candidate_stage = CandidateStage()
                candidate_stage.run(ctx)

                # 3. Ranking & selection
                rank_stage = RankStage()
                rank_result = rank_stage.run(ctx)
                candidates_to_save = rank_result.candidates

            char_focus = (project.settings_json or {}).get("character_focus")
            should_filter = (
                filter_by_characters
                if filter_by_characters is not None
                else bool(isinstance(char_focus, dict) and char_focus.get("filter_clips_by_selected"))
            )
            if should_filter and isinstance(char_focus, dict):
                candidates_to_save = filter_candidates_by_characters(candidates_to_save, char_focus)

            # Persist ranked candidates into DB
            db_ops.save_candidates(db, project_id, candidates_to_save)
            db.commit()

            candidates = db_ops.get_candidates(db, project_id)
            return [_format_candidate(c) for c in candidates]

    except Exception as exc:
        _logger.exception("Clip discovery failed for project %s: %s", project_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Clip discovery failed: {exc}",
        ) from exc


@router.post("/{project_id}/clips/{clip_id}/metadata", response_model=SocialMetadata)
def generate_clip_metadata(
    project_id: str,
    clip_id: str,
    provider: str | None = Query(default=None),
    model: str | None = Query(default=None),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> SocialMetadata:
    """Generate viral titles, hook overlays, descriptions, and hashtags for a candidate clip."""
    require_owned_project(db, project_id, user)
    candidates = db_ops.get_candidates(db, project_id)
    target_clip = next((c for c in candidates if c.id == clip_id), None)
    if not target_clip:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Candidate clip '{clip_id}' not found for project '{project_id}'.",
        )

    text = target_clip.text or ""
    return generate_social_metadata(text, settings, provider=provider, model=model)


@router.get("/{project_id}/clips/{clip_id}/thumbnail")
def get_clip_thumbnail(
    project_id: str,
    clip_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Extract and return a preview thumbnail frame from the source video at the clip's timecode.

    Thumbnails are cached under the app cache directory so repeated requests
    are instant. The frame is extracted at 30% into the clip duration for a
    representative preview.
    """
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )

    source_path = Path(project.source_path)
    if not source_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source video not found on disk.",
        )

    candidates = db_ops.get_candidates(db, project_id)
    target_clip = next((c for c in candidates if c.id == clip_id), None)
    if not target_clip:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Candidate clip '{clip_id}' not found.",
        )

    # Calculate thumbnail time (30% into the clip for a good preview)
    clip_duration = max(0.1, target_clip.end - target_clip.start)
    thumb_time = target_clip.start + clip_duration * 0.3

    # Cache path: deterministic from clip id
    thumb_hash = short_hash(hash_dict({"project": project_id, "clip": clip_id}), length=12)
    thumb_dir = settings.resolved_cache_dir() / "thumbnails" / project_id
    thumb_dir.mkdir(parents=True, exist_ok=True)
    thumb_path = thumb_dir / f"thumb_{thumb_hash}.jpg"

    if not thumb_path.is_file():
        try:
            from viralcut.core.ffmpeg import resolve_ffmpeg

            ffmpeg_path = str(resolve_ffmpeg().path)
            args = [
                "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{thumb_time:.3f}",
                "-i", str(source_path),
                "-frames:v", "1",
                "-vf", "scale=480:-2",
                "-q:v", "3",
                str(thumb_path),
            ]
            run_ffmpeg(args, timeout=30.0)
        except Exception as exc:
            _logger.warning("Thumbnail extraction failed for clip %s: %s", clip_id, exc)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to extract thumbnail: {exc}",
            ) from exc

    if not thumb_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thumbnail extraction produced no output.",
        )

    return FileResponse(
        path=str(thumb_path),
        media_type="image/jpeg",
        filename=f"thumb_{clip_id[:8]}.jpg",
    )


@router.get("/{project_id}/transcript")
def get_project_transcript(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return the word-level transcript for a project (from cache).

    This powers the transcript viewer / click-to-seek UI.  No Whisper
    re-run is performed; the endpoint reads the cached result from a
    prior ``Discover Moments`` or ``Autopilot`` invocation.
    """
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )

    source_path = Path(project.source_path)
    source_hash = project.source_hash or ""
    database_url = settings.resolved_database_url()
    cache = StageCache(settings.resolved_cache_dir())
    resolved_src_lang = _resolve_project_source_lang(project, settings)

    ctx = PipelineContext(
        project_id=project_id,
        source_path=source_path,
        source_hash=source_hash,
        cache=cache,
        database_url=database_url,
        settings=settings.model_copy(update={"default_language": resolved_src_lang}),
    )

    transcribe_stage = TranscriptionStage()
    cached = cache.get(transcribe_stage.cache_key(ctx))

    if not isinstance(cached, dict) or not cached.get("transcript"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No transcript cached. Run 'Discover Moments' first.",
        )

    from viralcut.intelligence.segmenter import flatten_words
    from viralcut.transcription.stage import TranscriptResult
    from sqlalchemy import select

    result = TranscriptResult.from_dict(cached)
    transcript = result.transcript

    speaker_map: dict[int, str] = {}
    for row in db.scalars(
        select(db_ops.TranscriptSegment).where(db_ops.TranscriptSegment.project_id == project_id)
    ).all():
        if row.speaker_id:
            speaker_map[row.segment_index] = row.speaker_id

    words = []
    if transcript:
        raw_words = flatten_words(transcript)
        for w in raw_words:
            text_val = getattr(w, "text", None) or getattr(w, "word", str(w)) if not isinstance(w, dict) else (w.get("text") or w.get("word", ""))
            prob_val = getattr(w, "confidence", None) if not isinstance(w, dict) else w.get("confidence")
            if prob_val is None:
                prob_val = getattr(w, "probability", 1.0) if not isinstance(w, dict) else w.get("probability", 1.0)
            words.append({
                "word": str(text_val).strip(),
                "start": float(getattr(w, "start", 0) if not isinstance(w, dict) else w.get("start", 0)),
                "end": float(getattr(w, "end", 0) if not isinstance(w, dict) else w.get("end", 0)),
                "probability": float(prob_val or 0.0),
            })

    return {
        "project_id": project_id,
        "language": transcript.language if transcript else "en",
        "duration": project.duration or 0.0,
        "word_count": len(words),
        "words": words,
        "segments": [
            {
                "id": seg.id,
                "start": seg.start,
                "end": seg.end,
                "text": seg.text,
                "speaker_id": speaker_map.get(seg.id),
                "words": [w.model_dump(mode="json") for w in seg.words],
            }
            for seg in (transcript.segments if transcript else [])
        ],
    }


class TranscriptSegmentEdit(BaseModel):
    id: int
    text: str
    words: list[dict[str, Any]] | None = None


class TranscriptUpdateRequest(BaseModel):
    segments: list[TranscriptSegmentEdit]


@router.put("/{project_id}/transcript")
def update_project_transcript(
    project_id: str,
    payload: TranscriptUpdateRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Save edited transcript segments/words to StageCache and SQLite for future caption burns."""
    from viralcut.core.schemas import TranscriptSegment as _Seg, TranscriptWord as _Word
    from viralcut.transcription.stage import TranscriptResult

    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    cache = StageCache(settings.resolved_cache_dir())
    resolved_src_lang = _resolve_project_source_lang(project, settings)
    ctx = PipelineContext(
        project_id=project_id,
        source_path=Path(project.source_path),
        source_hash=project.source_hash or "",
        cache=cache,
        database_url=settings.resolved_database_url(),
        settings=settings.model_copy(update={"default_language": resolved_src_lang}),
    )
    transcribe_stage = TranscriptionStage()
    key = transcribe_stage.cache_key(ctx)
    cached = cache.get(key)
    if not isinstance(cached, dict) or not cached.get("transcript"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No cached transcript found.")

    result = TranscriptResult.from_dict(cached)
    transcript = result.transcript
    edits = {e.id: e for e in payload.segments}

    new_segments: list[_Seg] = []
    for seg in transcript.segments:
        if seg.id in edits:
            ed = edits[seg.id]
            if ed.words is not None:
                updated_words = [
                    _Word(
                        text=str(w.get("text", w.get("word", ""))).strip(),
                        start=float(w.get("start", seg.start)),
                        end=float(w.get("end", seg.end)),
                        confidence=w.get("confidence"),
                    )
                    for w in ed.words
                    if str(w.get("text", w.get("word", ""))).strip()
                ]
            else:
                # Redistribute edited text across existing word slots cleanly
                tokens = ed.text.strip().split()
                updated_words = []
                if tokens:
                    if len(tokens) == len(seg.words):
                        updated_words = [
                            w.model_copy(update={"text": tok})
                            for w, tok in zip(seg.words, tokens)
                        ]
                    else:
                        step = max(0.05, (seg.end - seg.start) / len(tokens))
                        for idx, tok in enumerate(tokens):
                            ws = round(seg.start + idx * step, 3)
                            we = round(min(seg.end, ws + step), 3)
                            updated_words.append(_Word(text=tok, start=ws, end=max(ws + 0.01, we)))
            new_segments.append(
                _Seg(
                    id=seg.id,
                    start=seg.start,
                    end=seg.end,
                    text=ed.text.strip(),
                    words=updated_words,
                )
            )
        else:
            new_segments.append(seg)

    updated_transcript = transcript.model_copy(update={"segments": new_segments})
    updated_result = TranscriptResult(transcript=updated_transcript, skipped=result.skipped)
    cache.set(key, updated_result.as_dict())
    db_ops.save_transcript(db, project_id, updated_transcript.segments, language=updated_transcript.language)
    db.commit()
    try:
        from viralcut.workers.queue import StageQueue

        q = StageQueue(project_id, ctx.source_hash, database_url=ctx.database_url)
        q.reset("candidates")
        q.reset("rank")
        q.reset("render")
    except Exception as exc:
        _logger.exception("Failed to invalidate downstream stages after transcript edit for %s: %s", project_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Transcript updated, but failed to reset downstream candidate/render stages.",
        ) from exc
    return {"status": "updated", "segments_count": len(new_segments)}


class CustomClipRequest(BaseModel):
    start: float = Field(..., ge=0.0)
    end: float = Field(..., gt=0.0)
    text: str = ""
    title: str | None = None


@router.post("/{project_id}/clips/custom", response_model=CandidateClipResponse, status_code=status.HTTP_201_CREATED)
def create_custom_clip(
    project_id: str,
    payload: CustomClipRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a custom clip candidate from user transcript selection."""
    require_owned_project(db, project_id, user)
    if payload.end <= payload.start:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="End must be greater than start.")

    clip_id = f"custom-{short_hash(hash_dict({'p': project_id, 's': payload.start, 'e': payload.end}), length=10)}"
    existing = db.get(db_ops.CandidateClip, clip_id)
    if existing is None:
        row = db_ops.CandidateClip(
            id=clip_id,
            project_id=project_id,
            start=float(payload.start),
            end=float(payload.end),
            text=payload.text.strip(),
            scores_json={"final": 1.0, "custom": 1.0},
            rationale=payload.title or "Custom clip created from Transcript Editor selection",
        )
        db.add(row)
    else:
        row = existing
        row.text = payload.text.strip()
    db.commit()
    db.refresh(row)
    return _format_candidate(row)


@router.post("/{project_id}/diarize")
def run_project_diarization(
    project_id: str,
    max_speakers: int = Query(default=2, ge=1, le=6),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Identify speakers (Speaker 1, Speaker 2...) across transcript segments locally."""
    from viralcut.transcription.diarize import diarize_transcript
    from viralcut.transcription.stage import TranscriptResult

    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

    cache = StageCache(settings.resolved_cache_dir())
    resolved_src_lang = _resolve_project_source_lang(project, settings)
    ctx = PipelineContext(
        project_id=project_id,
        source_path=Path(project.source_path),
        source_hash=project.source_hash or "",
        cache=cache,
        database_url=settings.resolved_database_url(),
        settings=settings.model_copy(update={"default_language": resolved_src_lang}),
    )
    transcribe_stage = TranscriptionStage()
    cached = cache.get(transcribe_stage.cache_key(ctx))
    if not isinstance(cached, dict) or not cached.get("transcript"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run Discover Moments first.")

    transcript = TranscriptResult.from_dict(cached).transcript
    ingest_info = db_ops.get_project_ingest(db, project_id)
    audio_path = ingest_info.get("audio_path")
    diarized = diarize_transcript(transcript, audio_path=audio_path, max_speakers=max_speakers)

    # Persist speakers and segment speaker assignments in SQLite
    from sqlalchemy import delete, select
    db.execute(delete(db_ops.Speaker).where(db_ops.Speaker.project_id == project_id))
    for spk in diarized.speakers:
        db.add(
            db_ops.Speaker(
                id=f"{project_id[:8]}_{spk['speaker_id']}",
                project_id=project_id,
                label=spk["label"],
                voice_json=spk,
            )
        )
    seg_speaker = {s.segment_index: s.speaker_label for s in diarized.segments}
    db_segs = db.scalars(
        select(db_ops.TranscriptSegment).where(db_ops.TranscriptSegment.project_id == project_id)
    ).all()
    if not db_segs:
        db_ops.save_transcript(db, project_id, transcript.segments, language=transcript.language)
        db_segs = db.scalars(
            select(db_ops.TranscriptSegment).where(db_ops.TranscriptSegment.project_id == project_id)
        ).all()
    for row in db_segs:
        row.speaker_id = seg_speaker.get(row.segment_index)
    db.commit()
    return diarized.as_dict()


@router.get("/{project_id}/clips/{clip_id}/crop-preview")
def get_clip_crop_preview(
    project_id: str,
    clip_id: str,
    platform: str = Query(default="tiktok"),
    framing_mode: str | None = Query(default=None),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return face/person detections, crop keyframes, fallback reason, and user overrides."""
    from viralcut.core.cache import CacheKey
    from viralcut.editing.render import resolve_platform_dimensions
    from viralcut.vision.face_tracker import CropOverride, inspect_clip_framing

    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    source = Path(project.source_path)
    if not source.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source video missing.")

    target_clip = next((c for c in db_ops.get_candidates(db, project_id) if c.id == clip_id), None)
    if not target_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate clip not found.")

    tw, th, aspect = resolve_platform_dimensions(platform)
    src_w = project.width or 1920
    src_h = project.height or 1080
    rotation = 0
    try:
        from viralcut.ingest.probe import probe_media

        probed = probe_media(source)
        rot = abs(int(getattr(probed, "rotation", 0) or 0)) % 360
        rotation = rot
        if rot in (90, 270) and probed.width and probed.height:
            src_w, src_h = probed.height, probed.width
        elif probed.width and probed.height:
            src_w, src_h = probed.width, probed.height
    except Exception:
        pass

    overrides = (project.settings_json or {}).get("crop_overrides") or {}
    raw_override = dict(overrides.get(clip_id) or {})
    effective_mode = (
        framing_mode
        if framing_mode is not None
        else str(raw_override.get("framing_mode", "auto"))
    )
    override_obj = CropOverride(
        lock_x=raw_override.get("lock_x"),
        lock_y=raw_override.get("lock_y"),
        target_face_index=raw_override.get("target_face_index"),
        framing_mode=effective_mode,
        focal_bias_x=float(raw_override.get("focal_bias_x", 0.0) or 0.0),
    ) if (raw_override or framing_mode is not None) else None

    raw_char_focus = (project.settings_json or {}).get("character_focus")
    char_focus = dict(raw_char_focus) if isinstance(raw_char_focus, dict) else None

    cache = StageCache(settings.resolved_cache_dir())
    cache_params_preview: dict[str, Any] = {
        "in": round(float(target_clip.start), 3),
        "out": round(float(target_clip.end), 3),
        "tw": tw,
        "th": th,
        "rot": rotation,
        "mode": effective_mode,
        "lock_x": override_obj.lock_x if override_obj else None,
        "lock_y": override_obj.lock_y if override_obj else None,
        "target_idx": override_obj.target_face_index if override_obj else None,
        "bias_x": override_obj.focal_bias_x if override_obj else 0.0,
    }
    if char_focus:
        cache_params_preview["character_focus"] = {
            "selected": list(char_focus.get("selected_character_ids") or []),
            "rules": list(char_focus.get("timeline_rules") or []),
            "preset": char_focus.get("smoothness_preset", "ultra_steady"),
        }
    try:
        from viralcut.vision.face_trainer import get_active_face_adapter

        _adp = get_active_face_adapter(app_data_dir=settings.resolved_app_data_dir())
        cache_params_preview["adapter_ver"] = _adp.version_hash if _adp is not None else "base"
    except Exception:
        cache_params_preview["adapter_ver"] = "base"
    cache_key = CacheKey.from_params(
        source_hash=project.source_hash or project_id,
        stage_name="crop_preview",
        stage_version="4.4.0",
        params=cache_params_preview,
    )
    cached_res = cache.get(cache_key)
    if isinstance(cached_res, dict) and "observations" in cached_res:
        cached_res["clip_id"] = clip_id
        cached_res["platform"] = platform
        cached_res["aspect_ratio"] = aspect
        cached_res["override"] = raw_override
        return cached_res

    inspection = inspect_clip_framing(
        source,
        in_point=target_clip.start,
        out_point=target_clip.end,
        source_width=src_w,
        source_height=src_h,
        target_width=tw,
        target_height=th,
        sample_rate_fps=6.0,
        override=override_obj,
        rotation=rotation,
        character_focus=char_focus,
    )
    res = inspection.as_dict()
    cache.set(cache_key, res)
    res["clip_id"] = clip_id
    res["platform"] = platform
    res["aspect_ratio"] = aspect
    res["override"] = raw_override
    return res


@router.get("/{project_id}/clips/{clip_id}/crop-debug-video")
def get_clip_crop_debug_video(
    project_id: str,
    clip_id: str,
    platform: str = Query(default="tiktok"),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Render/return a cached source-space debug overlay MP4 showing tracks, head boxes, crop rect, and fallbacks."""
    from fastapi.responses import FileResponse
    from viralcut.editing.render import resolve_platform_dimensions
    from viralcut.vision.debug_overlay import render_debug_overlay_video
    from viralcut.vision.face_tracker import CropOverride, inspect_clip_framing

    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    source = Path(project.source_path)
    if not source.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source video missing.")
    target_clip = next((c for c in db_ops.get_candidates(db, project_id) if c.id == clip_id), None)
    if not target_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Candidate clip not found.")

    tw, th, _ = resolve_platform_dimensions(platform)
    src_w, src_h, rot = project.width or 1920, project.height or 1080, 0
    try:
        from viralcut.ingest.probe import probe_media

        probed = probe_media(source)
        rot = abs(int(getattr(probed, "rotation", 0) or 0)) % 360
        if rot in (90, 270) and probed.width and probed.height:
            src_w, src_h = probed.height, probed.width
        elif probed.width and probed.height:
            src_w, src_h = probed.width, probed.height
    except Exception:
        pass

    overrides = (project.settings_json or {}).get("crop_overrides") or {}
    raw_override = overrides.get(clip_id) or {}
    override_obj = CropOverride(
        lock_x=raw_override.get("lock_x"),
        lock_y=raw_override.get("lock_y"),
        target_face_index=raw_override.get("target_face_index"),
        framing_mode=str(raw_override.get("framing_mode", "auto")),
        focal_bias_x=float(raw_override.get("focal_bias_x", 0.0) or 0.0),
    ) if raw_override else None

    inspection = inspect_clip_framing(
        source,
        in_point=target_clip.start,
        out_point=target_clip.end,
        source_width=src_w,
        source_height=src_h,
        target_width=tw,
        target_height=th,
        sample_rate_fps=6.0,
        override=override_obj,
        rotation=rot,
    )
    debug_out = settings.resolved_cache_dir() / "debug_previews" / f"{project_id[:12]}_{clip_id[:16]}_{platform}.mp4"
    render_debug_overlay_video(
        source,
        inspection,
        debug_out,
        in_point=target_clip.start,
        out_point=target_clip.end,
        rotation=rot,
    )
    return FileResponse(str(debug_out), media_type="video/mp4", filename=f"{clip_id}_debug.mp4")


class CropOverrideRequest(BaseModel):
    lock_x: int | None = None
    lock_y: int | None = None
    target_face_index: int | None = None
    framing_mode: str = "auto"  # auto | single_speaker | interview_split | blurred_fit | center
    focal_bias_x: float = 0.0


@router.put("/{project_id}/clips/{clip_id}/crop-override")
def save_clip_crop_override(
    project_id: str,
    clip_id: str,
    payload: CropOverrideRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Persist user crop override / speaker lock / framing mode for a clip."""
    project = require_owned_project(db, project_id, user)

    settings_json = dict(project.settings_json or {})
    overrides = dict(settings_json.get("crop_overrides") or {})
    overrides[clip_id] = payload.model_dump()
    settings_json["crop_overrides"] = overrides
    project.settings_json = settings_json
    db.commit()
    return {"clip_id": clip_id, "override": overrides[clip_id]}


class TranslateClipRequest(BaseModel):
    target_language: str = "hi"
    bilingual: bool = False


@router.post("/{project_id}/clips/{clip_id}/translate")
def translate_clip_subtitles(
    project_id: str,
    clip_id: str,
    payload: TranslateClipRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Translate subtitles for a clip strictly between English (``en``) and Hindi (``hi``)."""
    from viralcut.editing.captions import build_caption_track, render_srt
    from viralcut.editing.translator import translate_caption_track
    from viralcut.intelligence.segmenter import flatten_words
    from viralcut.transcription.stage import TranscriptResult

    project = require_owned_project(db, project_id, user)
    target_lang = _validate_target_language(payload.target_language)
    if not project.source_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    target_clip = next((c for c in db_ops.get_candidates(db, project_id) if c.id == clip_id), None)
    if not target_clip:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Clip not found.")

    cache = StageCache(settings.resolved_cache_dir())
    resolved_src_lang = _resolve_project_source_lang(project, settings)
    ctx = PipelineContext(
        project_id=project_id,
        source_path=Path(project.source_path),
        source_hash=project.source_hash or "",
        cache=cache,
        database_url=settings.resolved_database_url(),
        settings=settings.model_copy(update={"default_language": resolved_src_lang}),
    )
    cached = cache.get(TranscriptionStage().cache_key(ctx))
    if not isinstance(cached, dict) or not cached.get("transcript"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run Discover Moments first.")

    t_res = TranscriptResult.from_dict(cached)
    words = flatten_words(t_res.transcript)
    track = build_caption_track(words, target_clip.start, target_clip.end)
    source_lang = t_res.transcript.language or "en"
    translated_track, engine = translate_caption_track(
        track,
        target_lang,
        source_lang=source_lang,
        bilingual=payload.bilingual,
        settings=settings,
    )
    return {
        "clip_id": clip_id,
        "source_language": source_lang,
        "target_language": target_lang,
        "bilingual": payload.bilingual,
        "engine": engine,
        "lines": [
            {"start": line.start, "end": line.end, "text": line.text}
            for line in translated_track.lines
        ],
        "srt": render_srt(translated_track),
    }


class WinnerRequest(BaseModel):
    variant_label: str = ""
    caption_style: str | None = None
    visual_effect: str | None = None
    style_preset: str | None = None
    platform: str = "tiktok"


@router.post("/{project_id}/clips/{clip_id}/winner")
def mark_clip_winner(
    project_id: str,
    clip_id: str,
    payload: WinnerRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Mark an A/B variant or clip as winning style to feed into analytics/ranking."""
    require_owned_project(db, project_id, user)
    target_clip = next((c for c in db_ops.get_candidates(db, project_id) if c.id == clip_id), None)
    duration = (target_clip.end - target_clip.start) if target_clip else None
    row = db_ops.record_clip_analytics(
        db,
        project_id=project_id,
        clip_id=clip_id,
        platform=payload.platform,
        style_preset=payload.style_preset,
        caption_style=payload.caption_style,
        visual_effect=payload.visual_effect,
        duration=duration,
        views=100,
        likes=20,
        completion_rate=0.85,
        is_winner=True,
        notes=f"Picked as A/B winner ({payload.variant_label})".strip(),
    )
    db.commit()
    return {"status": "recorded", "analytics_id": row.id, "clip_id": clip_id, "winner": payload.variant_label}

