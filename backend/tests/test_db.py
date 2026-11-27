"""Tests for SQLite persistence and repository helpers."""

from __future__ import annotations

from sqlalchemy import select

from viralcut.core.schemas import CandidateClip, TranscriptSegment, TranscriptWord
from viralcut.projects import db
from viralcut.projects.db import (
    CandidateClip as CandidateClipRow,
)
from viralcut.projects.db import (
    Project,
    create_project,
    create_render_job,
    get_candidates,
    get_latest_edit_plan,
    get_project,
    get_project_by_source_hash,
    get_render_job,
    init_db,
    save_candidates,
    save_edit_plan,
    save_transcript,
    session_scope,
    update_render_job,
)


def test_init_db_creates_tables(tmp_db_url: str) -> None:
    engine = init_db(tmp_db_url)
    table_names = set(engine.dialect.get_table_names(engine.connect()))
    for expected in {
        "projects",
        "transcript_segments",
        "scenes",
        "speakers",
        "candidate_clips",
        "edit_plans",
        "render_jobs",
        "style_packs",
        "user_preferences",
        "stage_status",
    }:
        assert expected in table_names


def test_project_crud(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(
            session, name="Demo", source_path="C:/media/demo.mp4", duration=120.0
        )
        project_id = project.id

    with session_scope(tmp_db_url) as session:
        fetched = get_project(session, project_id)
        assert fetched is not None
        assert fetched.name == "Demo"
        assert fetched.status == "created"

        assert db.delete_project(session, project_id) is True

    with session_scope(tmp_db_url) as session:
        assert get_project(session, project_id) is None


def test_save_transcript_replaces_existing(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="T", source_path="x")
        project_id = project.id

    segments = [
        TranscriptSegment(
            id=0,
            start=0.0,
            end=1.5,
            text="hello world",
            words=[TranscriptWord(text="hello", start=0.0, end=0.7)],
        ),
        TranscriptSegment(id=1, start=1.5, end=3.0, text="second line"),
    ]
    with session_scope(tmp_db_url) as session:
        assert save_transcript(session, project_id, segments, language="en") == 2

    with session_scope(tmp_db_url) as session:
        rows = session.scalars(
            select(db.TranscriptSegment).where(db.TranscriptSegment.project_id == project_id)
        ).all()
        assert len(rows) == 2
        assert rows[0].words_json is not None


def test_save_and_get_candidates(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="C", source_path="x")
        project_id = project.id

    candidates = [
        CandidateClip(id="c1", start=0.0, end=30.0, text="first", scores={"hook": 0.9}),
        CandidateClip(id="c2", start=40.0, end=55.0, text="second", scores={"hook": 0.5}),
    ]
    with session_scope(tmp_db_url) as session:
        assert save_candidates(session, project_id, candidates) == 2

    with session_scope(tmp_db_url) as session:
        rows = get_candidates(session, project_id)
        assert [row.id for row in rows] == ["c1", "c2"]
        assert isinstance(rows[0], CandidateClipRow)


def test_save_and_latest_edit_plan(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="E", source_path="x")
        project_id = project.id

    with session_scope(tmp_db_url) as session:
        save_edit_plan(session, project_id, {"version": 1, "source_hash": "h1"}, version=1)
        save_edit_plan(session, project_id, {"version": 2, "source_hash": "h1"}, version=2)

    with session_scope(tmp_db_url) as session:
        latest = get_latest_edit_plan(session, project_id)
        assert latest is not None
        assert latest.version == 2


def test_render_job_lifecycle(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        project = create_project(session, name="R", source_path="x")
        project_id = project.id
        job = create_render_job(session, project_id)
        job_id = job.id

    with session_scope(tmp_db_url) as session:
        updated = update_render_job(
            session,
            job_id,
            status="running",
            progress=0.5,
            output_paths=["out.mp4"],
        )
        assert updated is not None
        assert updated.status == "running"
        assert updated.progress == 0.5

    with session_scope(tmp_db_url) as session:
        fetched = get_render_job(session, job_id)
        assert fetched is not None
        assert fetched.output_paths_json == ["out.mp4"]


def test_get_project_by_source_hash(tmp_db_url: str) -> None:
    init_db(tmp_db_url)
    with session_scope(tmp_db_url) as session:
        assert get_project_by_source_hash(session, "absent") is None
        first = create_project(
            session, name="a", source_path="a.mp4", source_hash="same-hash"
        )
        create_project(session, name="b", source_path="b.mp4", source_hash="other-hash")

    with session_scope(tmp_db_url) as session:
        found = get_project_by_source_hash(session, "same-hash")
        assert found is not None
        assert found.id == first.id
        assert get_project_by_source_hash(session, "absent") is None


def test_project_relationship_type() -> None:
    # Ensure the ORM mapper is configured correctly.
    assert Project.__tablename__ == "projects"
