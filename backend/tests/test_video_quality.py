"""Dedicated verification suite for HD quality preservation, anti-upscaling, FPS fidelity & QA."""

from __future__ import annotations

from pathlib import Path

import pytest

from viralcut.core.config import Settings
from viralcut.core.ffmpeg import get_hw_encoder_args, run_ffmpeg
from viralcut.core.schemas import CropStrategy
from viralcut.editing.quality_profiles import (
    QUALITY_TIERS,
    resolve_export_dimensions,
    resolve_quality_tier,
    resolve_target_fps,
)
from viralcut.editing.render import (
    ClipRenderRequest,
    RenderConfig,
    _build_command,
    build_video_filter,
    render_clip,
)
from viralcut.fx.ai_director import ClipTimelinePlan, TimelineEffectEvent
from viralcut.fx.keyframes import Keyframe, KeyframeTrack
from viralcut.fx.timeline_compiler import compile_timeline_plan
from viralcut.ingest.probe import parse_probe_json, probe_media
from viralcut.quality.validator import (
    QASpec,
    measure_black_fraction,
    measure_ssim_psnr,
    validate_clip,
)


def _ffmpeg_available() -> bool:
    try:
        from viralcut.core.ffmpeg import resolve_ffmpeg

        resolve_ffmpeg()
        return True
    except Exception:
        return False


def _make_synthetic_clip(
    path: Path,
    *,
    width: int = 1280,
    height: int = 720,
    fps: float = 30.0,
    duration: float = 0.8,
    rotate: int | None = None,
    all_black: bool = False,
) -> Path:
    src = f"color=c=black:s={width}x{height}:d={duration}" if all_black else f"testsrc2=size={width}x{height}:rate={fps}:duration={duration}"
    args = [
        "-y",
        "-f", "lavfi", "-i", src,
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duration}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k",
        "-shortest",
    ]
    if rotate is not None:
        args += ["-metadata:s:v:0", f"rotate={rotate}"]
    args.append(str(path))
    run_ffmpeg(args)
    return path


# ---------------------------------------------------------------------------
# Unit tests: probing, geometry, FPS, quality profiles, encoder flags
# ---------------------------------------------------------------------------

def test_probe_extracts_hdr_bit_depth_and_color_tags() -> None:
    payload = {
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 3840,
                "height": 2160,
                "r_frame_rate": "60000/1001",
                "avg_frame_rate": "60000/1001",
                "pix_fmt": "yuv420p10le",
                "bits_per_raw_sample": "10",
                "color_space": "bt2020nc",
                "color_transfer": "smpte2084",
                "color_primaries": "bt2020",
                "color_range": "tv",
                "bit_rate": "24000000",
            },
            {
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "bit_rate": "256000",
            },
        ],
        "format": {"duration": "12.5", "size": "40000000", "bit_rate": "25000000"},
    }
    info = parse_probe_json(payload, path="hdr_4k.mp4")
    assert info.width == 3840
    assert info.height == 2160
    assert info.bit_depth == 10
    assert info.pix_fmt == "yuv420p10le"
    assert info.color_transfer == "smpte2084"
    assert info.is_hdr is True
    assert info.video_bitrate == 24000000
    assert info.audio_bitrate == 256000
    assert info.audio_sample_rate == 48000


def test_quality_tiers_and_encoder_args() -> None:
    assert set(QUALITY_TIERS.keys()) == {"standard", "high", "maximum"}
    max_tier = resolve_quality_tier("maximum")
    assert max_tier.crf_h264 == 15
    assert max_tier.audio_bitrate == "320k"
    assert max_tier.prefer_cpu_quality is True

    nv_args = get_hw_encoder_args("h264_nvenc", crf=17, preset="slow")
    assert "h264_nvenc" in nv_args
    assert "-spatial-aq" in nv_args
    assert "-temporal-aq" not in nv_args
    assert "-rc-lookahead" not in nv_args

    hevc_cpu = get_hw_encoder_args("h264_nvenc", crf=18, preset="slow", video_codec="h265", prefer_cpu_quality=True)
    assert "libx265" in hevc_cpu
    assert "hvc1" in hevc_cpu


