"""Studio 3 Section 10 Extras: Cover Maker, Post Pack, Retention Advisor, Splitter, Series, Batch & Perf Log."""

from __future__ import annotations

import json
import threading
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from viralcut.core.config import Settings, get_settings
from viralcut.core.logging import get_logger
from viralcut.studio3.panels import _crop_bgr_to_aspect_focal
from viralcut.studio3.schemas import (
    BatchQueueItem,
    PerformanceEntry,
    PostPack,
    RetentionWarning,
    Studio3Job,
    Studio3Language,
    Studio3PresetId,
    TimelineEdit,
)
from viralcut.studio3.storage import (
    create_studio3_job,
    get_studio3_job_dirs,
    list_series_episodes,
    load_analysis,
    load_batch_queue,
    load_performance_log,
    load_script,
    load_series_bible,
    load_story,
    load_studio3_job,
    load_timeline,
    save_batch_queue,
    save_performance_log,
    series_slug_from_title,
)

__all__ = [
    "enqueue_batch_urls",
    "generate_cover_image",
    "generate_post_pack",
    "get_series_continuity",
    "record_performance_entry",
    "run_retention_check",
    "suggest_chapter_parts",
    "summarize_performance_log",
]

_logger = get_logger("studio3.extras")
_BATCH_LOCK = threading.Lock()


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/NirmalaB.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "arial.ttf",
        "DejaVuSans-Bold.ttf",
    ]
    for fp in candidates:
        try:
            if Path(fp).is_file():
                return ImageFont.truetype(fp, size)
        except Exception:
            continue
    return ImageFont.load_default()


