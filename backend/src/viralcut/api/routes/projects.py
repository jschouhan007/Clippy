"""Project CRUD and asset ingestion endpoints."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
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
from viralcut.core.config import Settings
from viralcut.core.hashing import hash_file
from viralcut.core.logging import get_logger
from viralcut.core.paths import sanitize_name
from viralcut.core.resources import apply_opencv_thread_cap, low_priority_worker_context
from viralcut.core.schemas import (
    CharacterFocusPlan,
    CharacterProfile,
    TimelineCharacterRule,
)
from viralcut.ingest.downloader import (
    DownloaderError,
    download_video,
    probe_video_url,
    validate_video_url,
)
from viralcut.ingest.probe import probe_media
from viralcut.ingest.proxy import generate_proxy_video
from viralcut.ingest.trim import trim_video_segment
from viralcut.projects import db as db_ops
from viralcut.vision.character_scanner import (
    character_thumbnail_path,
    detect_faces_at_timestamp,
    pick_character_at_frame,
    scan_video_characters,
)

_logger = get_logger("api.projects")

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    source_path: str = ""
    settings: dict[str, Any] | None = None


class ProbeUrlRequest(BaseModel):
    url: str = Field(..., min_length=4)


class ProjectFromUrlRequest(BaseModel):
    url: str = Field(..., min_length=4)
    name: str | None = None
    settings: dict[str, Any] | None = None
    max_height: int | None = Field(default=None, ge=144)
    trim_start: float | None = Field(default=None, ge=0.0)
    trim_end: float | None = Field(default=None, gt=0.0)


class BatchUrlsRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=20)


class BrandingUpdateRequest(BaseModel):
    brand_color: str | None = None
    watermark_position: str = "top-right"
    watermark_opacity: float = Field(default=0.75, ge=0.05, le=1.0)
    watermark_scale: float = Field(default=0.14, ge=0.05, le=0.5)
    music_track: str | None = None
    speech_cleanup: bool = False
    intro_text: str | None = None
    outro_text: str | None = None


class ProjectResponse(BaseModel):
    id: str
    name: str
    source_path: str
    source_hash: str | None = None
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    codec: str | None = None
    has_audio: bool = False
    status: str
    progress: float | None = None
    stage_message: str | None = None
    error: str | None = None
    visual_consent: dict[str, Any] | None = None
    visual_analysis_status: dict[str, Any] | None = None
    created_at: str | None = None
    updated_at: str | None = None


def _get_proxy_executor() -> ThreadPoolExecutor:
    """Bounded single-worker executor so iGPU VCN proxy encodes never contend."""
    executor = globals().get("_PROXY_EXECUTOR")
    if executor is None:
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clipcat-proxy")
        globals()["_PROXY_EXECUTOR"] = executor
    return executor


def _probe_and_hash_parallel(path: Path) -> tuple[Any, str]:
    """Run ``probe_media`` and streaming ``hash_file`` concurrently under low priority."""
    def _run_probe() -> Any:
        with low_priority_worker_context(low_priority=True):
            return probe_media(path)

    def _run_hash() -> str:
        with low_priority_worker_context(low_priority=True):
            return hash_file(path)

    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="clipcat-ingest") as pool:
        probe_fut = pool.submit(_run_probe)
        hash_fut = pool.submit(_run_hash)
        return probe_fut.result(), hash_fut.result()


def _needs_web_proxy(dest_path: Path, media_info: Any) -> bool:
    """Only transcode a 720p web proxy when the source is >720p, non-MP4, or non-H.264."""
    height = int(getattr(media_info, "height", 0) or 0)
    codec = str(getattr(media_info, "codec", "") or "").lower()
    if dest_path.suffix.lower() != ".mp4":
        return True
    if height > 720:
        return True
    if codec and codec not in ("h264", "avc1"):
        return True
    return False


def _set_import_status(
    proj: db_ops.Project,
    *,
    progress: float,
    stage_message: str,
    error: str | None = None,
) -> None:
    settings_json = dict(proj.settings_json or {})
    status_payload: dict[str, Any] = {
        "progress": round(max(0.0, min(1.0, float(progress))), 4),
        "stage_message": stage_message,
    }
    if error:
        status_payload["error"] = error
    settings_json["import_status"] = status_payload
    proj.settings_json = settings_json


def _format_project(proj: db_ops.Project) -> dict[str, Any]:
    settings_json = proj.settings_json or {}
    import_status = settings_json.get("import_status") if isinstance(settings_json, dict) else None
    if not isinstance(import_status, dict):
        import_status = {}
    default_progress = 1.0 if proj.status == "ready" else (0.0 if proj.status == "error" else None)
    return {
        "id": proj.id,
        "name": proj.name,
        "source_path": proj.source_path,
        "source_hash": proj.source_hash,
        "duration": proj.duration,
        "width": proj.width,
        "height": proj.height,
        "fps": proj.fps,
        "codec": proj.codec,
        "has_audio": proj.has_audio,
        "status": proj.status,
        "progress": import_status.get("progress", default_progress),
        "stage_message": import_status.get("stage_message"),
        "error": import_status.get("error"),
        "visual_consent": settings_json.get("cloud_visual_consent") if isinstance(settings_json, dict) else None,
        "visual_analysis_status": settings_json.get("visual_analysis_status") if isinstance(settings_json, dict) else None,
        "created_at": proj.created_at.isoformat() if proj.created_at else None,
        "updated_at": proj.updated_at.isoformat() if proj.updated_at else None,
    }


def _enforce_project_quota(db: Session, user: Any) -> None:
    """No-op in 100% offline local mode (unlimited local projects)."""
    return None


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    user: Any = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """List all local projects."""
    projects = db_ops.list_projects(db, user_id=None)
    return [_format_project(p) for p in projects]


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreateRequest,
    user: Any = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a new local project record."""
    project = db_ops.create_project(
        db,
        user_id=None,
        name=payload.name,
        source_path=payload.source_path,
        settings=payload.settings,
    )
    db.commit()
    return _format_project(project)


