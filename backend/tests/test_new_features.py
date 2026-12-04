"""Unit and integration tests for newly implemented ClipCat AI features."""

from __future__ import annotations

import math
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.schemas import (
    ClipEditInstruction,
    EditPlan,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from viralcut.editing.captions import (
    CaptionConfig,
    CaptionLine,
    CaptionLineWord,
    CaptionTrack,
    caption_config_for_platform,
)
from viralcut.editing.render import (
    HookOverlayConfig,
    WatermarkConfig,
    build_hook_overlay_filter,
    build_watermark_filter,
    resolve_platform_dimensions,
)
from viralcut.editing.translator import (
    get_translation_capabilities,
    translate_caption_track,
    translate_texts,
)
from viralcut.fx.music_gen import (
    BUILTIN_MUSIC_TRACKS,
    ensure_audio_library,
    get_music_track_path,
    get_sfx_dir,
)
from viralcut.projects import db as db_ops
from viralcut.projects.db import get_session_factory, init_db
from viralcut.publishing.social import create_social_export_zip
from viralcut.transcription.diarize import diarize_transcript


@pytest.fixture()
def client(tmp_db_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from viralcut.core.config import reset_settings_cache
    from viralcut.core.security import auth_rate_limiter

    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_TEMP_DIR", str(tmp_path / "tmp"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "admin@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "AdminTestPass123!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(tmp_db_url)
    app = create_app()
    tc = TestClient(app)
    assert (
        tc.post(
            "/api/v1/auth/login",
            json={"email": "admin@clipcat.ai", "password": "AdminTestPass123!"},
        ).status_code
        == 200
    )
    return tc


# ---------------------------------------------------------------------------
# Procedural Music & SFX
# ---------------------------------------------------------------------------
def test_procedural_audio_library_generation(tmp_path: Path) -> None:
    music_dir, sfx_dir = ensure_audio_library(tmp_path)
    music_path = get_music_track_path(tmp_path, "lofi_chill")
    assert music_path is not None
    assert music_path.is_file()
    with wave.open(str(music_path), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == 48000
        assert wf.getnframes() > 48000

    sfx_resolved = get_sfx_dir(tmp_path)
    assert sfx_resolved.is_dir()
    assert any(sfx_resolved.glob("*.wav"))
    assert len(BUILTIN_MUSIC_TRACKS) >= 4
    assert music_dir.is_dir()


# ---------------------------------------------------------------------------
# Multi-Platform, Hook Text Overlay, Watermark, Caption Scaling
# ---------------------------------------------------------------------------
def test_platform_dimensions_and_caption_scaling() -> None:
    assert resolve_platform_dimensions("tiktok") == (1080, 1920, "9:16")
    assert resolve_platform_dimensions("instagram_post") == (1080, 1080, "1:1")
    assert resolve_platform_dimensions("youtube") == (1920, 1080, "16:9")

    base = CaptionConfig()
    cfg_916 = caption_config_for_platform(base, 1080, 1920, raise_for_low_face=True)
    cfg_169 = caption_config_for_platform(base, 1920, 1080, raise_for_low_face=False)
    assert cfg_916.margin_v > cfg_169.margin_v
    assert cfg_916.play_res_x == 1080
    assert cfg_169.play_res_x == 1920
    assert cfg_169.max_chars_per_line > cfg_916.max_chars_per_line


def test_watermark_and_hook_overlay_filters(tmp_path: Path) -> None:
    logo = tmp_path / "logo brand.png"
    logo.write_bytes(b"png")
    wm = WatermarkConfig(logo_path=logo, position="bottom-right", opacity=0.65, scale=0.15)
    wm_filter = build_watermark_filter(wm, width=1080, height=1920)
    assert "movie=" in wm_filter
    assert "colorchannelmixer=aa=0.65" in wm_filter
    assert "overlay=" in wm_filter

    hook = HookOverlayConfig(text="WAIT FOR THE ENDING: 100% TRUTH", duration=3.0)
    hook_filter = build_hook_overlay_filter(hook, width=1080)
    assert "drawtext=" in hook_filter
    assert "between(t\\,0\\,3.00)" in hook_filter
    assert "WAIT FOR THE ENDING\\:" in hook_filter


def test_clip_edit_instruction_new_fields() -> None:
    inst = ClipEditInstruction(
        clip_id="c1",
        in_point=0.0,
        out_point=15.0,
        tracking_mode="motion",
        fallback_reason="No face detected; using motion region tracker",
        hook_text="Wait until you hear this!",
        framing_mode="blurred_fit",
        caption_safe_margin_v=140,
    )
    plan = EditPlan(
        source_hash="abc123",
        clips=[inst],
    )
    dumped = plan.model_dump()
    assert dumped["clips"][0]["tracking_mode"] == "motion"
    assert dumped["clips"][0]["framing_mode"] == "blurred_fit"
    assert dumped["source_hash"] == "abc123"


# ---------------------------------------------------------------------------
# Translation & Diarization
# ---------------------------------------------------------------------------
def test_translation_capabilities_and_fallback() -> None:
    caps = get_translation_capabilities()
    assert "es" in caps.supported_languages

    out, engine = translate_texts(["Hello world"], "en", source_lang="en")
    assert out == ["Hello world"]
    assert engine == "identity"

    track = CaptionTrack(
        clip_start=0.0,
        clip_end=4.0,
        lines=[
            CaptionLine(
                start=0.0,
                end=2.0,
                words=[CaptionLineWord(text="Hello world", start=0.0, end=2.0)],
            )
        ],
    )
    t_track, _ = translate_caption_track(track, "es", source_lang="en", bilingual=True)
    assert len(t_track.lines) == 1


def test_acoustic_diarization_two_speakers(tmp_path: Path) -> None:
    wav_path = tmp_path / "audio.wav"
    sr = 16000
    dur = 8.0
    t = np.linspace(0, dur, int(sr * dur), endpoint=False)
    sig = np.zeros_like(t)
    # Segments 0,2 at low pitch (220Hz), segments 1,3 at high pitch (880Hz)
    for i in range(4):
        s_i = int(i * 2.0 * sr)
        e_i = int((i * 2.0 + 1.8) * sr)
        freq = 220.0 if i % 2 == 0 else 1100.0
        sig[s_i:e_i] = 0.5 * np.sin(2.0 * math.pi * freq * t[s_i:e_i])
    pcm = (sig * 32767).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())

    transcript = Transcript(
        language="en",
        segments=[
            TranscriptSegment(
                id=i,
                start=i * 2.0,
                end=i * 2.0 + 1.8,
                text=f"Turn {i}",
                words=[TranscriptWord(text="Turn", start=i * 2.0, end=i * 2.0 + 0.5)],
            )
            for i in range(4)
        ],
    )
    res = diarize_transcript(transcript, audio_path=wav_path, max_speakers=2)
    assert res.speaker_count >= 2
    assert len(res.segments) == 4


# ---------------------------------------------------------------------------
# Publishing ZIP Bundle
# ---------------------------------------------------------------------------
def test_social_export_zip_creation(tmp_path: Path) -> None:
    clip = tmp_path / "clip_00.mp4"
    clip.write_bytes(b"fake_mp4")
    zip_out = tmp_path / "bundle.zip"
    created = create_social_export_zip(
        zip_path=zip_out,
        project_name="Demo",
        output_paths=[str(clip)],
        metadata={"platform": "tiktok"},
    )
    assert created.is_file()
    import zipfile

    with zipfile.ZipFile(created, "r") as zf:
        names = zf.namelist()
        assert "clip_00.mp4" in names
        assert "post_pack.json" in names


# ---------------------------------------------------------------------------
# API Integration Tests for New Endpoints
# ---------------------------------------------------------------------------
def test_api_platforms_audio_translation_endpoints(client: TestClient) -> None:
    res = client.get("/api/v1/platforms")
    assert res.status_code == 200
    assert "tiktok" in res.json()

    lib = client.get("/api/v1/audio/library")
    assert lib.status_code == 200
    assert len(lib.json()["tracks"]) >= 4

    track_wav = client.get("/api/v1/audio/library/lofi_chill")
    assert track_wav.status_code == 200
    assert track_wav.headers["content-type"].startswith("audio/")

    trans = client.get("/api/v1/translation/status")
    assert trans.status_code == 200
    assert "supported_languages" in trans.json()


def test_api_analytics_branding_publishing_lifecycle(client: TestClient, tmp_path: Path) -> None:
    proj = client.post("/api/v1/projects", json={"name": "Studio Test"}).json()
    pid = proj["id"]

    # Branding PUT/GET
    upd = client.put(
        f"/api/v1/projects/{pid}/branding",
        json={"brand_color": "#ff0055", "speech_cleanup": True, "music_track": "lofi_chill"},
    )
    assert upd.status_code == 200
    assert upd.json()["brand_color"] == "#ff0055"
    assert upd.json()["speech_cleanup"] is True

    # Analytics CRUD + summary
    log_res = client.post(
        "/api/v1/analytics",
        json={
            "project_id": pid,
            "clip_id": "clip_00",
            "platform": "tiktok",
            "caption_style": "bold_hook",
            "duration": 28.0,
            "views": 5000,
            "likes": 620,
            "is_winner": True,
        },
    )
    assert log_res.status_code == 201
    rec_id = log_res.json()["id"]

    summary = client.get("/api/v1/analytics/summary").json()
    assert summary["total_views"] >= 5000
    assert summary["top_platform"] == "tiktok"
    assert summary["preferred_duration"] is not None

    assert client.delete(f"/api/v1/analytics/{rec_id}").status_code == 204

    # Publishing Accounts
    acc_save = client.post(
        "/api/v1/publishing/accounts",
        json={"platform": "youtube_shorts", "account_label": "Main Shorts", "access_token": "secret_oauth_token_123456"},
    )
    assert acc_save.status_code == 200
    accs = client.get("/api/v1/publishing/accounts").json()
    assert accs["youtube_shorts"]["connected"] is True
    assert client.delete("/api/v1/publishing/accounts/youtube_shorts").status_code == 204


def test_api_transcript_custom_clip_crop_and_job_cancel(
    client: TestClient, tmp_db_url: str, tmp_path: Path
) -> None:
    """Test render job cancel and crop override endpoints.

    The transcript and diarize endpoints require a fully populated StageCache
    from a prior pipeline run. Those are exercised via the pipeline integration
    tests in test_pipeline.py. Here we focus on the DB-backed endpoints.
    """
    proj = client.post("/api/v1/projects", json={"name": "Transcript & Cancel"}).json()
    pid = proj["id"]

    sf = get_session_factory(tmp_db_url)
    with sf() as session:
        p = db_ops.get_project(session, pid)
        assert p is not None
        p.status = "ready"
        p.duration = 20.0
        p.width = 1920
        p.height = 1080
        p.source_path = str(tmp_path / "dummy.mp4")
        session.flush()

        # Create a render job in running state to test cancel
        job = db_ops.create_render_job(session, project_id=pid)
        job.status = "running"
        session.flush()
        session.commit()
        jid = job.id

    # Cancel running job
    cancel_res = client.post(f"/api/v1/renders/{jid}/cancel")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    # Save manual crop override (doesn't require candidate to exist)
    ov = client.put(
        f"/api/v1/projects/{pid}/clips/clip_test_01/crop-override",
        json={"framing_mode": "interview_split", "focal_bias_x": 0.25},
    )
    assert ov.status_code == 200
    assert ov.json()["override"]["framing_mode"] == "interview_split"
