"""Tests for the QA validator and the QA stage.

Real-media cases generate tiny synthetic clips with the bundled ``static-ffmpeg``
binary and validate them with ffprobe; they skip gracefully when ffmpeg is
unavailable. Intentional-failure cases (wrong resolution, silent audio,
zero-length) assert that the corresponding fatal check fails.
"""

from __future__ import annotations

import json
from pathlib import Path

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.ffmpeg import run_ffmpeg
from viralcut.core.schemas import CropBox, CropStrategy
from viralcut.editing.render import (
    ClipRenderRequest,
    RenderConfig,
    compute_output_paths,
    render_clip,
)
from viralcut.editing.stage import RenderedClip, RenderResult
from viralcut.projects.db import create_project, init_db, session_scope
from viralcut.quality.stage import QAStage
from viralcut.quality.validator import QASpec, measure_mean_volume, validate_clip
from viralcut.vision.face_tracker import FaceBox
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _render_valid_clip(
    tmp_path: Path, source: Path, *, name: str = "clip"
) -> Path:
    """Render ``source`` into a valid 1080x1920 clip and return its path."""
    video_path, _ = compute_output_paths(tmp_path / "exports", "unit", 0, name)
    result = render_clip(
        ClipRenderRequest(
            clip_id=name,
            index=0,
            source_path=source,
            in_point=0.0,
            out_point=1.0,
            crop_strategy=CropStrategy.CENTER,
            output_path=video_path,
        ),
        config=RenderConfig(thumbnail=False),
    )
    return result.output_path


def _make_wrong_resolution(path: Path) -> Path:
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=640x480:rate=15:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-shortest",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ]
    )
    return path


def _make_silent_audio(path: Path) -> Path:
    run_ffmpeg(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=1080x1920:rate=15:duration=1",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=stereo:sample_rate=44100",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ]
    )
    return path


def _check(report, name: str):
    return next(check for check in report.checks if check.name == name)


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------


def test_validate_clip_missing_file_fails(tmp_path: Path) -> None:
    report = validate_clip(tmp_path / "nope.mp4")
    assert report.passed is False
    assert _check(report, "file_exists").passed is False


def test_validate_clip_zero_length_fails(tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    report = validate_clip(empty)
    assert report.passed is False
    assert _check(report, "file_exists").passed is False


def test_validate_clip_passes_for_valid_render(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video)
    report = validate_clip(clip, spec=QASpec(expected_duration=1.0))
    assert report.passed is True
    assert _check(report, "resolution").passed is True
    assert _check(report, "video_codec").passed is True
    assert _check(report, "audio_present").passed is True
    assert _check(report, "aspect_ratio").passed is True
    assert _check(report, "duration").passed is True


def test_validate_clip_wrong_resolution_fails(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _make_wrong_resolution(tmp_path / "wrong.mp4")
    report = validate_clip(clip, spec=QASpec(expected_duration=1.0))
    assert report.passed is False
    resolution = _check(report, "resolution")
    assert resolution.passed is False
    assert "1080x1920" in (resolution.expected or "")


def test_validate_clip_silent_audio_fails(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _make_silent_audio(tmp_path / "silent.mp4")
    report = validate_clip(clip, spec=QASpec(expected_duration=1.0))
    assert report.passed is False
    assert _check(report, "audio_present").passed is True
    assert _check(report, "audio_not_silent").passed is False


def test_validate_clip_silence_can_be_non_fatal(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _make_silent_audio(tmp_path / "silent2.mp4")
    report = validate_clip(
        clip, spec=QASpec(expected_duration=1.0, silence_is_fatal=False)
    )
    check = _check(report, "audio_not_silent")
    assert check.passed is False
    assert check.fatal is False
    # Non-fatal failure does not fail the report.
    assert report.passed is True


def test_validate_clip_missing_caption_is_warning(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video)
    report = validate_clip(
        clip,
        spec=QASpec(
            expected_duration=1.0,
            require_captions=True,
            caption_path=str(tmp_path / "absent.ass"),
        ),
    )
    caption = _check(report, "captions_present")
    assert caption.passed is False
    assert caption.fatal is False
    assert report.passed is True


def test_validate_clip_no_audio_expected_skips_audio(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video, name="clip-na")
    report = validate_clip(clip, spec=QASpec(expected_duration=1.0, require_audio=False))
    assert report.passed is True
    assert all(check.name != "audio_present" for check in report.checks)


def test_measure_mean_volume_returns_float(tmp_path: Path, synthetic_video: Path) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video, name="clip-vol")
    volume = measure_mean_volume(clip)
    assert volume is not None
    assert volume > -50.0


# ---------------------------------------------------------------------------
# Reframe checks (Phase 4)
# ---------------------------------------------------------------------------
# 16:9 source cropped to a 9:16 window: crop covers source x 656..1264.
_CROP_BOX = CropBox(x=656, y=0, width=608, height=1080)
_CENTER_FACE = FaceBox(x=860, y=300, width=200, height=300)  # inside the crop
_OFFSCREEN_FACE = FaceBox(x=200, y=300, width=200, height=300)  # left of the crop


def test_validate_clip_adds_reframe_checks_when_data_supplied(
    tmp_path: Path, synthetic_video: Path
) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video, name="reframe-ok")
    faces = [_CENTER_FACE for _ in range(6)]
    keyframes = [
        {"t": 0.0, "crop_x": 656, "focal_x": 960.0},
        {"t": 1.0, "crop_x": 660, "focal_x": 964.0},
    ]
    report = validate_clip(
        clip,
        spec=QASpec(expected_duration=1.0),
        faces=faces,
        crop_keyframes=keyframes,
        crop_box=_CROP_BOX,
    )
    names = {check.name for check in report.checks}
    assert {"reframe_empty_spans", "reframe_face_in_frame", "reframe_motion"} <= names
    assert report.details["reframe_checks"] == "3"
    assert report.passed is True


def test_validate_clip_reframe_flags_bad_crop_as_warning(
    tmp_path: Path, synthetic_video: Path
) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video, name="reframe-bad")
    report = validate_clip(
        clip,
        spec=QASpec(expected_duration=1.0),
        faces=[_OFFSCREEN_FACE for _ in range(6)],
        crop_box=_CROP_BOX,
    )
    face_check = _check(report, "reframe_face_in_frame")
    assert face_check.passed is False
    assert face_check.fatal is False  # warning by default -> report still passes
    assert report.passed is True


def test_validate_clip_omits_reframe_checks_without_data(
    tmp_path: Path, synthetic_video: Path
) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video, name="reframe-none")
    report = validate_clip(clip, spec=QASpec(expected_duration=1.0))
    assert all(not check.name.startswith("reframe_") for check in report.checks)
    assert "reframe_checks" not in report.details


