"""Project CRUD and asset ingestion endpoints."""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import get_current_settings, get_db
from viralcut.core.config import Settings
from viralcut.core.hashing import hash_file
from viralcut.core.logging import get_logger
from viralcut.core.paths import sanitize_name
from viralcut.ingest.downloader import DownloaderError, download_video, validate_video_url
from viralcut.ingest.probe import probe_media
from viralcut.ingest.proxy import generate_proxy_video
from viralcut.projects import db as db_ops

_logger = get_logger("api.projects")

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    source_path: str = ""
    settings: dict[str, Any] | None = None


class ProjectFromUrlRequest(BaseModel):
    url: str = Field(..., min_length=4)
    name: str | None = None
    settings: dict[str, Any] | None = None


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
    created_at: str | None = None
    updated_at: str | None = None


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
        "created_at": proj.created_at.isoformat() if proj.created_at else None,
        "updated_at": proj.updated_at.isoformat() if proj.updated_at else None,
    }


@router.get("", response_model=list[ProjectResponse])
def list_projects(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    """List all projects ordered by creation date descending."""
    projects = db_ops.list_projects(db)
    return [_format_project(p) for p in projects]


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Create a new project record."""
    project = db_ops.create_project(
        db,
        name=payload.name,
        source_path=payload.source_path,
        settings=payload.settings,
    )
    db.commit()
    return _format_project(project)


@router.post("/from-url", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project_from_url(
    payload: ProjectFromUrlRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Create a project and kick off video download in the background.

    Returns 201 immediately with status='downloading'.  The frontend polls
    ``GET /projects/{id}`` until ``status`` becomes ``ready`` or ``error``.
    """
    if not validate_video_url(payload.url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid video URL: '{payload.url}'",
        )

    initial_name = payload.name.strip() if payload.name and payload.name.strip() else "Importing Video..."
    project = db_ops.create_project(
        db,
        name=initial_name,
        source_path="",
        settings=payload.settings,
    )
    project.status = "downloading"
    _set_import_status(project, progress=0.02, stage_message="Starting URL download...")
    db.commit()

    # Capture serialisable values for the background thread (no ORM objects).
    project_id = project.id
    project_data = _format_project(project)
    url = payload.url
    user_name = payload.name
    db_url = settings.resolved_database_url()

    def _bg_download() -> None:
        """Run the download + probe in a background thread with its own DB session."""
        from viralcut.projects.db import get_session_factory

        SessionLocal = get_session_factory(db_url)
        session = SessionLocal()
        try:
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
                scaled = 0.03 + max(0.0, min(1.0, frac)) * 0.82
                _set_import_status(proj, progress=scaled, stage_message=message)
                try:
                    session.commit()
                except Exception:
                    session.rollback()

            try:
                downloaded = download_video(
                    url,
                    dest_dir,
                    settings=settings,
                    progress_callback=_on_dl_progress,
                )
            except (DownloaderError, Exception) as exc:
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

            _set_import_status(proj, progress=0.88, stage_message="Fingerprinting downloaded video...")
            session.commit()

            dest_path = downloaded.file_path
            source_hash = hash_file(dest_path)

            _set_import_status(proj, progress=0.94, stage_message="Probing video metadata...")
            session.commit()

            try:
                media_info = probe_media(dest_path)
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

            proj.source_path = str(dest_path.resolve())
            db_ops.update_project_media(session, project_id, media_info, source_hash=source_hash)
            proj.status = "ready"
            _set_import_status(proj, progress=1.0, stage_message="Ready")
            session.commit()
            _logger.info("BG download complete for %s", project_id)

            # Auto-generate lightweight 720p web proxy only when needed for smooth scrubbing
            if _needs_web_proxy(dest_path, media_info):
                try:
                    proxy_path = dest_dir / "proxy_720p.mp4"
                    if not proxy_path.is_file():
                        generate_proxy_video(dest_path, proxy_path)
                        _logger.info("Auto-generated 720p web proxy for %s", project_id)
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
                pass
        finally:
            session.close()

    # Launch in a daemon thread so the endpoint returns immediately.
    t = threading.Thread(target=_bg_download, daemon=True, name=f"dl-{project_id[:8]}")
    t.start()

    return project_data


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Get project by ID."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )
    return _format_project(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> None:
    """Delete project and associated cascade entities."""
    success = db_ops.delete_project(db, project_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )
    db.commit()


@router.post("/{project_id}/assets", response_model=ProjectResponse)
async def upload_asset(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a source video asset for the project, probe it, and update project metadata."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )

    # Validate file extension
    filename = file.filename or "video.mp4"
    extension = Path(filename).suffix.lower()
    allowed_extensions = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
    if extension not in allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file format '{extension}'. Allowed: {', '.join(allowed_extensions)}",
        )

    # Store under projects directory
    safe_name = sanitize_name(project_id, fallback="project")
    dest_dir = settings.resolved_projects_dir() / safe_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / f"source_{Path(filename).name}"

    # Stream to disk in 4 MiB chunks while computing SHA-256 inline (avoids 2nd disk pass).
    hasher = hashlib.sha256()
    try:
        with open(dest_path, "wb") as buffer:
            while True:
                chunk = await file.read(4 * 1024 * 1024)
                if not chunk:
                    break
                buffer.write(chunk)
                hasher.update(chunk)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to write file to disk: {exc}",
        ) from exc
    finally:
        await file.close()

    source_hash = hasher.hexdigest()
    try:
        media_info = probe_media(dest_path)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"ffprobe media analysis failed: {exc}",
        ) from exc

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

    # Auto-generate lightweight 720p web proxy in background only when helpful
    if _needs_web_proxy(dest_path, media_info):
        resolved_src = dest_path.resolve()
        proxy_target = dest_dir / "proxy_720p.mp4"

        def _bg_upload_proxy() -> None:
            try:
                if not proxy_target.is_file():
                    generate_proxy_video(resolved_src, proxy_target)
                    _logger.info("Auto-generated 720p web proxy for upload %s", project_id)
            except Exception as p_exc:
                _logger.warning("Non-fatal auto-proxy generation skipped for %s: %s", project_id, p_exc)

        threading.Thread(target=_bg_upload_proxy, daemon=True, name=f"proxy-{project_id[:8]}").start()

    return _format_project(project)