@router.post("/probe-url")
def probe_project_url(
    payload: ProbeUrlRequest,
    user: Any = Depends(require_subscribed_user),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Fetch video metadata (title, duration, max resolution, thumbnail) before downloading."""
    if not validate_video_url(payload.url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid video URL: '{payload.url}'",
        )
    try:
        info = probe_video_url(payload.url, settings=settings)
        return info.as_dict()
    except DownloaderError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.post("/from-url", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project_from_url(
    payload: ProjectFromUrlRequest,
    background_tasks: BackgroundTasks,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Create a project and kick off highest-quality (optionally trimmed) URL download.

    Returns 201 immediately with status='downloading'.  The frontend polls
    ``GET /projects/{id}`` until ``status`` becomes ``ready`` or ``error``.
    """
    _enforce_project_quota(db, user)
    if not validate_video_url(payload.url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid video URL: '{payload.url}'",
        )
    if (
        payload.trim_start is not None
        and payload.trim_end is not None
        and float(payload.trim_end) <= float(payload.trim_start) + 0.5
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid trim range: start ({payload.trim_start:.2f}s) must be earlier than end ({payload.trim_end:.2f}s).",
        )

    initial_name = payload.name.strip() if payload.name and payload.name.strip() else "Importing Video..."
    project = db_ops.create_project(
        db,
        user_id=None,
        name=initial_name,
        source_path="",
        settings=payload.settings,
    )
    project.status = "downloading"
    _set_import_status(project, progress=0.02, stage_message="Starting highest-quality URL download...")
    db.commit()

    # Capture serialisable values for the background thread (no ORM objects).
    project_id = project.id
    project_data = _format_project(project)
    url = payload.url
    user_name = payload.name
    req_max_height = payload.max_height
    req_trim_start = payload.trim_start
    req_trim_end = payload.trim_end
    db_url = settings.resolved_database_url()

    def _bg_download() -> None:
        """Run the download + optional post-trim + probe in a background thread."""
        from viralcut.projects.db import get_session_factory

        SessionLocal = get_session_factory(db_url)
        session = SessionLocal()
        try:
            with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
                safe = sanitize_name(project_id, fallback="project")
                dest_dir = settings.resolved_projects_dir() / safe
                dest_dir.mkdir(parents=True, exist_ok=True)

                proj = db_ops.get_project(session, project_id)
                if not proj:
                    _logger.error("BG download: project %s vanished", project_id)
                    return

                last_report_ts = 0.0
                last_report_frac = -1.0

                def _on_dl_progress(frac: float, message: str) -> None:
                    nonlocal last_report_ts, last_report_frac
                    now = time.monotonic()
                    if frac < 0.99 and abs(frac - last_report_frac) < 0.02 and (now - last_report_ts) < 0.4:
                        return
                    last_report_ts = now
                    last_report_frac = frac
                    scaled = 0.03 + max(0.0, min(1.0, frac)) * 0.80
                    _set_import_status(proj, progress=scaled, stage_message=message)
                    try:
                        session.commit()
                    except Exception:
                        session.rollback()

                try:
                    downloaded = download_video(
                        url,
                        dest_dir,
                        max_height=req_max_height,
                        trim_start=req_trim_start,
                        trim_end=req_trim_end,
                        settings=settings,
                        progress_callback=_on_dl_progress,
                    )
                except DownloaderError as exc:
                    _logger.error("BG download failed for %s: %s", project_id, exc)
                    proj.status = "error"
                    _set_import_status(
                        proj,
                        progress=0.0,
                        stage_message="URL download failed",
                        error=str(exc),
                    )
                    session.commit()
                    return

                if not (user_name and user_name.strip()) and downloaded.title:
                    proj.name = downloaded.title

                dest_path = downloaded.file_path
                _set_import_status(proj, progress=0.86, stage_message="Verifying & fingerprinting media...")
                session.commit()

                try:
                    media_info, source_hash = _probe_and_hash_parallel(dest_path)
                except Exception as exc:
                    _logger.error("BG probe failed for %s: %s", project_id, exc)
                    proj.status = "error"
                    _set_import_status(
                        proj,
                        progress=0.0,
                        stage_message="Media probe failed",
                        error=str(exc),
                    )
                    session.commit()
                    return

                # Range-trimmed downloads already start near trim_start; only trim full downloads
                # or excessively wide keyframe snaps (>6s over target span).
                did_local_trim = False
                if (req_trim_start is not None or req_trim_end is not None) and media_info.duration:
                    t_s = max(0.0, float(req_trim_start or 0.0))
                    orig_dur = float(downloaded.duration or media_info.duration or 0.0)
                    t_e = float(req_trim_end) if req_trim_end is not None else orig_dur
                    target_span = max(0.5, t_e - t_s)
                    local_dur = float(media_info.duration)
                    is_range_trimmed = bool(getattr(downloaded, "is_range_trimmed", False))

                    trim_bounds: tuple[float, float] | None = None
                    if not is_range_trimmed and local_dur > target_span + 2.5:
                        trim_bounds = (t_s, min(local_dur, t_e))
                    elif is_range_trimmed and local_dur > target_span + 6.0:
                        lead = max(0.0, local_dur - target_span)
                        trim_bounds = (lead, local_dur)

                    if trim_bounds is not None and trim_bounds[1] > trim_bounds[0] + 0.5:
                        _set_import_status(proj, progress=0.90, stage_message="Refining trimmed range...")
                        session.commit()
                        trimmed_path = dest_dir / f"source_trimmed_{int(t_s)}_{int(t_e)}{dest_path.suffix or '.mp4'}"
                        try:
                            trim_video_segment(
                                dest_path,
                                trimmed_path,
                                start_time=trim_bounds[0],
                                end_time=trim_bounds[1],
                                hwaccel=bool(getattr(settings, "ffmpeg_hwaccel", True)),
                            )
                            dest_path.unlink(missing_ok=True)
                            dest_path = trimmed_path
                            media_info, source_hash = _probe_and_hash_parallel(dest_path)
                            did_local_trim = True
                        except Exception as trim_exc:
                            _logger.warning("Post-download trim skipped (%s); keeping downloaded range", trim_exc)
                    settings_json = dict(proj.settings_json or {})
                    settings_json["trim_range"] = {
                        "start": round(t_s, 3),
                        "end": round(t_e, 3),
                        "original_duration": orig_dur,
                    }
                    proj.settings_json = settings_json

                if not did_local_trim:
                    _set_import_status(proj, progress=0.95, stage_message="Finalizing imported video...")
                    session.commit()

                proj.source_path = str(dest_path.resolve())
                db_ops.update_project_media(session, project_id, media_info, source_hash=source_hash)
                proj.status = "ready"
                _set_import_status(proj, progress=1.0, stage_message="Ready")
                session.commit()
                _logger.info("BG download complete for %s", project_id)

                if _needs_web_proxy(dest_path, media_info):
                    def _run_proxy() -> None:
                        with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
                            proxy_path = dest_dir / "proxy_720p.mp4"
                            if not proxy_path.is_file():
                                generate_proxy_video(
                                    dest_path,
                                    proxy_path,
                                    source_width=media_info.width,
                                    source_height=media_info.height,
                                    source_rotation=int(media_info.rotation or 0),
                                )
                                _logger.info("Auto-generated 720p web proxy for %s", project_id)

                    try:
                        _get_proxy_executor().submit(_run_proxy).result()
                    except Exception as p_exc:
                        _logger.warning("Non-fatal auto-proxy generation skipped for %s: %s", project_id, p_exc)
        except Exception as exc:
            _logger.exception("BG download unexpected error for %s: %s", project_id, exc)
            try:
                proj = db_ops.get_project(session, project_id)
                if proj:
                    proj.status = "error"
                    _set_import_status(
                        proj,
                        progress=0.0,
                        stage_message="Unexpected import error",
                        error=str(exc),
                    )
                    session.commit()
            except Exception:
                _logger.exception("Failed to persist import error status for project %s", project_id)
                try:
                    session.rollback()
                except Exception:
                    pass
        finally:
            session.close()

    # Launch in a bounded background executor so the endpoint returns immediately.
    from concurrent.futures import ThreadPoolExecutor

    executor = globals().get("_DOWNLOAD_EXECUTOR")
    if executor is None:
        executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="clipcat-dl")
        globals()["_DOWNLOAD_EXECUTOR"] = executor
    executor.submit(_bg_download)

    return project_data


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Get project by ID (scoped to owner)."""
    project = require_owned_project(db, project_id, user)
    return _format_project(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> None:
    """Delete project and associated cascade entities."""
    require_owned_project(db, project_id, user)
    db_ops.delete_project(db, project_id)
    db.commit()


def _resolve_effective_trim(
    trim_start: float | None,
    trim_end: float | None,
    media_duration: float,
) -> tuple[float, float] | None:
    """Return validated ``(start, end)`` when a strict sub-range of the video is requested."""
    if trim_start is None and trim_end is None:
        return None
    s = max(0.0, float(trim_start or 0.0))
    e = float(trim_end) if trim_end is not None else float(media_duration)
    if media_duration > 0:
        e = min(e, float(media_duration))
    if e <= s + 0.5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid trim range: start ({s:.2f}s) must be earlier than end ({e:.2f}s).",
        )
    # Skip trimming if range covers effectively the entire file
    if s <= 0.15 and (media_duration <= 0 or abs(media_duration - e) <= 0.5):
        return None
    return round(s, 3), round(e, 3)


def _schedule_auto_proxy(project_id: str, dest_path: Path, dest_dir: Path, media_info: Any) -> None:
    if not _needs_web_proxy(dest_path, media_info):
        return
    resolved_src = dest_path.resolve()
    proxy_target = dest_dir / "proxy_720p.mp4"
    src_w = getattr(media_info, "width", None)
    src_h = getattr(media_info, "height", None)
    src_rot = int(getattr(media_info, "rotation", 0) or 0)

    def _bg_upload_proxy() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                if not proxy_target.is_file():
                    generate_proxy_video(
                        resolved_src,
                        proxy_target,
                        source_width=src_w,
                        source_height=src_h,
                        source_rotation=src_rot,
                    )
                    _logger.info("Auto-generated 720p web proxy for %s", project_id)
        except Exception as p_exc:
            _logger.warning("Non-fatal auto-proxy generation skipped for %s: %s", project_id, p_exc)

    _get_proxy_executor().submit(_bg_upload_proxy)


class LocalImportRequest(BaseModel):
    local_path: str = Field(..., min_length=1)
    trim_start: float | None = Field(default=None, ge=0.0)
    trim_end: float | None = Field(default=None, gt=0.0)


@router.post("/{project_id}/import-local", response_model=ProjectResponse)
def import_local_asset(
    project_id: str,
    payload: LocalImportRequest,
    user: Any = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Import a local video file directly by disk path (zero HTTP upload, optional pre-trim).

    The original file on disk is NEVER modified or overwritten. When ``trim_start`` /
    ``trim_end`` selects a sub-range, only that trimmed segment is extracted into the
    project workspace.
    """
    project = require_owned_project(db, project_id, user)
    src = Path(payload.local_path).expanduser()
    if not src.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Local video file not found: '{payload.local_path}'",
        )
    extension = src.suffix.lower()
    allowed_extensions = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
    if extension not in allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{extension}'. Allowed: {', '.join(allowed_extensions)}",
        )

    try:
        orig_media = probe_media(src)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"ffprobe media analysis failed: {exc}",
        ) from exc

    trim_bounds = _resolve_effective_trim(payload.trim_start, payload.trim_end, float(orig_media.duration or 0.0))
    safe_name = sanitize_name(project_id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name
    dest_dir.mkdir(parents=True, exist_ok=True)

    if trim_bounds is not None:
        t_start, t_end = trim_bounds
        trimmed_name = f"source_trimmed_{int(t_start)}_{int(t_end)}{extension}"
        dest_path = dest_dir / trimmed_name
        try:
            with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
                trim_video_segment(
                    src,
                    dest_path,
                    start_time=t_start,
                    end_time=t_end,
                    hwaccel=bool(getattr(settings, "ffmpeg_hwaccel", True)),
                )
            media_info, source_hash = _probe_and_hash_parallel(dest_path)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to trim selected video range: {exc}",
            ) from exc
        settings_json = dict(project.settings_json or {})
        settings_json["trim_range"] = {
            "start": t_start,
            "end": t_end,
            "original_duration": float(orig_media.duration or 0.0),
        }
        project.settings_json = settings_json
        final_path = dest_path
    else:
        # Read-only reference to original local source without copying multi-GB files
        final_path = src.resolve()
        media_info = orig_media
        source_hash = hash_file(final_path)

    project.source_path = str(final_path.resolve())
    db_ops.update_project_media(db, project_id, media_info, source_hash=source_hash)
    project.status = "ready"
    _set_import_status(project, progress=1.0, stage_message="Ready")
    db.commit()
    db.refresh(project)
    _schedule_auto_proxy(project_id, final_path, dest_dir, media_info)
    return _format_project(project)


