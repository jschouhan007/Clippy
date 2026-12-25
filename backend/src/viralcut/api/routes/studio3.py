"""Studio 3: Manhwa Story Studio REST API endpoints (Phase 1+)."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse

from viralcut.api.deps import get_current_settings
from viralcut.api.routes.studio2 import get_studio2_engines
from viralcut.core.config import Settings
from viralcut.core.ffmpeg import FFmpegCancelledError, cancel_render_job_processes
from viralcut.core.hashing import short_hash
from viralcut.core.logging import get_logger
from viralcut.core.resources import low_priority_worker_context
from viralcut.fx.color_grading import COLOR_LOOKS
from viralcut.fx.music_gen import BUILTIN_MUSIC_TRACKS
from viralcut.studio3.analyzer import AnalyzeCancelledError, AnalyzeError, analyze_chapter_panels
from viralcut.studio3.audio_fx import ensure_studio3_sfx_library
from viralcut.studio3.extras import (
    enqueue_batch_urls,
    generate_cover_image,
    generate_post_pack,
    get_series_continuity,
    record_performance_entry,
    run_retention_check,
    suggest_chapter_parts,
    summarize_performance_log,
)
from viralcut.studio3.fetcher import (
    FetchBlockedError,
    FetchCancelledError,
    FetchError,
    fetch_chapter_url,
    ingest_manual_files,
    validate_chapter_url,
)
from viralcut.studio3.models_config import get_studio3_capabilities
from viralcut.studio3.panels import (
    PanelProcessCancelledError,
    PanelProcessError,
    auto_frame_panels,
    manual_crop_panel,
    manual_delete_panel,
    manual_merge_panels,
    manual_purge_trash,
    manual_restore_panel,
    manual_split_panel,
    process_and_slice_panels,
)
from viralcut.studio3.picker import (
    PickerCancelledError,
    PickerError,
    auto_cast_selection_voices,
    auto_pick_best_strip_panels,
    build_continuous_strip,
    swap_strip_panel,
    capture_free_slices,
    capture_strip_viewport,
    compute_selection_timeline_math,
    generate_selection_narration,
    get_or_init_selection,
    load_or_build_continuous_strip,
    preview_strip_crop_jpeg,
    render_selection_reel,
    run_background_ocr_all_panels,
    snap_strip_window,
    synthesize_selection_tts,
)
from viralcut.studio3.presets import list_preset_packs, save_user_preset_pack
from viralcut.studio3.renderer import (
    RenderCancelledError,
    RenderError,
    build_timeline_from_script,
    render_studio3_video,
)
from viralcut.studio3.schemas import (
    NarrationScript,
    PerformanceEntry,
    PickerNarrationRequest,
    PickerPanelPatchRequest,
    PickerRenderRequest,
    PickerBulkPatchRequest,
    PickerSelectionItemPatchRequest,
    PickerSelectionUpdateRequest,
    PickerTtsRequest,
    SourceAttribution,
    FreeSliceCaptureRequest,
    StripAutoPickRequest,
    StripCaptureRequest,
    StripCropPreviewRequest,
    StripSnapRequest,
    StripSwapPanelRequest,
    Studio3AutoFrameRequest,
    Studio3BatchAddRequest,
    Studio3CoverRequest,
    Studio3CreateJobRequest,
    Studio3FetchRequest,
    Studio3GenerateScriptRequest,
    Studio3Job,
    Studio3Language,
    Studio3ManualCropRequest,
    Studio3ManualMergeRequest,
    Studio3ManualSplitRequest,
    Studio3PanelsPatchRequest,
    Studio3PerfLogCreateRequest,
    Studio3PresetPack,
    Studio3RegenLineRequest,
    Studio3RenderRequest,
    Studio3StoryUpdateRequest,
    Studio3SynthesizeRequest,
    Studio3TimelineBuildRequest,
    Studio3VoicePreviewRequest,
    TimelineEdit,
)
from viralcut.studio3.scriptwriter import (
    ScriptError,
    generate_studio3_script,
    regenerate_studio3_line,
)
from viralcut.studio3.storage import (
    cancel_studio3_job,
    clear_studio3_cancellation,
    create_studio3_job,
    delete_studio3_job,
    duplicate_studio3_job,
    get_studio3_job_dirs,
    is_studio3_cancelled,
    list_studio3_jobs,
    load_analysis,
    load_batch_queue,
    load_script,
    load_selection,
    load_series_bible,
    load_story,
    load_studio3_job,
    load_timeline,
    save_analysis,
    save_script,
    save_selection,
    save_series_bible,
    save_story,
    save_studio3_job,
    save_timeline,
    series_slug_from_title,
    update_studio3_job_status,
)
from viralcut.studio3.voice import (
    Studio3VoiceCancelledError,
    Studio3VoiceError,
    list_voices_for_language,
    synthesize,
    synthesize_script_lines,
)

_logger = get_logger("api.studio3")

router = APIRouter(prefix="/studio3", tags=["studio3"])


def _start_ocr_thread(job_id: str, settings: Settings, *, force: bool = False, include_sfx: bool = False) -> None:
    def _ocr_bg() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                run_background_ocr_all_panels(job_id, force=force, include_sfx=include_sfx, settings=settings)
                build_continuous_strip(job_id, force=False, settings=settings)
        except Exception as exc:
            _logger.debug("Background Studio 3 OCR/strip ended for %s: %s", job_id, exc)

    threading.Thread(target=_ocr_bg, name=f"studio3-ocr-{job_id}", daemon=True).start()


def _start_fetch_thread(
    job_id: str,
    url: str,
    settings: Settings,
    *,
    scraper_profile: str = "auto",
) -> None:
    clear_studio3_cancellation(job_id)

    def _worker() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                fetch_chapter_url(
                    job_id,
                    url,
                    scraper_profile=scraper_profile,
                    settings=settings,
                )
                # Phase 2 plan requirement: run cached OCR on raw split panels, then build lossless continuous strip
                run_background_ocr_all_panels(job_id, settings=settings)
                build_continuous_strip(job_id, force=True, settings=settings)
        except (FetchBlockedError, FetchCancelledError, FetchError) as exc:
            _logger.info("Studio 3 fetch ended for %s: %s", job_id, exc)
        except Exception as exc:
            _logger.exception("Unexpected Studio 3 fetch failure for %s: %s", job_id, exc)

    t = threading.Thread(target=_worker, name=f"studio3-fetch-{job_id}", daemon=True)
    t.start()


@router.get("/config")
def get_studio3_config(
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return Studio 3 presets, model routing summary, dependency status & TTS voices."""
    return get_studio3_capabilities(settings)


@router.get("/jobs", response_model=list[Studio3Job])
def get_studio3_jobs(
    settings: Settings = Depends(get_current_settings),
) -> list[Studio3Job]:
    """List saved Studio 3 jobs newest-first."""
    return list_studio3_jobs(settings)


