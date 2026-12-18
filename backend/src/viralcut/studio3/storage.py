"""File-backed resumable workspace & cancellation registry for Studio 3."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from pathlib import Path

from viralcut.core.config import Settings, get_settings
from viralcut.studio3.schemas import (
    AnalysisDocument,
    BatchQueueItem,
    NarrationScript,
    PanelSelectionDocument,
    PerformanceEntry,
    SeriesBible,
    StorySummary,
    Studio3Job,
    Studio3JobStatus,
    TimelineEdit,
    utcnow_iso,
)

__all__ = [
    "Studio3JobDirs",
    "cancel_studio3_job",
    "clear_studio3_cancellation",
    "create_studio3_job",
    "delete_studio3_job",
    "duplicate_studio3_job",
    "get_studio3_download_cache_dir",
    "get_studio3_job_dirs",
    "get_studio3_jobs_root",
    "get_studio3_series_root",
    "is_studio3_cancelled",
    "list_series_episodes",
    "list_studio3_jobs",
    "load_analysis",
    "load_batch_queue",
    "load_performance_log",
    "load_script",
    "load_selection",
    "load_series_bible",
    "load_story",
    "load_studio3_job",
    "load_timeline",
    "save_analysis",
    "save_batch_queue",
    "save_performance_log",
    "save_script",
    "save_selection",
    "save_series_bible",
    "save_story",
    "save_studio3_job",
    "save_timeline",
    "series_slug_from_title",
    "update_studio3_job_status",
]

_JOB_LOCK = threading.RLock()
_CANCELLED_JOBS: set[str] = set()
_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")


class Studio3JobDirs:
    """Standard per-job folder tree matching Section 2 of the Studio 3 spec."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.job_json = root / "job.json"
        self.raw_dir = root / "raw"
        self.panels_dir = root / "panels"
        self.analysis_json = root / "analysis.json"
        self.story_json = root / "story.json"
        self.script_json = root / "script.json"
        self.selection_json = root / "selection.json"
        self.strip_json = root / "strip_manifest.json"
        self.audio_dir = root / "audio"
        self.timeline_json = root / "timeline.json"
        self.output_dir = root / "output"

    def ensure(self) -> Studio3JobDirs:
        for d in (self.root, self.raw_dir, self.panels_dir, self.audio_dir, self.output_dir):
            d.mkdir(parents=True, exist_ok=True)
        return self


def _validate_job_id(job_id: str) -> str:
    cleaned = (job_id or "").strip()
    if not _SAFE_ID_RE.match(cleaned):
        raise ValueError(f"Invalid Studio 3 job_id: {job_id!r}")
    return cleaned