@router.post("/{project_id}/assets", response_model=ProjectResponse)
async def upload_asset(
    project_id: str,
    file: UploadFile = File(...),
    trim_start: float | None = Form(default=None),
    trim_end: float | None = Form(default=None),
    user: Any = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a source video asset for the project (with optional pre-processing range trim)."""
    project = require_owned_project(db, project_id, user)

    # Validate file extension
    filename = file.filename or "video.mp4"
    extension = Path(filename).suffix.lower()
    allowed_extensions = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
    if extension not in allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{extension}'. Allowed: {', '.join(allowed_extensions)}",
        )

    # Store under projects directory; stream into an isolated .part file first so
    # an existing master video is never overwritten before validation succeeds.
    safe_name = sanitize_name(project_id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / f"source_{Path(filename).name}"
    tmp_path = dest_dir / f".upload_{uuid.uuid4().hex}.part{extension}"
    max_upload_bytes = int(getattr(settings, "max_upload_bytes", 4 * 1024 * 1024 * 1024) or (4 * 1024 * 1024 * 1024))

    # Stream to disk in 4 MiB chunks while computing SHA-256 inline (avoids 2nd disk pass).
    hasher = hashlib.sha256()
    written_bytes = 0
    try:
        try:
            with open(tmp_path, "wb") as buffer:
                while True:
                    chunk = await file.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    written_bytes += len(chunk)
                    if written_bytes > max_upload_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"Upload exceeds maximum allowed size ({max_upload_bytes} bytes).",
                        )
                    buffer.write(chunk)
                    hasher.update(chunk)
                buffer.flush()
                os.fsync(buffer.fileno())
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to write file to disk: {exc}",
            ) from exc
        finally:
            await file.close()

        source_hash = hasher.hexdigest()
        try:
            media_info = probe_media(tmp_path)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"ffprobe media analysis failed: {exc}",
            ) from exc

        trim_bounds = _resolve_effective_trim(trim_start, trim_end, float(media_info.duration or 0.0))
        if trim_bounds is not None:
            t_start, t_end = trim_bounds
            trimmed_path = dest_dir / f"source_trimmed_{int(t_start)}_{int(t_end)}_{Path(filename).stem}{extension}"
            with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
                trim_video_segment(
                    tmp_path,
                    trimmed_path,
                    start_time=t_start,
                    end_time=t_end,
                    hwaccel=bool(getattr(settings, "ffmpeg_hwaccel", True)),
                )
            settings_json = dict(project.settings_json or {})
            settings_json["trim_range"] = {
                "start": t_start,
                "end": t_end,
                "original_duration": float(media_info.duration or 0.0),
            }
            project.settings_json = settings_json
            media_info, source_hash = _probe_and_hash_parallel(trimmed_path)
            dest_path = trimmed_path
            tmp_path.unlink(missing_ok=True)
        else:
            os.replace(tmp_path, dest_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                _logger.warning("Could not remove temp upload file %s", tmp_path)

    project.source_path = str(dest_path.resolve())
    db_ops.update_project_media(
        db,
        project_id,
        media_info,
        source_hash=source_hash,
    )
    project.status = "ready"
    _set_import_status(project, progress=1.0, stage_message="Ready")
    db.commit()
    db.refresh(project)

    _schedule_auto_proxy(project_id, dest_path, dest_dir, media_info)

    return _format_project(project)


@router.post("/{project_id}/probe", response_model=ProjectResponse)
def probe_project_asset(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Probe an existing source asset for a project."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )

    source_file = Path(project.source_path)
    if not source_file.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source file '{project.source_path}' does not exist on disk.",
        )

    media_info = probe_media(source_file)
    source_hash = project.source_hash or hash_file(source_file)
    db_ops.update_project_media(db, project_id, media_info, source_hash=source_hash)
    db.commit()
    db.refresh(project)
    return _format_project(project)


@router.post("/{project_id}/proxy")
def create_project_proxy(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate a lightweight 720p web proxy of the project's source video."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )
    source_file = Path(project.source_path)
    if not source_file.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source file '{project.source_path}' does not exist on disk.",
        )

    safe_name = sanitize_name(project.id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    proxy_path = dest_dir / "proxy_720p.mp4"

    try:
        generate_proxy_video(source_file, proxy_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate proxy video: {exc}",
        ) from exc

    return {
        "project_id": project_id,
        "proxy_path": str(proxy_path),
        "size_bytes": proxy_path.stat().st_size,
    }


@router.get("/{project_id}/proxy")
def get_project_proxy(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Stream the generated lightweight web proxy for in-browser scrubbing."""
    project = require_owned_project(db, project_id, user)

    safe_name = sanitize_name(project.id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    proxy_path = dest_dir / "proxy_720p.mp4"

    if not proxy_path.is_file():
        if project.source_path and Path(project.source_path).is_file():
            src_p = Path(project.source_path)
            mime_map = {
                ".mp4": "video/mp4",
                ".m4v": "video/mp4",
                ".mov": "video/quicktime",
                ".webm": "video/webm",
                ".mkv": "video/x-matroska",
                ".avi": "video/x-msvideo",
            }
            media_t = mime_map.get(src_p.suffix.lower(), "video/mp4")
            return FileResponse(str(src_p), media_type=media_t)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proxy file not found and source video unavailable.",
        )

    return FileResponse(
        proxy_path,
        media_type="video/mp4",
        filename=f"proxy_{safe_name}.mp4",
    )


@router.get("/{project_id}/source")
def get_project_source_file(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Download the project's original/trimmed source video file cleanly."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path or not Path(project.source_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source video file not found.",
        )
    src_p = Path(project.source_path)
    mime_map = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".avi": "video/x-msvideo",
    }
    return FileResponse(
        str(src_p),
        media_type=mime_map.get(src_p.suffix.lower(), "video/mp4"),
        filename=src_p.name,
    )


