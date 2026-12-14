"""Comprehensive tests for ClipCat AI's Keyframes, Effects Library, Audio Beats,
15 Content Profiles, Autonomous AI Director, Retention Engine, and Real FFmpeg Renders.
"""

from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.config import reset_settings_cache
from viralcut.core.ffmpeg import resolve_ffmpeg
from viralcut.core.schemas import CandidateClip, Transcript, TranscriptSegment, TranscriptWord
from viralcut.core.security import auth_rate_limiter
from viralcut.editing.captions import CaptionConfig, build_caption_track, write_ass
from viralcut.editing.punch_in import PunchInConfig, build_punch_in_crop_filter
from viralcut.editing.render import ClipRenderRequest, RenderConfig, render_clip
from viralcut.fx.ai_director import ClipTimelinePlan, TimelineEffectEvent, ai_direct_clip
from viralcut.fx.audio_analysis import analyze_wav_beats
from viralcut.fx.keyframes import (
    Keyframe,
    KeyframeTrack,
    apply_easing,
    compile_ffmpeg_expr,
    duplicate_keyframe,
    evaluate_keyframe_track,
    keyframe_preset_track,
    reverse_keyframe_track,
    snap_keyframes_to_markers,
)
from viralcut.fx.profiles import CONTENT_PROFILES, detect_content_profile
from viralcut.fx.registry import (
    EFFECT_REGISTRY,
    check_effect_compatibility,
    list_effects,
    validate_effect_params,
)
from viralcut.ingest.probe import probe_media
from viralcut.intelligence.retention import (
    evaluate_clip_retention,
    refine_clip_boundaries_for_retention,
)
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.stage import PipelineContext
from viralcut.core.cache import StageCache


