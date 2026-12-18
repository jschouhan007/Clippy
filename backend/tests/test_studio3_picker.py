"""Tests for Manual Panel Picker + Synced Narration Reel workflow (Phases 2-7)."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.api.deps import get_current_settings
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.ingest.probe import probe_media
from viralcut.studio3.picker import (
    _build_picker_vf,
    _prepare_picker_panel_image,
    build_continuous_strip,
    clean_ocr_text_lines,
    compute_selection_timeline_math,
    generate_selection_narration,
    render_selection_reel,
    synthesize_selection_tts,
)
from viralcut.studio3.schemas import (
    PanelRecord,
    PanelSelectionItem,
    ScriptWordTiming,
    Studio3Job,
    Studio3Settings,
)
from viralcut.studio3.storage import create_studio3_job, get_studio3_job_dirs


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        app_data_dir=tmp_path / "app_data",
        cache_dir=tmp_path / "cache",
        temp_dir=tmp_path / "temp",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        local_only=True,
        worker_enabled=False,
    )


def _write_wav(path: Path, dur: float = 1.2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 48000
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    pcm = (0.25 * np.sin(2.0 * math.pi * 220.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _seed_picker_job(tmp_path: Path, cfg: Settings, job_id: str = "s3_pick_1") -> Studio3Job:
    job = create_studio3_job(
        Studio3Job(
            job_id=job_id,
            name="Solo Dungeon Ch 1",
            source_url="https://example.com/solo/ch-1",
            settings=Studio3Settings(mode="studio", preset="recap_narrator", language="en"),
        ),
        cfg,
    )
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    specs = [
        ("p001", 800, 700, "He stepped inside alone.", (40, 60, 120)),
        ("p002", 800, 650, "Everyone laughed behind him.", (80, 50, 90)),
        ("p003", 720, 2100, "A towering shadow split the hall!", (35, 95, 75)),
        ("p004", 800, 720, "Join our Discord at https://example.gg!", (20, 20, 20)),
    ]
    panels: list[PanelRecord] = []
    for i, (pid, w, h, ocr, col) in enumerate(specs):
        im = np.zeros((h, w, 3), dtype=np.uint8)
        im[:, :] = col
        cv2.putText(im, pid, (60, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3)
        pp = dirs.panels_dir / f"{pid}.jpg"
        cv2.imwrite(str(pp), im)
        panels.append(
            PanelRecord(
                id=pid,
                order=i,
                filename=f"{pid}.jpg",
                raw_path=str(pp),
                panel_path=str(pp),
                width=w,
                height=h,
                ocr_text=ocr,
                ocr_status="done",
                is_tall=(h > w * 1.9),
                ignored=(i == 3),
            )
        )
    job.panels = panels
    from viralcut.studio3.storage import save_studio3_job

    return save_studio3_job(job, cfg)


def test_ocr_clean_timeline_math_and_ffmpeg_filters() -> None:
    cleaned, sfx = clean_ocr_text_lines(
        [
            "Join our Discord at https://discord.gg/abc",
            "Watch closely!",
            "BAM!",
            "Watch closely!",
            "Translated by SpeedScans",
        ],
        keep_sfx=False,
    )
    assert cleaned == "Watch closely!"
    assert sfx == ["BAM!"]

    slots, total = compute_selection_timeline_math(
        [
            PanelSelectionItem(panel_id="p003", order=0, audio_duration_s=1.5, min_duration_s=1.2),
            PanelSelectionItem(panel_id="p001", order=1, audio_duration_s=0.0, min_duration_s=2.0),
        ]
    )
    assert slots == [(0.0, 1.75), (1.75, 2.0)]
    assert total == 3.75

    vf_pan = _build_picker_vf(
        PanelSelectionItem(panel_id="p003", order=0, fit_mode="pan_down", effect="none"),
        mode_used="pan_down",
        target_w=540,
        target_h=960,
        fps=24,
        dur=2.4,
    )
    assert "crop=540:960:" in vf_pan and "settb=AVTB" in vf_pan


def test_selection_ordering_narration_and_preview_render(
    tmp_path: Path, monkeypatch
) -> None:
    cfg = _settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cfg.cache_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", cfg.database_url)
    reset_settings_cache()

    job = _seed_picker_job(tmp_path, cfg, "s3_pick_e2e")
    dirs = get_studio3_job_dirs(job.job_id, cfg)

    app = create_app()
    app.dependency_overrides[get_current_settings] = lambda: cfg
    try:
        with TestClient(app) as client:
            r_get = client.get(f"/api/v1/studio3/jobs/{job.job_id}/panels")
            assert r_get.status_code == 200
            assert r_get.json()["ocr_done"] == 4

            # Save out-of-order picks: p003 first, p001 second
            r_put = client.put(
                f"/api/v1/studio3/jobs/{job.job_id}/selection",
                json={
                    "items": [
                        {"panel_id": "p003", "order": 0, "fit_mode": "pan_down", "effect": "zoom_in", "min_duration_s": 1.4},
                        {"panel_id": "p001", "order": 1, "fit_mode": "contain_blur", "effect": "pop", "min_duration_s": 1.4},
                    ]
                },
            )
            assert r_put.status_code == 200
            saved_items = r_put.json()["selection"]["items"]
            assert [it["panel_id"] for it in saved_items] == ["p003", "p001"]

            # Generate narration (offline fallback verifies exact count & order preservation)
            nar_doc = generate_selection_narration(job.job_id, settings=cfg)
            assert [it.panel_id for it in nar_doc.items] == ["p003", "p001"]
            assert all(it.narration_text.strip() for it in nar_doc.items)

            # Attach real WAVs matching exact word timings & render fast 540x960 preview MP4
            for i, it in enumerate(nar_doc.items):
                wp = dirs.audio_dir / f"sel_{i + 1:03d}_{it.panel_id}.wav"
                _write_wav(wp, dur=1.2)
                it.audio_path = str(wp)
                it.audio_duration_s = 1.2
                it.word_timings = [ScriptWordTiming(text=it.narration_text, start=0.0, end=1.2)]
            from viralcut.studio3.storage import save_selection

            save_selection(job.job_id, nar_doc, cfg)

            out = render_selection_reel(job.job_id, preview_mode=True, music_track="none", settings=cfg)
            assert out.preview_mp4 and Path(out.preview_mp4).is_file()
            info = probe_media(Path(out.preview_mp4))
            assert info.width == 540 and info.height == 960
            assert info.has_audio is True
            assert info.duration >= 2.6

            # Continuous lossless strip + cross-seam viewport capture (spanning p001 + p002 seam!)
            r_strip = client.get(f"/api/v1/studio3/jobs/{job.job_id}/strip")
            assert r_strip.status_code == 200
            st_data = r_strip.json()
            assert st_data["canonical_width"] == 800
            assert st_data["total_height"] == 700 + 650 + round(2100 * (800 / 720))
            assert len(st_data["tiles"]) >= 1

            # Capture 500..1100 across p001 (0..700) and p002 (700..1350)
            r_cap = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/strip/capture",
                json={"y_start": 500, "y_end": 1100},
            )
            assert r_cap.status_code == 200
            cap_pan = r_cap.json()["captured_panel"]
            assert cap_pan["is_strip_capture"] is True
            assert cap_pan["source_panel_ids"] == ["p001", "p002"]
            assert cap_pan["width"] == 800 and cap_pan["height"] == 600
            assert "He stepped inside alone." in cap_pan["ocr_text"]
            assert "Everyone laughed behind him." in cap_pan["ocr_text"]
    finally:
        reset_settings_cache()


def test_pan_down_aspect_strip_invalidation_and_tts_reuse(tmp_path: Path, monkeypatch) -> None:
    import os
    import time

    from viralcut.studio3 import picker as picker_mod
    from viralcut.studio3.storage import save_selection
    from viralcut.studio3.voice import Studio3VoiceResult

    cfg = _settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cfg.cache_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", cfg.database_url)
    reset_settings_cache()
    try:
        job = _seed_picker_job(tmp_path, cfg, "s3_opt_checks")
        # 1. pan_down on square-ish panel p001 (800x700) must preserve aspect ratio instead of stretching
        p001 = job.panels[0]
        prep_p, mode = _prepare_picker_panel_image(
            p001,
            PanelSelectionItem(panel_id="p001", order=0, fit_mode="pan_down"),
            out_w=540,
            out_h=960,
            dest_path=tmp_path / "pan_square.jpg",
        )
        assert mode == "pan_down"
        prep_img = cv2.imread(str(prep_p))
        assert prep_img is not None
        ph, pw = prep_img.shape[:2]
        assert ph >= 960 + 48 and pw >= 540
        src_ratio = p001.width / float(p001.height)
        out_ratio = pw / float(ph)
        assert abs(src_ratio - out_ratio) < 0.02

        # 2. Strip manifest cache invalidates when underlying raw panel file is modified
        m1 = build_continuous_strip(job.job_id, force=False, settings=cfg)
        p1_path = Path(p001.raw_path or p001.panel_path)
        im_mod = np.zeros((900, 800, 3), dtype=np.uint8)
        cv2.imwrite(str(p1_path), im_mod)
        future_ts = time.time() + 5.0
        os.utime(p1_path, (future_ts, future_ts))
        m2 = build_continuous_strip(job.job_id, force=False, settings=cfg)
        assert m2.total_height == m1.total_height + 200

        # 3. synthesize_selection_tts reuses unchanged existing WAVs & re-runs only missing/changed ones
        dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()
        wp0 = dirs.audio_dir / "sel_001_p001.wav"
        _write_wav(wp0, dur=1.1)
        from viralcut.studio3.schemas import PanelSelectionDocument

        sel = PanelSelectionDocument(
            job_id=job.job_id,
            voice_id="male_deep",
            voice_engine="auto",
            voice_speed=1.04,
            voice_pitch_semitones=0.0,
            items=[
                PanelSelectionItem(
                    panel_id="p001",
                    order=0,
                    narration_text="Already voiced",
                    audio_path=str(wp0),
                    audio_duration_s=1.1,
                ),
                PanelSelectionItem(
                    panel_id="p002",
                    order=1,
                    narration_text="Needs voice",
                ),
            ],
        )
        save_selection(job.job_id, sel, cfg)

        calls: list[str] = []

        def fake_synth(text: str, *, out_wav: Path, **kwargs):
            calls.append(text)
            _write_wav(out_wav, dur=1.35)
            return Studio3VoiceResult(
                wav_path=out_wav,
                duration=1.35,
                words=[ScriptWordTiming(text=text, start=0.0, end=1.35)],
                provider_id="mock-test",
                model_id="mock",
                timing_kind="measured",
            )

        monkeypatch.setattr(picker_mod, "synthesize", fake_synth)
        updated_sel = synthesize_selection_tts(job.job_id, settings=cfg)
        assert calls == ["Needs voice"]
        assert updated_sel.items[1].audio_duration_s == 1.35
    finally:
        reset_settings_cache()


def test_strip_snap_bbox_ocr_vfx_render_and_part2_continuity(
    tmp_path: Path, monkeypatch
) -> None:
    from viralcut.studio3.schemas import OcrBlockRecord, StorySummary
    from viralcut.studio3.storage import save_selection, save_story, save_studio3_job

    cfg = _settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cfg.cache_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", cfg.database_url)
    reset_settings_cache()

    job = _seed_picker_job(tmp_path, cfg, "s3_enhancements")
    # Paint bright white horizontal gutter band across p001 rows 670..699 and attach bbox-level OCR
    p1_path = Path(job.panels[0].raw_path)
    im1 = cv2.imread(str(p1_path))
    assert im1 is not None
    im1[670:700, :] = 250
    cv2.imwrite(str(p1_path), im1)
    job.panels[0].ocr_blocks = [
        OcrBlockRecord(text="Top dialogue inside slice", bbox=[20, 120, 300, 60], conf=0.95),
        OcrBlockRecord(text="Lower dialogue excluded", bbox=[20, 560, 300, 60], conf=0.95),
    ]
    save_studio3_job(job, cfg)
    save_story(
        job.job_id,
        StorySummary(
            job_id=job.job_id,
            title="Solo Dungeon",
            cliffhanger="He drew the black blade right before the gate closed!",
        ),
        cfg,
    )

    app = create_app()
    app.dependency_overrides[get_current_settings] = lambda: cfg
    try:
        with TestClient(app) as client:
            build_continuous_strip(job.job_id, force=True, settings=cfg)

            # 1. Strip gutter snap finds painted white band around y=685
            r_snap = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/strip/snap",
                json={"y_start": 40, "y_end": 655, "search_radius": 60},
            )
            assert r_snap.status_code == 200
            snap_d = r_snap.json()
            assert snap_d["snapped_bottom"] is True
            assert 668 <= snap_d["y_end"] <= 702

            # 2. Sub-region OCR captures only bbox inside [0, 320]
            r_cap = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/strip/capture",
                json={"y_start": 0, "y_end": 320},
            )
            assert r_cap.status_code == 200
            cap_ocr = r_cap.json()["captured_panel"]["ocr_text"]
            assert "Top dialogue inside slice" in cap_ocr
            assert "Lower dialogue excluded" not in cap_ocr

            # 3. Single-pass render with color_look + SFX + speed_lines + prep canvas cache
            from viralcut.studio3.schemas import PanelSelectionDocument

            dirs = get_studio3_job_dirs(job.job_id, cfg).ensure()
            wp = dirs.audio_dir / "sel_001_p001.wav"
            _write_wav(wp, dur=1.1)
            sel = PanelSelectionDocument(
                job_id=job.job_id,
                color_look="cinematic",
                enable_sfx=True,
                speed_lines=True,
                items=[
                    PanelSelectionItem(
                        panel_id="p001",
                        order=0,
                        effect="shake",
                        transition_in="cut",
                        narration_text="Look closely now!",
                        audio_path=str(wp),
                        audio_duration_s=1.1,
                        word_timings=[ScriptWordTiming(text="Look closely now!", start=0.0, end=1.1)],
                    ),
                ],
            )
            save_selection(job.job_id, sel, cfg)
            out = render_selection_reel(
                job.job_id,
                preview_mode=True,
                music_track="none",
                color_look="cinematic",
                enable_sfx=True,
                speed_lines=True,
                settings=cfg,
            )
            assert out.preview_mp4 and Path(out.preview_mp4).is_file()
            assert probe_media(Path(out.preview_mp4)).height == 960

            # 4. Part 2 / Next Chapter creation inherits continuity hook + voice/preset
            r_part2 = client.post(
                "/api/v1/studio3/jobs",
                json={"previous_job_id": job.job_id, "start_fetch": False},
            )
            assert r_part2.status_code == 201
            p2 = r_part2.json()
            assert p2["settings"]["previous_job_id"] == job.job_id
            assert "He drew the black blade" in p2["settings"]["series_continuity_hook"]
    finally:
        reset_settings_cache()