@router.post("/batch-url", response_model=list[ProjectResponse], status_code=status.HTTP_201_CREATED)
def batch_create_projects_from_urls(
    payload: BatchUrlsRequest,
    background_tasks: BackgroundTasks,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> list[dict[str, Any]]:
    """Create projects from a list of URLs and queue their downloads on the bounded download pool."""
    created: list[dict[str, Any]] = []
    for raw_url in payload.urls:
        url = raw_url.strip()
        if not url or not validate_video_url(url):
            continue
        res = create_project_from_url(
            ProjectFromUrlRequest(url=url),
            background_tasks=background_tasks,
            user=user,
            db=db,
            settings=settings,
        )
        created.append(res)
    if not created:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No valid video URLs provided.",
        )
    return created


@router.get("/{project_id}/scenes")
def get_project_scenes(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Detect and cache visual scene/shot cuts for timeline chapter navigation."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' or source media not found.",
        )
    source = Path(project.source_path)
    if not source.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source media missing.")

    cache_file = settings.resolved_cache_dir() / "scenes" / f"{project_id}.json"
    if cache_file.is_file():
        try:
            return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    scenes: list[dict[str, Any]] = []
    try:
        import cv2

        apply_opencv_thread_cap()
        with low_priority_worker_context(low_priority=True):
            proxy_candidate = source.parent / "proxy_720p.mp4"
            scan_source = proxy_candidate if proxy_candidate.is_file() else source
            cap = cv2.VideoCapture(str(scan_source))
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            if fps <= 0:
                fps = 30.0
            duration = float(project.duration or 0.0)
            if duration <= 0 and cap.isOpened():
                frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
                duration = frames / max(1.0, fps)

            prev_hist = None
            last_cut = 0.0
            # Target <= 180 sequential histogram samples (zero keyframe random-seek stalls).
            step_sec = max(0.5, duration / 180.0) if duration > 0 else 0.5
            frame_stride = max(1, int(round(fps * step_sec)))
            frame_idx = 0
            idx = 0

            while cap.isOpened():
                grabbed = cap.grab()
                if not grabbed:
                    break
                if frame_idx % frame_stride == 0:
                    ret, frame = cap.retrieve()
                    if not ret or frame is None:
                        break
                    t = frame_idx / fps
                    tiny = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
                    gray = cv2.cvtColor(tiny, cv2.COLOR_BGR2GRAY)
                    hist = cv2.calcHist([gray], [0], None, [64], [0, 256])
                    cv2.normalize(hist, hist)
                    if prev_hist is not None:
                        dist = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA))
                        if dist > 0.45 and (t - last_cut) >= 2.0:
                            scenes.append({
                                "index": idx,
                                "start": round(last_cut, 2),
                                "end": round(t, 2),
                                "score": round(dist, 3),
                            })
                            last_cut = t
                            idx += 1
                    prev_hist = hist
                frame_idx += 1
            cap.release()
        if duration > last_cut + 0.5:
            scenes.append({"index": idx, "start": round(last_cut, 2), "end": round(duration, 2), "score": 0.0})
    except Exception as exc:
        _logger.warning("Scene detection fallback for %s: %s", project_id, exc)
        dur = float(project.duration or 0.0)
        if dur > 0:
            scenes = [{"index": 0, "start": 0.0, "end": round(dur, 2), "score": 0.0}]

    payload = {"project_id": project_id, "scene_count": len(scenes), "scenes": scenes}
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