def test_validate_clip_reframe_checks_can_be_disabled(
    tmp_path: Path, synthetic_video: Path
) -> None:
    clip = _render_valid_clip(tmp_path, synthetic_video, name="reframe-off")
    report = validate_clip(
        clip,
        spec=QASpec(expected_duration=1.0, reframe_checks=False),
        faces=[_CENTER_FACE for _ in range(6)],
        crop_box=_CROP_BOX,
    )
    assert all(not check.name.startswith("reframe_") for check in report.checks)


# ---------------------------------------------------------------------------
# QA stage
# ---------------------------------------------------------------------------


def _ctx_with_render(tmp_path: Path, source: Path, clip: RenderedClip) -> PipelineContext:
    source_hash = "hash-qa"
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
    ctx.artifacts["render"] = RenderResult(
        clips=[clip], exports_dir=str(tmp_path / "exports")
    )
    return ctx


def test_qa_stage_writes_report_and_passes(tmp_path: Path, synthetic_video: Path) -> None:
    clip_path = _render_valid_clip(tmp_path, synthetic_video, name="qa-clip")
    clip = RenderedClip(
        clip_id="qa-clip",
        index=0,
        in_point=0.0,
        out_point=1.0,
        duration=1.0,
        output_path=str(clip_path),
        has_audio=True,
    )
    ctx = _ctx_with_render(tmp_path, synthetic_video, clip)
    result = QAStage(exports_dir=tmp_path / "exports").run(ctx)

    assert result.skipped is False
    assert result.passed is True
    assert result.count == 1
    assert result.report_path is not None
    report_file = Path(result.report_path)
    assert report_file.is_file()
    payload = json.loads(report_file.read_text(encoding="utf-8"))
    assert payload["passed"] is True

    queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=ctx.database_url)
    assert queue.is_done(QAStage.name, QAStage.version) is True


def test_qa_stage_reports_failure(tmp_path: Path, synthetic_video: Path) -> None:
    clip_path = _make_wrong_resolution(tmp_path / "bad.mp4")
    clip = RenderedClip(
        clip_id="bad",
        index=0,
        in_point=0.0,
        out_point=1.0,
        duration=1.0,
        output_path=str(clip_path),
        has_audio=True,
    )
    ctx = _ctx_with_render(tmp_path, synthetic_video, clip)
    result = QAStage(exports_dir=tmp_path / "exports").run(ctx)
    assert result.passed is False
    assert result.failed_count == 1
    assert "resolution" in result.clips[0].fatal_failures


def test_qa_stage_resumes(tmp_path: Path, synthetic_video: Path) -> None:
    clip_path = _render_valid_clip(tmp_path, synthetic_video, name="qa-resume")
    clip = RenderedClip(
        clip_id="qa-resume",
        index=0,
        in_point=0.0,
        out_point=1.0,
        duration=1.0,
        output_path=str(clip_path),
        has_audio=True,
    )
    ctx = _ctx_with_render(tmp_path, synthetic_video, clip)
    first = QAStage(exports_dir=tmp_path / "exports").run(ctx)
    assert first.skipped is False

    ctx2 = _ctx_with_render(tmp_path, synthetic_video, clip)
    second = QAStage(exports_dir=tmp_path / "exports").run(ctx2)
    assert second.skipped is True