def get_studio3_jobs_root(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    root = cfg.resolved_app_data_dir() / "studio3_jobs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_studio3_download_cache_dir(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    cache_dir = cfg.resolved_cache_dir() / "studio3_downloads"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def get_studio3_job_dirs(job_id: str, settings: Settings | None = None) -> Studio3JobDirs:
    safe_id = _validate_job_id(job_id)
    return Studio3JobDirs(get_studio3_jobs_root(settings) / safe_id)


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def save_studio3_job(job: Studio3Job, settings: Settings | None = None) -> Studio3Job:
    """Persist ``job`` atomically to ``job.json``."""
    with _JOB_LOCK:
        dirs = get_studio3_job_dirs(job.job_id, settings).ensure()
        job.updated_at = utcnow_iso()
        payload = json.dumps(job.model_dump(mode="json"), indent=2, ensure_ascii=False)
        _atomic_write_text(dirs.job_json, payload)
        return job


def load_studio3_job(job_id: str, settings: Settings | None = None) -> Studio3Job | None:
    """Load ``Studio3Job`` from disk or return ``None`` if absent."""
    with _JOB_LOCK:
        dirs = get_studio3_job_dirs(job_id, settings)
        if not dirs.job_json.is_file():
            return None
        raw = dirs.job_json.read_text(encoding="utf-8")
        return Studio3Job.model_validate_json(raw)


def list_studio3_jobs(settings: Settings | None = None) -> list[Studio3Job]:
    """List all Studio 3 jobs sorted newest-first by ``updated_at``."""
    root = get_studio3_jobs_root(settings)
    jobs: list[Studio3Job] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        job_file = entry / "job.json"
        if not job_file.is_file():
            continue
        try:
            jobs.append(Studio3Job.model_validate_json(job_file.read_text(encoding="utf-8")))
        except Exception:
            continue
    jobs.sort(key=lambda j: j.updated_at or j.created_at, reverse=True)
    return jobs


def create_studio3_job(job: Studio3Job | None = None, settings: Settings | None = None) -> Studio3Job:
    """Create and persist a new ``Studio3Job`` workspace."""
    if job is None:
        job_id = f"s3_{uuid.uuid4().hex[:12]}"
        job = Studio3Job(job_id=job_id, name="Untitled Chapter")
    else:
        _validate_job_id(job.job_id)
    get_studio3_job_dirs(job.job_id, settings).ensure()
    return save_studio3_job(job, settings)


def delete_studio3_job(job_id: str, settings: Settings | None = None) -> bool:
    """Delete an entire Studio 3 job workspace from disk."""
    with _JOB_LOCK:
        dirs = get_studio3_job_dirs(job_id, settings)
        if not dirs.root.exists():
            return False
        shutil.rmtree(dirs.root, ignore_errors=True)
        _CANCELLED_JOBS.discard(job_id)
        return True


def update_studio3_job_status(
    job_id: str,
    *,
    status: Studio3JobStatus | None = None,
    progress: float | None = None,
    stage_message: str | None = None,
    error: str | None = None,
    blocked_reason: str | None = None,
    clear_errors: bool = False,
    settings: Settings | None = None,
) -> Studio3Job | None:
    """Update status/progress fields atomically without clobbering concurrent panel edits."""
    with _JOB_LOCK:
        job = load_studio3_job(job_id, settings)
        if job is None:
            return None
        if status is not None:
            job.status = status
        if progress is not None:
            job.progress = max(0.0, min(1.0, float(progress)))
        if stage_message is not None:
            job.stage_message = stage_message
        if clear_errors:
            job.error = None
            job.blocked_reason = None
        if error is not None:
            job.error = error
        if blocked_reason is not None:
            job.blocked_reason = blocked_reason
        return save_studio3_job(job, settings)


def cancel_studio3_job(job_id: str) -> None:
    with _JOB_LOCK:
        _CANCELLED_JOBS.add(job_id)


def clear_studio3_cancellation(job_id: str) -> None:
    with _JOB_LOCK:
        _CANCELLED_JOBS.discard(job_id)


def is_studio3_cancelled(job_id: str) -> bool:
    with _JOB_LOCK:
        return job_id in _CANCELLED_JOBS


def get_studio3_series_root(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    root = cfg.resolved_app_data_dir() / "studio3_series"
    root.mkdir(parents=True, exist_ok=True)
    return root


def series_slug_from_title(title: str) -> str:
    base = re.sub(r"\s*·\s*Chapter.*$", "", (title or "").strip(), flags=re.IGNORECASE)
    base = re.sub(r"[-:\s]+Chapter\s*\d+.*$", "", base, flags=re.IGNORECASE)
    slug = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")
    return slug[:64] or "default-series"


def save_analysis(
    job_id: str,
    doc: AnalysisDocument,
    settings: Settings | None = None,
) -> AnalysisDocument:
    dirs = get_studio3_job_dirs(job_id, settings).ensure()
    _atomic_write_text(
        dirs.analysis_json,
        json.dumps(doc.model_dump(mode="json"), indent=2, ensure_ascii=False),
    )
    return doc


def load_analysis(job_id: str, settings: Settings | None = None) -> AnalysisDocument | None:
    dirs = get_studio3_job_dirs(job_id, settings)
    if not dirs.analysis_json.is_file():
        return None
    return AnalysisDocument.model_validate_json(dirs.analysis_json.read_text(encoding="utf-8"))


def save_story(
    job_id: str,
    story: StorySummary,
    settings: Settings | None = None,
) -> StorySummary:
    dirs = get_studio3_job_dirs(job_id, settings).ensure()
    story.updated_at = utcnow_iso()
    _atomic_write_text(
        dirs.story_json,
        json.dumps(story.model_dump(mode="json"), indent=2, ensure_ascii=False),
    )
    return story


def load_story(job_id: str, settings: Settings | None = None) -> StorySummary | None:
    dirs = get_studio3_job_dirs(job_id, settings)
    if not dirs.story_json.is_file():
        return None
    return StorySummary.model_validate_json(dirs.story_json.read_text(encoding="utf-8"))


def save_series_bible(
    bible: SeriesBible,
    settings: Settings | None = None,
) -> SeriesBible:
    root = get_studio3_series_root(settings)
    slug = re.sub(r"[^a-z0-9_-]", "-", bible.series_slug.lower()).strip("-") or "default-series"
    path = root / slug / "series_bible.json"
    bible.updated_at = utcnow_iso()
    _atomic_write_text(
        path,
        json.dumps(bible.model_dump(mode="json"), indent=2, ensure_ascii=False),
    )
    return bible


def load_series_bible(
    series_slug: str,
    settings: Settings | None = None,
) -> SeriesBible | None:
    root = get_studio3_series_root(settings)
    slug = re.sub(r"[^a-z0-9_-]", "-", (series_slug or "").lower()).strip("-")
    if not slug:
        return None
    path = root / slug / "series_bible.json"
    if not path.is_file():
        return None
    return SeriesBible.model_validate_json(path.read_text(encoding="utf-8"))


def save_script(
    job_id: str,
    script: NarrationScript,
    settings: Settings | None = None,
) -> NarrationScript:
    dirs = get_studio3_job_dirs(job_id, settings).ensure()
    script.updated_at = utcnow_iso()
    _atomic_write_text(
        dirs.script_json,
        json.dumps(script.model_dump(mode="json"), indent=2, ensure_ascii=False),
    )
    return script


def load_script(job_id: str, settings: Settings | None = None) -> NarrationScript | None:
    dirs = get_studio3_job_dirs(job_id, settings)
    if not dirs.script_json.is_file():
        return None
    return NarrationScript.model_validate_json(dirs.script_json.read_text(encoding="utf-8"))


def save_selection(
    job_id: str,
    selection: PanelSelectionDocument,
    settings: Settings | None = None,
) -> PanelSelectionDocument:
    dirs = get_studio3_job_dirs(job_id, settings).ensure()
    selection.updated_at = utcnow_iso()
    with _JOB_LOCK:
        _atomic_write_text(
            dirs.selection_json,
            json.dumps(selection.model_dump(mode="json"), indent=2, ensure_ascii=False),
        )
    return selection


def load_selection(job_id: str, settings: Settings | None = None) -> PanelSelectionDocument | None:
    dirs = get_studio3_job_dirs(job_id, settings)
    if not dirs.selection_json.is_file():
        return None
    with _JOB_LOCK:
        return PanelSelectionDocument.model_validate_json(dirs.selection_json.read_text(encoding="utf-8"))


def save_timeline(
    job_id: str,
    timeline: TimelineEdit,
    settings: Settings | None = None,
) -> TimelineEdit:
    dirs = get_studio3_job_dirs(job_id, settings).ensure()
    timeline.updated_at = utcnow_iso()
    _atomic_write_text(
        dirs.timeline_json,
        json.dumps(timeline.model_dump(mode="json"), indent=2, ensure_ascii=False),
    )
    return timeline


def load_timeline(job_id: str, settings: Settings | None = None) -> TimelineEdit | None:
    dirs = get_studio3_job_dirs(job_id, settings)
    if not dirs.timeline_json.is_file():
        return None
    return TimelineEdit.model_validate_json(dirs.timeline_json.read_text(encoding="utf-8"))


def duplicate_studio3_job(
    job_id: str,
    *,
    new_name: str | None = None,
    settings: Settings | None = None,
) -> Studio3Job | None:
    """Create an independent editable copy of a Studio 3 job & all panel/script artifacts."""
    src_job = load_studio3_job(job_id, settings)
    if src_job is None:
        return None
    src_dirs = get_studio3_job_dirs(job_id, settings)
    new_id = f"s3_{uuid.uuid4().hex[:12]}"
    dst_dirs = get_studio3_job_dirs(new_id, settings).ensure()

    for sub in ("raw", "panels", "audio"):
        sp = src_dirs.root / sub
        dp = dst_dirs.root / sub
        if sp.is_dir():
            shutil.copytree(sp, dp, dirs_exist_ok=True)
    for fn in ("analysis.json", "story.json", "script.json", "timeline.json"):
        sf = src_dirs.root / fn
        if sf.is_file():
            txt = sf.read_text(encoding="utf-8").replace(job_id, new_id)
            _atomic_write_text(dst_dirs.root / fn, txt)

    src_root_str = str(src_dirs.root)
    dst_root_str = str(dst_dirs.root)
    new_panels = []
    for p in src_job.panels:
        pc = p.model_copy(deep=True)
        for attr in ("raw_path", "panel_path", "cleaned_path"):
            val = getattr(pc, attr)
            if val and src_root_str in val:
                setattr(pc, attr, val.replace(src_root_str, dst_root_str))
        new_panels.append(pc)

    dup = src_job.model_copy(
        update={
            "job_id": new_id,
            "name": new_name or f"{src_job.name} (Copy)",
            "status": "done",
            "progress": 1.0,
            "stage_message": f"Duplicated from {src_job.name}",
            "has_render": False,
            "render_outputs": None,
            "panels": new_panels,
            "deleted_panels": [],
            "created_at": utcnow_iso(),
        }
    )
    return save_studio3_job(dup, settings)


def list_series_episodes(series_slug: str, settings: Settings | None = None) -> list[Studio3Job]:
    """Return all Studio 3 jobs sharing a normalized series slug, oldest-first for Part ordering."""
    target = re.sub(r"[^a-z0-9_-]", "-", (series_slug or "").lower()).strip("-")
    if not target:
        return []
    matches: list[Studio3Job] = []
    for j in list_studio3_jobs(settings):
        story = load_story(j.job_id, settings)
        slug = (story.series_slug if story else "") or series_slug_from_title(
            j.source_attribution.title or j.name
        )
        if slug == target:
            matches.append(j)
    matches.sort(key=lambda x: x.created_at)
    return matches


def _studio3_meta_root(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    root = cfg.resolved_app_data_dir() / "studio3_meta"
    root.mkdir(parents=True, exist_ok=True)
    return root


def load_batch_queue(settings: Settings | None = None) -> list[BatchQueueItem]:
    p = _studio3_meta_root(settings) / "batch_queue.json"
    if not p.is_file():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return [BatchQueueItem.model_validate(item) for item in (raw if isinstance(raw, list) else [])]
    except Exception:
        return []


def save_batch_queue(items: list[BatchQueueItem], settings: Settings | None = None) -> list[BatchQueueItem]:
    p = _studio3_meta_root(settings) / "batch_queue.json"
    _atomic_write_text(
        p,
        json.dumps([it.model_dump(mode="json") for it in items], indent=2, ensure_ascii=False),
    )
    return items


def load_performance_log(settings: Settings | None = None) -> list[PerformanceEntry]:
    p = _studio3_meta_root(settings) / "performance_log.json"
    if not p.is_file():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return [PerformanceEntry.model_validate(item) for item in (raw if isinstance(raw, list) else [])]
    except Exception:
        return []


def save_performance_log(items: list[PerformanceEntry], settings: Settings | None = None) -> list[PerformanceEntry]:
    p = _studio3_meta_root(settings) / "performance_log.json"
    _atomic_write_text(
        p,
        json.dumps([it.model_dump(mode="json") for it in items], indent=2, ensure_ascii=False),
    )
    return items
