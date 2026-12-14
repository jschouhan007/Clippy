"""Tests for the FFmpeg render engine and the render stage.

Pure/unit tests (filter building, command assembly, deterministic paths, atomic
failure cleanup) run offline. Real renders use the bundled ``static-ffmpeg``
binary against tiny synthetic media and verify the produced file with ffprobe;
they skip gracefully when ffmpeg is unavailable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import RenderError
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.schemas import (
    CandidateClip,
    CropBox,
    CropStrategy,
    MediaInfo,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from viralcut.editing.captions import build_caption_track, write_ass
from viralcut.editing.fx_render import build_caption_ass
from viralcut.editing.render import (
    ClipRenderRequest,
    RenderConfig,
    _build_command,
    build_video_filter,
    compute_output_paths,
    render_clip,
)
from viralcut.fx.contracts import (
    BleepCue,
    EditStyle,
    FxCaptionStyle,
    FxHookTitle,
    FxScene,
    RateSegment,
    WarpPlan,
    ZoomCue,
)
from viralcut.editing.stage import RenderResult, RenderStage
from viralcut.ingest.probe import probe_media
from viralcut.ingest.stage import IngestResult
from viralcut.intelligence.stage import RankResult
from viralcut.projects.db import create_project, init_db, session_scope
from viralcut.transcription.stage import TranscriptResult
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext

# ---------------------------------------------------------------------------
# Pure: filter + command assembly
# ---------------------------------------------------------------------------


def test_build_video_filter_center_crops() -> None:
    chain = build_video_filter(RenderConfig(), CropStrategy.CENTER)
    assert "scale=1080:1920:force_original_aspect_ratio=increase" in chain
    assert "crop=1080:1920" in chain
    assert "setsar=1" in chain
    assert "ass=" not in chain


def test_build_video_filter_pad_letterboxes() -> None:
    chain = build_video_filter(RenderConfig(), CropStrategy.PAD)
    assert "scale=1080:1920:force_original_aspect_ratio=decrease" in chain
    assert "pad=1080:1920" in chain


def test_build_video_filter_appends_escaped_caption_path(tmp_path: Path) -> None:
    caption = tmp_path / "subs.ass"
    chain = build_video_filter(RenderConfig(), CropStrategy.CENTER, caption_path=caption)
    assert ",ass='" in chain
    assert chain.rstrip().endswith("'")


def test_render_config_rejects_odd_dimensions() -> None:
    with pytest.raises(RenderError):
        RenderConfig(width=1081, height=1920)


def test_render_config_rejects_non_positive_dimensions() -> None:
    with pytest.raises(RenderError):
        RenderConfig(width=0, height=1920)


def test_compute_output_paths_are_deterministic(tmp_path: Path) -> None:
    first = compute_output_paths(tmp_path / "exports", "proj-1", 0, "clip-a")
    second = compute_output_paths(tmp_path / "exports", "proj-1", 0, "clip-a")
    assert first == second
    video, thumb = first
    assert video.suffix == ".mp4"
    assert thumb.suffix == ".jpg"
    assert video.name.startswith("clip_01_")
    assert video.parent.name == "proj-1"


def test_compute_output_paths_differ_per_clip(tmp_path: Path) -> None:
    a, _ = compute_output_paths(tmp_path, "p", 0, "clip-a")
    b, _ = compute_output_paths(tmp_path, "p", 1, "clip-b")
    assert a != b


def test_render_clip_requires_output_path() -> None:
    request = ClipRenderRequest(
        clip_id="c", index=0, source_path=Path("x.mp4"), in_point=0.0, out_point=1.0
    )
    with pytest.raises(RenderError):
        render_clip(request)


def test_render_clip_cleans_up_on_runner_failure(tmp_path: Path, synthetic_video: Path) -> None:
    output = tmp_path / "out" / "clip.mp4"

    def failing_runner(*_args: object, **_kwargs: object) -> object:
        raise RenderError("boom")

    request = ClipRenderRequest(
        clip_id="c",
        index=0,
        source_path=synthetic_video,
        in_point=0.0,
        out_point=1.0,
        crop_strategy=CropStrategy.CENTER,
        output_path=output,
    )
    with pytest.raises(RenderError):
        render_clip(request, run=failing_runner)
    assert not output.exists()
    assert not output.with_name(output.name + ".part").exists()


# ---------------------------------------------------------------------------
# Real render (skips without ffmpeg)
# ---------------------------------------------------------------------------


def test_render_clip_produces_vertical_video(tmp_path: Path, synthetic_video: Path) -> None:
    video_path, thumb_path = compute_output_paths(tmp_path / "exports", "proj", 0, "clip-a")
    request = ClipRenderRequest(
        clip_id="clip-a",
        index=0,
        source_path=synthetic_video,
        in_point=0.0,
        out_point=1.0,
        crop_strategy=CropStrategy.CENTER,
        crop_box=CropBox(x=0, y=0, width=320, height=240),
        output_path=video_path,
        thumbnail_path=thumb_path,
    )
    result = render_clip(request, config=RenderConfig(thumbnail=True))
    assert result.output_path.is_file()
    assert result.output_path.stat().st_size > 0
    assert result.thumbnail_path is not None and result.thumbnail_path.is_file()

    media = probe_media(result.output_path)
    assert media.width == 1080
    assert media.height == 1920
    assert media.codec == "h264"
    assert media.has_audio is True
    assert 0.3 <= media.duration <= 2.0


def test_render_clip_burns_captions(tmp_path: Path, synthetic_video: Path) -> None:
    track = build_caption_track(
        [TranscriptWord(text="hello", start=0.0, end=0.6)], 0.0, 1.0
    )
    ass_path = write_ass(tmp_path / "subs" / "clip.ass", track)
    video_path, _ = compute_output_paths(tmp_path / "exports", "proj", 0, "clip-c")
    request = ClipRenderRequest(
        clip_id="clip-c",
        index=0,
        source_path=synthetic_video,
        in_point=0.0,
        out_point=1.0,
        caption_ass_path=ass_path,
        output_path=video_path,
    )
    result = render_clip(request, config=RenderConfig(burn_captions=True, thumbnail=False))
    assert result.output_path.is_file()
    media = probe_media(result.output_path)
    assert (media.width, media.height) == (1080, 1920)


def test_render_clip_no_audio_source(tmp_path: Path, synthetic_video_no_audio: Path) -> None:
    video_path, _ = compute_output_paths(tmp_path / "exports", "proj", 0, "clip-na")
    request = ClipRenderRequest(
        clip_id="clip-na",
        index=0,
        source_path=synthetic_video_no_audio,
        in_point=0.0,
        out_point=1.0,
        has_audio=False,
        output_path=video_path,
    )
    result = render_clip(request, config=RenderConfig(thumbnail=False))
    assert result.output_path.is_file()
    media = probe_media(result.output_path)
    assert (media.width, media.height) == (1080, 1920)


# ---------------------------------------------------------------------------
# Render stage (real ffmpeg; resumable)
# ---------------------------------------------------------------------------


def _transcript() -> Transcript:
    word = TranscriptWord(text="hello", start=0.0, end=0.6)
    segment = TranscriptSegment(id=0, start=0.0, end=0.6, text="hello", words=[word])
    return Transcript(language="en", segments=[segment])


def _ctx(tmp_path: Path, source: Path) -> PipelineContext:
    source_hash = "hash-render"
    database_url = f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}"
    init_db(database_url)
    with session_scope(database_url) as session:
        from viralcut.projects.db import get_project_by_source_hash

        existing = get_project_by_source_hash(session, source_hash)
        if existing is not None:
            project_id = existing.id
        else:
            project = create_project(
                session, name="p", source_path=str(source), source_hash=source_hash
            )
            project_id = project.id

    settings = Settings(
        app_data_dir=tmp_path / "appdata",
        cache_dir=tmp_path / "cache",
        exports_dir=tmp_path / "exports",
    )
    ctx = PipelineContext(
        project_id=project_id,
        source_path=source,
        source_hash=source_hash,
        cache=StageCache(settings.resolved_cache_dir()),
        settings=settings,
        database_url=database_url,
    )
    ctx.artifacts["transcribe"] = TranscriptResult(transcript=_transcript())
    ctx.artifacts["ingest"] = IngestResult(
        MediaInfo(path=str(source), duration=1.0, width=320, height=240, has_audio=True),
        tmp_path / "audio.wav",
    )
    ctx.artifacts["rank"] = RankResult(
        candidates=[CandidateClip(id="clip-a", start=0.0, end=1.0, text="hello")]
    )
    return ctx


def test_render_stage_renders_and_persists(tmp_path: Path, synthetic_video: Path) -> None:
    ctx = _ctx(tmp_path, synthetic_video)
    stage = RenderStage(render_config=RenderConfig(thumbnail=True), exports_dir=tmp_path / "exports")
    result = stage.run(ctx)
    assert isinstance(result, RenderResult)
    assert result.skipped is False
    assert result.count == 1
    clip = result.clips[0]
    assert Path(clip.output_path).is_file()
    assert clip.caption_ass is not None and Path(clip.caption_ass).is_file()
    assert clip.caption_srt is not None and Path(clip.caption_srt).is_file()

    queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=ctx.database_url)
    assert queue.is_done(RenderStage.name, RenderStage.version) is True


def test_render_stage_resumes(tmp_path: Path, synthetic_video: Path) -> None:
    ctx = _ctx(tmp_path, synthetic_video)
    stage = RenderStage(exports_dir=tmp_path / "exports")
    first = stage.run(ctx)
    assert first.skipped is False

    ctx2 = _ctx(tmp_path, synthetic_video)
    second = RenderStage(exports_dir=tmp_path / "exports").run(ctx2)
    assert second.skipped is True
    assert second.count == first.count


def test_render_stage_requires_ranked_candidates(tmp_path: Path, synthetic_video: Path) -> None:
    ctx = _ctx(tmp_path, synthetic_video)
    del ctx.artifacts["rank"]
    with pytest.raises(Exception):
        RenderStage(exports_dir=tmp_path / "exports").run(ctx)


# ---------------------------------------------------------------------------
# Phase 3: the FX (-filter_complex) render path
# ---------------------------------------------------------------------------


def _fx_scene(duration: float = 1.0) -> FxScene:
    """Return a punchy 1s scene with a zoom, a bleep, captions and a hook."""
    return FxScene(
        scene_id="clip-fx.fx",
        style=EditStyle.PUNCHY,
        width=1080,
        height=1920,
        duration_e=duration,
        duration_f=duration,
        cues=[
            ZoomCue(cue_id="z1", clock="E", start=0.10, end=0.50, intensity=0.8),
            BleepCue(cue_id="b1", clock="E", start=0.20, end=0.40),
        ],
        caption=FxCaptionStyle(template="fx-punchy", animation="pop", intensity=0.8),
        hook=FxHookTitle(text="HOOK", style="slam", e_start=0.0, e_end=0.8),
    )


def test_build_command_uses_filter_complex_for_fx_scene(tmp_path: Path) -> None:
    request = ClipRenderRequest(
        clip_id="clip-fx",
        index=0,
        source_path=tmp_path / "src.mp4",
        in_point=0.0,
        out_point=1.0,
        fx_scene=_fx_scene(),
    )
    part = tmp_path / "out.part.mp4"
    command = _build_command(
        request, RenderConfig(), output_path=part, ffmpeg_path="ffmpeg"
    )
    assert command[0] == "ffmpeg"
    assert "-filter_complex" in command
    assert "-vf" not in command
    # The graph names its terminal labels and normalises loudness.
    assert "[vout]" in command
    assert "[aout]" in command
    assert "loudnorm=I=-14:TP=-1:LRA=11" in command[command.index("-filter_complex") + 1]
    # Renders always target the atomic ``.part`` path.
    assert command[-1] == str(part)


def test_build_command_tightener_select_uses_fx_path(tmp_path: Path) -> None:
    """A tightener expression alone (no scene) still uses paired trim+atrim filter_complex."""
    request = ClipRenderRequest(
        clip_id="clip-tight",
        index=0,
        source_path=tmp_path / "src.mp4",
        in_point=0.0,
        out_point=2.0,
        select_expression="between(t,0.000,1.000)",
    )
    command = _build_command(
        request, RenderConfig(), output_path=tmp_path / "t.part.mp4", ffmpeg_path="ffmpeg"
    )
    graph = command[command.index("-filter_complex") + 1]
    assert "trim=start_frame=0:end_frame=30" in graph
    assert "atrim=start=0.000000:end=1.000000" in graph
    assert "aselect=" not in graph


def test_render_clip_applies_fx_scene(tmp_path: Path, synthetic_video: Path) -> None:
    """End-to-end: a scene with zoom + bleep + animated captions + hook renders."""
    scene = _fx_scene()
    track = build_caption_track(
        [TranscriptWord(text="hello", start=0.0, end=0.6)], 0.0, 1.0
    )
    ass_path = tmp_path / "fx" / "clip.ass"
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text(build_caption_ass(scene, track), encoding="utf-8")

    video_path, _ = compute_output_paths(tmp_path / "exports", "proj", 0, "clip-fx")
    request = ClipRenderRequest(
        clip_id="clip-fx",
        index=0,
        source_path=synthetic_video,
        in_point=0.0,
        out_point=1.0,
        caption_ass_path=ass_path,
        fx_scene=scene,
        output_path=video_path,
    )
    result = render_clip(request, config=RenderConfig(thumbnail=False))

    assert result.output_path.is_file()
    assert result.output_path.stat().st_size > 0
    media = probe_media(result.output_path)
    assert (media.width, media.height) == (1080, 1920)
    assert media.has_audio is True
    assert 0.3 <= media.duration <= 2.0


def test_render_stage_fx_path_records_scene(tmp_path: Path, synthetic_video: Path) -> None:
    ctx = _ctx(tmp_path, synthetic_video)
    stage = RenderStage(
        render_config=RenderConfig(thumbnail=False),
        exports_dir=tmp_path / "exports",
        fx_enabled=True,
    )
    result = stage.run(ctx)
    clip = result.clips[0]
    assert Path(clip.output_path).is_file()
    assert clip.fx_applied is True
    assert clip.fx_scene_id  # resolved deterministically from the transcript


def test_render_stage_legacy_path_when_fx_disabled(tmp_path: Path, synthetic_video: Path) -> None:
    ctx = _ctx(tmp_path, synthetic_video)
    stage = RenderStage(
        render_config=RenderConfig(thumbnail=False),
        exports_dir=tmp_path / "exports",
        fx_enabled=False,
        tighten_silence=False,
    )
    result = stage.run(ctx)
    clip = result.clips[0]
    assert Path(clip.output_path).is_file()
    assert clip.fx_applied is False


@pytest.mark.integration
def test_fx_render_integration_smoke(tmp_path: Path, synthetic_video: Path) -> None:
    """Opt-in smoke: warp + hook + captions + ducked CC0-ish music bed.

    The music bed is synthesised at test time with ffmpeg (no vendored asset), so
    the run proves the music-ducking and loudness branches on real media.
    """
    music = tmp_path / "bed.wav"
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:duration=2",
            "-c:a",
            "pcm_s16le",
            str(music),
        ]
    )

    warp = WarpPlan(rate_segments=[RateSegment(e_start=0.2, e_end=0.6, rate=1.5)])
    duration_f = 0.2 + 0.4 / 1.5 + 0.4
    scene = FxScene(
        scene_id="clip-int.fx",
        style=EditStyle.CINEMATIC,
        width=1080,
        height=1920,
        duration_e=1.0,
        duration_f=round(duration_f, 6),
        warp=warp,
        cues=[ZoomCue(cue_id="z", clock="E", start=0.1, end=0.5, intensity=0.6)],
        caption=FxCaptionStyle(template="fx-cinematic", animation="fade"),
        hook=FxHookTitle(text="SMOKE", style="neon", e_start=0.0, e_end=0.6),
    )
    track = build_caption_track(
        [TranscriptWord(text="hello", start=0.0, end=0.6)], 0.0, 1.0
    )
    ass_path = tmp_path / "fx" / "int.ass"
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text(build_caption_ass(scene, track), encoding="utf-8")

    video_path, _ = compute_output_paths(tmp_path / "exports", "proj", 0, "clip-int")
    request = ClipRenderRequest(
        clip_id="clip-int",
        index=0,
        source_path=synthetic_video,
        in_point=0.0,
        out_point=1.0,
        caption_ass_path=ass_path,
        fx_scene=scene,
        output_path=video_path,
    )
    result = render_clip(
        request,
        config=RenderConfig(thumbnail=False, music_path=music),
    )

    media = probe_media(result.output_path)
    assert (media.width, media.height) == (1080, 1920)
    assert media.has_audio is True
    # The compressed timeline is shorter than the 1s source.
    assert media.duration < 1.0


def test_tightener_audio_video_subtitle_sync_e2e(tmp_path: Path) -> None:
    """Real FFmpeg tightener drops silence in BOTH audio and video matching .ass timestamps."""
    import wave
    import numpy as np

    src = tmp_path / "tight_src.mp4"
    # Build 4.8s test clip: [0..0.6] 440Hz, [0.6..4.2] silence, [4.2..4.8] 880Hz
    try:
        run_ffmpeg(
            [
                "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=4.8",
                "-f", "lavfi", "-i",
                "aevalsrc=if(lt(t\\,0.6)\\,0.5*sin(2*PI*440*t)\\,if(gte(t\\,4.2)\\,0.5*sin(2*PI*880*t)\\,0)):s=48000:d=4.8",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                "-c:a", "aac", "-shortest",
                str(src),
            ]
        )
    except Exception:
        pytest.skip("ffmpeg not available for sync e2e")

    from viralcut.core.schemas import ClipEditInstruction, EditPlan

    media_info = probe_media(src)
    transcript = Transcript(
        language="en",
        segments=[
            TranscriptSegment(
                id=0, start=0.05, end=0.55, text="first opening day.",
                words=[
                    TranscriptWord(text="first", start=0.05, end=0.22),
                    TranscriptWord(text="opening", start=0.22, end=0.38),
                    TranscriptWord(text="day.", start=0.38, end=0.55),
                ],
            ),
            TranscriptSegment(
                id=1, start=4.25, end=4.75, text="second.",
                words=[TranscriptWord(text="second", start=4.25, end=4.75)],
            ),
        ],
    )
    cand = CandidateClip(id="sync0", start=0.0, end=4.8, text="first second")
    ctx = _ctx(tmp_path, src)
    ctx.artifacts["ingest"] = IngestResult(media=media_info, audio_path=tmp_path / "audio.wav")
    ctx.artifacts["transcribe"] = TranscriptResult(transcript=transcript)
    ctx.artifacts["rank"] = RankResult(candidates=[cand])
    ctx.artifacts["edit_plan"] = EditPlan(
        source_hash=ctx.source_hash,
        clips=[
            ClipEditInstruction(
                clip_id="sync0", in_point=0.0, out_point=4.8,
                crop_strategy=CropStrategy.CENTER,
            )
        ],
    )

    out_dir = tmp_path / "exports"
    res = RenderStage(
        render_config=RenderConfig(thumbnail=False),
        exports_dir=out_dir,
        force=True,
        tighten_silence=True,
    ).run(ctx)

    clip_res = res.clips[0]
    rendered_m = probe_media(clip_res.output_path)
    assert rendered_m.has_audio is True
    # Preserves 2.0s after "day." (0.55 -> 2.55) + 0.15s lead before "second" -> ~3.25s total, dropping ~1.55s excess silence
    assert 2.8 <= rendered_m.duration <= 3.7

    # Subtitle timestamp for "second" aligns after the 2.0s hold + 0.15s lead (~2.70s), NOT immediately (~0.6s) or raw (4.25s)
    ass_txt = Path(clip_res.caption_ass or "").read_text(encoding="utf-8")
    assert "second" in ass_txt
    second_line = [ln for ln in ass_txt.splitlines() if "second" in ln and ln.startswith("Dialogue:")][0]
    start_ts = second_line.split(",")[1]  # H:MM:SS.cc
    hh, mm, ss = start_ts.split(":")
    ass_sec_t = int(hh) * 3600 + int(mm) * 60 + float(ss)
    assert 2.35 <= ass_sec_t <= 3.05

    # Extract rendered WAV and confirm the 880Hz tone actually starts aligned with ass_sec_t
    wav_path = tmp_path / "check_sync.wav"
    run_ffmpeg(["-hide_banner", "-loglevel", "error", "-y", "-i", str(clip_res.output_path), "-ac", "1", "-ar", "16000", str(wav_path)])
    with wave.open(str(wav_path), "rb") as wf:
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float64)
    sr = 16000
    # Slice [ass_sec_t .. ass_sec_t + 0.35s] where "second" subtitle is displayed -> must contain ~880Hz energy!
    i0 = max(0, int(ass_sec_t * sr))
    i1 = min(len(pcm), int((ass_sec_t + 0.35) * sr))
    seg = pcm[i0:i1]
    assert seg.size >= 1600
    assert float(np.sqrt(np.mean(seg ** 2))) > 500.0
    freqs = np.fft.rfftfreq(len(seg), d=1.0 / sr)
    peak_hz = float(freqs[int(np.argmax(np.abs(np.fft.rfft(seg))))])
    assert 750.0 <= peak_hz <= 1020.0