def test_anti_upscale_export_dimensions_across_aspect_ratios() -> None:
    # Landscape 4K -> TikTok preserves crisp 1440p portrait (without blurry overcrop)
    w, h, ar = resolve_export_dimensions("tiktok", source_width=3840, source_height=2160, resolution_profile="auto_source")
    assert (w, h, ar) == (1440, 2560, "9:16")

    # Landscape 4K -> YouTube keeps native 4K
    w4, h4, ar4 = resolve_export_dimensions("youtube", source_width=3840, source_height=2160, resolution_profile="auto_source")
    assert (w4, h4, ar4) == (3840, 2160, "16:9")

    # Landscape 720p -> TikTok auto_source prevents upscaling to 1080p
    w7, h7, _ = resolve_export_dimensions("tiktok", source_width=1280, source_height=720, resolution_profile="auto_source")
    assert w7 == 720 and h7 == 1280

    # Explicit 4K requested on 720p source without allow_upscale refuses blurry upscale
    wu, hu, _ = resolve_export_dimensions("tiktok", source_width=1280, source_height=720, resolution_profile="4k", allow_upscale=False)
    assert wu <= 720 and hu <= 1280

    # Rotated 90° 1920x1080 behaves as portrait 1080x1920
    wr, hr, _ = resolve_export_dimensions("tiktok", source_width=1920, source_height=1080, resolution_profile="auto_source", rotation=90)
    assert (wr, hr) == (1080, 1920)

    # Low-res 640x360 square avoids blowing up to 1080x1080
    ws, hs, ars = resolve_export_dimensions("instagram_post", source_width=640, source_height=360, resolution_profile="auto_source")
    assert ws == hs == 480 and ars == "1:1"


def test_resolve_target_fps_preserves_broadcast_and_60fps() -> None:
    fps24, force24 = resolve_target_fps(23.976, fps_mode="source", is_vfr=False)
    assert fps24 == 23.976 and force24 is False

    fps60, force60 = resolve_target_fps(59.94, fps_mode="source", is_vfr=False)
    assert fps60 == 59.94 and force60 is False

    fps_vfr, force_vfr = resolve_target_fps(30.0, fps_mode="source", is_vfr=True)
    assert fps_vfr == 30.0 and force_vfr is True

    fps_explicit, force_exp = resolve_target_fps(60.0, fps_mode="24", is_vfr=False)
    assert fps_explicit == 24.0 and force_exp is True


def test_lanczos_and_hdr_tonemap_filter_generation() -> None:
    from viralcut.fx.framing import blurred_fit_filter

    cfg = RenderConfig(width=1080, height=1920, source_is_hdr=True)
    req = ClipRenderRequest(clip_id="c1", index=0, source_path=Path("hdr.mp4"), in_point=0.0, out_point=3.0)
    vf = build_video_filter(cfg, CropStrategy.CENTER)
    assert "flags=lanczos+accurate_rnd+full_chroma_int" in vf
    assert "zscale=t=linear" in vf
    assert "tonemap=tonemap=hable" in vf
    assert "flags=lanczos+accurate_rnd+full_chroma_int" in blurred_fit_filter(1080, 1920)

    cmd = _build_command(req, cfg, output_path=Path("out.mp4"), ffmpeg_path="ffmpeg")
    assert "-colorspace" in cmd and "bt709" in cmd
    assert "rotate=0" in cmd


def test_timeline_compiler_clamps_zoom_for_low_res_source() -> None:
    plan = ClipTimelinePlan(
        clip_id="c_low",
        events=[
            TimelineEffectEvent(
                id="ev1",
                effect_id="soc_punch_zoom",
                category="social",
                start=0.5,
                end=2.5,
                intensity=1.0,
                keyframes=[
                    KeyframeTrack(
                        id="kf1",
                        property="crop_zoom",
                        keyframes=[
                            Keyframe(t=0.5, value=1.0),
                            Keyframe(t=1.5, value=2.5),
                        ],
                    )
                ],
            )
        ],
    )
    compiled = compile_timeline_plan(plan, clip_duration=4.0, width=1080, height=1920, source_width=640, source_height=360)
    joined = ";".join(compiled.spatial_filters)
    assert "min(1.06" in joined
    assert "flags=lanczos+accurate_rnd+full_chroma_int" in joined


def test_renders_route_payload_carries_quality_options() -> None:
    from viralcut.api.routes.renders import BatchRenderRequest, _build_render_payload

    req = BatchRenderRequest(
        clip_ids=["c1"],
        quality_level="maximum",
        resolution_profile="1440p",
        fps_mode="60",
        video_codec="h265",
    )
    payload = _build_render_payload(
        render_job_id="job_q1",
        settings=Settings(local_only=True),
        clips_count=1,
        burn_captions=True,
        thumbnail=True,
        caption_style="bold_hook",
        visual_effect="none",
        quality_level=req.quality_level,
        resolution_profile=req.resolution_profile,
        fps_mode=req.fps_mode,
        video_codec=req.video_codec,
    )
    assert payload["quality_level"] == "maximum"
    assert payload["resolution_profile"] == "1440p"
    assert payload["fps_mode"] == "60"
    assert payload["video_codec"] == "h265"