def generate_cover_image(
    job_id: str,
    *,
    panel_id: str | None = None,
    title_text: str = "",
    subtitle_text: str = "",
    settings: Settings | None = None,
) -> Path:
    """Create a 1080x1920 cover image from the strongest hero/face panel with title overlay."""
    import cv2

    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None or not job.panels:
        raise ValueError(f"Studio 3 job {job_id!r} has no panels for cover generation.")

    chosen = next((p for p in job.panels if panel_id and p.id == panel_id), None)
    if chosen is None:
        active = [p for p in job.panels if p.kept] or list(job.panels)
        active.sort(
            key=lambda p: (
                2.0 if p.is_hero else 0.0,
                1.5 if p.has_clear_faces else 0.0,
                p.visual_score,
            ),
            reverse=True,
        )
        chosen = active[0]

    im_bgr = cv2.imread(chosen.panel_path, cv2.IMREAD_COLOR)
    if im_bgr is None:
        raise ValueError("Chosen cover panel image could not be read.")

    framed = _crop_bgr_to_aspect_focal(
        im_bgr,
        target_w_over_h=9.0 / 16.0,
        focal_x=float(chosen.focal_x),
        focal_y=float(chosen.focal_y),
        out_width=1080,
        out_height=1920,
    )
    rgb = cv2.cvtColor(framed, cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb).convert("RGBA")

    # Dark lower gradient scrim for clean readable cover title
    overlay = Image.new("RGBA", pil.size, (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    for y in range(1180, 1920):
        alpha = int(min(215, ((y - 1180) / 740.0) * 215))
        draw_ov.line([(0, y), (1080, y)], fill=(8, 12, 10, alpha))
    pil = Image.alpha_composite(pil, overlay)

    draw = ImageDraw.Draw(pil)
    story = load_story(job_id, cfg)
    headline = (title_text or (story.title if story else "") or job.source_attribution.title or job.name).strip()
    if len(headline) > 42:
        headline = headline[:39].rstrip() + "..."
    sub = (subtitle_text or job.source_attribution.chapter or (story.chapter if story else "")).strip()

    f_main = _load_font(78)
    f_sub = _load_font(44)

    # Wrap headline to max 2 lines cleanly
    words = headline.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if len(cand) <= 18:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:2]

    y_pos = 1480
    for ln in lines:
        draw.text((540, y_pos), ln.upper(), font=f_main, fill=(255, 255, 255, 255), anchor="mm", stroke_width=8, stroke_fill=(0, 0, 0, 255))
        y_pos += 92
    if sub:
        draw.text((540, y_pos + 24), sub.upper(), font=f_sub, fill=(193, 251, 121, 255), anchor="mm", stroke_width=5, stroke_fill=(0, 0, 0, 255))

    cover_path = dirs.output_dir / "cover.jpg"
    pil.convert("RGB").save(cover_path, format="JPEG", quality=92)
    return cover_path


def generate_post_pack(job_id: str, settings: Settings | None = None) -> tuple[PostPack, Path]:
    """Generate 3 viral titles, description, hashtags, pinned comment & attributed ``post.txt``."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise ValueError(f"Studio 3 job {job_id!r} not found.")

    story = load_story(job_id, cfg)
    script = load_script(job_id, cfg)

    series_title = (job.source_attribution.title or (story.title if story else "") or job.name).strip()
    chapter_lbl = (job.source_attribution.chapter or (story.chapter if story else "")).strip()
    link_url = (job.source_attribution.link or job.source_url or "").strip()
    creator = (job.source_attribution.creator or "").strip()

    attr_parts = [p for p in (series_title, chapter_lbl, f"by {creator}" if creator else "", link_url) if p]
    attr_line = "Source: " + " · ".join(attr_parts)

    hook_txt = (script.lines[0].text if script and script.lines else "").strip()
    summary_txt = (story.summary if story else hook_txt or f"{series_title} recap.").strip()
    cliff = (story.cliffhanger if story else "").strip()

    titles = [
        f"Everyone Mocked Him Until This Moment | {series_title}"[:95],
        f"Wait For The Ending Twist! ({series_title} {chapter_lbl})".strip()[:95],
        (hook_txt[:88] + "...") if len(hook_txt) > 88 else (hook_txt or f"{series_title} Explained"),
    ]
    desc = f"{summary_txt}\n\n{cliff}".strip()
    tags = ["#manhwa", "#webtoon", "#manhwarecap", "#anime", "#shorts", "#manga", "#isekai"]
    slug_tag = "#" + "".join(ch for ch in series_title.lower() if ch.isalnum())[:24]
    if len(slug_tag) > 3:
        tags.append(slug_tag)
    pinned = "Would you survive in this world or join his side? Drop Part 2 if you want the next chapter!"

    post_txt = (
        f"TITLE OPTIONS:\n1. {titles[0]}\n2. {titles[1]}\n3. {titles[2]}\n\n"
        f"DESCRIPTION:\n{desc}\n\n"
        f"PINNED COMMENT:\n{pinned}\n\n"
        f"HASHTAGS:\n{' '.join(tags)}\n\n"
        f"ATTRIBUTION (Use only material you have permission to adapt):\n{attr_line}\n"
    )
    pack = PostPack(
        title_options=titles,
        description=desc,
        hashtags=tags,
        pinned_comment=pinned,
        attribution_line=attr_line,
        post_txt=post_txt,
    )
    post_path = dirs.output_dir / "post.txt"
    post_path.write_text(post_txt, encoding="utf-8")
    return pack, post_path


def run_retention_check(
    job_id: str,
    *,
    timeline: TimelineEdit | None = None,
    settings: Settings | None = None,
) -> list[RetentionWarning]:
    """Return advisory retention checks without blocking export (Section 10 #8)."""
    cfg = settings or get_settings()
    script = load_script(job_id, cfg)
    tl = timeline or load_timeline(job_id, cfg)
    warnings: list[RetentionWarning] = []

    if script and script.lines:
        first = script.lines[0]
        if len(first.text.split()) > 24 or (first.audio_duration and first.audio_duration > 3.8):
            warnings.append(
                RetentionWarning(
                    code="slow_hook",
                    severity="warn",
                    message=f"Opening hook runs {first.audio_duration:.1f}s ({len(first.text.split())} words); punchy <3.0s hooks keep viewers past scroll.",
                    time_sec=0.0,
                )
            )
        if not script.loop_ending and script.lines[-1].role not in {"cliffhanger", "loop"}:
            warnings.append(
                RetentionWarning(
                    code="weak_ending",
                    severity="info",
                    message="Consider enabling Loop Ending or using a stronger cliffhanger final line.",
                )
            )

    if tl and tl.clips:
        prev_end = 0.0
        for cl in tl.clips:
            if cl.duration > 3.05:
                warnings.append(
                    RetentionWarning(
                        code="long_static_hold",
                        severity="warn",
                        message=f"Panel {cl.panel_id} is shown for {cl.duration:.1f}s (>3s); split or add an extra cut for tighter pacing.",
                        time_sec=round(cl.start, 2),
                        panel_id=cl.panel_id,
                    )
                )
            gap = cl.start - prev_end
            if gap > 0.75:
                warnings.append(
                    RetentionWarning(
                        code="long_silence",
                        severity="warn",
                        message=f"Gap of {gap:.2f}s before {cl.panel_id} at {cl.start:.1f}s.",
                        time_sec=round(prev_end, 2),
                    )
                )
            prev_end = max(prev_end, cl.start + cl.duration)

        if tl.caption_config.font_size < 36:
            warnings.append(
                RetentionWarning(
                    code="small_captions",
                    severity="info",
                    message="Caption font size is under 36px; 48–62px improves mobile readability.",
                )
            )
    return warnings


def suggest_chapter_parts(
    job_id: str,
    *,
    max_parts: int = 4,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    """Split a long chapter into balanced Mini-Episodes along natural tension peaks / cliffhangers."""
    cfg = settings or get_settings()
    job = load_studio3_job(job_id, cfg)
    if job is None or not job.panels:
        return []
    active = [p for p in job.panels if p.kept] or list(job.panels)
    n = len(active)
    parts_ct = max(2, min(max_parts, max(2, n // 18))) if n >= 20 else 1
    if parts_ct == 1:
        return [{"part_index": 1, "panel_ids": [p.id for p in active], "cliffhanger_panel": active[-1].id}]

    # Snap split boundaries toward local high visual_score / hero panels near even intervals
    splits: list[int] = [0]
    for k in range(1, parts_ct):
        target = int(round(k * n / float(parts_ct)))
        lo = max(splits[-1] + 4, target - max(2, n // (parts_ct * 4)))
        hi = min(n - 4, target + max(2, n // (parts_ct * 4)))
        if lo >= hi:
            splits.append(target)
        else:
            best_i = max(
                range(lo, hi + 1),
                key=lambda i: (2.5 if active[i].is_hero else 0.0) + active[i].visual_score,
            )
            splits.append(best_i + 1)
    splits.append(n)

    out: list[dict[str, Any]] = []
    for idx in range(len(splits) - 1):
        sl = active[splits[idx] : splits[idx + 1]]
        if sl:
            out.append(
                {
                    "part_index": idx + 1,
                    "total_parts": len(splits) - 1,
                    "panel_count": len(sl),
                    "panel_ids": [p.id for p in sl],
                    "cliffhanger_panel": sl[-1].id,
                }
            )
    return out


def get_series_continuity(job_id: str, settings: Settings | None = None) -> dict[str, Any]:
    """Return Part N suggestion, 'Previously on' line & shared voice/style from sibling episodes."""
    cfg = settings or get_settings()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        return {}
    story = load_story(job_id, cfg)
    slug = (story.series_slug if story else "") or series_slug_from_title(
        job.source_attribution.title or job.name
    )
    bible = load_series_bible(slug, cfg)
    episodes = list_series_episodes(slug, cfg)
    idx = next((i for i, ep in enumerate(episodes) if ep.job_id == job_id), len(episodes) - 1)
    part_num = max(1, idx + 1)
    prev_summary = ""
    if idx > 0 and episodes:
        prev_story = load_story(episodes[idx - 1].job_id, cfg)
        if prev_story and prev_story.cliffhanger:
            prev_summary = f"Previously: {prev_story.cliffhanger}"
    elif bible and bible.past_events:
        prev_summary = f"Previously: {bible.past_events[-1]}"

    return {
        "series_slug": slug,
        "suggested_part_number": part_num,
        "total_episodes": max(1, len(episodes)),
        "previously_on_line": prev_summary,
        "consistent_voice_id": episodes[0].settings.voice_id if episodes else job.settings.voice_id,
        "consistent_preset_pack": episodes[0].settings.preset_pack_id if episodes else job.settings.preset_pack_id,
    }


def record_performance_entry(entry: PerformanceEntry, settings: Settings | None = None) -> list[PerformanceEntry]:
    items = load_performance_log(settings)
    items.append(entry)
    return save_performance_log(items, settings)


def summarize_performance_log(settings: Settings | None = None) -> dict[str, Any]:
    items = load_performance_log(settings)
    by_preset: dict[str, list[PerformanceEntry]] = defaultdict(list)
    by_pack: dict[str, list[PerformanceEntry]] = defaultdict(list)
    for it in items:
        by_preset[it.preset].append(it)
        by_pack[it.preset_pack_id].append(it)

    preset_stats = [
        {
            "preset": k,
            "videos": len(v),
            "avg_views": int(round(sum(x.views for x in v) / len(v))),
            "avg_retention_pct": round(sum(x.retention_pct for x in v) / len(v), 1),
        }
        for k, v in by_preset.items()
    ]
    preset_stats.sort(key=lambda r: (r["avg_views"], r["avg_retention_pct"]), reverse=True)

    pack_stats = [
        {
            "preset_pack_id": k,
            "videos": len(v),
            "avg_views": int(round(sum(x.views for x in v) / len(v))),
            "avg_retention_pct": round(sum(x.retention_pct for x in v) / len(v), 1),
        }
        for k, v in by_pack.items()
    ]
    pack_stats.sort(key=lambda r: (r["avg_views"], r["avg_retention_pct"]), reverse=True)

    return {"entries": items, "by_preset": preset_stats, "by_pack": pack_stats}


def enqueue_batch_urls(
    urls: list[str],
    *,
    preset: Studio3PresetId = "recap_narrator",
    preset_pack_id: str = "action_hype",
    language: Studio3Language = "en",
    target_duration_sec: int = 45,
    auto_render: bool = False,
    settings: Settings | None = None,
) -> list[BatchQueueItem]:
    """Queue multiple chapter URLs and run them strictly one-by-one in background."""
    cfg = settings or get_settings()
    items = load_batch_queue(cfg)
    added: list[BatchQueueItem] = []
    for raw_url in urls:
        u = (raw_url or "").strip()
        if not u:
            continue
        item = BatchQueueItem(
            id=f"bq_{uuid.uuid4().hex[:8]}",
            url=u,
            preset=preset,
            preset_pack_id=preset_pack_id,
            language=language,
            target_duration_sec=target_duration_sec,
            auto_render=auto_render,
        )
        items.append(item)
        added.append(item)
    save_batch_queue(items, cfg)
    if added:
        threading.Thread(
            target=_run_batch_worker,
            args=(cfg,),
            name="studio3-batch-queue",
            daemon=True,
        ).start()
    return items


def _run_batch_worker(cfg: Settings) -> None:
    if not _BATCH_LOCK.acquire(blocking=False):
        return
    try:
        from viralcut.studio3.analyzer import analyze_chapter_panels
        from viralcut.studio3.fetcher import fetch_chapter_url
        from viralcut.studio3.renderer import render_studio3_video
        from viralcut.studio3.schemas import Studio3Job, Studio3Settings
        from viralcut.studio3.scriptwriter import generate_studio3_script
        from viralcut.studio3.voice import synthesize_script_lines

        while True:
            items = load_batch_queue(cfg)
            next_item = next((it for it in items if it.status == "queued"), None)
            if next_item is None:
                break
            next_item.status = "running"
            next_item.message = "Fetching chapter..."
            save_batch_queue(items, cfg)
            try:
                jid = f"s3_{uuid.uuid4().hex[:12]}"
                job = create_studio3_job(
                    Studio3Job(
                        job_id=jid,
                        name="Batch Chapter",
                        source_url=next_item.url,
                        settings=Studio3Settings(
                            preset=next_item.preset,
                            preset_pack_id=next_item.preset_pack_id,
                            language=next_item.language,
                            target_duration_sec=next_item.target_duration_sec,
                        ),
                    ),
                    cfg,
                )
                next_item.job_id = job.job_id
                fetch_chapter_url(job.job_id, next_item.url, settings=cfg)

                next_item.message = "Analyzing OCR & Story..."
                save_batch_queue(items, cfg)
                analyze_chapter_panels(job.job_id, settings=cfg, force_reslice=False)

                next_item.message = "Generating Script & Voice..."
                save_batch_queue(items, cfg)
                generate_studio3_script(job.job_id, settings=cfg)
                synthesize_script_lines(job.job_id, settings=cfg)

                if next_item.auto_render:
                    next_item.message = "Rendering 9:16 MP4..."
                    save_batch_queue(items, cfg)
                    render_studio3_video(job.job_id, preview_mode=False, settings=cfg)

                next_item.status = "done"
                next_item.message = "Ready"
            except Exception as exc:
                next_item.status = "failed"
                next_item.message = str(exc)[:180]
            save_batch_queue(items, cfg)
    finally:
        _BATCH_LOCK.release()
