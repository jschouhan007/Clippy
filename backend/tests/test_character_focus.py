"""Regression tests for Character Selection & Timeline-Scoped Crop Focus."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from viralcut.api.app import create_app
from viralcut.core.cache import CacheKey, StageCache
from viralcut.core.config import reset_settings_cache
from viralcut.core.schemas import (
    CandidateClip,
    CharacterAppearance,
    CharacterFocusPlan,
    CharacterProfile,
    ClipEditInstruction,
    MediaInfo,
    TimelineCharacterRule,
)
from viralcut.core.security import auth_rate_limiter
from viralcut.editing.plan import PlanConfig, build_edit_plan
from viralcut.projects.db import init_db
from viralcut.vision.character_scanner import (
    character_thumbnail_path,
    compute_face_descriptor,
    descriptor_similarity,
    filter_candidates_by_characters,
    scan_video_characters,
)
from viralcut.vision.face_tracker import (
    CropOverride,
    _active_rule_for_shot,
    _choose_protected_tracks_for_shot,
    _DecodedSample,
    _rebase_timeline_rules,
    _resolve_smoothness_settings,
    inspect_clip_framing,
)
from viralcut.vision.tracker import Detection


def _make_person_frame(
    width: int = 1280,
    height: int = 720,
    *,
    left_shirt: tuple[int, int, int] = (20, 40, 220),   # red-ish BGR
    right_shirt: tuple[int, int, int] = (220, 160, 20), # cyan-blue BGR
    show_left: bool = True,
    show_right: bool = True,
) -> np.ndarray:
    """Create a deterministic 1280x720 synthetic frame with up to two colored speakers."""
    frame = np.full((height, width, 3), 30, dtype=np.uint8)
    if show_left:
        # Left speaker torso + face at x=200..360, y=140..300
        cv2.rectangle(frame, (170, 300), (390, 620), left_shirt, -1)
        cv2.ellipse(frame, (280, 220), (65, 80), 0, 0, 360, (140, 175, 225), -1)
        cv2.circle(frame, (258, 205), 8, (40, 40, 40), -1)
        cv2.circle(frame, (302, 205), 8, (40, 40, 40), -1)
        cv2.line(frame, (262, 255), (298, 255), (60, 60, 120), 3)
    if show_right:
        # Right speaker torso + face at x=920..1080, y=140..300
        cv2.rectangle(frame, (890, 300), (1110, 620), right_shirt, -1)
        cv2.ellipse(frame, (1000, 220), (65, 80), 0, 0, 360, (90, 120, 165), -1)
        cv2.circle(frame, (978, 205), 8, (30, 30, 30), -1)
        cv2.circle(frame, (1022, 205), 8, (30, 30, 30), -1)
        cv2.line(frame, (982, 255), (1018, 255), (50, 50, 90), 3)
    return frame


def _write_two_speaker_mp4(path: Path, *, duration_s: float = 4.0, fps: int = 6) -> None:
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, float(fps), (1280, 720))
    assert writer.isOpened()
    total = int(duration_s * fps)
    for idx in range(total):
        frame = _make_person_frame()
        writer.write(frame)
    writer.release()


def test_character_focus_schemas_roundtrip() -> None:
    plan = CharacterFocusPlan(
        characters=[
            CharacterProfile(
                id="char_1",
                name="Host",
                appearance_count=12,
                avg_x_ratio=0.22,
                first_seen=0.0,
                last_seen=30.0,
                sample_times=[0.5, 5.0, 12.0],
                appearances=[CharacterAppearance(t=0.5, x=200, y=140, width=160, height=160, confidence=0.95)],
                selected=True,
            )
        ],
        selected_character_ids=["char_1"],
        timeline_rules=[
            TimelineCharacterRule(
                id="r1",
                start=0.0,
                end=15.0,
                character_id="char_1",
                mode="focus_character",
                stability_mode="steady_lock",
            )
        ],
        filter_clips_by_selected=True,
        smoothness_preset="ultra_steady",
    )
    dumped = plan.model_dump(mode="json")
    restored = CharacterFocusPlan.model_validate(dumped)
    assert restored.selected_character_ids == ["char_1"]
    assert restored.timeline_rules[0].mode == "focus_character"
    assert restored.smoothness_preset == "ultra_steady"

    inst = ClipEditInstruction(
        clip_id="c1",
        in_point=0.0,
        out_point=10.0,
        character_focus_used=["char_1"],
    )
    assert inst.character_focus_used == ["char_1"]


def test_descriptor_distinguishes_two_speakers() -> None:
    f1 = _make_person_frame()
    d_left_a = compute_face_descriptor(f1, 215, 140, 130, 160)
    d_left_b = compute_face_descriptor(f1, 218, 142, 128, 158)
    d_right = compute_face_descriptor(f1, 935, 140, 130, 160)

    assert len(d_left_a) > 0 and len(d_right) > 0
    sim_same = descriptor_similarity(d_left_a, d_left_b)
    sim_diff = descriptor_similarity(d_left_a, d_right)
    assert sim_same > 0.90
    assert sim_same > sim_diff + 0.15


def test_scan_video_characters_discovers_clusters_and_caches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vid_path = tmp_path / "two_speakers.mp4"
    _write_two_speaker_mp4(vid_path, duration_s=3.0, fps=6)
    cache_dir = tmp_path / "cache"
    cache = StageCache(cache_dir)

    # Return exact synthetic detections for left and right speakers so test is 100% deterministic
    def _fake_detect(frame: Any, **kwargs: Any) -> list[Detection]:
        return [
            Detection(x=215, y=140, width=130, height=160, kind="face", confidence=0.96),
            Detection(x=935, y=140, width=130, height=160, kind="face", confidence=0.94),
        ]

    monkeypatch.setattr("viralcut.vision.character_scanner.detect_faces_multi", _fake_detect)

    profiles = scan_video_characters(
        vid_path,
        project_id="proj_scan",
        cache_dir=cache_dir,
        stage_cache=cache,
        source_hash="hash_scan_1",
        max_samples=10,
    )
    assert len(profiles) == 2
    assert {p.id for p in profiles} == {"char_1", "char_2"}
    assert all(p.appearance_count >= 2 for p in profiles)
    assert all(character_thumbnail_path(cache_dir, "proj_scan", p.id).is_file() for p in profiles)

    # Cached fast-path verification (should not need detect_faces_multi again)
    def _explode(*args: Any, **kwargs: Any) -> list[Detection]:
        raise AssertionError("Should hit StageCache instead of rescanning frames")

    monkeypatch.setattr("viralcut.vision.character_scanner.detect_faces_multi", _explode)
    cached_profiles = scan_video_characters(
        vid_path,
        project_id="proj_scan",
        cache_dir=cache_dir,
        stage_cache=cache,
        source_hash="hash_scan_1",
        max_samples=10,
    )
    assert len(cached_profiles) == 2


def test_filter_candidates_by_characters_with_safe_fallback() -> None:
    cands = [
        CandidateClip(id="c1", start=0.0, end=20.0, text="host intro"),
        CandidateClip(id="c2", start=40.0, end=60.0, text="guest monologue"),
    ]
    focus = {
        "filter_clips_by_selected": True,
        "selected_character_ids": ["char_2"],
        "characters": [
            {"id": "char_1", "sample_times": [5.0, 10.0]},
            {"id": "char_2", "sample_times": [45.0, 52.0]},
        ],
        "timeline_rules": [],
    }
    filtered = filter_candidates_by_characters(cands, focus)
    assert [c.id for c in filtered] == ["c2"]

    # When zero match, fallback safely preserves candidates instead of dropping all
    focus_none = {
        "filter_clips_by_selected": True,
        "selected_character_ids": ["char_99"],
        "characters": [{"id": "char_99", "sample_times": [500.0]}],
        "timeline_rules": [],
    }
    fallback = filter_candidates_by_characters(cands, focus_none)
    assert [c.id for c in fallback] == ["c1", "c2"]


def test_timeline_rule_rebasing_and_steady_lock_prevents_jitter() -> None:
    focus = {
        "smoothness_preset": "ultra_steady",
        "selected_character_ids": ["char_1", "char_2"],
        "timeline_rules": [
            {"id": "r1", "start": 10.0, "end": 22.0, "character_id": "char_1", "mode": "focus_character", "stability_mode": "steady_lock"},
            {"id": "r2", "start": 22.0, "end": 40.0, "character_id": "char_2", "mode": "focus_character", "stability_mode": "steady_lock"},
        ],
    }
    rebased = _rebase_timeline_rules(focus, in_point=15.0, out_point=30.0)
    assert len(rebased) == 2
    assert rebased[0]["rel_start"] == 0.0 and rebased[0]["rel_end"] == 7.0
    assert rebased[1]["rel_start"] == 7.0 and rebased[1]["rel_end"] == 15.0

    r_first = _active_rule_for_shot(rebased, 0.0, 7.0)
    r_second = _active_rule_for_shot(rebased, 7.0, 15.0)
    assert r_first is not None and r_first["character_id"] == "char_1"
    assert r_second is not None and r_second["character_id"] == "char_2"

    lead, limits = _resolve_smoothness_settings(focus, r_first, 0.5)
    assert lead >= 1.35
    assert limits.speed_weight >= 15.0

    # Verify _choose_protected_tracks_for_shot locks strictly on char_1 AND holds on gap frames
    # instead of jumping to unselected track 2
    samples = [
        _DecodedSample(frame_id=i, t_rel=i * 0.5, frame=None, gray=None, cut_is_change=False, scene_id=0)
        for i in range(6)
    ]
    shot_tracks = [
        {1: Detection(x=200, y=140, width=130, height=160, kind="face"), 2: Detection(x=930, y=140, width=130, height=160, kind="face")},
        {1: Detection(x=202, y=140, width=130, height=160, kind="face"), 2: Detection(x=932, y=140, width=130, height=160, kind="face")},
        {2: Detection(x=935, y=140, width=130, height=160, kind="face")},  # char_1 temporarily absent!
        {1: Detection(x=204, y=140, width=130, height=160, kind="face"), 2: Detection(x=932, y=140, width=130, height=160, kind="face")},
        {1: Detection(x=204, y=140, width=130, height=160, kind="face"), 2: Detection(x=932, y=140, width=130, height=160, kind="face")},
        {1: Detection(x=205, y=140, width=130, height=160, kind="face"), 2: Detection(x=930, y=140, width=130, height=160, kind="face")},
    ]
    tmap = {1: {"id": "char_1", "name": "Left Host"}, 2: {"id": "char_2", "name": "Right Guest"}}
    req, leaders, switches, is_group = _choose_protected_tracks_for_shot(
        samples,
        shot_tracks,
        [{1: 0.1, 2: 0.8} for _ in range(6)],  # even if track 2 speaks louder!
        [0.9] * 6,
        source_width=1280,
        source_height=720,
        crop_width=404,
        crop_height=720,
        track_character_map=tmap,
        selected_character_ids={"char_1", "char_2"},
        active_rule=r_first,
    )
    assert switches == 0
    assert is_group is False
    assert req[0] == [1]
    assert req[2] == []  # steady_lock holds position rather than jumping to track 2!
    assert req[3] == [1]
    assert all(l in (1, None) for l in leaders)


def test_inspect_clip_framing_switches_cleanly_at_timeline_rule_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vid_path = tmp_path / "split_rule.mp4"
    _write_two_speaker_mp4(vid_path, duration_s=4.0, fps=6)
    f0 = _make_person_frame()
    desc_left = compute_face_descriptor(f0, 215, 140, 130, 160)
    desc_right = compute_face_descriptor(f0, 935, 140, 130, 160)

    def _fake_detect(frame: Any, **kwargs: Any) -> list[Detection]:
        return [
            Detection(x=215, y=140, width=130, height=160, kind="face", confidence=0.96),
            Detection(x=935, y=140, width=130, height=160, kind="face", confidence=0.96),
        ]

    monkeypatch.setattr("viralcut.vision.face_tracker.detect_faces_multi", _fake_detect)

    focus = {
        "characters": [
            {"id": "char_left", "name": "Left", "descriptor": desc_left, "avg_x_ratio": 0.22, "selected": True},
            {"id": "char_right", "name": "Right", "descriptor": desc_right, "avg_x_ratio": 0.78, "selected": True},
        ],
        "selected_character_ids": ["char_left", "char_right"],
        "timeline_rules": [
            {"id": "r1", "start": 0.0, "end": 2.0, "character_id": "char_left", "mode": "focus_character", "stability_mode": "steady_lock"},
            {"id": "r2", "start": 2.0, "end": 4.0, "character_id": "char_right", "mode": "focus_character", "stability_mode": "steady_lock"},
        ],
        "smoothness_preset": "ultra_steady",
    }
    insp = inspect_clip_framing(
        vid_path,
        in_point=0.0,
        out_point=4.0,
        source_width=1280,
        source_height=720,
        sample_rate_fps=4.0,
        character_focus=focus,
    )
    assert len(insp.shots) >= 2
    assert set(insp.character_focus_used) == {"char_left", "char_right"}

    first_shot_obs = [o for o in insp.observations if o.t < 1.9 and o.actual_crop_box]
    second_shot_obs = [o for o in insp.observations if o.t >= 2.1 and o.actual_crop_box]
    assert first_shot_obs and second_shot_obs
    assert first_shot_obs[0].actual_crop_box.x < 300
    assert second_shot_obs[-1].actual_crop_box.x > 650


def test_build_edit_plan_invalidates_face_track_cache_on_character_focus(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vid_path = tmp_path / "plan_test.mp4"
    _write_two_speaker_mp4(vid_path, duration_s=2.0, fps=6)
    cache = StageCache(tmp_path / "cache")

    calls: list[dict[str, Any] | None] = []

    def _spy_inspect(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs.get("character_focus"))
        return inspect_clip_framing(*args, **{k: v for k, v in kwargs.items() if k != "character_focus"}, character_focus=None)

    from viralcut.vision import face_tracker as ft

    orig_inspect = ft.inspect_clip_framing

    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs.get("character_focus"))
        return orig_inspect(*args, **kwargs)

    monkeypatch.setattr(ft, "inspect_clip_framing", _wrapped)

    cand = [CandidateClip(id="c1", start=0.0, end=2.0, text="hi")]
    media = MediaInfo(path=str(vid_path), duration=2.0, width=1280, height=720, fps=6.0, has_audio=False)

    build_edit_plan(
        cand,
        source_hash="h_plan",
        source_path=vid_path,
        media=media,
        config=PlanConfig(character_focus={"selected_character_ids": ["char_1"], "timeline_rules": []}),
        cache=cache,
    )
    build_edit_plan(
        cand,
        source_hash="h_plan",
        source_path=vid_path,
        media=media,
        config=PlanConfig(character_focus={"selected_character_ids": ["char_2"], "timeline_rules": []}),
        cache=cache,
    )
    assert len(calls) == 2


def test_character_api_endpoints_auth_scan_crud_and_thumbnail(
    tmp_db_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "admin@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "AdminTestPass123!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(tmp_db_url)

    app = create_app()
    tc = TestClient(app)

    # Admin creates a project + writes synthetic source video
    assert tc.post("/api/v1/auth/login", json={"email": "admin@clipcat.ai", "password": "AdminTestPass123!"}).status_code == 200
    vid_path = tmp_path / "api_vid.mp4"
    _write_two_speaker_mp4(vid_path, duration_s=2.0, fps=6)

    proj = tc.post("/api/v1/projects", json={"name": "Interview", "source_path": str(vid_path)}).json()
    pid = proj["id"]

    # Deterministic face scan detections
    monkeypatch.setattr(
        "viralcut.vision.character_scanner.detect_faces_multi",
        lambda frame, **kw: [
            Detection(x=215, y=140, width=130, height=160, kind="face", confidence=0.96),
            Detection(x=935, y=140, width=130, height=160, kind="face", confidence=0.95),
        ],
    )

    scan_res = tc.post(f"/api/v1/projects/{pid}/characters/scan?max_samples=8")
    assert scan_res.status_code == 200
    body = scan_res.json()
    assert len(body["characters"]) == 2
    assert body["characters"][0]["descriptor"] == []  # compact public payload

    # Thumbnail JPEG download works
    thumb_res = tc.get(f"/api/v1/projects/{pid}/characters/{body['characters'][0]['id']}/thumbnail")
    assert thumb_res.status_code == 200
    assert thumb_res.headers["content-type"].startswith("image/jpeg")
    assert len(thumb_res.content) > 200

    # Update selection, names, timeline rules, smoothness preset (without echoing descriptors)
    updated_payload = {
        "characters": [
            {"id": body["characters"][0]["id"], "name": "Host", "selected": True},
            {"id": body["characters"][1]["id"], "name": "Guest", "selected": False},
        ],
        "selected_character_ids": [body["characters"][0]["id"]],
        "timeline_rules": [
            {"id": "r1", "start": 0.0, "end": 1.5, "character_id": body["characters"][0]["id"], "mode": "focus_character", "stability_mode": "steady_lock"},
        ],
        "filter_clips_by_selected": True,
        "smoothness_preset": "ultra_steady",
    }
    put_res = tc.put(f"/api/v1/projects/{pid}/characters", json=updated_payload)
    assert put_res.status_code == 200
    put_data = put_res.json()
    assert put_data["filter_clips_by_selected"] is True
    assert len(put_data["timeline_rules"]) == 1
    assert put_data["characters"][0]["name"] == "Host"

    # Unsubscribed registered user cannot access project characters (402)
    other = TestClient(app)
    assert other.post(
        "/api/v1/auth/register",
        json={"email": "freeuser@example.com", "password": "StrongPassword123!", "full_name": "Free"},
    ).status_code == 201
    assert other.get(f"/api/v1/projects/{pid}/characters").status_code == 402
    assert TestClient(app).get(f"/api/v1/projects/{pid}/characters").status_code == 401


def test_pick_face_on_video_frame_and_frame_faces_endpoint(
    tmp_db_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VIRALCUT_DATABASE_URL", tmp_db_url)
    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("VIRALCUT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("VIRALCUT_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("VIRALCUT_ADMIN_EMAIL", "admin@clipcat.ai")
    monkeypatch.setenv("VIRALCUT_ADMIN_PASSWORD", "AdminTestPass123!")
    reset_settings_cache()
    auth_rate_limiter.reset()
    init_db(tmp_db_url)

    app = create_app()
    tc = TestClient(app)
    assert tc.post("/api/v1/auth/login", json={"email": "admin@clipcat.ai", "password": "AdminTestPass123!"}).status_code == 200

    vid_path = tmp_path / "pick_vid.mp4"
    _write_two_speaker_mp4(vid_path, duration_s=4.0, fps=6)
    proj = tc.post("/api/v1/projects", json={"name": "PickTest", "source_path": str(vid_path)}).json()
    pid = proj["id"]

    monkeypatch.setattr(
        "viralcut.vision.character_scanner.detect_faces_multi",
        lambda frame, **kw: [
            Detection(x=215, y=140, width=130, height=160, kind="face", confidence=0.96),
            Detection(x=935, y=140, width=130, height=160, kind="face", confidence=0.95),
        ],
    )

    # 1. Detect faces at paused frame t=0.5s
    ff_res = tc.post(f"/api/v1/projects/{pid}/characters/frame-faces", json={"t": 0.5})
    assert ff_res.status_code == 200
    ff_data = ff_res.json()
    assert ff_data["frame_width"] == 1280 and ff_data["frame_height"] == 720
    assert len(ff_data["faces"]) == 2

    # 2. Manual clicks via pick-face MUST NOT run automatic AI face detection!
    def _no_ai_during_manual(*args: Any, **kwargs: Any) -> list[Detection]:
        raise AssertionError("Automatic AI face detector should not run during manual face picking!")

    monkeypatch.setattr("viralcut.vision.character_scanner.detect_faces_multi", _no_ai_during_manual)

    # User clicks left person on the video frame
    p1 = tc.post(
        f"/api/v1/projects/{pid}/characters/pick-face",
        json={"t": 0.5, "x_ratio": 0.22, "y_ratio": 0.30},
    )
    assert p1.status_code == 200
    p1_data = p1.json()
    assert p1_data["matched_existing"] is False
    c1_id = p1_data["picked_character"]["id"]
    assert p1_data["picked_character"]["selected"] is True
    assert tc.get(f"/api/v1/projects/{pid}/characters/{c1_id}/thumbnail").status_code == 200

    # 3. User clicks right person in a later scene at t=2.5s
    p2 = tc.post(
        f"/api/v1/projects/{pid}/characters/pick-face",
        json={"t": 2.5, "x_ratio": 0.78, "y_ratio": 0.30},
    )
    assert p2.status_code == 200
    p2_data = p2.json()
    c2_id = p2_data["picked_character"]["id"]
    assert c2_id != c1_id
    assert len(p2_data["plan"]["characters"]) == 2

    # 4. Clicking left person again at t=3.2s matches existing character rather than duplicating
    p1_again = tc.post(
        f"/api/v1/projects/{pid}/characters/pick-face",
        json={"t": 3.2, "x_ratio": 0.22, "y_ratio": 0.30},
    )
    assert p1_again.status_code == 200
    assert p1_again.json()["matched_existing"] is True
    assert p1_again.json()["picked_character"]["id"] == c1_id
    assert len(p1_again.json()["plan"]["characters"]) == 2

    # 5. Assign two separate timeline durations for c1 and c2
    put_res = tc.put(
        f"/api/v1/projects/{pid}/characters",
        json={
            "characters": p1_again.json()["plan"]["characters"],
            "selected_character_ids": [c1_id, c2_id],
            "timeline_rules": [
                {"id": "r1", "start": 0.0, "end": 2.0, "character_id": c1_id, "mode": "focus_character", "stability_mode": "steady_lock"},
                {"id": "r2", "start": 2.0, "end": 4.0, "character_id": c2_id, "mode": "focus_character", "stability_mode": "steady_lock"},
            ],
            "smoothness_preset": "ultra_steady",
        },
    )
    assert put_res.status_code == 200
    assert len(put_res.json()["timeline_rules"]) == 2

    # 6. Deleting a character removes it, its thumbnail, and its timeline rules cleanly
    del_res = tc.delete(f"/api/v1/projects/{pid}/characters/{c1_id}")
    assert del_res.status_code == 200
    del_data = del_res.json()
    assert [c["id"] for c in del_data["characters"]] == [c2_id]
    assert [r["character_id"] for r in del_data["timeline_rules"]] == [c2_id]
    assert tc.get(f"/api/v1/projects/{pid}/characters/{c1_id}/thumbnail").status_code == 404


def test_empty_timeline_gap_and_absent_face_use_ai_clipping(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When timeline is left empty OR focused face is absent, AI framing handles those scenes."""
    vid_path = tmp_path / "mixed_ai.mp4"
    _write_two_speaker_mp4(vid_path, duration_s=4.0, fps=6)
    f0 = _make_person_frame()
    desc_left = compute_face_descriptor(f0, 215, 140, 130, 160)
    desc_right = compute_face_descriptor(f0, 935, 140, 130, 160)

    # First 2s shows left & right; last 2s ONLY shows right speaker (char_left absent)
    def _fake_detect(frame: Any, **kwargs: Any) -> list[Detection]:
        return [Detection(x=935, y=140, width=130, height=160, kind="face", confidence=0.96)]

    monkeypatch.setattr("viralcut.vision.face_tracker.detect_faces_multi", _fake_detect)

    focus = {
        "characters": [
            {"id": "char_left", "name": "Left", "descriptor": desc_left, "avg_x_ratio": 0.22, "selected": True},
        ],
        "selected_character_ids": ["char_left"],
        "timeline_rules": [
            # Rule 1 only covers [0..2]; [2..4] is intentionally LEFT EMPTY!
            {"id": "r1", "start": 0.0, "end": 2.0, "character_id": "char_left", "mode": "focus_character", "stability_mode": "steady_lock"},
        ],
        "smoothness_preset": "ultra_steady",
    }
    insp = inspect_clip_framing(
        vid_path,
        in_point=0.0,
        out_point=4.0,
        source_width=1280,
        source_height=720,
        sample_rate_fps=4.0,
        character_focus=focus,
    )
    # In [0..2], char_left was absent so AI fell back to tracking the visible right face cleanly
    # AND in [2..4] (empty timeline gap), AI framed the visible right face automatically!
    assert len(insp.shots) >= 2
    obs_first = [o for o in insp.observations if o.t < 1.9 and o.actual_crop_box]
    obs_gap = [o for o in insp.observations if o.t >= 2.1 and o.actual_crop_box]
    assert obs_first and obs_gap
    assert obs_first[-1].actual_crop_box.x > 650
    assert obs_gap[-1].actual_crop_box.x > 650
    assert desc_right is not None