def test_qa_clip_summary_exposes_details() -> None:
    from viralcut.core.schemas import QACheck, QAReport
    from viralcut.quality.stage import QAClipSummary

    rep = QAReport(
        checks=[QACheck(name="file_exists", passed=True)],
        passed=True,
        details={"video_bitrate_kbps": "3200", "pix_fmt": "yuv420p", "fps": "30.00"},
    )
    summary = QAClipSummary(clip_id="c1", path="out.mp4", passed=True, report=rep)
    assert summary.details["video_bitrate_kbps"] == "3200"
    assert summary.details["pix_fmt"] == "yuv420p"


def test_no_auto_hook_duplicating_opening_caption(tmp_path: Path) -> None:
    from viralcut.core.schemas import ClipEditInstruction, CropBox, EditPlan, Transcript, TranscriptSegment, TranscriptWord
    from viralcut.editing.fx_render import build_caption_ass
    from viralcut.editing.captions import CAPTION_PRESETS, build_caption_track
    from viralcut.fx.contracts import EditStyle
    from viralcut.fx.resolver import resolve_fx_scene

    tr = Transcript(
        language="en",
        segments=[
            TranscriptSegment(
                id=0,
                start=0.0,
                end=2.5,
                text="I don't even know who half of you are",
                words=[
                    TranscriptWord(text="I", start=0.0, end=0.2),
                    TranscriptWord(text="don't", start=0.2, end=0.45),
                    TranscriptWord(text="even", start=0.45, end=0.7),
                    TranscriptWord(text="know", start=0.7, end=1.0),
                ],
            )
        ],
    )
    instr = ClipEditInstruction(
        clip_id="c_nohook",
        in_point=0.0,
        out_point=2.5,
        crop_box=CropBox(x=0, y=0, width=1080, height=1920),
    )
    plan = EditPlan(source_hash="deadbeef", width=1080, height=1920, clips=[instr])
    scene = resolve_fx_scene(plan, instr, tr, style=EditStyle.PUNCHY, seed=42)
    assert scene.hook is None

    cfg = CAPTION_PRESETS["clean_white"]
    track = build_caption_track(tr.segments[0].words, 0.0, 2.5, config=cfg)
    ass = build_caption_ass(scene, track, hook_title=None, config_override=cfg, allow_hook=False)
    assert "Style: HookTitle" not in ass
    assert "Dialogue: 1," not in ass


