"""Tests for Colab T4 remote tunnel authentication, CORS, and CUDA provider selection."""

from __future__ import annotations

import types
import sys

from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core import resources


def test_local_loopback_guard_preserved_without_remote_token(monkeypatch) -> None:
    monkeypatch.delenv("VIRALCUT_REMOTE_TOKEN", raising=False)
    monkeypatch.delenv("VIRALCUT_ALLOW_LAN", raising=False)
    client = TestClient(create_app())

    ok_res = client.get("/api/v1/health")
    assert ok_res.status_code == 200

    diag = client.get("/api/v1/diagnostics")
    assert diag.status_code == 200
    assert diag.json()["remote_mode"] is False

    bad_host = client.get("/api/v1/health", headers={"Host": "evil.trycloudflare.com"})
    assert bad_host.status_code == 403

    bad_origin = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert bad_origin.status_code == 403


def test_remote_colab_token_auth_and_cors(monkeypatch) -> None:
    monkeypatch.setenv("VIRALCUT_REMOTE_TOKEN", "colab-secret-token-xyz")
    client = TestClient(create_app())

    # Unauthenticated request fails with 401 and still includes CORS header for localhost UI
    unauth = client.get(
        "/api/v1/health",
        headers={
            "Host": "demo-tunnel.trycloudflare.com",
            "Origin": "http://localhost:3000",
            "X-Forwarded-For": "198.51.100.42",
        },
    )
    assert unauth.status_code == 401
    assert unauth.headers.get("access-control-allow-origin") == "http://localhost:3000"

    # Wrong token fails with 401
    bad_tok = client.get(
        "/api/v1/health",
        headers={
            "Host": "demo-tunnel.trycloudflare.com",
            "Authorization": "Bearer wrong-token",
        },
    )
    assert bad_tok.status_code == 401

    # Valid Bearer token through Cloudflare proxy succeeds and reports remote_mode=True
    good_hdr = client.get(
        "/api/v1/providers/status",
        headers={
            "Host": "demo-tunnel.trycloudflare.com",
            "Origin": "http://localhost:3000",
            "X-Forwarded-For": "198.51.100.42",
            "Authorization": "Bearer colab-secret-token-xyz",
        },
    )
    assert good_hdr.status_code == 200
    assert good_hdr.json()["remote_mode"] is True
    assert good_hdr.headers.get("access-control-allow-origin") == "http://localhost:3000"

    # Valid query ?token= succeeds for <video>/<img> element requests
    good_qs = client.get(
        "/api/v1/health?token=colab-secret-token-xyz",
        headers={"Host": "demo-tunnel.trycloudflare.com"},
    )
    assert good_qs.status_code == 200

    # Preflight OPTIONS for localhost:3000 succeeds without token
    preflight = client.options(
        "/api/v1/providers/status",
        headers={
            "Host": "demo-tunnel.trycloudflare.com",
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_onnx_providers_linux_cuda_vs_windows_cpu(monkeypatch) -> None:
    fake_ort = types.SimpleNamespace(
        get_available_providers=lambda: ["CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    # Linux (Colab T4) picks CUDA first
    resources.get_onnx_execution_providers.cache_clear()
    monkeypatch.setattr(resources.sys, "platform", "linux")
    assert resources.get_onnx_execution_providers() == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert resources.has_cuda_gpu() is True

    # Windows keeps CPU by default so Ryzen iGPU stays crash-free
    resources.get_onnx_execution_providers.cache_clear()
    monkeypatch.setattr(resources.sys, "platform", "win32")
    monkeypatch.delenv("VIRALCUT_FORCE_DML", raising=False)
    assert resources.get_onnx_execution_providers() == ["CPUExecutionProvider"]
    assert resources.has_cuda_gpu() is False

    resources.get_onnx_execution_providers.cache_clear()


def test_whisper_metadata_errors_falls_back_to_stdlib_wav(tmp_path) -> None:
    import wave
    import numpy as np

    from viralcut.transcription.whisper import WhisperConfig, transcribe_audio

    wav_path = tmp_path / "sample.wav"
    samples = (np.zeros(16000, dtype=np.int16)).tobytes()
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples)

    seen_types: list[str] = []

    class _FakeModel:
        def transcribe(self, audio_input, **_kwargs):
            seen_types.append(type(audio_input).__name__)
            if isinstance(audio_input, str):
                raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
            seg = types.SimpleNamespace(
                start=0.0,
                end=0.8,
                text="Hello Colab",
                words=[types.SimpleNamespace(word="Hello", start=0.0, end=0.4, probability=0.95)],
            )
            info = types.SimpleNamespace(language="en")
            return [seg], info

    transcript = transcribe_audio(
        wav_path,
        WhisperConfig(model="small", device="cpu", compute_type="int8"),
        model_factory=lambda _cfg: _FakeModel(),
    )
    assert seen_types == ["str", "ndarray"]
    assert transcript.language == "en"
    assert len(transcript.segments) == 1
    assert transcript.segments[0].text == "Hello Colab"


def test_whisper_cuda_library_error_falls_back_to_cpu(tmp_path) -> None:
    import wave
    import numpy as np

    from viralcut.transcription.whisper import WhisperConfig, transcribe_audio

    wav_path = tmp_path / "sample_cuda.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.zeros(16000, dtype=np.int16).tobytes())

    seen_devices: list[tuple[str, str]] = []

    class _CudaFailThenCpuModel:
        def __init__(self, device: str) -> None:
            self.device = device

        def transcribe(self, _audio_input, **_kwargs):
            if self.device == "cuda":
                raise RuntimeError("Library libcublas.so.12 is not found or cannot be loaded")
            seg = types.SimpleNamespace(
                start=0.0,
                end=0.7,
                text="CPU fallback works",
                words=[types.SimpleNamespace(word="CPU", start=0.0, end=0.3, probability=0.9)],
            )
            return [seg], types.SimpleNamespace(language="en")

    def _factory(cfg: WhisperConfig):
        seen_devices.append((cfg.device, cfg.compute_type))
        return _CudaFailThenCpuModel(cfg.device)

    transcript = transcribe_audio(
        wav_path,
        WhisperConfig(model="small", device="cuda", compute_type="float16", beam_size=5),
        model_factory=_factory,
    )
    assert seen_devices == [("cuda", "float16"), ("cpu", "int8")]
    assert transcript.language == "en"
    assert transcript.segments[0].text == "CPU fallback works"


def test_nvenc_uses_balanced_preset_with_high_quality_flags() -> None:
    from viralcut.core.ffmpeg import get_hw_encoder_args

    fast_args = get_hw_encoder_args("h264_nvenc", 19, "veryfast")
    assert "-preset" in fast_args and fast_args[fast_args.index("-preset") + 1] == "p4"
    assert "-spatial-aq" in fast_args
    assert "-temporal-aq" not in fast_args
    assert "-rc-lookahead" not in fast_args
    assert fast_args[fast_args.index("-cq") + 1] == "19"

    slow_args = get_hw_encoder_args("h264_nvenc", 18, "slow")
    assert slow_args[slow_args.index("-preset") + 1] == "p5"


def test_cuda_onnx_yunet_wrapper_decodes_face_outputs() -> None:
    import numpy as np
    from viralcut.vision.tracker import _CudaOnnxYuNet

    class _FakeInput:
        name = "input"

    class _FakeSession:
        def get_inputs(self):
            return [_FakeInput()]

        def run(self, _outputs, feed):
            assert feed["input"].shape == (1, 3, 640, 640)
            cls_8 = np.zeros((1, 6400, 1), dtype=np.float32)
            obj_8 = np.zeros((1, 6400, 1), dtype=np.float32)
            bbox_8 = np.zeros((1, 6400, 4), dtype=np.float32)
            kps_8 = np.zeros((1, 6400, 10), dtype=np.float32)
            # Place one high-confidence detection at grid cell (row=20, col=30) on stride 8 -> (240, 160)
            idx = 20 * 80 + 30
            cls_8[0, idx, 0] = 0.9
            obj_8[0, idx, 0] = 0.9
            bbox_8[0, idx, :] = [0.0, 0.0, np.log(8.0), np.log(10.0)]  # w=64, h=80
            cls_16 = np.zeros((1, 1600, 1), dtype=np.float32)
            obj_16 = np.zeros((1, 1600, 1), dtype=np.float32)
            bbox_16 = np.zeros((1, 1600, 4), dtype=np.float32)
            kps_16 = np.zeros((1, 1600, 10), dtype=np.float32)
            cls_32 = np.zeros((1, 400, 1), dtype=np.float32)
            obj_32 = np.zeros((1, 400, 1), dtype=np.float32)
            bbox_32 = np.zeros((1, 400, 4), dtype=np.float32)
            kps_32 = np.zeros((1, 400, 10), dtype=np.float32)
            return [cls_8, cls_16, cls_32, obj_8, obj_16, obj_32, bbox_8, bbox_16, bbox_32, kps_8, kps_16, kps_32]

    wrapper = _CudaOnnxYuNet(_FakeSession(), score_threshold=0.5)
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    status, faces = wrapper.detect(frame)
    assert status == 1
    assert faces is not None and len(faces) == 1
    bx, by, bw, bh = faces[0][:4]
    assert abs(bw - 64.0) < 0.5 and abs(bh - 80.0) < 0.5
    assert abs(bx - (240.0 - 32.0)) < 0.5 and abs(by - (160.0 - 40.0)) < 0.5


def test_ai_director_never_adds_waveform_bar(tmp_path) -> None:
    import wave
    import numpy as np

    from viralcut.core.schemas import TranscriptWord
    from viralcut.fx.ai_director import ai_direct_clip
    from viralcut.fx.audio_analysis import analyze_wav_beats

    wav = tmp_path / "music.wav"
    sr = 16000
    t = np.linspace(0, 3.0, int(sr * 3.0), endpoint=False)
    samples = (np.sin(2 * np.pi * 220 * t) * 12000).astype(np.int16)
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())

    audio_res = analyze_wav_beats(wav)
    plan = ai_direct_clip(
        clip_id="c_music",
        clip_start=0.0,
        clip_end=5.0,
        words=[TranscriptWord(text="drop", start=0.5, end=1.0)],
        transcript_text="Feel the drop now",
        audio_analysis=audio_res,
        profile_override="music_clip",
    )
    assert not any(ev.effect_id == "aud_waveform_bar" for ev in plan.events)


def test_render_clip_hwaccel_retry_before_cpu_fallback(tmp_path, monkeypatch) -> None:
    from pathlib import Path
    from viralcut.core.ffmpeg import FFmpegExecutionError
    from viralcut.editing.render import ClipRenderRequest, RenderConfig, render_clip

    src = tmp_path / "src.mp4"
    src.write_bytes(b"\x00" * 64)
    out = tmp_path / "out.mp4"

    monkeypatch.setattr("viralcut.editing.render.detect_hw_encoder", lambda _c="h264": "h264_nvenc")
    monkeypatch.setattr(
        "viralcut.editing.render.get_hw_decoder_args",
        lambda enabled=True: ["-hwaccel", "cuda"] if enabled else [],
    )
    monkeypatch.setattr("viralcut.editing.render._resolve_ffmpeg_path", lambda: "ffmpeg")

    seen_runs: list[list[str]] = []

    def _fake_runner(args: list[str], timeout: float | None = None):
        seen_runs.append(args)
        if "-hwaccel" in args:
            raise FFmpegExecutionError(
                "ffmpeg exited with code 69",
                command=["ffmpeg", *args],
                returncode=69,
                stderr="CUDA hwaccel decode error",
            )
        out_idx = args.index("-f") + 2
        Path(args[out_idx]).write_bytes(b"FAKE_MP4")
        return None

    req = ClipRenderRequest(
        clip_id="cand-hwretry",
        index=0,
        source_path=src,
        in_point=0.0,
        out_point=2.0,
        output_path=out,
    )
    render_clip(req, config=RenderConfig(hwaccel=True, prefer_cpu_quality=False), run=_fake_runner)
    assert len(seen_runs) == 2
    assert "-hwaccel" in seen_runs[0]
    assert "-hwaccel" not in seen_runs[1]
    assert "h264_nvenc" in seen_runs[1]


def test_audio_energy_candidates_skip_whisper(tmp_path) -> None:
    import wave
    import numpy as np

    from viralcut.intelligence.stage import build_audio_energy_candidates

    wav = tmp_path / "speech.wav"
    sr = 16000
    t = np.linspace(0, 60.0, int(sr * 60.0), endpoint=False)
    env = np.where((t >= 8.0) & (t <= 22.0), 14000.0, 2500.0)
    samples = (np.sin(2 * np.pi * 300 * t) * env).astype(np.int16)
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())

    cands = build_audio_energy_candidates(wav, media_duration=60.0, count=3, target_duration=20)
    assert len(cands) >= 1
    assert all(c.start < c.end <= 60.0 for c in cands)
    assert any("energy" in (c.rationale or "").lower() or "non-stt" in (c.rationale or "").lower() for c in cands)


def test_studio3_skip_word_align_and_expanded_effects(tmp_path, monkeypatch) -> None:
    import wave
    import numpy as np
    from pathlib import Path

    from viralcut.core.schemas import TranscriptWord
    from viralcut.studio3 import voice
    from viralcut.studio3.schemas import TimelinePanelClip

    def _forbid_whisper(*_args, **_kwargs):
        raise AssertionError("Whisper alignment should not run when skip_word_align=True")

    monkeypatch.setattr(voice, "_align_words_with_whisper", _forbid_whisper)
    monkeypatch.setattr(
        voice,
        "_apply_pitch_shift_wav",
        lambda src, dst, _pitch: dst.write_bytes(Path(src).read_bytes()),
    )

    def _fake_synth(
        text,
        out_path,
        *,
        voice_id="male_deep",
        language="en",
        speed=1.04,
        settings=None,
        preferred_provider=None,
        cancel_check=None,
    ):
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
        return types.SimpleNamespace(
            audio_path=p,
            duration=1.0,
            provider_id="mock_tts",
            model_id="mock",
            timing_kind="estimated",
            words=[TranscriptWord(text=w, start=0.0, end=0.25) for w in text.split()],
        )

    monkeypatch.setattr(voice, "synthesize_speech_with_timings", _fake_synth)

    out_wav = tmp_path / "line_b1.wav"
    res = voice.synthesize(
        "Zero Whisper alignment needed!",
        out_wav=out_wav,
        skip_word_align=True,
    )
    assert res.wav_path.exists()
    assert res.duration >= 0.9
    assert len(res.words) == 4

    clip = TimelinePanelClip(
        id="c1",
        panel_id="p1",
        start=0.0,
        duration=2.0,
        motion="dolly_zoom",
        transition_in="sword_slash",
        vfx="focus_lines",
    )
    assert clip.transition_in == "sword_slash"


def test_manhwa_spec_transitions_colors_and_preset_packs() -> None:
    from viralcut.fx.color_grading import COLOR_LOOKS, build_color_grade_filters, resolve_color_look_name
    from viralcut.fx.transitions import XFADE_TRANSITION_MAP
    from viralcut.studio3.presets import list_preset_packs

    for key in ("sword_slash", "page_turn", "ink_wipe", "blinds", "curtain", "shatter_tx", "film_burn"):
        assert key in XFADE_TRANSITION_MAP

    for look in ("cyberpunk", "horror", "bleach_bypass", "fade_matte", "vhs", "polaroid", "sketch"):
        assert look in COLOR_LOOKS
        assert resolve_color_look_name(look) == look
        assert build_color_grade_filters(look=look)

    packs = {p.id: p for p in list_preset_packs()}
    for pack_id in ("viral_shorts", "dark_fantasy", "romance_dreamy", "horror_thriller", "cyber_scifi", "retro_anime"):
        assert pack_id in packs


def test_studio3_slicer_and_continuous_strip_no_first_panel_repeat(tmp_path) -> None:
    import cv2
    import numpy as np

    from viralcut.core.config import Settings
    from viralcut.studio3.panels import process_and_slice_panels
    from viralcut.studio3.picker import build_continuous_strip, load_or_build_continuous_strip
    from viralcut.studio3.schemas import PanelRecord, Studio3Job
    from viralcut.studio3.storage import get_studio3_job_dirs, save_studio3_job

    cfg = Settings(app_data_dir=tmp_path)
    job_id = "s3_strip_norepeat"
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()

    # Build 3 visually distinct non-blank panels with unique dominant colors (blue, green, red)
    palettes_bgr = [
        (220, 40, 20),   # Blue panel
        (30, 220, 40),   # Green panel
        (20, 40, 220),   # Red panel
    ]
    raw_panels: list[PanelRecord] = []
    for idx, bgr in enumerate(palettes_bgr, start=1):
        img = np.zeros((500, 640, 3), dtype=np.uint8)
        img[:] = bgr
        # Add high-contrast pattern inside panel so gutter slicer preserves each panel cleanly
        cv2.rectangle(img, (80, 90), (560, 410), (245, 245, 245), thickness=12)
        cv2.putText(img, f"SCENE {idx}", (170, 270), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (15, 15, 15), 5)
        raw_p = dirs.raw_dir / f"p{idx:03d}.png"
        cv2.imwrite(str(raw_p), img)
        raw_panels.append(
            PanelRecord(
                id=f"p{idx:03d}",
                order=idx - 1,
                filename=raw_p.name,
                raw_path=str(raw_p),
                panel_path=str(raw_p),
                width=640,
                height=500,
            )
        )

    job = Studio3Job(job_id=job_id, name="Test Mangak Strip", panels=raw_panels)
    save_studio3_job(job, cfg)

    sliced_job = process_and_slice_panels(job_id, settings=cfg)
    assert len(sliced_job.panels) == 3
    # Every panel must point to its OWN distinct image file (never raw/p001 repeated)
    assert len({p.panel_path for p in sliced_job.panels}) == 3
    assert len({p.raw_path for p in sliced_job.panels}) == 3

    manifest = build_continuous_strip(job_id, force=True, settings=cfg)
    assert manifest.strip_version == 3
    assert manifest.tiles[0].filename.endswith(".jpg")
    assert len(manifest.raw_slices) == 3
    tile_img = cv2.imread(str(dirs.panels_dir / ".strip_tiles" / manifest.tiles[0].filename))
    assert tile_img is not None

    # Verify top/mid/bot slices retain their distinct BGR channels instead of repeating panel #1
    top_mean = tile_img[40:120, 10:60].mean(axis=(0, 1))
    mid_mean = tile_img[540:620, 10:60].mean(axis=(0, 1))
    bot_mean = tile_img[1040:1120, 10:60].mean(axis=(0, 1))
    assert np.argmax(top_mean) == 0  # Blue
    assert np.argmax(mid_mean) == 1  # Green
    assert np.argmax(bot_mean) == 2  # Red

    # Stale v2 strip.json must automatically rebuild to strip_version == 3 (JPEG tiles)
    stale_doc = manifest.model_copy(update={"strip_version": 2})
    dirs.strip_json.write_text(stale_doc.model_dump_json(indent=2), encoding="utf-8")
    rebuilt = load_or_build_continuous_strip(job_id, settings=cfg)
    assert rebuilt.strip_version == 3


def test_studio3_free_crop_capture_slices(tmp_path) -> None:
    import cv2
    import numpy as np

    from viralcut.core.config import Settings
    from viralcut.studio3.picker import capture_free_slices
    from viralcut.studio3.schemas import FreeSliceSpec, PanelRecord, Studio3Job
    from viralcut.studio3.storage import get_studio3_job_dirs, save_studio3_job

    cfg = Settings(app_data_dir=tmp_path)
    job_id = "s3_free_crop"
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()

    p1 = np.zeros((400, 600, 3), dtype=np.uint8)
    p1[:] = (220, 30, 20)  # Blue
    p2 = np.zeros((400, 600, 3), dtype=np.uint8)
    p2[:] = (30, 220, 40)  # Green
    p1_path = dirs.panels_dir / "p001.jpg"
    p2_path = dirs.panels_dir / "p002.jpg"
    cv2.imwrite(str(p1_path), p1)
    cv2.imwrite(str(p2_path), p2)

    save_studio3_job(
        Studio3Job(
            job_id=job_id,
            name="Free Crop Test",
            panels=[
                PanelRecord(id="p001", order=0, filename="p001.jpg", raw_path=str(p1_path), panel_path=str(p1_path), width=600, height=400),
                PanelRecord(id="p002", order=1, filename="p002.jpg", raw_path=str(p2_path), panel_path=str(p2_path), width=600, height=400),
            ],
        ),
        cfg,
    )

    rec, sel, slots, total_s = capture_free_slices(
        job_id,
        [
            FreeSliceSpec(panel_id="p001", y0_ratio=0.5, y1_ratio=1.0),
            FreeSliceSpec(panel_id="p002", y0_ratio=0.0, y1_ratio=0.5),
        ],
        settings=cfg,
    )
    # ZERO full-chapter strip tiles should ever be generated!
    assert not (dirs.panels_dir / ".strip_tiles").exists()
    assert rec.is_strip_capture is True
    assert rec.source_panel_ids == ["p001", "p002"]
    assert len(sel.items) == 1 and sel.items[0].panel_id == rec.id
    assert len(slots) == 1 and total_s > 0

    stitched = cv2.imread(rec.panel_path)
    assert stitched is not None and stitched.shape[0] == 400 and stitched.shape[1] == 600
    assert np.argmax(stitched[50:120, 50:120].mean(axis=(0, 1))) == 0  # Blue top half
    assert np.argmax(stitched[280:350, 50:120].mean(axis=(0, 1))) == 1  # Green bottom half


def test_studio3_picker_caption_font_and_size_presets(tmp_path) -> None:
    from viralcut.studio3.captions_ass import build_caption_config_for_style, build_studio3_subtitles
    from viralcut.studio3.schemas import NarrationScript, ScriptBeat, TimelinePanelClip

    cfg = build_caption_config_for_style(
        "fire_gradient",
        font_name="Impact",
        font_size=68,
        position="top_safe",
    )
    assert cfg.font_name == "Impact"
    assert cfg.font_size == 68
    assert cfg.position == "top_safe"
    assert cfg.highlight_color == "#FF7B00"

    script = NarrationScript(
        job_id="cap_test",
        lines=[ScriptBeat(id="b1", order=0, role="hook", text="Unbelievable moment!", audio_duration=1.6)],
    )
    clips = [TimelinePanelClip(id="c1", panel_id="p1", beat_id="b1", start=0.0, duration=1.6)]
    ass_p, srt_p = build_studio3_subtitles(
        script,
        clips,
        cfg=cfg,
        width=1080,
        height=1920,
        ass_path=tmp_path / "caps.ass",
        srt_path=tmp_path / "caps.srt",
    )
    ass_txt = ass_p.read_text(encoding="utf-8")
    assert "Impact,68," in ass_txt
    assert srt_p.is_file()


def test_studio3_picker_character_names_and_line_regen(tmp_path, monkeypatch) -> None:
    from viralcut.core.config import Settings
    from viralcut.studio3 import picker
    from viralcut.studio3.schemas import PanelRecord, PanelSelectionDocument, PanelSelectionItem, Studio3Job
    from viralcut.studio3.storage import get_studio3_job_dirs, save_studio3_job

    cfg = Settings(app_data_dir=tmp_path)
    job_id = "s3_char_names"
    get_studio3_job_dirs(job_id, cfg).ensure()

    panels = [
        PanelRecord(id="p001", order=0, filename="p001.jpg", raw_path="p001.jpg", panel_path="p001.jpg", width=400, height=600, ocr_text="Stand back!"),
        PanelRecord(id="p002", order=1, filename="p002.jpg", raw_path="p002.jpg", panel_path="p002.jpg", width=400, height=600, ocr_text="Impossible power!"),
    ]
    save_studio3_job(Studio3Job(job_id=job_id, name="Test Char Names", panels=panels), cfg)
    picker.save_selection(
        job_id,
        PanelSelectionDocument(
            job_id=job_id,
            items=[
                PanelSelectionItem(panel_id="p001", order=0, narration_text="Keep line one."),
                PanelSelectionItem(panel_id="p002", order=1, narration_text="Wrong name Sung steps up."),
            ],
        ),
        cfg,
    )

    seen_prompts: list[tuple[str, str]] = []

    def _fake_llm(*, sys_prompt: str, user_prompt: str, settings, schema_cls):
        seen_prompts.append((sys_prompt, user_prompt))
        parsed = schema_cls.model_validate(
            {"items": [{"panel_id": "p002", "narration": "Kael unleashes true power!"}]}
        )
        return parsed, "mock-model"

    monkeypatch.setattr(picker, "_call_script_llm", _fake_llm)

    updated = picker.generate_selection_narration(
        job_id,
        character_names="MC: Kael",
        custom_instruction="High hype tone",
        target_panel_id="p002",
        line_instruction="Use name Kael",
        settings=cfg,
    )
    assert updated.items[0].narration_text == "Keep line one."
    assert updated.items[1].narration_text == "Kael unleashes true power!"
    assert "MC: Kael" in seen_prompts[0][0]
    assert "Use name Kael" in seen_prompts[0][0]