def _make_synthetic_video(path: Path, *, duration: float = 4.0, width: int = 360, height: int = 640) -> None:
    """Create a real playable test MP4 with audio tone using FFmpeg lavfi."""
    ff = str(resolve_ffmpeg().path)
    cmd = [
        ff,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate=30:duration={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=44100:duration={duration}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    ]
    subprocess.run(cmd, check=True, timeout=30)


def _make_beat_wav(path: Path, *, bpm: float = 120.0, duration: float = 4.0, sr: int = 16000) -> None:
    """Create a deterministic PCM WAV with drum impulses at exact BPM intervals."""
    t = np.linspace(0, duration, int(sr * duration), endpoint=False, dtype=np.float32)
    sig = np.zeros_like(t)
    period = 60.0 / bpm
    beat_t = 0.25
    while beat_t < duration - 0.1:
        idx = int(beat_t * sr)
        burst_len = min(int(0.08 * sr), len(sig) - idx)
        decay = np.exp(-np.linspace(0, 6, burst_len, dtype=np.float32))
        sig[idx : idx + burst_len] += 0.85 * np.sin(2 * math.pi * 110.0 * np.arange(burst_len) / sr) * decay
        beat_t += period
    pcm = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


# ---------------------------------------------------------------------------
# 1. Registry, Validation & Keyframe Math
# ---------------------------------------------------------------------------
def test_registry_categories_validation_and_compatibility() -> None:
    cats = {e.category for e in EFFECT_REGISTRY.values()}
    assert {
        "transitions",
        "text_captions",
        "camera_motion",
        "speed_time",
        "visual_fx",
        "color_grade",
        "motion_graphics",
        "masks",
        "social_engagement",
        "audio_reactive",
    }.issubset(cats)

    assert len(list_effects(category="transitions")) >= 20
    assert len(list_effects(query="glitch")) >= 2

    clamped = validate_effect_params("vfx_blur", {"intensity": 9.9})
    assert clamped["intensity"] == 1.0
    ok, why = check_effect_compatibility("vfx_glitch", [], profile_id="documentary")
    assert ok is False and "documentary" in (why or "")
    ok_conflict, _ = check_effect_compatibility("cam_shake", ["speed_freeze"], profile_id="gaming")
    assert ok_conflict is False
    for shake_eid in ("cam_shake", "cam_handheld", "cam_drift", "aud_beat_shake"):
        assert EFFECT_REGISTRY[shake_eid].ai_rules.allow_auto is False
        assert EFFECT_REGISTRY[shake_eid].ai_rules.requires_confirmation is True


def test_keyframe_interpolation_looping_snap_and_ffmpeg_compile() -> None:
    tr = KeyframeTrack(
        id="z",
        property="crop_zoom",
        loop_mode="pingpong",
        keyframes=[
            Keyframe(t=0.0, value=1.0, easing="linear"),
            Keyframe(t=1.0, value=1.5, easing="cubic_bezier", bezier=(0.25, 0.1, 0.25, 1.0)),
            Keyframe(t=2.0, value=1.0, easing="hold"),
        ],
    )
    assert math.isclose(evaluate_keyframe_track(tr, 0.5), 1.25, abs_tol=1e-4)
    assert evaluate_keyframe_track(tr, 1.5) > 1.0
    # Ping-pong at t=3.0 mirrors t=1.0
    assert math.isclose(evaluate_keyframe_track(tr, 3.0), evaluate_keyframe_track(tr, 1.0), abs_tol=1e-4)
    assert apply_easing(0.5, "hold") == 0.0

    snapped = snap_keyframes_to_markers(tr, [0.0, 1.05, 2.02], tolerance=0.1)
    assert snapped.keyframes[1].t == 1.05
    assert len(duplicate_keyframe(tr, 0, offset=0.25).keyframes) == 4
    rev = reverse_keyframe_track(keyframe_preset_track("slow_push_in", start=0.0, end=2.0))
    assert rev.keyframes[0].value > rev.keyframes[-1].value

    expr = compile_ffmpeg_expr(tr)
    assert "if(between(" in expr and "mod(" in expr


def test_eased_punch_in_preserves_substring_and_adds_easing() -> None:
    f = build_punch_in_crop_filter(PunchInConfig(zoom=1.15, start=2.0, duration=3.0, ease_duration=0.35), 1080, 1920)
    assert "crop=w='if(between(t,2.00,5.00)" in f
    assert "iw/1.150" in f
    assert "cos(PI*" in f


# ---------------------------------------------------------------------------
# 2. 15 Content Profiles, Beat Detection, AI Restraint & Retention
# ---------------------------------------------------------------------------
def test_15_profiles_and_ai_director_restraint(tmp_path: Path) -> None:
    assert len(CONTENT_PROFILES) == 15

    wav = tmp_path / "beats.wav"
    _make_beat_wav(wav, bpm=120.0, duration=4.0)
    audio_res = analyze_wav_beats(wav)
    assert len(audio_res.beats) >= 4
    assert 95.0 <= audio_res.bpm <= 145.0

    # Educational stat spike -> triggers stat counter
    words_edu = [
        TranscriptWord(text="Wait", start=0.1, end=0.4),
        TranscriptWord(text="our", start=0.5, end=0.7),
        TranscriptWord(text="growth", start=0.8, end=1.1),
        TranscriptWord(text="hit", start=1.2, end=1.4),
        TranscriptWord(text="85%", start=1.5, end=2.0),
        TranscriptWord(text="today.", start=2.1, end=2.5),
    ]
    edu_plan = ai_direct_clip(
        clip_id="c_edu",
        clip_start=0.0,
        clip_end=6.0,
        words=words_edu,
        transcript_text="Wait our growth hit 85% today.",
        audio_analysis=audio_res,
        profile_override="educational",
    )
    assert any(ev.effect_id == "gfx_stat_counter" for ev in edu_plan.events)

    # Emotional/solemn clip -> AI restrains from glitch/shake/meme badges
    solemn_plan = ai_direct_clip(
        clip_id="c_emo",
        clip_start=0.0,
        clip_end=6.0,
        words=[TranscriptWord(text="honestly", start=0.2, end=0.7), TranscriptWord(text="grief", start=1.0, end=1.6)],
        transcript_text="Honestly dealing with grief and painful loss taught me patience.",
        audio_analysis=audio_res,
    )
    assert not any(ev.effect_id in ("vfx_glitch", "cam_shake", "soc_comic_impact") for ev in solemn_plan.events)
    assert len(solemn_plan.rejected_notes) >= 1

    # Auto-profile classifier detects podcast on multi-speaker text
    prof, _ = detect_content_profile("Welcome to the podcast episode guest", duration=30.0, speaker_count=2)
    assert prof.id == "podcast"

    # Retention boundaries trim dead air > 0.35s
    rs, re_end = refine_clip_boundaries_for_retention(0.0, 12.0, [
        TranscriptWord(text="Hello", start=2.0, end=2.4),
        TranscriptWord(text="world", start=2.5, end=2.9),
        TranscriptWord(text="everyone", start=3.0, end=3.4),
        TranscriptWord(text="here", start=3.5, end=3.9),
        TranscriptWord(text="is", start=4.0, end=4.3),
        TranscriptWord(text="done.", start=4.4, end=4.9),
    ])
    assert rs >= 1.8
    assert re_end <= 6.0
    diag = evaluate_clip_retention(start=rs, end=re_end, words=words_edu, rule_scores={"hook": 0.8, "completeness": 0.9}, audio_analysis=audio_res)
    assert 0.0 <= diag.composite_retention <= 1.0


# ---------------------------------------------------------------------------
# 3. Real FFmpeg Render with Keyframes, Transitions, Particles, Overlays & Captions
# ---------------------------------------------------------------------------
def test_real_ffmpeg_render_with_timeline_plan_and_xfade(tmp_path: Path) -> None:
    src = tmp_path / "src.mp4"
    _make_synthetic_video(src, duration=4.0, width=360, height=640)
    out_mp4 = tmp_path / "rendered.mp4"
    ass_path = tmp_path / "subs.ass"

    words = [
        TranscriptWord(text="HELLO", start=0.2, end=0.8),
        TranscriptWord(text="WORLD", start=0.9, end=1.6),
        TranscriptWord(text="CLIPCAT", start=2.0, end=2.8),
    ]
    cap_cfg = CaptionConfig(karaoke=True, font_size=44, highlight_colour="&H0000FFFF")
    track = build_caption_track(words, 0.0, 3.8, config=cap_cfg)
    write_ass(ass_path, track, config=cap_cfg, animation="slide_up")

    tl = ClipTimelinePlan(
        clip_id="c1",
        profile_id="talking_head",
        color_look="cinematic",
        transition_in="fade",
        transition_out="fade",
        transition_between_cuts="cross_dissolve",
        beat_markers=[0.5, 1.0, 1.5, 2.0, 2.5],
        bpm=120.0,
        keyframe_tracks=[keyframe_preset_track("smooth_punch_in", start=0.3, end=2.2, intensity=0.6)],
        events=[
            TimelineEffectEvent(
                id="ev_bar",
                effect_id="gfx_progress_bar",
                category="motion_graphics",
                start=0.0,
                end=3.8,
                intensity=0.85,
                params={"color": "#C1FB79"},
            ),
            TimelineEffectEvent(
                id="ev_badge",
                effect_id="gfx_lower_third",
                category="motion_graphics",
                start=0.4,
                end=2.4,
                intensity=0.8,
                params={"text": "PRO CREATOR", "color": "#C1FB79"},
            ),
            TimelineEffectEvent(
                id="ev_spark",
                effect_id="vfx_particles_sparkles",
                category="visual_fx",
                start=0.2,
                end=2.0,
                intensity=0.6,
            ),
            TimelineEffectEvent(
                id="ev_beat",
                effect_id="aud_beat_zoom",
                category="audio_reactive",
                start=0.0,
                end=3.8,
                intensity=0.5,
            ),
        ],
    )

    cfg = RenderConfig(width=360, height=640, fps=30.0, preset="ultrafast", crf=26, thumbnail=False)
    req = ClipRenderRequest(
        clip_id="c1",
        index=0,
        source_path=src,
        in_point=0.0,
        out_point=3.8,
        caption_ass_path=ass_path,
        output_path=out_mp4,
        has_audio=True,
        keep_ranges=[(0.0, 1.8), (2.0, 3.8)],  # exercises multi-segment xfade + acrossfade!
        timeline_plan=tl,
        cache_dir=tmp_path / "cache",
    )
    res = render_clip(req, config=cfg)
    assert res.output_path.is_file()
    assert res.output_path.stat().st_size > 4000
    info = probe_media(res.output_path)
    assert info.width == 360 and info.height == 640
    assert info.has_audio is True
    assert info.duration > 2.5


def test_real_ffmpeg_speed_reverse_and_optical_flow(tmp_path: Path) -> None:
    src = tmp_path / "src_spd.mp4"
    _make_synthetic_video(src, duration=2.5, width=360, height=640)

    # 1. Slow-motion with optical flow minterpolate + chained atempo
    out_slow = tmp_path / "slow.mp4"
    tl_slow = ClipTimelinePlan(
        clip_id="s1",
        events=[
            TimelineEffectEvent(
                id="sp1",
                effect_id="speed_slow_mo",
                category="speed_time",
                start=0.2,
                end=1.4,
                intensity=0.7,
                params={"rate": 0.45, "optical_flow": True},
            )
        ],
    )
    res_slow = render_clip(
        ClipRenderRequest(
            clip_id="s1",
            index=0,
            source_path=src,
            in_point=0.0,
            out_point=2.2,
            output_path=out_slow,
            has_audio=True,
            timeline_plan=tl_slow,
            cache_dir=tmp_path / "cache",
        ),
        config=RenderConfig(width=360, height=640, fps=30.0, preset="ultrafast", crf=27, burn_captions=False, thumbnail=False),
    )
    assert res_slow.output_path.is_file()
    info_slow = probe_media(res_slow.output_path)
    assert info_slow.duration > 2.8  # stretched beyond original 2.2s
    assert info_slow.has_audio is True

    # 2. Reverse playback preserving A/V sync
    out_rev = tmp_path / "rev.mp4"
    tl_rev = ClipTimelinePlan(
        clip_id="r1",
        events=[
            TimelineEffectEvent(
                id="rv1",
                effect_id="speed_reverse",
                category="speed_time",
                start=0.2,
                end=1.6,
                intensity=0.8,
            )
        ],
    )
    res_rev = render_clip(
        ClipRenderRequest(
            clip_id="r1",
            index=0,
            source_path=src,
            in_point=0.0,
            out_point=2.0,
            output_path=out_rev,
            has_audio=True,
            timeline_plan=tl_rev,
            cache_dir=tmp_path / "cache",
        ),
        config=RenderConfig(width=360, height=640, fps=30.0, preset="ultrafast", crf=27, burn_captions=False, thumbnail=False),
    )
    assert res_rev.output_path.is_file()
    assert probe_media(res_rev.output_path).has_audio is True


# ---------------------------------------------------------------------------
# 4. API End-to-End Test (/effects, /profiles, /beats, /edit-plan, /preview-render)
# ---------------------------------------------------------------------------
def test_effects_api_endpoints_and_exact_preview_render(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "boss@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "SuperAdminPass99!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(tmp_db_url)

    src = tmp_path / "clip_src.mp4"
    _make_synthetic_video(src, duration=3.0, width=360, height=640)

    with get_session_factory(tmp_db_url)() as s:
        admin_user = db_ops.get_user_by_email(s, "boss@clipcat.ai")
        assert admin_user is not None
        proj = db_ops.create_project(s, user_id=admin_user.id, name="FX API Test", source_path=str(src), source_hash="fxhash123")
        proj.status = "ready"
        db_ops.update_project_media(s, proj.id, {"duration": 3.0, "width": 360, "height": 640, "has_audio": True})
        db_ops.save_candidates(s, proj.id, [CandidateClip(id="c1", start=0.0, end=2.8, text="Growth hit 95% today!")])
        s.commit()
        pid = proj.id

    # Seed transcript into cache
    cache = StageCache(tmp_path / "cache")
    ctx = PipelineContext(project_id=pid, source_path=src, source_hash="fxhash123", cache=cache, database_url=tmp_db_url)
    t_stage = TranscriptionStage(cache=cache, database_url=tmp_db_url)
    cache.set(
        t_stage.cache_key(ctx),
        TranscriptResult(
            transcript=Transcript(
                language="en",
                source_hash="fxhash123",
                segments=[
                    TranscriptSegment(
                        id=0,
                        start=0.1,
                        end=2.6,
                        text="Growth hit 95% today!",
                        words=[
                            TranscriptWord(text="Growth", start=0.1, end=0.5),
                            TranscriptWord(text="hit", start=0.6, end=0.9),
                            TranscriptWord(text="95%", start=1.0, end=1.6),
                            TranscriptWord(text="today!", start=1.7, end=2.4),
                        ],
                    )
                ],
            )
        ).as_dict(),
    )

    tc = TestClient(create_app())

    assert len(tc.get("/api/v1/effects").json()) >= 50
    assert len(tc.get("/api/v1/profiles").json()) == 15

    beats_res = tc.post(f"/api/v1/projects/{pid}/clips/c1/beats")
    assert beats_res.status_code == 200
    assert "bpm" in beats_res.json()

    ep_res = tc.get(f"/api/v1/projects/{pid}/clips/c1/edit-plan")
    assert ep_res.status_code == 200
    plan_data = ep_res.json()["plan"]
    assert "retention" in ep_res.json()

    # Save edited plan
    save_res = tc.put(f"/api/v1/projects/{pid}/clips/c1/edit-plan", json=plan_data)
    assert save_res.status_code == 200
    assert save_res.json()["saved"] is True

    # Reject incompatible glitch inside documentary profile
    bad_plan = {
        **plan_data,
        "profile_id": "documentary",
        "events": [
            {
                "id": "bad1",
                "effect_id": "vfx_glitch",
                "category": "visual_fx",
                "start": 0.2,
                "end": 0.6,
                "intensity": 0.7,
                "direction": "left",
                "params": {},
                "keyframes": [],
                "source": "manual",
                "reason": "test",
                "requires_confirmation": True,
                "confirmed": True,
                "enabled": True,
            }
        ],
    }
    assert tc.put(f"/api/v1/projects/{pid}/clips/c1/edit-plan", json=bad_plan).status_code == 400

    # Render exact 480p before & after previews and stream them
    for mode in ("before", "after"):
        pr = tc.post(
            f"/api/v1/projects/{pid}/clips/c1/preview-render",
            json={"mode": mode, "platform": "tiktok", "caption_style": "hormozi", "burn_captions": True},
        )
        assert pr.status_code == 200
        assert pr.json()["ready"] is True
        dl = tc.get(f"/api/v1/projects/{pid}/clips/c1/preview-render?mode={mode}")
        assert dl.status_code == 200
        assert len(dl.content) > 3000