@pytest.mark.skipif(not _ffmpeg_available(), reason="FFmpeg binary unavailable")
def test_audio_reactive_waveform_and_sfx_filtergraph_executes(tmp_path: Path) -> None:
    from viralcut.editing.fx_render import build_ffmpeg_complex
    from viralcut.fx.contracts import FxScene

    src = _make_synthetic_clip(tmp_path / "src_wave.mp4", width=640, height=360, fps=30.0, duration=1.0)
    plan = ClipTimelinePlan(
        clip_id="c_wave",
        beat_markers=[0.2, 0.6],
        events=[
            TimelineEffectEvent(
                id="ev_zoom",
                effect_id="aud_beat_zoom",
                category="audio_reactive",
                start=0.0,
                end=0.9,
                intensity=0.6,
            ),
            TimelineEffectEvent(
                id="ev_wave",
                effect_id="aud_waveform_bar",
                category="audio_reactive",
                start=0.0,
                end=0.9,
                intensity=0.6,
            ),
        ],
    )
    sfx_dir = tmp_path / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(["-y", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=0.3", str(sfx_dir / "impact.wav")])

    from viralcut.fx.contracts import FxCueKind, SfxCue

    scene = FxScene(
        scene_id="c_wave.fx",
        style="clean",
        seed=1,
        width=480,
        height=854,
        duration_e=0.8,
        duration_f=0.8,
        cues=[
            SfxCue(cue_id="sfx1", kind=FxCueKind.SFX, clock="S", start=0.2, clip_ref="c_wave", params={"sample": "impact"}),
        ],
    )
    graph = build_ffmpeg_complex(
        scene,
        has_audio=True,
        base_video_filter="scale=480:854:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int,crop=480:854,setsar=1",
        sfx_dir=sfx_dir,
        timeline_plan=plan,
        target_fps=30.0,
    )
    assert "flags=bilinear" not in graph.filter_complex
    assert "[aaudr_0][sfx0]amix=" in graph.filter_complex

    out = tmp_path / "wave_out.mp4"
    run_ffmpeg([
        "-y", "-i", str(src),
        *graph.extra_inputs,
        "-filter_complex", graph.filter_complex,
        "-map", f"[{graph.video_label}]",
        "-map", f"[{graph.audio_label}]",
        "-t", "0.7",
        "-c:v", "libx264", "-preset", "ultrafast",
        "-c:a", "aac",
        str(out),
    ])
    assert out.is_file() and out.stat().st_size > 0


def test_extended_clip_durations_up_to_3_minutes(tmp_path: Path) -> None:
    from viralcut.core.cache import StageCache
    from viralcut.intelligence.candidates import CandidateConfig, generate_candidates
    from viralcut.intelligence.segmenter import SegmentationResult, TextUnit, WordToken
    from viralcut.intelligence.stage import CandidateStage
    from viralcut.workers.stage import PipelineContext

    cache = StageCache(tmp_path / "cache")
    for tgt, lo, hi in [(75.0, 45.0, 80.0), (90.0, 70.0, 105.0), (105.0, 82.0, 120.0), (120.0, 95.0, 140.0), (180.0, 129.0, 180.0)]:
        ctx = PipelineContext(
            project_id="p_dur",
            source_path=tmp_path / "src.mp4",
            source_hash="h_dur",
            cache=cache,
            settings=Settings(local_only=True, target_clip_duration=tgt, strict_under_1min=False),
        )
        cfg = CandidateStage()._candidate_config(ctx)
        assert cfg.target_duration == tgt
        assert cfg.min_duration >= lo - 0.1
        assert cfg.resolved_max() <= hi + 0.1

    # Generate a 180s (3-minute max) candidate without dropping due to lead/tail padding
    words = [WordToken(index=i, text="word.", start=float(i * 2), end=float(i * 2 + 1.8)) for i in range(95)]
    units = [
        TextUnit(
            id=u,
            word_indices=tuple(range(u * 15, min(len(words), (u + 1) * 15))),
            start=words[u * 15].start,
            end=words[min(len(words) - 1, (u + 1) * 15 - 1)].end,
            text="unit.",
            sentence_count=1,
            ends_sentence=True,
        )
        for u in range(7)
    ]
    seg = SegmentationResult(words=words, units=units)
    c_cfg = CandidateConfig(min_duration=129.6, max_duration=180.0, target_duration=180.0)
    wins = generate_candidates(seg, source_hash="src3m", config=c_cfg, media_duration=195.0)
    assert any(170.0 <= w.duration <= 180.0 for w in wins)


# ---------------------------------------------------------------------------
# Integration tests (real FFmpeg execution & QA verification)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not _ffmpeg_available(), reason="FFmpeg binary unavailable")
def test_real_render_preserves_60fps_and_color_bt709(tmp_path: Path) -> None:
    src = _make_synthetic_clip(tmp_path / "src_60.mp4", width=1280, height=720, fps=60.0, duration=0.8)
    out = tmp_path / "out_60_vert.mp4"
    cfg = RenderConfig(
        width=720,
        height=1280,
        fps=60.0,
        crf=17,
        preset="ultrafast",
        preserve_source_fps=True,
        burn_captions=False,
        thumbnail=False,
    )
    render_clip(ClipRenderRequest(clip_id="c60", index=0, source_path=src, in_point=0.0, out_point=0.7, output_path=out), config=cfg)

    info = probe_media(out)
    assert info.width == 720 and info.height == 1280
    assert info.fps >= 58.0
    assert info.color_space in (None, "bt709")
    assert info.rotation == 0

    qa = validate_clip(
        out,
        spec=QASpec(
            expected_width=720,
            expected_height=1280,
            expected_fps=60.0,
            fps_tolerance=2.0,
            expected_duration=0.7,
            check_black_frames=True,
        ),
    )
    assert qa.passed, f"QA failed: {[c for c in qa.checks if not c.passed]}"


@pytest.mark.skipif(not _ffmpeg_available(), reason="FFmpeg binary unavailable")
def test_real_render_24fps_rotated_lowres_and_square(tmp_path: Path) -> None:
    rot_src = _make_synthetic_clip(tmp_path / "rot24.mp4", width=640, height=360, fps=24.0, duration=0.8, rotate=90)
    out_rot = tmp_path / "out_rot.mp4"
    render_clip(
        ClipRenderRequest(clip_id="c24", index=0, source_path=rot_src, in_point=0.0, out_point=0.7, output_path=out_rot),
        config=RenderConfig(width=480, height=854, fps=24.0, crf=18, preset="ultrafast", preserve_source_fps=True, burn_captions=False, thumbnail=False),
    )
    info = probe_media(out_rot)
    assert (info.width, info.height) == (480, 854)
    assert abs(info.fps - 24.0) < 0.5
    assert info.rotation == 0

    # Letterbox / PAD non-stretched output test
    wide_src = _make_synthetic_clip(tmp_path / "wide30.mp4", width=640, height=360, fps=30.0, duration=0.8)
    out_blur = tmp_path / "out_pad.mp4"
    render_clip(
        ClipRenderRequest(
            clip_id="cpad",
            index=1,
            source_path=wide_src,
            in_point=0.0,
            out_point=0.7,
            crop_strategy=CropStrategy.PAD,
            output_path=out_blur,
        ),
        config=RenderConfig(width=480, height=854, fps=30.0, crf=18, preset="ultrafast", burn_captions=False, thumbnail=False),
    )
    b_info = probe_media(out_blur)
    assert (b_info.width, b_info.height) == (480, 854)


@pytest.mark.skipif(not _ffmpeg_available(), reason="FFmpeg binary unavailable")
def test_real_render_h265_and_lossless_stream_copy(tmp_path: Path) -> None:
    src = _make_synthetic_clip(tmp_path / "src_h264.mp4", width=640, height=360, fps=30.0, duration=1.0)

    # Lossless stream copy
    out_copy = tmp_path / "out_copy.mp4"
    render_clip(
        ClipRenderRequest(
            clip_id="ccopy",
            index=0,
            source_path=src,
            in_point=0.1,
            out_point=0.8,
            lossless_stream_copy=True,
            output_path=out_copy,
        ),
        config=RenderConfig(width=640, height=360, burn_captions=False, thumbnail=False),
    )
    c_info = probe_media(out_copy)
    assert (c_info.width, c_info.height) == (640, 360)
    assert c_info.video_bitrate is not None

    # H.265 / HEVC render + QA codec check
    out_hevc = tmp_path / "out_hevc.mp4"
    render_clip(
        ClipRenderRequest(clip_id="chevc", index=1, source_path=src, in_point=0.0, out_point=0.7, output_path=out_hevc),
        config=RenderConfig(
            width=480,
            height=854,
            fps=30.0,
            crf=21,
            preset="ultrafast",
            video_codec="h265",
            prefer_cpu_quality=True,
            burn_captions=False,
            thumbnail=False,
        ),
    )
    qa = validate_clip(
        out_hevc,
        spec=QASpec(expected_width=480, expected_height=854, expected_duration=0.7),
    )
    assert qa.passed, f"HEVC QA failed: {[c for c in qa.checks if not c.passed]}"
    assert qa.details.get("video_codec", "").lower() in {"hevc", "h265", "hvc1", "hev1"}


@pytest.mark.skipif(not _ffmpeg_available(), reason="FFmpeg binary unavailable")
def test_ssim_psnr_and_black_frame_qa_metrics(tmp_path: Path) -> None:
    src = _make_synthetic_clip(tmp_path / "ref_sharp.mp4", width=480, height=640, fps=30.0, duration=0.8)
    hq_out = tmp_path / "hq_match.mp4"
    render_clip(
        ClipRenderRequest(clip_id="cssim", index=0, source_path=src, in_point=0.0, out_point=0.75, output_path=hq_out),
        config=RenderConfig(width=480, height=640, fps=30.0, crf=15, preset="ultrafast", prefer_cpu_quality=True, burn_captions=False, thumbnail=False),
    )
    metrics = measure_ssim_psnr(src, hq_out, width=480, height=640, duration=0.75)
    assert metrics is not None
    assert metrics["ssim"] >= 0.90
    assert metrics["psnr_db"] >= 28.0

    black = _make_synthetic_clip(tmp_path / "black.mp4", width=320, height=240, fps=24.0, duration=0.8, all_black=True)
    black_ratio = measure_black_fraction(black, total_duration=0.8)
    assert black_ratio >= 0.80
    normal_ratio = measure_black_fraction(hq_out, total_duration=0.75)
    assert normal_ratio <= 0.10