@router.get("/{project_id}/branding")
def get_project_branding(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return custom branding & audio defaults persisted for this project."""
    project = require_owned_project(db, project_id, user)
    settings_json = dict(project.settings_json or {})
    branding = dict(settings_json.get("branding") or {})
    return {
        "brand_color": branding.get("brand_color"),
        "watermark_path": branding.get("watermark_path"),
        "watermark_position": branding.get("watermark_position", "top-right"),
        "watermark_opacity": branding.get("watermark_opacity", 0.75),
        "watermark_scale": branding.get("watermark_scale", 0.14),
        "music_track": branding.get("music_track"),
        "speech_cleanup": branding.get("speech_cleanup", False),
        "intro_text": branding.get("intro_text"),
        "outro_text": branding.get("outro_text"),
        "has_logo": bool(branding.get("watermark_path") and Path(branding["watermark_path"]).is_file()),
    }


@router.put("/{project_id}/branding")
def update_project_branding(
    project_id: str,
    payload: BrandingUpdateRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Update persistent custom branding & audio preferences on a project."""
    project = require_owned_project(db, project_id, user)
    settings_json = dict(project.settings_json or {})
    branding = dict(settings_json.get("branding") or {})
    branding.update(
        {
            "brand_color": payload.brand_color,
            "watermark_position": payload.watermark_position,
            "watermark_opacity": payload.watermark_opacity,
            "watermark_scale": payload.watermark_scale,
            "music_track": payload.music_track,
            "speech_cleanup": payload.speech_cleanup,
            "intro_text": payload.intro_text,
            "outro_text": payload.outro_text,
        }
    )
    settings_json["branding"] = branding
    project.settings_json = settings_json
    db.commit()
    return get_project_branding(project_id, user=user, db=db)


@router.post("/{project_id}/branding/logo")
async def upload_project_logo(
    project_id: str,
    file: UploadFile = File(...),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a custom PNG/JPG logo watermark for this project."""
    project = require_owned_project(db, project_id, user)

    ext = Path(file.filename or "logo.png").suffix.lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported logo image format.")

    safe_name = sanitize_name(project_id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name / "branding"
    dest_dir.mkdir(parents=True, exist_ok=True)
    logo_path = dest_dir / f"watermark{ext}"
    with open(logo_path, "wb") as handle:
        shutil.copyfileobj(file.file, handle)
    await file.close()

    settings_json = dict(project.settings_json or {})
    branding = dict(settings_json.get("branding") or {})
    branding["watermark_path"] = str(logo_path.resolve())
    settings_json["branding"] = branding
    project.settings_json = settings_json
    db.commit()
    return get_project_branding(project_id, user=user, db=db)


@router.get("/{project_id}/branding/logo")
def get_project_logo(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Serve the project's uploaded watermark logo image."""
    project = require_owned_project(db, project_id, user)
    branding = (project.settings_json or {}).get("branding") or {}
    raw = branding.get("watermark_path")
    if not raw or not Path(raw).is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No watermark logo uploaded.")
    return FileResponse(raw)


@router.post("/{project_id}/branding/music")
async def upload_project_music(
    project_id: str,
    file: UploadFile = File(...),
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a custom royalty-free background music audio file (MP3/WAV/OGG/M4A)."""
    project = require_owned_project(db, project_id, user)

    ext = Path(file.filename or "music.wav").suffix.lower()
    if ext not in {".wav", ".mp3", ".ogg", ".m4a", ".aac"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported audio format.")

    safe_name = sanitize_name(project_id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name / "branding"
    dest_dir.mkdir(parents=True, exist_ok=True)
    music_path = dest_dir / f"custom_music{ext}"
    with open(music_path, "wb") as handle:
        shutil.copyfileobj(file.file, handle)
    await file.close()

    settings_json = dict(project.settings_json or {})
    branding = dict(settings_json.get("branding") or {})
    branding["music_track"] = str(music_path.resolve())
    settings_json["branding"] = branding
    project.settings_json = settings_json
    db.commit()
    return get_project_branding(project_id, user=user, db=db)


# ---------------------------------------------------------------------------
# Character scanning & timeline-scoped framing focus rules
# ---------------------------------------------------------------------------

def _public_character_focus(plan: CharacterFocusPlan) -> dict[str, Any]:
    """Serialize CharacterFocusPlan cleanly for API clients (omitting heavy descriptors)."""
    data = plan.model_dump(mode="json")
    for c in data.get("characters") or []:
        c["descriptor"] = []
    return data


@router.get("/{project_id}/characters")
def get_project_character_focus(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return discovered characters, selection state, and timeline focus rules."""
    project = require_owned_project(db, project_id, user)
    raw = (project.settings_json or {}).get("character_focus")
    if isinstance(raw, dict):
        try:
            return _public_character_focus(CharacterFocusPlan.model_validate(raw))
        except Exception:
            pass
    return _public_character_focus(CharacterFocusPlan())


@router.post("/{project_id}/characters/scan")
def scan_project_characters(
    project_id: str,
    max_samples: int = 45,
    force: bool = False,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Offline-scan the source video to discover recurring characters and thumbnails."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path or not Path(project.source_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source video for project '{project_id}' not found on disk.",
        )

    cache = StageCache(settings.resolved_cache_dir())
    source_path = Path(project.source_path)
    rotation = 0
    try:
        info = probe_media(source_path)
        rotation = int(info.rotation or 0)
    except Exception:
        rotation = 0

    with low_priority_worker_context(low_priority=bool(getattr(settings, "low_priority_workers", True))):
        scanned = scan_video_characters(
            source_path,
            project_id=project_id,
            cache_dir=settings.resolved_cache_dir(),
            stage_cache=cache,
            source_hash=project.source_hash or "",
            rotation=rotation,
            max_samples=max(8, min(120, int(max_samples))),
            force=bool(force),
        )

    existing_raw = (project.settings_json or {}).get("character_focus")
    existing_plan = CharacterFocusPlan()
    if isinstance(existing_raw, dict):
        try:
            existing_plan = CharacterFocusPlan.model_validate(existing_raw)
        except Exception:
            existing_plan = CharacterFocusPlan()

    existing_by_id = {c.id: c for c in existing_plan.characters}
    merged_chars: list[CharacterProfile] = []
    for prof in scanned:
        prev = existing_by_id.get(prof.id)
        if prev is not None and not force:
            prof = prof.model_copy(
                update={
                    "name": prev.name or prof.name,
                    "selected": prev.selected,
                }
            )
        merged_chars.append(prof)

    selected_ids = [c.id for c in merged_chars if c.selected]
    valid_ids = {c.id for c in merged_chars}
    kept_rules = [
        r for r in existing_plan.timeline_rules
        if not r.character_id or r.character_id in valid_ids
    ]

    plan = CharacterFocusPlan(
        characters=merged_chars,
        selected_character_ids=selected_ids,
        timeline_rules=kept_rules,
        filter_clips_by_selected=existing_plan.filter_clips_by_selected,
        smoothness_preset=existing_plan.smoothness_preset,
        scanned_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    settings_json = dict(project.settings_json or {})
    settings_json["character_focus"] = plan.model_dump(mode="json")
    project.settings_json = settings_json
    db.commit()
    db.refresh(project)
    return _public_character_focus(plan)


@router.put("/{project_id}/characters")
def update_project_character_focus(
    project_id: str,
    payload: CharacterFocusPlan,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Save character names/selections, timeline focus rules, and smoothness preset."""
    project = require_owned_project(db, project_id, user)
    existing_raw = (project.settings_json or {}).get("character_focus")
    existing_chars: dict[str, CharacterProfile] = {}
    scanned_at = payload.scanned_at
    if isinstance(existing_raw, dict):
        try:
            old_plan = CharacterFocusPlan.model_validate(existing_raw)
            existing_chars = {c.id: c for c in old_plan.characters}
            if not scanned_at:
                scanned_at = old_plan.scanned_at
        except Exception:
            pass

    selected_set = {str(cid) for cid in payload.selected_character_ids if cid}
    rebuilt_chars: list[CharacterProfile] = []
    seen_ids: set[str] = set()
    for ch in payload.characters:
        prev = existing_chars.get(ch.id)
        is_sel = ch.id in selected_set if payload.selected_character_ids else ch.selected
        rebuilt = ch.model_copy(
            update={
                "selected": is_sel,
                "descriptor": ch.descriptor or (prev.descriptor if prev else []),
                "thumbnail_url": ch.thumbnail_url or (prev.thumbnail_url if prev else None),
                "appearances": ch.appearances or (prev.appearances if prev else []),
                "sample_times": ch.sample_times or (prev.sample_times if prev else []),
                "appearance_count": ch.appearance_count or (prev.appearance_count if prev else 0),
                "avg_x_ratio": ch.avg_x_ratio if ch.avg_x_ratio != 0.5 or not prev else prev.avg_x_ratio,
            }
        )
        rebuilt_chars.append(rebuilt)
        seen_ids.add(rebuilt.id)

    # Include any existing scanned characters omitted in a partial payload
    for cid, prev in existing_chars.items():
        if cid not in seen_ids:
            rebuilt_chars.append(prev.model_copy(update={"selected": cid in selected_set}))

    normalized_selected = [c.id for c in rebuilt_chars if c.selected]
    clean_rules: list[TimelineCharacterRule] = []
    for idx, rule in enumerate(payload.timeline_rules):
        if rule.end <= rule.start:
            continue
        rid = rule.id or f"rule_{idx + 1}"
        clean_rules.append(
            TimelineCharacterRule(
                id=rid,
                start=round(float(rule.start), 3),
                end=round(float(rule.end), 3),
                character_id=rule.character_id if rule.mode == "focus_character" else rule.character_id,
                mode=rule.mode,
                stability_mode=rule.stability_mode,
            )
        )
    clean_rules.sort(key=lambda r: (r.start, r.end))

    updated_plan = CharacterFocusPlan(
        characters=rebuilt_chars,
        selected_character_ids=normalized_selected,
        timeline_rules=clean_rules,
        filter_clips_by_selected=bool(payload.filter_clips_by_selected),
        smoothness_preset=payload.smoothness_preset,
        scanned_at=scanned_at,
    )
    settings_json = dict(project.settings_json or {})
    settings_json["character_focus"] = updated_plan.model_dump(mode="json")
    project.settings_json = settings_json
    db.commit()
    db.refresh(project)
    return _public_character_focus(updated_plan)


@router.get("/{project_id}/characters/{character_id}/thumbnail")
def get_project_character_thumbnail(
    project_id: str,
    character_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve the cached JPEG face portrait for a scanned project character."""
    require_owned_project(db, project_id, user)
    thumb_path = character_thumbnail_path(settings.resolved_cache_dir(), project_id, character_id)
    if not thumb_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character thumbnail '{character_id}' not found.",
        )
    return FileResponse(str(thumb_path), media_type="image/jpeg")


@router.delete("/{project_id}/characters/{character_id}")
def delete_project_character(
    project_id: str,
    character_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Delete a scanned/picked character, its thumbnail, and any timeline rules targeting it."""
    project = require_owned_project(db, project_id, user)
    existing_raw = (project.settings_json or {}).get("character_focus")
    existing_plan = CharacterFocusPlan()
    if isinstance(existing_raw, dict):
        try:
            existing_plan = CharacterFocusPlan.model_validate(existing_raw)
        except Exception:
            existing_plan = CharacterFocusPlan()

    remaining_chars = [c for c in existing_plan.characters if c.id != character_id]
    if len(remaining_chars) == len(existing_plan.characters):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Character '{character_id}' not found.",
        )

    remaining_selected = [cid for cid in existing_plan.selected_character_ids if cid != character_id]
    remaining_rules = [
        r for r in existing_plan.timeline_rules
        if r.character_id != character_id
    ]

    updated_plan = CharacterFocusPlan(
        characters=remaining_chars,
        selected_character_ids=remaining_selected,
        timeline_rules=remaining_rules,
        filter_clips_by_selected=existing_plan.filter_clips_by_selected,
        smoothness_preset=existing_plan.smoothness_preset,
        scanned_at=existing_plan.scanned_at,
    )
    settings_json = dict(project.settings_json or {})
    settings_json["character_focus"] = updated_plan.model_dump(mode="json")
    project.settings_json = settings_json
    db.commit()
    db.refresh(project)

    thumb_path = character_thumbnail_path(settings.resolved_cache_dir(), project_id, character_id)
    if thumb_path.is_file():
        try:
            thumb_path.unlink()
        except OSError:
            pass

    return _public_character_focus(updated_plan)


class FrameFacesRequest(BaseModel):
    t: float = Field(..., ge=0.0)


class PickFaceRequest(BaseModel):
    t: float = Field(..., ge=0.0)
    x_ratio: float = Field(..., ge=0.0, le=1.0)
    y_ratio: float = Field(..., ge=0.0, le=1.0)
    name: str | None = Field(default=None, max_length=80)


@router.post("/{project_id}/characters/frame-faces")
def detect_project_frame_faces(
    project_id: str,
    payload: FrameFacesRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Detect clickable faces on a single video frame timestamp."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path or not Path(project.source_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source video for project '{project_id}' not found on disk.",
        )
    rotation = 0
    try:
        rotation = int(probe_media(Path(project.source_path)).rotation or 0)
    except Exception:
        rotation = 0
    return detect_faces_at_timestamp(
        Path(project.source_path),
        t_sec=payload.t,
        rotation=rotation,
    )


@router.post("/{project_id}/characters/pick-face")
def pick_project_character_at_frame(
    project_id: str,
    payload: PickFaceRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Pick/create a character directly from a user click on the main video frame."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path or not Path(project.source_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Source video for project '{project_id}' not found on disk.",
        )

    existing_raw = (project.settings_json or {}).get("character_focus")
    existing_plan = CharacterFocusPlan()
    if isinstance(existing_raw, dict):
        try:
            existing_plan = CharacterFocusPlan.model_validate(existing_raw)
        except Exception:
            existing_plan = CharacterFocusPlan()

    rotation = 0
    try:
        rotation = int(probe_media(Path(project.source_path)).rotation or 0)
    except Exception:
        rotation = 0

    picked, updated_chars, matched_existing = pick_character_at_frame(
        Path(project.source_path),
        project_id=project_id,
        cache_dir=settings.resolved_cache_dir(),
        t_sec=payload.t,
        x_ratio=payload.x_ratio,
        y_ratio=payload.y_ratio,
        existing_characters=existing_plan.characters,
        name_override=payload.name,
        rotation=rotation,
    )
    if picked is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Could not decode video frame at the requested timestamp.",
        )

    selected_ids = [c.id for c in updated_chars if c.selected]
    updated_plan = CharacterFocusPlan(
        characters=updated_chars,
        selected_character_ids=selected_ids,
        timeline_rules=existing_plan.timeline_rules,
        filter_clips_by_selected=existing_plan.filter_clips_by_selected,
        smoothness_preset=existing_plan.smoothness_preset,
        scanned_at=existing_plan.scanned_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    )
    settings_json = dict(project.settings_json or {})
    settings_json["character_focus"] = updated_plan.model_dump(mode="json")
    project.settings_json = settings_json
    db.commit()
    db.refresh(project)

    pub_picked = picked.model_copy(update={"descriptor": []}).model_dump(mode="json")
    return {
        "picked_character": pub_picked,
        "matched_existing": matched_existing,
        "plan": _public_character_focus(updated_plan),
    }


# ---------------------------------------------------------------------------
# Project-Level Privacy Consent for Cloud Visual Analysis
# ---------------------------------------------------------------------------
class VisualConsentUpdateRequest(BaseModel):
    approved: bool
    acknowledged_disclosure: bool = False


_VISUAL_DISCLOSURE_NOTICE = (
    "NVIDIA Nemotron 3.5 Super VL (free) on OpenRouter is a public free endpoint. "
    "Requests may be logged and used under NVIDIA/OpenRouter terms. Do NOT enable this for "
    "personal, confidential, or identifiable face/voice footage. Local face detection runs first "
    "to skip face frames, but automated detection can miss faces and is not a privacy guarantee."
)


@router.get("/{project_id}/visual-consent")
def get_project_visual_consent(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return project cloud-visual consent state, disclosure, and visual stage status."""
    project = require_owned_project(db, project_id, user)
    sjson = project.settings_json if isinstance(project.settings_json, dict) else {}
    consent = sjson.get("cloud_visual_consent") if isinstance(sjson.get("cloud_visual_consent"), dict) else {}
    vis_status = sjson.get("visual_analysis_status") if isinstance(sjson.get("visual_analysis_status"), dict) else None
    src_hash = project.source_hash or ""
    is_valid_for_source = bool(
        consent.get("approved")
        and consent.get("acknowledged_disclosure")
        and src_hash
        and consent.get("approved_for_source_hash") == src_hash
    )
    return {
        "project_id": project_id,
        "global_visual_enabled": bool(not settings.local_only and settings.cloud_visual_enabled),
        "local_only": bool(settings.local_only),
        "provider": settings.visual_provider,
        "model": settings.visual_model,
        "disclosure": _VISUAL_DISCLOSURE_NOTICE,
        "consent": {
            "approved": bool(consent.get("approved", False)),
            "acknowledged_disclosure": bool(consent.get("acknowledged_disclosure", False)),
            "approved_for_source_hash": consent.get("approved_for_source_hash", ""),
            "valid_for_current_source": is_valid_for_source,
            "recorded_at": consent.get("recorded_at"),
            "revoked_at": consent.get("revoked_at"),
        },
        "visual_analysis_status": vis_status,
    }


@router.put("/{project_id}/visual-consent")
def update_project_visual_consent(
    project_id: str,
    payload: VisualConsentUpdateRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Explicitly grant or revoke project consent for cloud visual analysis."""
    project = require_owned_project(db, project_id, user)
    if payload.approved and not payload.acknowledged_disclosure:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You must acknowledge the privacy disclosure before approving cloud visual analysis.",
        )

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    src_hash = project.source_hash or ""
    if payload.approved:
        consent_obj = {
            "approved": True,
            "acknowledged_disclosure": True,
            "approved_for_source_hash": src_hash,
            "recorded_at": now_iso,
            "revoked_at": None,
        }
    else:
        existing = (project.settings_json or {}).get("cloud_visual_consent") or {}
        consent_obj = {
            "approved": False,
            "acknowledged_disclosure": False,
            "approved_for_source_hash": "",
            "recorded_at": existing.get("recorded_at"),
            "revoked_at": now_iso,
        }

    next_settings = dict(project.settings_json or {})
    next_settings["cloud_visual_consent"] = consent_obj
    if not payload.approved:
        next_settings["visual_analysis_status"] = {
            "status": "skipped",
            "skip_reason": "Project cloud visual consent revoked by user.",
            "provider": settings.visual_provider,
            "model": settings.visual_model,
            "frames_sent": 0,
            "frames_skipped_privacy": 0,
            "summary": "",
            "source_hash": src_hash,
        }
    project.settings_json = next_settings
    db.commit()
    db.refresh(project)
    return get_project_visual_consent(project_id, user=user, db=db, settings=settings)
