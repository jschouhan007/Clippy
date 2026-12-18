"""Phase 2 tests for Studio 3: strip stitching, gutter slicing, RapidOCR, Nemotron curation, manual crop/split/merge & story/series bible."""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.studio3.analyzer import analyze_chapter_panels, run_rapidocr_on_image
from viralcut.studio3.panels import (
    auto_frame_panels,
    manual_crop_panel,
    manual_merge_panels,
    manual_split_panel,
    process_and_slice_panels,
)
from viralcut.studio3.schemas import PanelRecord, Studio3Job, Studio3Settings
from viralcut.studio3.storage import create_studio3_job, get_studio3_job_dirs, load_series_bible, load_story


def _test_settings(tmp_path) -> Settings:
    return Settings(
        app_data_dir=tmp_path / "app_data",
        cache_dir=tmp_path / "cache",
        temp_dir=tmp_path / "temp",
        log_dir=tmp_path / "logs",
        projects_dir=tmp_path / "projects",
        exports_dir=tmp_path / "exports",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        local_only=True,
        worker_enabled=False,
    )


def _draw_textured_panel(w: int, h: int, color_a: tuple[int, int, int], text: str = "") -> np.ndarray:
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = color_a
    # Add rich edges + dialogue bubble
    for y in range(20, h - 20, 28):
        cv2.line(img, (30, y), (w - 30, y + 10), (240, 200, 90), 2)
    cv2.rectangle(img, (40, 40), (w - 40, h - 40), (255, 255, 255), 3)
    if text:
        cv2.rectangle(img, (70, 70), (w - 70, 190), (250, 250, 250), -1)
        cv2.putText(img, text, (95, 145), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (15, 15, 15), 3, cv2.LINE_AA)
    return img


def test_strip_stitch_across_break_and_gutter_slicing(tmp_path) -> None:
    cfg = _test_settings(tmp_path)
    job = create_studio3_job(Studio3Job(job_id="s3_slice_1", name="Test Slice"), cfg)
    dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()

    # Build a synthetic comic sequence across two raw strip images:
    # Panel A (340h) + white gutter (40h) + Panel B split 200h in strip1 + 220h in strip2 + black gutter (40h) + blank white spacer
    panel_a = _draw_textured_panel(800, 340, (40, 70, 130), "FIRST SCENE")
    gutter_white = np.full((40, 800, 3), 255, dtype=np.uint8)
    panel_b_full = _draw_textured_panel(800, 420, (120, 40, 60), "SECOND SCENE")
    panel_b_top = panel_b_full[:200, :]
    panel_b_bot = panel_b_full[200:, :]
    gutter_black = np.zeros((40, 800, 3), dtype=np.uint8)
    blank_spacer = np.full((300, 800, 3), 248, dtype=np.uint8)

    strip1 = np.vstack([panel_a, gutter_white, panel_b_top])
    strip2 = np.vstack([panel_b_bot, gutter_black, blank_spacer])

    r1 = dirs.raw_dir / "p001.jpg"
    r2 = dirs.raw_dir / "p002.jpg"
    cv2.imwrite(str(r1), strip1)
    cv2.imwrite(str(r2), strip2)
    p1 = dirs.panels_dir / "p001.jpg"
    p2 = dirs.panels_dir / "p002.jpg"
    cv2.imwrite(str(p1), strip1)
    cv2.imwrite(str(p2), strip2)

    job.panels = [
        PanelRecord(id="p001", order=0, filename="p001.jpg", raw_path=str(r1), panel_path=str(p1), width=800, height=strip1.shape[0]),
        PanelRecord(id="p002", order=1, filename="p002.jpg", raw_path=str(r2), panel_path=str(p2), width=800, height=strip2.shape[0]),
    ]
    from viralcut.studio3.storage import save_studio3_job

    save_studio3_job(job, cfg)

    sliced = process_and_slice_panels(job.job_id, settings=cfg)
    assert sliced.panels_sliced is True
    # Blank spacer must be filtered out; Panel A (~309h trimmed) and stitched Panel B (~390h) must remain intact (NOT split at 200h!)
    kept = [p for p in sliced.panels if p.kept]
    assert len(kept) == 2
    assert 280 <= kept[0].height <= 350
    assert kept[1].height >= 360


def test_manual_split_merge_and_crop(tmp_path) -> None:
    cfg = _test_settings(tmp_path)
    job = create_studio3_job(Studio3Job(job_id="s3_edit_1", name="Manual Ops"), cfg)
    dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()

    panel_img = _draw_textured_panel(760, 720, (50, 90, 60), "HELLO")
    rp = dirs.raw_dir / "p001.jpg"
    pp = dirs.panels_dir / "p001.jpg"
    cv2.imwrite(str(rp), panel_img)
    cv2.imwrite(str(pp), panel_img)
    job.panels = [
        PanelRecord(id="p001", order=0, filename="p001.jpg", raw_path=str(rp), panel_path=str(pp), width=760, height=720)
    ]
    from viralcut.studio3.storage import save_studio3_job

    save_studio3_job(job, cfg)

    split_job = manual_split_panel(job.job_id, "p001", split_ratio=0.5, settings=cfg)
    assert len(split_job.panels) == 2

    merged_job = manual_merge_panels(job.job_id, [p.id for p in split_job.panels], settings=cfg)
    assert len(merged_job.panels) == 1

    mid = merged_job.panels[0].id
    cropped_job = manual_crop_panel(job.job_id, mid, x=40, y=40, width=500, height=500, settings=cfg)
    assert len(cropped_job.panels) == 1
    assert cropped_job.panels[0].width <= 500
    assert cropped_job.panels[0].height <= 500


