"""Tests for offline no-auth mode, GPU/CPU resource caps, and pre-processing video trimming."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.config import Settings, reset_settings_cache
from viralcut.core.ffmpeg import detect_hw_decoder, detect_hw_encoder, get_hw_encoder_args, run_ffmpeg
from viralcut.core.hashing import hash_file
from viralcut.core.resources import (
    configure_compute_env,
    downsample_and_gray_igpu,
    get_cpu_thread_budget,
    get_ffmpeg_gpu_filter_threads,
    get_ffmpeg_thread_cap,
    probe_igpu_opencl,
    subprocess_priority_kwargs,
)
from viralcut.editing.render import RenderConfig, build_video_filter
from viralcut.fx.framing import blurred_fit_filter
from viralcut.vision.character_scanner import descriptor_similarity
from viralcut.vision.tracker import HardCutDetector
from viralcut.core.schemas import CropStrategy
from viralcut.ingest.probe import probe_media
from viralcut.ingest.proxy import _compute_even_scaled_dims, generate_proxy_video
from viralcut.ingest.trim import trim_video_segment
from viralcut.projects.db import init_db

from .conftest import ffmpeg_available


def test_resource_thread_budgets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VIRALCUT_CPU_THREADS", raising=False)
    monkeypatch.delenv("VIRALCUT_FFMPEG_THREADS", raising=False)
    budget = get_cpu_thread_budget()
    assert 1 <= budget <= 4
    assert get_ffmpeg_thread_cap() == budget

    monkeypatch.setenv("VIRALCUT_CPU_THREADS", "2")
    assert get_cpu_thread_budget() == 2
    assert get_cpu_thread_budget(override=3) == 3

    kwargs = subprocess_priority_kwargs(low_priority=True)
    assert isinstance(kwargs, dict)

    env_budget = configure_compute_env()
    assert 1 <= env_budget <= 4
    assert 1 <= get_ffmpeg_gpu_filter_threads() <= 2
    import os
    assert os.environ.get("OMP_WAIT_POLICY") == "PASSIVE"
    ocl = probe_igpu_opencl()
    assert isinstance(ocl, dict) and "available" in ocl

    import numpy as np
    hd_frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    ds_bgr, ds_gray = downsample_and_gray_igpu(hd_frame, max_width=1280, with_gray=True)
    assert ds_bgr.shape[:2] == (720, 1280)
    assert ds_gray is not None and ds_gray.shape[:2] == (720, 1280)


def test_blurred_fit_downscale_and_fast_scale_filters() -> None:
    fast_graph = blurred_fit_filter(1080, 1920, downscale_blur=4)
    assert "scale=270:480" in fast_graph
    assert "flags=bilinear" in fast_graph
    assert "flags=lanczos+accurate_rnd+full_chroma_int" in fast_graph

    fast_cfg = RenderConfig(width=1080, height=1920, fast_scale=True)
    assert fast_cfg.scale_flags == "bicubic"
    vf = build_video_filter(fast_cfg, CropStrategy.CENTER)
    assert "flags=bicubic" in vf

    sim = descriptor_similarity([1.0, 0.0, 0.0], [1.0, 0.0, 0.0])
    assert sim == pytest.approx(1.0)
    det = HardCutDetector()
    import numpy as np

    f0 = np.zeros((180, 320, 3), dtype=np.uint8)
    f0[:, :160] = (20, 40, 220)
    f1 = np.full((180, 320, 3), 240, dtype=np.uint8)
    f1[90:, :] = (10, 120, 20)
    assert det.evaluate(f0, frame_id=0, timestamp_s=0.0).is_cut is False
    assert det.evaluate(f1, frame_id=1, timestamp_s=0.5).is_cut is True


def test_offline_settings_defaults() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.local_only is True
    assert settings.max_concurrent_renders == 1
    assert settings.ffmpeg_hwaccel is True
    assert settings.prefer_gpu_encode is True
    assert settings.low_priority_workers is True


def test_amf_encoder_args_include_transcoding_usage() -> None:
    h264_args = get_hw_encoder_args("h264_amf", crf=17, preset="slow")
    assert "h264_amf" in h264_args
    assert "-usage" in h264_args
    assert "transcoding" in h264_args
    assert "-qp_b" in h264_args

    hevc_args = get_hw_encoder_args("h264_amf", crf=21, preset="medium", video_codec="h265")
    assert "hevc_amf" in hevc_args
    assert "hvc1" in hevc_args


def test_detect_hw_encoder_accepts_h265() -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    enc_264 = detect_hw_encoder("h264")
    enc_265 = detect_hw_encoder("h265")
    assert isinstance(enc_264, str) and enc_264
    assert isinstance(enc_265, str) and enc_265
    # Verify detect_hw_decoder runs without error
    dec = detect_hw_decoder()
    assert dec is None or isinstance(dec, str)


def _make_4s_video(path: Path) -> Path:
    run_ffmpeg([
        "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=s=640x360:d=4:r=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        str(path),
    ])
    return path


def test_trim_video_segment_non_destructive(tmp_path: Path) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    src_video = _make_4s_video(tmp_path / "source_4s.mp4")
    before_hash = hash_file(src_video)
    orig_info = probe_media(src_video)
    assert orig_info.duration >= 3.5

    trimmed_out = tmp_path / "trimmed.mp4"
    result = trim_video_segment(
        src_video,
        trimmed_out,
        start_time=1.0,
        end_time=2.8,
    )
    assert result.is_file()
    assert result.stat().st_size > 0
    # Original source video must remain byte-for-byte untouched
    assert hash_file(src_video) == before_hash

    trimmed_info = probe_media(result)
    assert 1.2 <= trimmed_info.duration <= 3.0


def test_offline_api_opens_without_auth_and_imports_trimmed_local(
    tmp_path: Path, tmp_db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    src_video = _make_4s_video(tmp_path / "api_source_4s.mp4")

    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_EXPORTS_DIR", str(tmp_path / "exports"))
    reset_settings_cache()
    init_db(tmp_db_url)

    client = TestClient(create_app())

    # No login/auth needed for projects, diagnostics, or provider status
    assert client.get("/api/v1/projects").status_code == 200
    diag = client.get("/api/v1/diagnostics")
    assert diag.status_code == 200
    assert "cpu_thread_budget" in diag.json()
    assert "hw_decoder" in diag.json()

    status_res = client.get("/api/v1/providers/status")
    assert status_res.status_code == 200
    assert status_res.json()["active_tier"] == "local"

    # Removed SaaS routes should not exist
    assert client.post("/api/v1/auth/login", json={}).status_code == 404
    assert client.get("/api/v1/billing/plans").status_code == 404

    # Create project and import a trimmed slice of local video
    proj = client.post("/api/v1/projects", json={"name": "Trimmed Local"}).json()
    imp = client.post(
        f"/api/v1/projects/{proj['id']}/import-local",
        json={"local_path": str(src_video), "trim_start": 1.0, "trim_end": 2.8},
    )
    assert imp.status_code == 200
    data = imp.json()
    assert data["status"] == "ready"
    assert 1.2 <= float(data["duration"]) <= 3.0
    # Working file lives under projects dir, not overwriting original
    assert Path(data["source_path"]).resolve() != src_video.resolve()


def test_proxy_zero_copy_d3d11_amf_pipeline(tmp_path: Path) -> None:
    if not ffmpeg_available():
        pytest.skip("ffmpeg not available")
    assert _compute_even_scaled_dims(3840, 2160, 720) == (1280, 720)
    assert _compute_even_scaled_dims(1920, 1080, 720) == (1280, 720)
    vert_w, vert_h = _compute_even_scaled_dims(1080, 1920, 720)
    assert vert_h == 720 and vert_w in (404, 406) and vert_w % 2 == 0

    src_hd = tmp_path / "src_1080p.mp4"
    run_ffmpeg([
        "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=s=1920x1080:d=1.5:r=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
        "-c:v", "h264_amf" if detect_hw_encoder("h264") == "h264_amf" else "libx264",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "96k",
        str(src_hd),
    ])
    proxy_out = tmp_path / "proxy_720p.mp4"
    result = generate_proxy_video(
        src_hd,
        proxy_out,
        target_height=720,
        source_width=1920,
        source_height=1080,
        source_rotation=0,
    )
    assert result.is_file()
    info = probe_media(result)
    assert info.height == 720
    assert info.width == 1280
    assert info.codec == "h264"
