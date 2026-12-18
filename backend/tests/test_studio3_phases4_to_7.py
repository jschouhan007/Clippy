"""Phases 4-7 tests for Studio 3: Preset Packs, SFX/Music, ASS Captions, FFmpeg Render, Hook A/B & Extras."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.api.deps import get_current_settings
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.core.schemas import TranscriptWord
from viralcut.ingest.probe import probe_media
from viralcut.studio3.audio_fx import ensure_studio3_sfx_library, pick_sfx_for_emotion, resolve_music_track
from viralcut.studio3.captions_ass import build_studio3_subtitles
from viralcut.studio3.extras import (
    generate_cover_image,
    generate_post_pack,
    get_series_continuity,
    record_performance_entry,
    run_retention_check,
    suggest_chapter_parts,
    summarize_performance_log,
)
from viralcut.studio3.presets import get_preset_pack, list_preset_packs, save_user_preset_pack
from viralcut.studio3.renderer import build_timeline_from_script, render_studio3_video
from viralcut.studio3.schemas import (
    CaptionRenderConfig,
    NarrationScript,
    PanelRecord,
    PerformanceEntry,
    ScriptBeat,
    ScriptWordTiming,
    SourceAttribution,
    StorySummary,
    Studio3Job,
    Studio3PresetPack,
    Studio3Settings,
)
from viralcut.studio3.storage import (
    create_studio3_job,
    duplicate_studio3_job,
    get_studio3_job_dirs,
    load_studio3_job,
    save_script,
    save_story,
    save_studio3_job,
)


def _test_settings(tmp_path: Path) -> Settings:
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
        prefer_gpu_encode=False,  # Deterministic CI/test portability; GPU verified separately
    )


def _write_tone_wav(path: Path, duration_sec: float = 1.2, sample_rate: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = max(4800, int(round(duration_sec * sample_rate)))
    t = np.arange(n_frames, dtype=np.float32) / float(sample_rate)
    samples = (0.28 * np.sin(2.0 * math.pi * 240.0 * t) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())


def _draw_panel(w: int, h: int, color: tuple[int, int, int], label: str) -> np.ndarray:
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = color
    cv2.rectangle(img, (35, 35), (w - 35, h - 35), (245, 245, 245), 3)
    cv2.putText(img, label, (70, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (255, 255, 255), 3, cv2.LINE_AA)
    return img


def _seed_voiced_job(tmp_path: Path, cfg: Settings, job_id: str = "s3_render_1") -> Studio3Job:
    job = create_studio3_job(
        Studio3Job(
            job_id=job_id,
            name="Obsidian Gate Ch 1",
            source_url="https://example.com/obsidian/ch-1",
            source_attribution=SourceAttribution(
                title="Obsidian Gate",
                chapter="Chapter 1",
                link="https://example.com/obsidian/ch-1",
                creator="StudioX",
            ),
            settings=Studio3Settings(preset="hype", preset_pack_id="action_hype", aspect_ratio="9:16"),
        ),
        cfg,
    )
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()

    panels: list[PanelRecord] = []
    colors = [(35, 50, 120), (110, 35, 50), (35, 95, 70)]
    for i, col in enumerate(colors):
        pid = f"p{i + 1:03d}"
        im = _draw_panel(720, 1280 if i < 2 else 1600, col, f"SCENE {i + 1}")
        rp = dirs.raw_dir / f"{pid}.jpg"
        pp = dirs.panels_dir / f"{pid}.jpg"
        cv2.imwrite(str(rp), im)
        cv2.imwrite(str(pp), im)
        panels.append(
            PanelRecord(
                id=pid,
                order=i,
                filename=f"{pid}.jpg",
                raw_path=str(rp),
                panel_path=str(pp),
                width=im.shape[1],
                height=im.shape[0],
                kept=True,
                is_hero=(i == 1),
                is_tall=(i == 2),
                visual_score=9.2 if i == 1 else 7.4,
            )
        )
    job.panels = panels
    job.panels_sliced = True
    job.has_story = True
    job.has_script = True
    job.has_audio = True
    save_studio3_job(job, cfg)

    save_story(
        job_id,
        StorySummary(
            job_id=job_id,
            title="Obsidian Gate",
            chapter="Chapter 1",
            series_slug="obsidian-gate",
            summary="Everyone mocked Jin until the obsidian blade chose him.",
            conflict="Betrayed at the altar.",
            twist="The cursed gate obeyed his command.",
            cliffhanger="A crimson sky tore open above the capital.",
        ),
        cfg,
    )

    lines: list[ScriptBeat] = []
    texts = [
        ("hook", "Nobody expected this moment to change everything.", "p001", "hype"),
        ("twist", "The obsidian blade bowed right at his feet.", "p002", "shock"),
        ("cliffhanger", "Now the crimson sky opens over the capital.", "p003", "intense"),
    ]
    for i, (role, txt, pid, emo) in enumerate(texts):
        lid = f"line_{i + 1}"
        wp = dirs.audio_dir / f"{lid}.wav"
        _write_tone_wav(wp, duration_sec=1.25)
        toks = txt.split()
        step = 1.25 / len(toks)
        lines.append(
            ScriptBeat(
                id=lid,
                order=i,
                role=role,  # type: ignore[arg-type]
                text=txt,
                panel_ids=[pid],
                speaker="Narrator",
                emotion=emo,
                pause_after_sec=0.14,
                audio_path=str(wp),
                audio_duration=1.25,
                word_timings=[
                    ScriptWordTiming(text=w, start=round(k * step, 3), end=round((k + 1) * step, 3))
                    for k, w in enumerate(toks)
                ],
                timing_kind="provider_exact",
                tts_provider="kokoro_local",
            )
        )

    save_script(
        job_id,
        NarrationScript(
            job_id=job_id,
            preset="hype",
            language="en",
            hook_options=[
                "Nobody expected this moment to change everything.",
                "Watch closely before the shadow awakens right now.",
                "They laughed first and regretted it two seconds later.",
            ],
            selected_hook_index=0,
            lines=lines,
        ),
        cfg,
    )
    return job


def test_preset_packs_audio_sfx_and_captions(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path)

    # 1. Built-in 5 JSON packs + custom save/reload
    packs = list_preset_packs(cfg)
    pack_ids = {p.id for p in packs}
    assert {"action_hype", "dark_revenge", "emotional", "clean_recap", "comedy"}.issubset(pack_ids)

    custom = save_user_preset_pack(
        Studio3PresetPack(id="neon_custom", name="Neon Custom", color_look="neon_punch"),
        cfg,
    )
    assert custom.is_custom is True
    assert get_preset_pack("neon_custom", cfg).color_look == "neon_punch"

    # 2. Procedural royalty-free SFX & mood music WAVs + license
    sfx_dir = ensure_studio3_sfx_library(cfg)
    for name in ("whoosh", "pop", "boom", "slash", "heartbeat", "riser"):
        f = sfx_dir / f"{name}.wav"
        assert f.is_file()
        assert f.read_bytes()[:4] == b"RIFF"

    assert pick_sfx_for_emotion("anger", "escalation") == "slash"
    assert pick_sfx_for_emotion("shock", "twist") == "riser"
    assert pick_sfx_for_emotion("sadness", "setup") == "heartbeat"

    m_path, bpm, lic = resolve_music_track("hype_beat", settings=cfg)
    assert m_path is not None and m_path.is_file()
    assert bpm > 80 and "CC0" in lic

    # 3. ASS + SRT captions for English styles and Hindi Devanagari Nirmala UI shaping
    job = _seed_voiced_job(tmp_path, cfg, "s3_cap_test")
    tl = build_timeline_from_script(job.job_id, preset_pack_id="action_hype", settings=cfg)
    script = NarrationScript.model_validate_json(get_studio3_job_dirs(job.job_id, cfg).script_json.read_text(encoding="utf-8"))
    for st in ("word_pop", "karaoke", "typewriter", "impact_shake", "character_color", "hormozi_pill", "hormozi", "mrbeast", "neon_cyber", "glass_box", "serif_editorial", "karaoke_yellow"):
        ass_p = tmp_path / f"{st}.ass"
        srt_p = tmp_path / f"{st}.srt"
        build_studio3_subtitles(
            script,
            tl.clips,
            cfg=CaptionRenderConfig(style=st, emojis=(st == "tiktok_pop"), character_colors={"Narrator": "#C1FB79"}),  # type: ignore[arg-type]
            width=1080,
            height=1920,
            ass_path=ass_p,
            srt_path=srt_p,
        )
        assert "Dialogue: 0," in ass_p.read_text(encoding="utf-8")
        assert srt_p.is_file()

    # Hindi Nirmala UI verification
    hi_script = script.model_copy(update={"language": "hi"})
    hi_script.lines[0].text = "असली ताकत अभी सामने आने वाली थी।"
    hi_script.lines[0].word_timings = [ScriptWordTiming(text="असली", start=0.0, end=0.5)]
    hi_ass = tmp_path / "hi.ass"
    build_studio3_subtitles(
        hi_script,
        tl.clips,
        cfg=CaptionRenderConfig(style="karaoke"),
        width=1080,
        height=1920,
        ass_path=hi_ass,
        srt_path=tmp_path / "hi.srt",
    )
    assert "Nirmala UI" in hi_ass.read_text(encoding="utf-8")


def test_real_ffmpeg_preview_final_and_hook_ab_render(tmp_path: Path) -> None:
    cfg = _test_settings(tmp_path)
    job = _seed_voiced_job(tmp_path, cfg, "s3_ffmpeg_ren")

    # 1. Fast low-res preview MP4
    prev_out = render_studio3_video(
        job.job_id,
        preview_mode=True,
        preset_pack_id="action_hype",
        aspect_ratio="9:16",
        end_card_text="Follow for Part 2",
        generate_cover=False,
        generate_post=False,
        settings=cfg,
    )
    assert prev_out.preview_mp4 and Path(prev_out.preview_mp4).is_file()
    prev_info = probe_media(Path(prev_out.preview_mp4))
    assert prev_info.width == 480 and prev_info.height == 854
    assert prev_info.has_audio is True
    assert prev_info.duration >= 3.5

    # 2. Full 1080x1920 MP4 + Cover + post.txt + Hook A/B variant
    from viralcut.studio3 import renderer as s3_ren

    # Avoid Windows TTS/network inside unit test for Hook B variant
    def _mock_synth(text, *, out_wav: Path, **kwargs):
        _write_tone_wav(out_wav, duration_sec=1.1)
        from viralcut.studio3.voice import Studio3VoiceResult

        return Studio3VoiceResult(
            wav_path=out_wav,
            duration=1.1,
            words=[ScriptWordTiming(text=text or "hook", start=0.0, end=1.1)],
            provider_id="kokoro_local",
            model_id="test",
            timing_kind="provider_exact",
        )

    orig_synth = s3_ren.synthesize
    s3_ren.synthesize = _mock_synth  # type: ignore[assignment]
    try:
        final_out = render_studio3_video(
            job.job_id,
            preview_mode=False,
            preset_pack_id="dark_revenge",
            aspect_ratio="9:16",
            fps=30,
            parallax_25d=True,
            hook_variant_indices=[1],
            generate_cover=True,
            generate_post=True,
            settings=cfg,
        )
    finally:
        s3_ren.synthesize = orig_synth  # type: ignore[assignment]

    assert final_out.final_mp4 and Path(final_out.final_mp4).is_file()
    fin_info = probe_media(Path(final_out.final_mp4))
    assert fin_info.width == 1080 and fin_info.height == 1920
    assert fin_info.has_audio is True
    assert fin_info.duration >= 3.5

    assert final_out.cover_path and Path(final_out.cover_path).is_file()
    assert final_out.post_txt_path and Path(final_out.post_txt_path).is_file()
    assert "Source: Obsidian Gate" in Path(final_out.post_txt_path).read_text(encoding="utf-8")
    assert len(final_out.hook_variants) == 1
    assert Path(final_out.hook_variants[0].mp4_path).is_file()


def test_section10_extras_and_fastapi_routes_phases4_to_7(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _test_settings(tmp_path)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(cfg.app_data_dir))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(cfg.cache_dir))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", cfg.database_url)
    reset_settings_cache()

    job = _seed_voiced_job(tmp_path, cfg, "s3_extras_1")
    ep2 = duplicate_studio3_job(job.job_id, new_name="Obsidian Gate Ch 2", settings=cfg)
    assert ep2 is not None and ep2.job_id != job.job_id

    cont = get_series_continuity(ep2.job_id, settings=cfg)
    assert cont["suggested_part_number"] >= 2
    assert "crimson sky" in cont["previously_on_line"]

    cov = generate_cover_image(job.job_id, title_text="SHADOW AWAKENS", settings=cfg)
    assert cov.is_file()
    pack, ptxt = generate_post_pack(job.job_id, settings=cfg)
    assert len(pack.title_options) == 3 and ptxt.is_file()

    # Retention check warns on >3s hold without throwing
    tl = build_timeline_from_script(job.job_id, settings=cfg)
    tl.clips[0].duration = 4.2
    warns = run_retention_check(job.job_id, timeline=tl, settings=cfg)
    assert any(w.code == "long_static_hold" for w in warns)

    # Long chapter splitter
    for extra_i in range(4, 24):
        job.panels.append(job.panels[0].model_copy(update={"id": f"p{extra_i:03d}", "order": extra_i - 1}))
    save_studio3_job(job, cfg)
    parts = suggest_chapter_parts(job.job_id, max_parts=3, settings=cfg)
    assert len(parts) >= 2

    # Performance log summary
    record_performance_entry(
        PerformanceEntry(
            id="perf1",
            job_id=job.job_id,
            title="Obsidian Gate",
            preset="hype",
            preset_pack_id="action_hype",
            views=14500,
            avg_watch_sec=36.0,
            retention_pct=82.0,
        ),
        cfg,
    )
    perf_sum = summarize_performance_log(cfg)
    assert perf_sum["by_preset"][0]["avg_views"] == 14500

    # FastAPI routes
    app = create_app()
    app.dependency_overrides[get_current_settings] = lambda: cfg
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/studio3/preset-packs").status_code == 200
            r_tl = client.post(
                f"/api/v1/studio3/jobs/{job.job_id}/timeline/build",
                json={"preset_pack_id": "comedy", "aspect_ratio": "1:1"},
            )
            assert r_tl.status_code == 200
            assert r_tl.json()["timeline"]["aspect_ratio"] == "1:1"

            assert client.post(f"/api/v1/studio3/jobs/{job.job_id}/cover", json={"title_text": "TEST"}).status_code == 200
            assert client.post(f"/api/v1/studio3/jobs/{job.job_id}/post-pack").status_code == 200
            assert client.get(f"/api/v1/studio3/jobs/{job.job_id}/output/cover.jpg").status_code == 200
            assert client.get(f"/api/v1/studio3/jobs/{job.job_id}/output/post.txt").status_code == 200
            assert client.get(f"/api/v1/studio3/jobs/{job.job_id}/chapter-splits").status_code == 200
            assert client.post(f"/api/v1/studio3/jobs/{job.job_id}/duplicate").status_code == 200
            assert client.get("/api/v1/studio3/performance").json()["by_preset"][0]["preset"] == "hype"
    finally:
        reset_settings_cache()


def test_render_8clip_mixed_concat_xfade_action_hype(tmp_path: Path) -> None:
    """Regression test: 8-clip chunk mixing concat + xfade + punch_zoom + shake + impact_frame + GPU encode."""
    cfg = _test_settings(tmp_path)
    job = _seed_voiced_job(tmp_path, cfg, "s3_8clip_xfade")
    dirs = get_studio3_job_dirs(job.job_id, cfg)

    # Expand to 8 panels & 8 voiced script beats so chunk_00 has 8 shots (matching chunk_size=8)
    for idx in range(4, 9):
        p_path = dirs.panels_dir / f"p{idx:03d}.jpg"
        cv2.imwrite(str(p_path), _draw_panel(900, 1400, (40 + idx * 20, 70 + idx * 10, 120), f"SCENE {idx}"))
        job.panels.append(
            PanelRecord(
                id=f"p{idx:03d}",
                order=idx - 1,
                filename=f"p{idx:03d}.jpg",
                raw_path=str(p_path),
                panel_path=str(p_path),
                width=900,
                height=1400,
                kept=True,
            )
        )
    save_studio3_job(job, cfg)

    script = NarrationScript.model_validate_json(dirs.script_json.read_text(encoding="utf-8"))
    for idx in range(4, 9):
        lid = f"line_{idx}"
        wp = dirs.audio_dir / f"{lid}.wav"
        _write_tone_wav(wp, duration_sec=1.25)
        txt = f"Beat {idx} explodes across the battlefield right now."
        toks = txt.split()
        step = 1.25 / len(toks)
        script.lines.append(
            ScriptBeat(
                id=lid,
                order=idx - 1,
                role="escalation",
                text=txt,
                panel_ids=[f"p{idx:03d}"],
                speaker="Narrator",
                emotion="hype",
                pause_after_sec=0.14,
                audio_path=str(wp),
                audio_duration=1.25,
                word_timings=[
                    ScriptWordTiming(text=w, start=round(k * step, 3), end=round((k + 1) * step, 3))
                    for k, w in enumerate(toks)
                ],
                timing_kind="provider_exact",
                tts_provider="kokoro_local",
            )
        )
    save_script(job.job_id, script, cfg)

    tl = build_timeline_from_script(job.job_id, preset_pack_id="action_hype", settings=cfg)
    assert len(tl.clips) == 8

    # Force exact mixed concat + xfade + motion + impact pattern that triggered -22 EINVAL
    motions = ["punch_zoom", "punch_zoom", "shake", "ken_burns", "pan_vertical", "punch_zoom", "ken_burns", "shake"]
    tx_in = ["cut", "cut", "slide", "cut", "flash", "zoom_through", "cut", "cut"]
    for i, clip in enumerate(tl.clips):
        clip.motion = motions[i]  # type: ignore[assignment]
        clip.transition_in = tx_in[i]  # type: ignore[assignment]
        if i == 1:
            clip.vfx = "impact_frame"  # type: ignore[assignment]
        elif i == 3:
            clip.vfx = "bw_to_color"  # type: ignore[assignment]
    dirs.timeline_json.write_text(tl.model_dump_json(indent=2), encoding="utf-8")

    out = render_studio3_video(
        job.job_id,
        preview_mode=False,
        fps=30,
        parallax_25d=tl.parallax_25d,
        generate_cover=False,
        generate_post=False,
        settings=cfg,
    )
    assert out.final_mp4 and Path(out.final_mp4).is_file()
    info = probe_media(Path(out.final_mp4))
    assert info.width == 1080 and info.height == 1920
    assert info.has_audio is True
    assert info.duration >= 8.0


def test_chronological_panel_sync_and_expanded_transitions(tmp_path: Path) -> None:
    """Verify beats stay in reading order, sub-cuts never steal future beat panels, and all 18 transitions resolve."""
    from typing import get_args
    from viralcut.fx.transitions import resolve_xfade_name
    from viralcut.studio3.renderer import _STUDIO3_TX_TO_XFADE
    from viralcut.studio3.schemas import TransitionEffect
    from viralcut.studio3.scriptwriter import _enforce_chronological_panel_sync

    # 1. Every Studio 3 TransitionEffect maps to a valid xfade transition (or None for cut)
    all_tx = get_args(TransitionEffect)
    assert len(all_tx) >= 16
    for tx in all_tx:
        xf_key = _STUDIO3_TX_TO_XFADE[tx]
        if tx == "cut":
            assert resolve_xfade_name(xf_key) is None
        else:
            assert resolve_xfade_name(xf_key) is not None, f"{tx} -> {xf_key} missing in XFADE_TRANSITION_MAP"

    # 2. Out-of-order beats get clamped to chronological panel reading order
    valid_ids = ["p001", "p002", "p003", "p004"]
    beats = [
        ScriptBeat(id="l1", order=0, role="hook", text="Hook", panel_ids=["p001"]),
        ScriptBeat(id="l2", order=1, role="setup", text="Setup", panel_ids=["p003"]),
        ScriptBeat(id="l3", order=2, role="escalation", text="Later", panel_ids=["p002"]),
        ScriptBeat(id="l4", order=3, role="cliffhanger", text="End", panel_ids=["p004"]),
    ]
    _enforce_chronological_panel_sync(beats, valid_ids)
    assert beats[1].panel_ids == ["p003"]
    assert beats[2].panel_ids == ["p003"]  # never jumps backwards to p002
    assert beats[3].panel_ids == ["p004"]

    # 3. build_timeline_from_script never steals the next beat's panel on long >3s holds
    cfg = _test_settings(tmp_path)
    job = _seed_voiced_job(tmp_path, cfg, "s3_sync_check")
    dirs = get_studio3_job_dirs(job.job_id, cfg)
    script = NarrationScript.model_validate_json(dirs.script_json.read_text(encoding="utf-8"))
    # Beat 0 is 3.8s (triggers 2 sub-cuts) on p001, Beat 1 is on p002
    script.lines[0].panel_ids = ["p001"]
    script.lines[0].audio_duration = 3.8
    script.lines[1].panel_ids = ["p002"]
    script.lines[2].panel_ids = ["p003"]
    save_script(job.job_id, script, cfg)

    tl = build_timeline_from_script(job.job_id, preset_pack_id="action_hype", settings=cfg)
    beat0_panels = {c.panel_id for c in tl.clips if c.beat_id == script.lines[0].id}
    assert beat0_panels == {"p001"}, f"Beat 0 stole future panel: {beat0_panels}"
    # Auto-applied transitions include non-cut transitions
    assert any(c.transition_in != "cut" for c in tl.clips)

    # 4. Dynamic ONNX provider detection never fails cleanly
    from viralcut.core.resources import get_onnx_execution_providers
    providers = get_onnx_execution_providers()
    assert "CPUExecutionProvider" in providers