def test_rapidocr_bubble_clean_and_story_series_bible(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = _test_settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cfg.cache_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", str(cfg.database_url))
    monkeypatch.setenv("VIRALCUT_LOCAL_ONLY", "true")
    monkeypatch.setenv("VIRALCUT_WORKER_ENABLED", "false")
    reset_settings_cache()

    job = create_studio3_job(
        Studio3Job(
            job_id="s3_ocr_1",
            name="Former Pastor · Chapter 1",
            settings=Studio3Settings(enable_upscale=True, enable_bubble_removal=True),
        ),
        cfg,
    )
    dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()

    p_img = _draw_textured_panel(720, 620, (30, 50, 90), "STOP NOW")
    txt, polys, _conf = run_rapidocr_on_image(p_img)
    assert "STOP" in txt.upper() or len(txt) > 0

    rp = dirs.raw_dir / "p001.jpg"
    pp = dirs.panels_dir / "p001.jpg"
    cv2.imwrite(str(rp), p_img)
    cv2.imwrite(str(pp), p_img)
    job.panels = [
        PanelRecord(id="p001", order=0, filename="p001.jpg", raw_path=str(rp), panel_path=str(pp), width=720, height=620)
    ]
    from viralcut.studio3.storage import save_studio3_job

    save_studio3_job(job, cfg)

    res = analyze_chapter_panels(job.job_id, settings=cfg, force_reslice=True)
    assert res["kept_panels"] >= 1

    story = load_story(job.job_id, cfg)
    assert story is not None
    assert len(story.events) >= 1

    bible = load_series_bible(story.series_slug, cfg)
    assert bible is not None
    assert len(bible.past_events) >= 1

    app = create_app()
    with TestClient(app) as client:
        r_story = client.get(f"/api/v1/studio3/jobs/{job.job_id}/story")
        assert r_story.status_code == 200
        body = r_story.json()
        assert body["story"]["job_id"] == job.job_id
        assert body["analysis"] is not None

        # User edits story summary & saves back
        body["story"]["summary"] = "User-corrected chapter summary."
        r_put = client.put(f"/api/v1/studio3/jobs/{job.job_id}/story", json={"story": body["story"]})
        assert r_put.status_code == 200
        assert r_put.json()["story"]["summary"] == "User-corrected chapter summary."

        # Soft-delete panel to Trash Bin via API -> serve image from Bin -> restore to original index -> purge
        del_pid = r_put.json()["analysis"]["panels"][0]["panel_id"]
        r_del = client.delete(f"/api/v1/studio3/jobs/{job.job_id}/panels/{del_pid}")
        assert r_del.status_code == 200
        del_json = r_del.json()
        assert all(p["id"] != del_pid for p in del_json["panels"])
        assert any(t["panel"]["id"] == del_pid and t["original_index"] == 0 for t in del_json["deleted_panels"])

        # Thumbnail still loads cleanly from Bin
        r_bin_img = client.get(f"/api/v1/studio3/jobs/{job.job_id}/panels/{del_pid}/image?w=220")
        assert r_bin_img.status_code == 200

        # Restore back to exact original index (0)
        r_rest = client.post(f"/api/v1/studio3/jobs/{job.job_id}/panels/{del_pid}/restore")
        assert r_rest.status_code == 200
        rest_json = r_rest.json()
        assert rest_json["panels"][0]["id"] == del_pid
        assert len(rest_json["deleted_panels"]) == 0

        # Delete again then empty Bin permanently
        r_del2 = client.delete(f"/api/v1/studio3/jobs/{job.job_id}/panels/{del_pid}")
        assert r_del2.status_code == 200
        r_purge = client.delete(f"/api/v1/studio3/jobs/{job.job_id}/trash")
        assert r_purge.status_code == 200
        assert len(r_purge.json()["deleted_panels"]) == 0

    reset_settings_cache()


def test_nemotron_curation_rejects_blank_halfcut_and_highlights_best_scenes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _test_settings(tmp_path).model_copy(update={"local_only": False, "openrouter_api_key": "or-test-key"})
    job = create_studio3_job(Studio3Job(job_id="s3_curator_1", name="Aura Solo · Chapter 2"), cfg)
    dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()

    p1_img = _draw_textured_panel(720, 620, (25, 25, 45), "AWAKEN")
    p2_img = _draw_textured_panel(720, 620, (80, 35, 35), "CLIMAX")
    p3_img = _draw_textured_panel(720, 260, (220, 220, 220), "")

    panels = []
    for idx, img in enumerate((p1_img, p2_img, p3_img), start=1):
        pid = f"p{idx:03d}"
        rp = dirs.raw_dir / f"{pid}.jpg"
        pp = dirs.panels_dir / f"{pid}.jpg"
        cv2.imwrite(str(rp), img)
        cv2.imwrite(str(pp), img)
        panels.append(PanelRecord(id=pid, order=idx - 1, filename=f"{pid}.jpg", raw_path=str(rp), panel_path=str(pp), width=img.shape[1], height=img.shape[0]))
    job.panels = panels
    job.panels_sliced = True
    from viralcut.studio3.storage import save_studio3_job

    save_studio3_job(job, cfg)

    from viralcut.studio3 import analyzer as s3_analyzer

    def _fake_vision_batch(batch_panels, *, ocr_by_id, settings, api_key):
        outs = [
            s3_analyzer._RawPanelVision(
                panel_id="p001",
                text=[s3_analyzer._RawDialogue(speaker="Kael", line="I refuse to fall here!")],
                action="Kael glares in close-up",
                emotion="anger",
                importance=9,
                confidence=0.92,
                visual_quality=9,
                panel_category="face_closeup",
                has_clear_faces=True,
                is_complete_panel=True,
                curation_reason="Crisp protagonist face close-up",
            ),
            s3_analyzer._RawPanelVision(
                panel_id="p002",
                text=[s3_analyzer._RawDialogue(speaker="Narrator", line="Golden lightning shattered the hall.")],
                action="Massive sword slash erupts",
                emotion="awe",
                importance=10,
                confidence=0.95,
                visual_quality=10,
                panel_category="high_graphic",
                has_clear_faces=False,
                is_complete_panel=True,
                curation_reason="High-graphic climax artwork",
            ),
            s3_analyzer._RawPanelVision(
                panel_id="p003",
                text=[],
                action="Half-cut transition edge",
                emotion="neutral",
                importance=1,
                confidence=0.9,
                visual_quality=1,
                panel_category="blank_or_half_cut",
                has_clear_faces=False,
                is_complete_panel=False,
                curation_reason="Half-cut empty transition",
            ),
        ]
        return outs, "nvidia/nemotron-3.5-super-vl:free"

    monkeypatch.setattr(s3_analyzer, "_call_nemotron_vision_batch", _fake_vision_batch)
    monkeypatch.setattr(s3_analyzer, "_call_story_llm", lambda **kwargs: None)

    summary = analyze_chapter_panels(job.job_id, settings=cfg, force_reslice=False)
    assert summary["generator"] == "openrouter_nemotron"
    assert summary["filtered_panels"] == 1
    assert summary["kept_panels"] == 2

    from viralcut.studio3.storage import load_studio3_job

    reloaded = load_studio3_job(job.job_id, cfg)
    assert reloaded is not None
    by_id = {p.id: p for p in reloaded.panels}
    assert by_id["p001"].is_hero is True
    assert by_id["p002"].is_hero is True
    assert by_id["p003"].kept is False
    assert by_id["p003"].is_blank_or_cut is True


def test_long_panel_shorts_subdivision_and_auto_frame(tmp_path) -> None:
    cfg = _test_settings(tmp_path)
    job = create_studio3_job(Studio3Job(job_id="s3_shorts_frame", name="Long Strip Test"), cfg)
    dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()

    # Build a 690x3600 continuous non-uniform strip (no uniform solid gutter rows) -> must auto-split ~9:16
    tall = _draw_textured_panel(690, 3600, (35, 65, 95), "TALL ACTION")
    short_a = _draw_textured_panel(690, 380, (90, 40, 40), "BEAT A")
    short_b = _draw_textured_panel(690, 400, (40, 90, 60), "BEAT B")

    raw_recs: list[PanelRecord] = []
    for idx, im in enumerate((tall, short_a, short_b), start=1):
        pid = f"p{idx:03d}"
        rp = dirs.raw_dir / f"{pid}.jpg"
        pp = dirs.panels_dir / f"{pid}.jpg"
        cv2.imwrite(str(rp), im)
        cv2.imwrite(str(pp), im)
        raw_recs.append(
            PanelRecord(
                id=pid,
                order=idx - 1,
                filename=f"{pid}.jpg",
                raw_path=str(rp),
                panel_path=str(pp),
                width=im.shape[1],
                height=im.shape[0],
            )
        )
    job.panels = raw_recs
    from viralcut.studio3.storage import save_studio3_job

    save_studio3_job(job, cfg)

    # 1. process_and_slice_panels subdivides 690x3600 into Shorts-proportioned panels
    sliced = process_and_slice_panels(job.job_id, settings=cfg)
    kept_sliced = [p for p in sliced.panels if p.kept]
    assert len(kept_sliced) >= 4
    assert max(p.height for p in kept_sliced) <= int(round(690 * 1.92))

    # 2. auto_frame_panels produces exact 720x1280 (9:16) edge-to-edge panels with short pairs stacked
    framed = auto_frame_panels(job.job_id, aspect_ratio="9:16", stack_short_panels=True, settings=cfg)
    assert len(framed.panels) >= 3
    assert all(p.width == 720 and p.height == 1280 for p in framed.panels)
    assert framed.settings.aspect_ratio == "9:16"
