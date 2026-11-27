"""Tests for paths, schemas and CLI smoke behaviour."""

from __future__ import annotations

import json
from pathlib import Path

from viralcut import __version__
from viralcut.cli import main
from viralcut.core import paths as paths_module
from viralcut.core.schemas import (
    CandidateClip,
    EditPlan,
    MediaInfo,
    QAReport,
    RenderJob,
    RenderStatus,
)


def test_sanitize_name_removes_illegal_chars() -> None:
    assert paths_module.sanitize_name("a/b:c*d?") == "a_b_c_d_"
    assert paths_module.sanitize_name("   ") == "item"
    assert paths_module.sanitize_name("CON") == "_CON"
    # Path traversal is neutralised: leading dots are stripped.
    assert paths_module.sanitize_name("../evil") == "_evil"


def test_project_artifact_path_is_scoped(tmp_path: Path) -> None:
    artifact = paths_module.project_artifact_path(
        tmp_path, "proj1", filename="out.srt", extra_dirs=("captions",)
    )
    assert artifact == tmp_path / "proj1" / "captions" / "out.srt"
    assert artifact.parent.is_dir()


def test_media_info_schema() -> None:
    info = MediaInfo(path="x.mp4", duration=10.0, width=1920, height=1080)
    assert info.schema_version
    assert info.has_audio is False


def test_orchestration_models_forbid_extra_fields() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        MediaInfo(path="x.mp4", duration=1.0, unexpected=1)  # type: ignore[call-arg]

    with pytest.raises(ValidationError):
        EditPlan(source_hash="h", unexpected=True)  # type: ignore[call-arg]


def test_candidate_and_render_job_defaults() -> None:
    candidate = CandidateClip(id="c1", start=0.0, end=30.0)
    assert candidate.scores == {}
    job = RenderJob(id="j1", project_id="p1")
    assert job.status == RenderStatus.PENDING
    assert job.output_paths == []
    report = QAReport(checks=[])
    assert report.passed is False


def test_cli_version(capsys) -> None:
    assert main(["--version"]) == 0
    out = capsys.readouterr().out
    assert __version__ in out


def test_cli_doctor_smoke(capsys) -> None:
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "doctor" in out
    assert "python" in out


def test_cli_doctor_json(capsys) -> None:
    assert main(["doctor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["viralcut_version"] == __version__
    assert "tools" in payload
    assert "directories" in payload


def test_cli_run_missing_file(capsys) -> None:
    # A missing source is a clean error with a non-zero exit code.
    assert main(["run", "definitely_missing_video.mp4"]) == 2
    err = capsys.readouterr().err
    assert "not found" in err