@router.post("/{project_id}/probe", response_model=ProjectResponse)
def probe_project_asset(
    project_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Probe an existing source asset for a project."""
    project = db_ops.get_project(db, project_id)
    if not project or not project.source_path:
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
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate a lightweight 720p web proxy of the project's source video."""
    project = db_ops.get_project(db, project_id)
    if not project or not project.source_path:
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
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Stream the generated lightweight web proxy for in-browser scrubbing."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Project '{project_id}' not found.",
        )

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


@router.post("/batch-url", response_model=list[ProjectResponse], status_code=status.HTTP_201_CREATED)
def batch_create_projects_from_urls(
    payload: BatchUrlsRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> list[dict[str, Any]]:
    """Create multiple projects from a list of URLs and download them concurrently."""
    created: list[dict[str, Any]] = []
    for raw_url in payload.urls:
        url = raw_url.strip()
        if not url or not validate_video_url(url):
            continue
        res = create_project_from_url(
            ProjectFromUrlRequest(url=url),
            background_tasks=background_tasks,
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
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Detect and cache visual scene/shot cuts for timeline chapter navigation."""
    import json

    project = db_ops.get_project(db, project_id)
    if not project or not project.source_path:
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
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return custom branding & audio defaults persisted for this project."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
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
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Update persistent custom branding & audio preferences on a project."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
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
    return get_project_branding(project_id, db)


@router.post("/{project_id}/branding/logo")
async def upload_project_logo(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a custom PNG/JPG logo watermark for this project."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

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
    return get_project_branding(project_id, db)


@router.get("/{project_id}/branding/logo")
def get_project_logo(
    project_id: str,
    db: Session = Depends(get_db),
) -> FileResponse:
    """Serve the project's uploaded watermark logo image."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    branding = (project.settings_json or {}).get("branding") or {}
    raw = branding.get("watermark_path")
    if not raw or not Path(raw).is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No watermark logo uploaded.")
    return FileResponse(raw)


@router.post("/{project_id}/branding/music")
async def upload_project_music(
    project_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload a custom royalty-free background music audio file (MP3/WAV/OGG/M4A)."""
    project = db_ops.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")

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
    return get_project_branding(project_id, db)