@router.post("/jobs", response_model=Studio3Job, status_code=status.HTTP_201_CREATED)
def create_job(
    body: Studio3CreateJobRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Create a Studio 3 job and optionally begin fetching a chapter URL."""
    clean_url: str | None = None
    if body.source_url and body.source_url.strip():
        try:
            clean_url = validate_chapter_url(body.source_url)
        except FetchError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    job_id = f"s3_{uuid.uuid4().hex[:12]}"
    default_name = ((body.name or "").strip() or "Untitled Chapter")[:140]
    eff_settings = body.settings.model_copy()
    eff_attr = body.source_attribution or SourceAttribution(
        title=default_name,
        link=clean_url or "",
    )

    if body.previous_job_id:
        prev_job = load_studio3_job(body.previous_job_id, settings)
        if prev_job is not None:
            prev_story = load_story(prev_job.job_id, settings)
            eff_settings.previous_job_id = prev_job.job_id
            eff_settings.voice_id = prev_job.settings.voice_id
            eff_settings.voice_engine = prev_job.settings.voice_engine
            eff_settings.voice_speed = prev_job.settings.voice_speed
            eff_settings.voice_pitch_semitones = prev_job.settings.voice_pitch_semitones
            eff_settings.preset_pack_id = prev_job.settings.preset_pack_id
            eff_settings.preset = prev_job.settings.preset
            eff_settings.language = prev_job.settings.language
            if prev_story and (prev_story.cliffhanger or prev_story.summary):
                eff_settings.series_continuity_hook = (
                    f"Previously: {(prev_story.cliffhanger or prev_story.summary)[:160]}"
                )
            if not body.name and prev_job.source_attribution.title:
                default_name = f"{prev_job.source_attribution.title} (Next Part)"[:140]
            if not eff_attr.title and prev_job.source_attribution.title:
                eff_attr.title = prev_job.source_attribution.title
            if not eff_attr.creator and prev_job.source_attribution.creator:
                eff_attr.creator = prev_job.source_attribution.creator

    job = Studio3Job(
        job_id=job_id,
        name=default_name,
        source_url=clean_url,
        source_attribution=eff_attr,
        settings=eff_settings,
        status="fetching" if (clean_url and body.start_fetch) else "queued",
        progress=0.04 if (clean_url and body.start_fetch) else 0.0,
        stage_message=(
            "Starting chapter fetch..."
            if (clean_url and body.start_fetch)
            else "Ready — paste a chapter link or drop images / ZIP / PDF."
        ),
    )
    created = create_studio3_job(job, settings)
    if clean_url and body.start_fetch:
        _start_fetch_thread(
            created.job_id,
            clean_url,
            settings,
            scraper_profile=eff_settings.scraper_profile,
        )
    return created


@router.get("/jobs/{job_id}", response_model=Studio3Job)
def get_job(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Return full Studio 3 job manifest and panels."""
    try:
        job = load_studio3_job(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    return job


@router.post("/jobs/{job_id}/fetch", response_model=Studio3Job)
def fetch_into_job(
    job_id: str,
    body: Studio3FetchRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Fetch (or retry with another URL) into an existing Studio 3 job."""
    try:
        job = load_studio3_job(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    try:
        clean_url = validate_chapter_url(body.source_url)
    except FetchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    job.source_url = clean_url
    job.source_attribution.link = clean_url
    if body.scraper_profile is not None:
        job.settings.scraper_profile = body.scraper_profile
    job.status = "fetching"
    job.progress = 0.04
    job.stage_message = "Starting chapter fetch..."
    job.error = None
    job.blocked_reason = None
    save_studio3_job(job, settings)
    _start_fetch_thread(
        job.job_id,
        clean_url,
        settings,
        scraper_profile=job.settings.scraper_profile,
    )
    return job


@router.post("/jobs/{job_id}/upload", response_model=Studio3Job)
async def upload_manual_chapter(
    job_id: str,
    files: list[UploadFile] = File(...),
    replace: bool = Form(True),
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Manual fallback: upload images, folders, ZIP archives, or PDF chapters."""
    try:
        job = load_studio3_job(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    payloads: list[tuple[str, bytes]] = []
    for f in files:
        raw_bytes = await f.read()
        if raw_bytes:
            payloads.append((f.filename or "panel.jpg", raw_bytes))

    if not payloads:
        raise HTTPException(status_code=400, detail="No non-empty files uploaded.")

    try:
        res_job = ingest_manual_files(
            job_id,
            payloads,
            replace_existing=bool(replace),
            settings=settings,
        )
        _start_ocr_thread(job_id, settings, force=False)
        return res_job
    except FetchError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/jobs/{job_id}/panels", response_model=Studio3Job)
def patch_panels(
    job_id: str,
    body: Studio3PanelsPatchRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Reorder panels, toggle keep/exclude/hero, and save attribution or settings."""
    try:
        job = load_studio3_job(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    by_id = {p.id: p for p in job.panels}
    for upd in body.updates:
        p = by_id.get(upd.id)
        if p is None:
            continue
        if upd.kept is not None:
            p.kept = upd.kept
        if upd.is_hero is not None:
            p.is_hero = upd.is_hero

    if body.ordered_ids:
        seen: set[str] = set()
        reordered = []
        for pid in body.ordered_ids:
            if pid in by_id and pid not in seen:
                reordered.append(by_id[pid])
                seen.add(pid)
        for p in job.panels:
            if p.id not in seen:
                reordered.append(p)
        for idx, p in enumerate(reordered):
            p.order = idx
        job.panels = reordered

    if body.source_attribution is not None:
        job.source_attribution = body.source_attribution
    if body.settings is not None:
        job.settings = body.settings

    return save_studio3_job(job, settings)


@router.post("/jobs/{job_id}/cancel", response_model=Studio3Job)
def cancel_job(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Cancel an active Studio 3 fetch or processing job."""
    try:
        job = load_studio3_job(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    cancel_studio3_job(job_id)
    cancel_render_job_processes(job_id)
    updated = update_studio3_job_status(
        job_id,
        status="cancelled",
        stage_message="Cancelled by user.",
        settings=settings,
    )
    return updated or job


@router.delete("/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_job(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> None:
    """Delete a Studio 3 job and all cached panel files."""
    try:
        deleted = delete_studio3_job(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")


@router.get("/jobs/{job_id}/panels/{panel_id}/image")
def get_panel_image(
    job_id: str,
    panel_id: str,
    variant: str = "original",
    w: int = 0,
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve a single panel image (or cached resized thumbnail when ``w`` > 0) safely."""
    try:
        job = load_studio3_job(job_id, settings)
        dirs = get_studio3_job_dirs(job_id, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    panel = next((p for p in job.panels if p.id == panel_id), None)
    if panel is None:
        panel = next((t.panel for t in job.deleted_panels if t.panel.id == panel_id), None)
    if panel is None:
        raise HTTPException(status_code=404, detail="Panel not found.")

    use_cleaned = variant == "cleaned" and bool(panel.cleaned_path)
    chosen = panel.cleaned_path if use_cleaned else panel.panel_path
    img_path = Path(chosen).resolve()
    panels_root = dirs.panels_dir.resolve()
    if panels_root not in img_path.parents or not img_path.is_file():
        raise HTTPException(status_code=404, detail="Panel image file missing.")

    serve_path = img_path
    if w > 0 and w < max(1, panel.width):
        target_w = max(120, min(1200, int(w)))
        thumbs_dir = panels_root / ".thumbs"
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        tag = f"{img_path.stem}_{'clean' if use_cleaned else 'orig'}_w{target_w}.jpg"
        thumb_path = thumbs_dir / tag
        if not thumb_path.is_file() or thumb_path.stat().st_mtime < img_path.stat().st_mtime:
            try:
                from PIL import Image

                with Image.open(img_path) as im:
                    iw, ih = im.size
                    if iw > target_w:
                        new_h = max(1, int(round(ih * (target_w / float(iw)))))
                        resized = im.convert("RGB").resize((target_w, new_h), Image.Resampling.BILINEAR)
                        resized.save(thumb_path, format="JPEG", quality=78)
                        serve_path = thumb_path
            except Exception:
                serve_path = img_path
        else:
            serve_path = thumb_path

    return FileResponse(
        path=str(serve_path),
        media_type="image/jpeg",
        filename=panel.filename,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.post("/jobs/{job_id}/process-panels", response_model=Studio3Job)
def start_process_panels(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Stitch long strips & slice clean panels at gutters, filtering blanks/half-cuts."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    if not job.panels:
        raise HTTPException(status_code=400, detail="Load chapter panels first before slicing.")

    clear_studio3_cancellation(job_id)
    updated = update_studio3_job_status(
        job_id,
        status="processing",
        progress=0.04,
        stage_message="Starting strip stitch & gutter slicer...",
        clear_errors=True,
        settings=settings,
    )

    def _worker() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                process_and_slice_panels(job_id, settings=settings)
        except (PanelProcessCancelledError, PanelProcessError) as exc:
            update_studio3_job_status(
                job_id,
                status="cancelled" if isinstance(exc, PanelProcessCancelledError) else "failed",
                stage_message="Panel slicing stopped",
                error=str(exc),
                settings=settings,
            )
        except Exception as exc:
            _logger.exception("Studio 3 slice error %s: %s", job_id, exc)
            update_studio3_job_status(
                job_id,
                status="failed",
                stage_message="Panel slicing failed",
                error=str(exc),
                settings=settings,
            )

    threading.Thread(target=_worker, name=f"studio3-slice-{job_id}", daemon=True).start()
    return updated or job


@router.post("/jobs/{job_id}/panels/{panel_id}/crop", response_model=Studio3Job)
def crop_panel_endpoint(
    job_id: str,
    panel_id: str,
    body: Studio3ManualCropRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Manually crop a panel."""
    try:
        return manual_crop_panel(
            job_id,
            panel_id,
            x=body.x,
            y=body.y,
            width=body.width,
            height=body.height,
            settings=settings,
        )
    except PanelProcessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/panels/{panel_id}/split", response_model=Studio3Job)
def split_panel_endpoint(
    job_id: str,
    panel_id: str,
    body: Studio3ManualSplitRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Manually split a panel horizontally at ``split_ratio``."""
    try:
        return manual_split_panel(job_id, panel_id, split_ratio=body.split_ratio, settings=settings)
    except PanelProcessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/panels/merge", response_model=Studio3Job)
def merge_panels_endpoint(
    job_id: str,
    body: Studio3ManualMergeRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Manually merge 2 or more panels vertically."""
    try:
        return manual_merge_panels(job_id, body.panel_ids, settings=settings)
    except PanelProcessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/panels/auto-frame", response_model=Studio3Job)
def auto_frame_panels_endpoint(
    job_id: str,
    body: Studio3AutoFrameRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Auto-crop (and stack tiny strips) into full-bleed 9:16 / 1:1 / 16:9 panels with zero black sides."""
    try:
        return auto_frame_panels(
            job_id,
            aspect_ratio=body.aspect_ratio,
            stack_short_panels=body.stack_short_panels,
            settings=settings,
        )
    except PanelProcessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}/panels/{panel_id}", response_model=Studio3Job)
def delete_panel_endpoint(
    job_id: str,
    panel_id: str,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Move a panel to the Studio 3 Trash Bin (recoverable to original index)."""
    try:
        return manual_delete_panel(job_id, panel_id, settings=settings)
    except PanelProcessError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/panels/{panel_id}/restore", response_model=Studio3Job)
def restore_panel_endpoint(
    job_id: str,
    panel_id: str,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Restore a deleted panel from the Trash Bin back to its exact original index."""
    try:
        return manual_restore_panel(job_id, panel_id, settings=settings)
    except PanelProcessError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}/trash", response_model=Studio3Job)
def purge_trash_endpoint(
    job_id: str,
    panel_id: str | None = None,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Permanently purge one trashed panel or empty the entire Trash Bin."""
    try:
        return manual_purge_trash(job_id, panel_id=panel_id, settings=settings)
    except PanelProcessError as exc:
        raise HTTPException(status_code=404 if "not found" in str(exc).lower() else 400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/analyze", response_model=Studio3Job)
def start_analyze_chapter(
    job_id: str,
    force_reslice: bool = False,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Run Phase 2: strip slice (if needed) + RapidOCR + Nemotron Vision curation + story.json."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    if not job.panels:
        raise HTTPException(status_code=400, detail="Load chapter panels first before analyzing.")

    clear_studio3_cancellation(job_id)
    updated = update_studio3_job_status(
        job_id,
        status="analyzing",
        progress=0.04,
        stage_message="Starting RapidOCR + Nemotron visual curation...",
        clear_errors=True,
        settings=settings,
    )

    def _worker() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                analyze_chapter_panels(job_id, settings=settings, force_reslice=force_reslice)
        except (AnalyzeCancelledError, PanelProcessCancelledError) as exc:
            update_studio3_job_status(
                job_id,
                status="cancelled",
                stage_message="Analysis cancelled by user.",
                error=str(exc),
                settings=settings,
            )
        except (AnalyzeError, PanelProcessError) as exc:
            update_studio3_job_status(
                job_id,
                status="failed",
                stage_message="Analysis failed",
                error=str(exc),
                settings=settings,
            )
        except Exception as exc:
            _logger.exception("Studio 3 analyze error %s: %s", job_id, exc)
            update_studio3_job_status(
                job_id,
                status="failed",
                stage_message="Analysis failed",
                error=str(exc),
                settings=settings,
            )

    threading.Thread(target=_worker, name=f"studio3-analyze-{job_id}", daemon=True).start()
    return updated or job


@router.get("/jobs/{job_id}/story")
def get_job_story(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return Phase 2 analysis.json, story.json, and matching series_bible.json."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    analysis = load_analysis(job_id, settings)
    story = load_story(job_id, settings)
    slug = (story.series_slug if story else "") or series_slug_from_title(
        job.source_attribution.title or job.name
    )
    bible = load_series_bible(slug, settings)
    return {
        "analysis": analysis.model_dump(mode="json") if analysis else None,
        "story": story.model_dump(mode="json") if story else None,
        "series_bible": bible.model_dump(mode="json") if bible else None,
    }


@router.put("/jobs/{job_id}/story")
def update_job_story(
    job_id: str,
    body: Studio3StoryUpdateRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Save user edits to per-panel OCR/dialogue analysis and chapter story summary."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    if body.analysis is not None:
        save_analysis(job_id, body.analysis, settings)
        job.has_analysis = True
        by_id = {p.id: p for p in job.panels}
        for pa in body.analysis.panels:
            if pa.panel_id in by_id:
                by_id[pa.panel_id].confidence = pa.confidence
                by_id[pa.panel_id].panel_category = pa.panel_category
        save_studio3_job(job, settings)

    if body.story is not None:
        save_story(job_id, body.story, settings)
        job.has_story = True
        save_studio3_job(job, settings)
        slug = body.story.series_slug or series_slug_from_title(body.story.title or job.name)
        existing_bible = load_series_bible(slug, settings)
        if existing_bible is not None:
            existing_bible.characters = body.story.characters or existing_bible.characters
            save_series_bible(existing_bible, settings)

    return get_job_story(job_id, settings)


# ---------------------------------------------------------------------------
# Phase 3: Script Writer, Voice Preview, TTS Synthesis & Audio Streaming
# ---------------------------------------------------------------------------


def _start_voice_thread(
    job_id: str,
    body: Studio3SynthesizeRequest,
    settings: Settings,
) -> None:
    clear_studio3_cancellation(job_id)

    def _worker() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                synthesize_script_lines(
                    job_id,
                    line_ids=body.line_ids,
                    voice_id=body.voice_id,
                    voice_engine=body.voice_engine,
                    voice_speed=body.voice_speed,
                    voice_pitch_semitones=body.voice_pitch_semitones,
                    voice_mode=body.voice_mode,
                    character_voices=body.character_voices,
                    pronunciation_dict=body.pronunciation_dict,
                    skip_word_align=body.skip_word_align,
                    settings=settings,
                )
        except (Studio3VoiceCancelledError, Studio3VoiceError) as exc:
            _logger.info("Studio 3 voice synthesis ended for %s: %s", job_id, exc)
        except Exception as exc:
            _logger.exception("Unexpected Studio 3 voice failure for %s: %s", job_id, exc)
            update_studio3_job_status(
                job_id,
                status="failed",
                stage_message="Voice synthesis failed",
                error=str(exc),
                settings=settings,
            )

    t = threading.Thread(target=_worker, name=f"studio3-voice-{job_id}", daemon=True)
    t.start()


@router.get("/voices")
def get_studio3_voices(
    language: Studio3Language = "en",
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """List language-filtered Studio 3 voices alongside Studio 2/3 TTS engine chain."""
    return {
        "language": language,
        "voices": list_voices_for_language(language),
        "engines": get_studio2_engines(settings),
    }


@router.post("/voices/{voice_id}/preview")
def preview_studio3_voice(
    voice_id: str,
    body: Studio3VoicePreviewRequest,
    settings: Settings = Depends(get_current_settings),
) -> Response:
    """Synthesize a quick speech preview WAV at the requested speed, pitch, emotion & engine."""
    default_samples = {
        "en": "He stood motionless while everyone laughed, hiding a terrifying power.",
        "hi": "वह चुपचाप खड़ा रहा, जबकि उसकी असली ताकत अभी सामने आनी बाकी थी।",
        "hinglish": "Woh bilkul shaant khada raha, par uske andar ek alag hi power chhupi thi.",
    }
    sample_text = (body.text or "").strip() or default_samples.get(body.language, default_samples["en"])
    cache_dir = settings.resolved_cache_dir() / "studio3_voice_previews"
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = short_hash(
        f"{voice_id}:{body.tts_provider}:{body.language}:{body.speed:.2f}:"
        f"{body.pitch_semitones:.2f}:{body.emotion}:{sample_text}"
    )
    out_wav = cache_dir / f"preview_{key}.wav"
    try:
        res = synthesize(
            sample_text,
            voice=voice_id,
            speed=body.speed,
            emotion=body.emotion,
            pitch_semitones=body.pitch_semitones,
            language=body.language,
            preferred_provider=body.tts_provider,
            out_wav=out_wav,
            settings=settings,
        )
    except Studio3VoiceError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return Response(
        content=res.wav_path.read_bytes(),
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store",
            "X-Voice-Provider": res.provider_id,
            "X-Voice-Model": res.model_id,
        },
    )


@router.get("/jobs/{job_id}/script")
def get_job_script(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return the saved Studio 3 narration script (if generated yet)."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    return {"script": load_script(job_id, settings)}


@router.put("/jobs/{job_id}/script")
def update_job_script(
    job_id: str,
    body: NarrationScript,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Persist manual edits to hooks, lines, panel links, voice settings, and pronunciation dict."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    script = body.model_copy(update={"job_id": job_id})
    for idx, line in enumerate(script.lines):
        line.order = idx
    save_script(job_id, script, settings)

    job.has_script = True
    job.settings.preset = script.preset
    job.settings.language = script.language
    job.settings.target_duration_sec = script.target_duration_sec
    job.settings.custom_instruction = script.custom_instruction
    job.settings.loop_ending = script.loop_ending
    job.settings.voice_id = script.voice_id
    job.settings.voice_engine = script.voice_engine
    job.settings.voice_speed = script.voice_speed
    job.settings.voice_pitch_semitones = script.voice_pitch_semitones
    job.settings.voice_mode = script.voice_mode
    save_studio3_job(job, settings)

    story = load_story(job_id, settings)
    slug = (story.series_slug if story else "") or series_slug_from_title(
        (story.title if story else "") or job.name
    )
    bible = load_series_bible(slug, settings)
    if bible is not None:
        bible.pronunciation_dict = dict(script.pronunciation_dict or {})
        save_series_bible(bible, settings)

    return {"script": script}


@router.post("/jobs/{job_id}/script/generate")
def generate_job_script_route(
    job_id: str,
    body: Studio3GenerateScriptRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate a preset-driven commentary script + 3-5 hooks grounded in story & panels."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    if not job.panels:
        raise HTTPException(status_code=400, detail="Add or fetch panels before generating a script.")

    try:
        script = generate_studio3_script(
            job_id,
            preset=body.preset,
            target_duration_sec=body.target_duration_sec,
            language=body.language,
            custom_instruction=body.custom_instruction,
            loop_ending=body.loop_ending,
            part_index=body.part_index,
            total_parts=body.total_parts,
            settings=settings,
        )
    except ScriptError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    refreshed = load_studio3_job(job_id, settings)
    return {"script": script, "job": refreshed}


@router.post("/jobs/{job_id}/script/lines/{line_id}/regenerate")
def regenerate_script_line_route(
    job_id: str,
    line_id: str,
    body: Studio3RegenLineRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Regenerate a single script beat without changing any other lines."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    try:
        script = regenerate_studio3_line(
            job_id,
            line_id,
            instruction=body.instruction,
            settings=settings,
        )
    except ScriptError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"script": script}


@router.post("/jobs/{job_id}/voice/synthesize")
def synthesize_job_voice_route(
    job_id: str,
    body: Studio3SynthesizeRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Synthesize TTS audio + word timings for one line (sync) or the full script (background)."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    if load_script(job_id, settings) is None:
        raise HTTPException(status_code=400, detail="Generate or save a script first.")

    if body.line_ids:
        clear_studio3_cancellation(job_id)
        try:
            script = synthesize_script_lines(
                job_id,
                line_ids=body.line_ids,
                voice_id=body.voice_id,
                voice_engine=body.voice_engine,
                voice_speed=body.voice_speed,
                voice_pitch_semitones=body.voice_pitch_semitones,
                voice_mode=body.voice_mode,
                character_voices=body.character_voices,
                pronunciation_dict=body.pronunciation_dict,
                skip_word_align=body.skip_word_align,
                settings=settings,
            )
        except Studio3VoiceError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {"status": "ready", "script": script, "job": load_studio3_job(job_id, settings)}

    if job.status in {"fetching", "processing", "analyzing", "voicing", "rendering"}:
        raise HTTPException(
            status_code=409,
            detail=f"Job is currently '{job.status}'. Wait or cancel before starting voice synthesis.",
        )

    updated = update_studio3_job_status(
        job_id,
        status="voicing",
        progress=0.05,
        stage_message="Queued voice synthesis...",
        error=None,
        settings=settings,
    )
    _start_voice_thread(job_id, body, settings)
    return {"status": "voicing", "job": updated or job, "script": None}


@router.get("/jobs/{job_id}/audio/{filename}")
def get_studio3_audio_file(
    job_id: str,
    filename: str,
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve a generated per-line or combined preview WAV inside this job's audio_dir."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")

    dirs = get_studio3_job_dirs(job_id, settings)
    safe_name = Path(filename).name
    target = (dirs.audio_dir / safe_name).resolve()
    if target.parent != dirs.audio_dir.resolve() or not target.exists():
        raise HTTPException(status_code=404, detail="Audio file not found.")

    return FileResponse(
        path=str(target),
        media_type="audio/wav",
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------------------
# Phases 4, 6 & 7: Preset Packs, Timeline, VFX/Music, Render, Cover, Batch & Perf
# ---------------------------------------------------------------------------


@router.get("/preset-packs")
def get_studio3_preset_packs(
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return built-in + custom JSON preset packs, bundled music beds, SFX list & color looks."""
    ensure_studio3_sfx_library(settings)
    return {
        "packs": [p.model_dump(mode="json") for p in list_preset_packs(settings)],
        "music_tracks": [m.as_dict() for m in BUILTIN_MUSIC_TRACKS.values()],
        "color_looks": sorted(COLOR_LOOKS.keys()),
        "sfx_names": ["whoosh", "boom", "slash", "heartbeat", "riser", "pop"],
    }


@router.post("/preset-packs")
def create_custom_preset_pack(
    body: Studio3PresetPack,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Save a user-customized Studio 3 preset pack JSON file."""
    saved = save_user_preset_pack(body, settings)
    return {"pack": saved.model_dump(mode="json")}


@router.get("/jobs/{job_id}/timeline")
def get_job_timeline(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return saved timeline.json along with live advisory retention warnings."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    tl = load_timeline(job_id, settings)
    warnings = run_retention_check(job_id, timeline=tl, settings=settings)
    return {
        "timeline": tl.model_dump(mode="json") if tl else None,
        "retention_warnings": [w.model_dump(mode="json") for w in warnings],
    }


@router.put("/jobs/{job_id}/timeline")
def update_job_timeline(
    job_id: str,
    body: TimelineEdit,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Save edits to panel clips, motion, transitions, captions, VFX, music & SFX cues."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    tl = body.model_copy(update={"job_id": job_id})
    saved = save_timeline(job_id, tl, settings)
    job.has_timeline = True
    job.settings.preset_pack_id = saved.preset_pack_id
    job.settings.aspect_ratio = saved.aspect_ratio
    save_studio3_job(job, settings)
    warnings = run_retention_check(job_id, timeline=saved, settings=settings)
    return {
        "timeline": saved.model_dump(mode="json"),
        "retention_warnings": [w.model_dump(mode="json") for w in warnings],
    }


@router.post("/jobs/{job_id}/timeline/build")
def build_job_timeline_route(
    job_id: str,
    body: Studio3TimelineBuildRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Compile a fresh voice-timed timeline.json using the chosen preset pack & options."""
    try:
        tl = build_timeline_from_script(
            job_id,
            preset_pack_id=body.preset_pack_id,
            aspect_ratio=body.aspect_ratio,
            fps=body.fps,
            color_look=body.color_look,
            music_track=body.music_track,
            sfx_enabled=body.sfx_enabled,
            beat_sync=body.beat_sync,
            parallax_25d=body.parallax_25d,
            end_card_text=body.end_card_text,
            caption_config=body.caption_config,
            settings=settings,
        )
        
    except RenderError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    warnings = run_retention_check(job_id, timeline=tl, settings=settings)
    return {
        "timeline": tl.model_dump(mode="json"),
        "retention_warnings": [w.model_dump(mode="json") for w in warnings],
        "job": load_studio3_job(job_id, settings),
    }


@router.post("/jobs/{job_id}/music/upload")
async def upload_custom_music_route(
    job_id: str,
    file: UploadFile = File(...),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Upload user-supplied MP3/WAV background music and link it into timeline.json."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    ext = Path(file.filename or "bgm.mp3").suffix.lower()
    if ext not in {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}:
        raise HTTPException(status_code=400, detail="Unsupported audio format.")
    dirs = get_studio3_job_dirs(job_id, settings).ensure()
    dst = dirs.audio_dir / f"custom_bgm{ext}"
    dst.write_bytes(await file.read())
    tl = load_timeline(job_id, settings)
    if tl is not None:
        tl.music.track_id = "custom"
        tl.music.custom_path = str(dst)
        tl.music.license_source = "User-Supplied Audio"
        save_timeline(job_id, tl, settings)
    return {"path": str(dst), "license_source": "User-Supplied Audio"}


def _start_render_thread(job_id: str, body: Studio3RenderRequest, settings: Settings) -> None:
    clear_studio3_cancellation(job_id)

    def _worker() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                render_studio3_video(
                    job_id,
                    preview_mode=body.preview_mode,
                    preset_pack_id=body.preset_pack_id,
                    aspect_ratio=body.aspect_ratio,
                    fps=body.fps,
                    color_look=body.color_look,
                    parallax_25d=body.parallax_25d,
                    end_card_text=body.end_card_text,
                    hook_variant_indices=body.hook_variant_indices,
                    generate_cover=body.generate_cover,
                    generate_post=body.generate_post_pack,
                    burn_captions=body.burn_captions,
                    settings=settings,
                )
        except (RenderCancelledError, RenderError) as exc:
            _logger.info("Studio 3 render ended for %s: %s", job_id, exc)
        except Exception as exc:
            _logger.exception("Unexpected Studio 3 render error for %s: %s", job_id, exc)
            update_studio3_job_status(
                job_id,
                status="failed",
                stage_message="Render failed",
                error=str(exc),
                settings=settings,
            )

    threading.Thread(target=_worker, name=f"studio3-render-{job_id}", daemon=True).start()


@router.post("/jobs/{job_id}/render", response_model=Studio3Job)
def start_render_studio3_route(
    job_id: str,
    body: Studio3RenderRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    """Start fast low-res preview or full 1080p MP4 export via AMD GPU/FFmpeg."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    if load_script(job_id, settings) is None:
        raise HTTPException(status_code=400, detail="Generate a script before rendering.")
    if not body.attribution_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Confirm source rights / attribution notice before exporting.",
        )
    if job.status in {"fetching", "processing", "analyzing", "voicing", "rendering"}:
        raise HTTPException(
            status_code=409,
            detail=f"Job is currently '{job.status}'. Wait or cancel first.",
        )

    updated = update_studio3_job_status(
        job_id,
        status="rendering",
        progress=0.03,
        stage_message="Starting Studio 3 render...",
        clear_errors=True,
        settings=settings,
    )
    _start_render_thread(job_id, body, settings)
    return updated or job


@router.get("/jobs/{job_id}/output/{filename}")
def get_studio3_output_file(
    job_id: str,
    filename: str,
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve rendered MP4, cover JPG, post.txt, or subtitle files from output/."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    dirs = get_studio3_job_dirs(job_id, settings)
    safe_name = Path(filename).name
    target = (dirs.output_dir / safe_name).resolve()
    if target.parent != dirs.output_dir.resolve() or not target.is_file():
        raise HTTPException(status_code=404, detail="Output file not found.")

    ext = target.suffix.lower()
    mime = (
        "video/mp4"
        if ext == ".mp4"
        else ("image/jpeg" if ext in {".jpg", ".jpeg"} else ("text/plain; charset=utf-8" if ext in {".txt", ".srt", ".ass"} else "application/octet-stream"))
    )
    return FileResponse(path=str(target), media_type=mime, filename=safe_name)


@router.post("/jobs/{job_id}/cover")
def generate_cover_route(
    job_id: str,
    body: Studio3CoverRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate/update the 1080x1920 cover thumbnail for this chapter."""
    try:
        p = generate_cover_image(
            job_id,
            panel_id=body.panel_id,
            title_text=body.title_text,
            subtitle_text=body.subtitle_text,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    job = load_studio3_job(job_id, settings)
    if job and job.render_outputs is not None:
        job.render_outputs["cover_path"] = str(p)
        save_studio3_job(job, settings)
    return {"cover_path": str(p), "filename": p.name}


@router.post("/jobs/{job_id}/post-pack")
def generate_post_pack_route(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate/refresh post titles, description, hashtags, pinned comment & post.txt."""
    try:
        pack, p = generate_post_pack(job_id, settings=settings)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    job = load_studio3_job(job_id, settings)
    if job and job.render_outputs is not None:
        job.render_outputs["post_pack"] = pack.model_dump(mode="json")
        job.render_outputs["post_txt_path"] = str(p)
        save_studio3_job(job, settings)
    return {"post_pack": pack.model_dump(mode="json"), "post_txt_path": str(p)}


@router.get("/jobs/{job_id}/retention")
def get_retention_check_route(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    warnings = run_retention_check(job_id, settings=settings)
    return {"warnings": [w.model_dump(mode="json") for w in warnings]}


@router.get("/jobs/{job_id}/series-continuity")
def get_series_continuity_route(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    return get_series_continuity(job_id, settings=settings)


@router.get("/jobs/{job_id}/chapter-splits")
def get_chapter_splits_route(
    job_id: str,
    max_parts: int = 4,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    return {"parts": suggest_chapter_parts(job_id, max_parts=max_parts, settings=settings)}


@router.post("/jobs/{job_id}/duplicate", response_model=Studio3Job)
def duplicate_job_route(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    dup = duplicate_studio3_job(job_id, settings=settings)
    if dup is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    return dup


@router.get("/batch")
def get_batch_queue_route(
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    return {"items": [it.model_dump(mode="json") for it in load_batch_queue(settings)]}


@router.post("/batch")
def enqueue_batch_route(
    body: Studio3BatchAddRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    items = enqueue_batch_urls(
        body.urls,
        preset=body.preset,
        preset_pack_id=body.preset_pack_id,
        language=body.language,
        target_duration_sec=body.target_duration_sec,
        auto_render=body.auto_render,
        settings=settings,
    )
    return {"items": [it.model_dump(mode="json") for it in items]}


@router.get("/performance")
def get_performance_log_route(
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    return summarize_performance_log(settings)


@router.post("/performance")
def add_performance_entry_route(
    body: Studio3PerfLogCreateRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    entry = PerformanceEntry(
        id=f"perf_{uuid.uuid4().hex[:8]}",
        job_id=body.job_id,
        title=body.title or body.job_id,
        preset=body.preset,
        preset_pack_id=body.preset_pack_id,
        hook_text=body.hook_text,
        views=body.views,
        avg_watch_sec=body.avg_watch_sec,
        retention_pct=body.retention_pct,
        likes=body.likes,
        notes=body.notes,
    )
    record_performance_entry(entry, settings)
    return summarize_performance_log(settings)


# ---------------------------------------------------------------------------
# Manual Panel Picker + Synced Narration Reel Endpoints
# ---------------------------------------------------------------------------


@router.get("/jobs/{job_id}/panels")
def list_job_panels_with_ocr(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return panels in reading order along with per-panel OCR text/status and saved selection."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    sel = get_or_init_selection(job_id, settings)
    raw_only = [p for p in job.panels if not p.is_strip_capture]
    done_ct = sum(1 for p in raw_only if p.ocr_status in {"done", "cached"})
    running_ct = sum(1 for p in raw_only if p.ocr_status == "running")
    slots, total_s = compute_selection_timeline_math(sel.items)
    return {
        "job_id": job_id,
        "panels": [p.model_dump(mode="json") for p in job.panels],
        "ocr_done": done_ct,
        "ocr_total": len(raw_only),
        "ocr_running": running_ct > 0,
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.post("/jobs/{job_id}/ocr/run")
def trigger_background_ocr_route(
    job_id: str,
    force: bool = False,
    include_sfx: bool = False,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Trigger background hash-cached OCR on all panels."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    if not job.panels:
        raise HTTPException(status_code=400, detail="Load chapter panels first.")
    _start_ocr_thread(job_id, settings, force=force, include_sfx=include_sfx)
    return {"started": True, "panel_count": len(job.panels)}


@router.patch("/jobs/{job_id}/panels/{panel_id}")
def patch_single_panel_ocr_or_ignore(
    job_id: str,
    panel_id: str,
    body: PickerPanelPatchRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Edit OCR text or toggle `ignored` on a single panel (for ad/credit exclusion)."""
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    target = next((p for p in job.panels if p.id == panel_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Panel {panel_id!r} not found.")
    if body.ocr_text is not None:
        target.ocr_text = body.ocr_text.strip()
        if target.ocr_status == "pending":
            target.ocr_status = "done"
    if body.ignored is not None:
        target.ignored = bool(body.ignored)
    save_studio3_job(job, settings)
    return {"panel": target.model_dump(mode="json")}


@router.get("/jobs/{job_id}/selection")
def get_selection_route(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return persistent selection.json along with exact slot timings."""
    try:
        sel = get_or_init_selection(job_id, settings)
    except PickerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    slots, total_s = compute_selection_timeline_math(sel.items)
    return {
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.put("/jobs/{job_id}/selection")
def put_selection_route(
    job_id: str,
    body: PickerSelectionUpdateRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Autosave ordered panel selection and reel settings."""
    try:
        sel = get_or_init_selection(job_id, settings)
    except PickerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    job = load_studio3_job(job_id, settings)
    valid_pids = {p.id for p in (job.panels if job else [])}

    voice_params = ("language", "voice_id", "voice_engine", "voice_speed", "voice_pitch_semitones", "pronunciation_dict")
    voice_dirty = False
    for fld in (
        "tone",
        "language",
        "words_per_panel",
        "allow_spoilers",
        "include_sfx_ocr",
        "character_names",
        "custom_instruction",
        "voice_id",
        "enable_voice",
        "voice_engine",
        "voice_speed",
        "voice_pitch_semitones",
        "pronunciation_dict",
        "outro_text",
        "burn_captions",
        "caption_style",
        "caption_font_name",
        "caption_font_size",
        "caption_position",
        "music_track",
        "color_look",
        "enable_sfx",
        "speed_lines",
        "hook_text",
        "watermark_text",
        "progress_bar",
        "auto_scroll_next",
    ):
        val = getattr(body, fld)
        if val is not None:
            if fld in voice_params and getattr(sel, fld) != val:
                voice_dirty = True
            setattr(sel, fld, val)

    if body.items is not None:
        cleaned_items = []
        for idx, it in enumerate(body.items):
            if valid_pids and it.panel_id not in valid_pids:
                continue
            it.order = idx
            cleaned_items.append(it)
        sel.items = cleaned_items

    if voice_dirty:
        for it in sel.items:
            it.audio_path = None
            it.audio_duration_s = 0.0
            it.word_timings = []

    saved = save_selection(job_id, sel, settings)
    eff_voice_on = bool(getattr(saved, "enable_voice", True)) and str(saved.voice_id or "").strip().lower() != "none"
    slots, total_s = compute_selection_timeline_math(saved.items, enable_voice=eff_voice_on)
    return {
        "selection": saved.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.patch("/jobs/{job_id}/selection/bulk-patch")
def bulk_patch_selection_items_route(
    job_id: str,
    body: PickerBulkPatchRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Apply fit mode, motion effect, transition, duration, voice, or emotion to multiple selected panels at once."""
    try:
        sel = get_or_init_selection(job_id, settings)
    except PickerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    target_set = set(body.panel_ids)
    updated_count = 0
    for item in sel.items:
        if item.panel_id not in target_set:
            continue
        updated_count += 1
        if body.fit_mode is not None:
            item.fit_mode = body.fit_mode
        if body.effect is not None:
            item.effect = body.effect
        if body.transition_in is not None:
            item.transition_in = body.transition_in
        if body.min_duration_s is not None:
            item.min_duration_s = float(body.min_duration_s)
        if body.is_silent is not None:
            item.is_silent = bool(body.is_silent)
            if item.is_silent:
                item.narration_text = ""
                item.audio_path = None
                item.audio_duration_s = 0.0
                item.word_timings = []
        if body.voice_override is not None:
            clean_vo = body.voice_override.strip() or None
            if clean_vo != item.voice_override:
                item.audio_path = None
                item.audio_duration_s = 0.0
                item.word_timings = []
            item.voice_override = clean_vo
        if body.emotion is not None:
            clean_em = body.emotion.strip() or "neutral"
            if clean_em != item.emotion:
                item.audio_path = None
                item.audio_duration_s = 0.0
                item.word_timings = []
            item.emotion = clean_em
        if body.voice_direction is not None:
            clean_vd = body.voice_direction.strip()
            if clean_vd != item.voice_direction:
                item.audio_path = None
                item.audio_duration_s = 0.0
                item.word_timings = []
            item.voice_direction = clean_vd

    if updated_count == 0:
        raise HTTPException(status_code=404, detail="None of the requested panel_ids are in the selection.")

    saved = save_selection(job_id, sel, settings)
    eff_voice_on = bool(getattr(saved, "enable_voice", True)) and str(saved.voice_id or "").strip().lower() != "none"
    slots, total_s = compute_selection_timeline_math(saved.items, enable_voice=eff_voice_on)
    return {
        "updated_count": updated_count,
        "selection": saved.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.patch("/jobs/{job_id}/selection/{panel_id}")
def patch_selection_item_route(
    job_id: str,
    panel_id: str,
    body: PickerSelectionItemPatchRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Update fit_mode, effect, transition, min_duration, silent flag, or narration on one selected panel."""
    try:
        sel = get_or_init_selection(job_id, settings)
    except PickerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    item = next((it for it in sel.items if it.panel_id == panel_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail=f"Selected panel {panel_id!r} not in selection.")

    if body.fit_mode is not None:
        item.fit_mode = body.fit_mode
    if body.effect is not None:
        item.effect = body.effect
    if body.transition_in is not None:
        item.transition_in = body.transition_in
    if body.min_duration_s is not None:
        item.min_duration_s = float(body.min_duration_s)
    if body.is_silent is not None:
        item.is_silent = bool(body.is_silent)
        if item.is_silent:
            item.narration_text = ""
            item.audio_path = None
            item.audio_duration_s = 0.0
            item.word_timings = []
    if body.narration_text is not None:
        if body.narration_text != item.narration_text:
            item.audio_path = None
            item.audio_duration_s = 0.0
            item.word_timings = []
        item.narration_text = body.narration_text.strip()
    if body.caption_text is not None:
        item.caption_text = body.caption_text.strip()
    if body.voice_override is not None:
        clean_vo = body.voice_override.strip() or None
        if clean_vo != item.voice_override:
            item.audio_path = None
            item.audio_duration_s = 0.0
            item.word_timings = []
        item.voice_override = clean_vo
    if body.emotion is not None:
        clean_em = body.emotion.strip() or "neutral"
        if clean_em != item.emotion:
            item.audio_path = None
            item.audio_duration_s = 0.0
            item.word_timings = []
        item.emotion = clean_em
    if body.speaker_name is not None:
        item.speaker_name = body.speaker_name.strip() or "Narrator"
    if body.speaker_role is not None:
        item.speaker_role = body.speaker_role.strip().lower() or "narrator"
    if body.voice_direction is not None:
        clean_vd = body.voice_direction.strip()
        if clean_vd != item.voice_direction:
            item.audio_path = None
            item.audio_duration_s = 0.0
            item.word_timings = []
        item.voice_direction = clean_vd

    saved = save_selection(job_id, sel, settings)
    eff_voice_on = bool(getattr(saved, "enable_voice", True)) and str(saved.voice_id or "").strip().lower() != "none"
    slots, total_s = compute_selection_timeline_math(saved.items, enable_voice=eff_voice_on)
    return {
        "selection": saved.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.post("/jobs/{job_id}/selection/narration")
def generate_selection_narration_route(
    job_id: str,
    body: PickerNarrationRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Generate full-chapter-context narration strictly for selected panels in selected order."""
    try:
        saved = generate_selection_narration(
            job_id,
            tone=body.tone,
            language=body.language,
            words_per_panel=body.words_per_panel,
            allow_spoilers=body.allow_spoilers,
            include_sfx_ocr=body.include_sfx_ocr,
            character_names=body.character_names,
            custom_instruction=body.custom_instruction,
            target_panel_id=body.target_panel_id,
            line_instruction=body.line_instruction,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    slots, total_s = compute_selection_timeline_math(saved.items)
    return {
        "selection": saved.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.post("/jobs/{job_id}/selection/tts")
def synthesize_selection_tts_route(
    job_id: str,
    body: PickerTtsRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Synthesize per-panel TTS WAV + exact durations & word timings for selected panels."""
    try:
        saved = synthesize_selection_tts(
            job_id,
            voice_id=body.voice_id,
            voice_engine=body.voice_engine,
            voice_speed=body.voice_speed,
            voice_pitch_semitones=body.voice_pitch_semitones,
            skip_word_align=body.skip_word_align,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    slots, total_s = compute_selection_timeline_math(saved.items)
    return {
        "selection": saved.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


def _launch_picker_render_job(job_id: str, body: PickerRenderRequest, settings: Settings) -> Studio3Job:
    job = load_studio3_job(job_id, settings)
    if job is None:
        raise HTTPException(status_code=404, detail="Studio 3 job not found.")
    sel = load_selection(job_id, settings)
    if sel is None or not sel.items:
        raise HTTPException(status_code=400, detail="Select at least one panel first.")

    clear_studio3_cancellation(job_id)
    updated = update_studio3_job_status(
        job_id,
        status="rendering",
        progress=0.05,
        stage_message=(
            "Rendering 540x960 Picker Preview..."
            if body.preview_mode
            else "Rendering 1080x1920 Synced Reel MP4..."
        ),
        clear_errors=True,
        settings=settings,
    )

    def _worker() -> None:
        try:
            with low_priority_worker_context(low_priority=True):
                render_selection_reel(
                    job_id,
                    preview_mode=body.preview_mode,
                    enable_voice=body.enable_voice,
                    burn_captions=body.burn_captions,
                    caption_style=body.caption_style,
                    caption_font_name=body.caption_font_name,
                    caption_font_size=body.caption_font_size,
                    caption_position=body.caption_position,
                    music_track=body.music_track,
                    color_look=body.color_look,
                    enable_sfx=body.enable_sfx,
                    speed_lines=body.speed_lines,
                    hook_text=body.hook_text,
                    watermark_text=body.watermark_text,
                    progress_bar=body.progress_bar,
                    settings=settings,
                )
        except (FFmpegCancelledError, PickerCancelledError) as exc:
            _logger.info("Picker render cancelled for %s: %s", job_id, exc)
            update_studio3_job_status(
                job_id,
                status="cancelled",
                stage_message="Picker render cancelled by user.",
                settings=settings,
            )
        except PickerError as exc:
            if is_studio3_cancelled(job_id) or "cancelled" in str(exc).lower():
                update_studio3_job_status(
                    job_id,
                    status="cancelled",
                    stage_message=str(exc),
                    settings=settings,
                )
            else:
                _logger.exception("Picker render failed for %s: %s", job_id, exc)
                update_studio3_job_status(
                    job_id,
                    status="failed",
                    stage_message="Picker render failed",
                    error=str(exc),
                    settings=settings,
                )
        except Exception as exc:
            _logger.exception("Picker render failed for %s: %s", job_id, exc)
            update_studio3_job_status(
                job_id,
                status="failed",
                stage_message="Picker render failed",
                error=str(exc),
                settings=settings,
            )

    threading.Thread(target=_worker, name=f"studio3-pickren-{job_id}", daemon=True).start()
    return updated or job


@router.post("/jobs/{job_id}/selection/preview", response_model=Studio3Job)
def preview_selection_route(
    job_id: str,
    body: PickerRenderRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    body_prev = body.model_copy(update={"preview_mode": True})
    return _launch_picker_render_job(job_id, body_prev, settings)


@router.post("/jobs/{job_id}/selection/render", response_model=Studio3Job)
def render_selection_route(
    job_id: str,
    body: PickerRenderRequest,
    settings: Settings = Depends(get_current_settings),
) -> Studio3Job:
    body_full = body.model_copy(update={"preview_mode": False})
    return _launch_picker_render_job(job_id, body_full, settings)


@router.get("/jobs/{job_id}/audio/{filename}")
def get_job_audio_file(
    job_id: str,
    filename: str,
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve per-panel synthesized WAV files for in-browser synced reel preview."""
    safe_name = Path(filename).name
    dirs = get_studio3_job_dirs(job_id, settings)
    target = dirs.audio_dir / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Audio file not found.")
    return FileResponse(str(target), media_type="audio/wav", filename=safe_name)


@router.get("/jobs/{job_id}/strip")
def get_job_strip_manifest(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return lossless continuous stitched strip manifest (auto-building tiles if needed)."""
    try:
        manifest = load_or_build_continuous_strip(job_id, settings=settings)
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return manifest.model_dump(mode="json")


@router.post("/jobs/{job_id}/strip/build")
def rebuild_job_strip(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Force-rebuild the lossless continuous strip from active raw scraped panels."""
    try:
        manifest = build_continuous_strip(job_id, force=True, settings=settings)
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return manifest.model_dump(mode="json")


@router.get("/jobs/{job_id}/strip/tiles/{filename}")
def get_strip_tile_image(
    job_id: str,
    filename: str,
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Serve a cached JPEG/PNG strip tile for fast vertical browser scrolling."""
    safe_name = Path(filename).name
    dirs = get_studio3_job_dirs(job_id, settings)
    target = dirs.panels_dir / ".strip_tiles" / safe_name
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Strip tile not found.")
    media_type = "image/jpeg" if target.suffix.lower() in {".jpg", ".jpeg"} else "image/png"
    return FileResponse(
        str(target),
        media_type=media_type,
        filename=safe_name,
        headers={"Cache-Control": "public, max-age=86400, immutable"},
    )


@router.post("/jobs/{job_id}/selection/capture-slices")
def capture_free_slices_route(
    job_id: str,
    body: FreeSliceCaptureRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Fast on-demand stitch of only the 1–N visible panel slices in Free Crop mode."""
    try:
        rec, sel, slots, total_s = capture_free_slices(
            job_id,
            body.slices,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "captured_panel": rec.model_dump(mode="json"),
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.post("/jobs/{job_id}/strip/capture")
def capture_strip_viewport_route(
    job_id: str,
    body: StripCaptureRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Capture an exact seamless [y_start, y_end] viewport crop from the stitched strip."""
    try:
        rec, sel, slots, total_s = capture_strip_viewport(
            job_id,
            y_start=body.y_start,
            y_end=body.y_end,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "captured_panel": rec.model_dump(mode="json"),
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.post("/jobs/{job_id}/strip/auto-pick")
def auto_pick_strip_panels_route(
    job_id: str,
    body: StripAutoPickRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """AI Auto-Pick best non-repeating 9:16 artwork/character panels from the stitched continuous strip."""
    try:
        recs, sel, slots, total_s, summary = auto_pick_best_strip_panels(
            job_id,
            target_count=body.target_count,
            replace_existing=body.replace_existing,
            avoid_repeats=body.avoid_repeats,
            use_vision_rerank=body.use_vision_rerank,
            auto_randomize_fx=body.auto_randomize_fx,
            auto_generate_cover=body.auto_generate_cover,
            custom_prompt=body.custom_prompt,
            focus=body.focus,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "captured_panels": [r.model_dump(mode="json") for r in recs],
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
        "summary": summary,
    }


@router.post("/jobs/{job_id}/strip/swap-panel")
def swap_strip_panel_route(
    job_id: str,
    body: StripSwapPanelRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Swap an AI-picked panel in-place with a runner-up crop from the continuous strip."""
    try:
        rec, sel, slots, total_s = swap_strip_panel(
            job_id,
            panel_id=body.panel_id,
            y_start=body.y_start,
            y_end=body.y_end,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "captured_panel": rec.model_dump(mode="json"),
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
    }


@router.post("/jobs/{job_id}/selection/auto-cast")
def auto_cast_selection_voices_route(
    job_id: str,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Auto-assign distinct character voices (Narrator / Hero / Female / Villain) across selected panels."""
    try:
        sel, slots, total_s, assignments = auto_cast_selection_voices(job_id, settings=settings)
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "selection": sel.model_dump(mode="json"),
        "estimated_duration_s": total_s,
        "slots": [{"start_s": s, "duration_s": d} for s, d in slots],
        "assignments": assignments,
    }


@router.post("/jobs/{job_id}/strip/preview-crop")
def preview_strip_crop_route(
    job_id: str,
    body: StripCropPreviewRequest,
    settings: Settings = Depends(get_current_settings),
) -> Response:
    """Fast JPEG preview thumbnail of any [y_start, y_end] band on the continuous strip."""
    try:
        jpg = preview_strip_crop_jpeg(
            job_id,
            y_start=body.y_start,
            y_end=body.y_end,
            width=body.width,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(content=jpg, media_type="image/jpeg")


@router.post("/jobs/{job_id}/strip/snap")
def snap_strip_viewport_route(
    job_id: str,
    body: StripSnapRequest,
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Detect uniform white/black horizontal gutter bands near y_start & y_end."""
    try:
        return snap_strip_window(
            job_id,
            y_start=body.y_start,
            y_end=body.y_end,
            search_radius=body.search_radius,
            settings=settings,
        )
    except PickerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
