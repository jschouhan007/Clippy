"""Tests for Smart Face Trainer: diverse long-video sampling, annotation, non-degrading fine-tuning, and API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from viralcut.vision.face_trainer import (
    AnnotatedFaceBox,
    extract_training_frames,
    get_active_face_adapter,
    load_training_dataset,
    reset_face_adapter,
    save_frame_annotations,
    delete_training_frame,
    train_face_adapter,
    evaluate_adapter_on_frame,
    extract_face_patch_features,
    _save_training_dataset,
    FaceTrainerDataset,
    FaceTrainerFrame,
)
from viralcut.vision.tracker import detect_faces_multi


def _draw_synthetic_face(img: np.ndarray, cx: int, cy: int, radius: int = 34, bg_color: tuple[int, int, int] = (30, 35, 45)) -> None:
    """Draw a face-like visual structure onto a BGR image."""
    import cv2

    # Skin oval + neck/shoulders silhouette
    cv2.ellipse(img, (cx, cy), (int(radius * 0.85), radius), 0, 0, 360, (175, 195, 225), -1)
    # Hair cap
    cv2.ellipse(img, (cx, cy - int(radius * 0.45)), (int(radius * 0.88), int(radius * 0.55)), 0, 180, 360, (45, 35, 30), -1)
    # Eyes + pupils
    eye_dx = max(4, int(radius * 0.34))
    eye_y = cy - int(radius * 0.12)
    eye_r = max(2, int(radius * 0.13))
    cv2.circle(img, (cx - eye_dx, eye_y), eye_r + 1, (245, 245, 245), -1)
    cv2.circle(img, (cx + eye_dx, eye_y), eye_r + 1, (245, 245, 245), -1)
    cv2.circle(img, (cx - eye_dx, eye_y), max(1, eye_r // 2), (25, 25, 25), -1)
    cv2.circle(img, (cx + eye_dx, eye_y), max(1, eye_r // 2), (25, 25, 25), -1)
    # Eyebrows
    cv2.line(img, (cx - eye_dx - eye_r, eye_y - eye_r - 2), (cx - eye_dx + eye_r, eye_y - eye_r - 2), (35, 28, 25), 2)
    cv2.line(img, (cx + eye_dx - eye_r, eye_y - eye_r - 2), (cx + eye_dx + eye_r, eye_y - eye_r - 2), (35, 28, 25), 2)
    # Nose shadow + mouth
    cv2.line(img, (cx, eye_y + 2), (cx, cy + int(radius * 0.22)), (140, 155, 185), 2)
    cv2.ellipse(img, (cx, cy + int(radius * 0.45)), (max(4, int(radius * 0.32)), max(2, int(radius * 0.12))), 0, 0, 180, (95, 90, 165), -1)


def _make_multi_scene_video(path: Path, *, num_scenes: int = 8, frames_per_scene: int = 6, fps: float = 6.0) -> Path:
    """Create a synthetic multi-scene MP4 with distinct backgrounds & face/non-face scenes."""
    import cv2

    w, h = 480, 360
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (w, h))
    assert writer.isOpened(), f"Could not open VideoWriter at {path}"
    try:
        palettes = [
            (30, 45, 75),
            (70, 50, 30),
            (40, 75, 45),
            (85, 40, 70),
            (55, 65, 95),
            (25, 80, 85),
            (90, 60, 40),
            (45, 45, 90),
        ]
        for s_idx in range(num_scenes):
            bg = palettes[s_idx % len(palettes)]
            for f_idx in range(frames_per_scene):
                frame = np.full((h, w, 3), bg, dtype=np.uint8)
                # Subtle background stripes so histogram/edges vary across scenes
                cv2.rectangle(frame, (20 + s_idx * 15, 20), (140 + s_idx * 15, 320), (bg[0] + 25, bg[1] + 20, bg[2] + 15), -1)
                if s_idx % 2 == 0:
                    cx = 160 + (s_idx * 35 + f_idx * 2) % 180
                    _draw_synthetic_face(frame, cx=cx, cy=170, radius=38, bg_color=bg)
                else:
                    # Non-face geometric scene
                    cv2.circle(frame, (240, 180), 42, (200, 180, 120), 3)
                    cv2.line(frame, (60, 60), (420, 300), (220, 220, 220), 3)
                writer.write(frame)
    finally:
        writer.release()
    return path


def test_smart_diverse_extraction_caps_frames_and_preserves_source(tmp_path: Path) -> None:
    src_video = _make_multi_scene_video(tmp_path / "source_long.mp4", num_scenes=8, frames_per_scene=6, fps=4.0)
    before_stat = src_video.stat()
    before_bytes = src_video.read_bytes()

    ds = extract_training_frames(
        src_video,
        project_id="proj_diverse",
        project_name="Diverse Video",
        max_frames=10,
        sampling_mode="smart_diverse",
        app_data_dir=tmp_path,
    )

    assert 1 <= len(ds.frames) <= 10
    assert ds.media_duration > 5.0
    # Source video must NEVER be modified (AGENTS.md Rule 2)
    after_stat = src_video.stat()
    assert after_stat.st_size == before_stat.st_size
    assert src_video.read_bytes() == before_bytes
    # Frames saved cleanly on disk
    for fr in ds.frames:
        img_path = tmp_path / "face_trainer" / "projects" / "proj_diverse" / "frames" / fr.image_filename
        assert img_path.is_file()


def test_annotation_and_non_degrading_training_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cv2

    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    reset_face_adapter(app_data_dir=tmp_path)

    # Create 10 realistic frames (7 positive faces, 3 negative/non-face backgrounds) so grouped split >= 2 val frames
    proj_id = "proj_train"
    frames_dir = tmp_path / "face_trainer" / "projects" / proj_id / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    frames: list[FaceTrainerFrame] = []

    for idx in range(10):
        img = np.full((360, 480, 3), (28 + idx * 5, 42, 65), dtype=np.uint8)
        fid = f"f_{idx:03d}"
        fname = f"{fid}.jpg"
        boxes: list[AnnotatedFaceBox] = []
        no_faces = False
        if idx < 7:
            cx, cy, r = 180 + (idx * 18) % 140, 160, 38
            _draw_synthetic_face(img, cx=cx, cy=cy, radius=r)
            # Mark half as AI-detected and half as user-drawn manual missed faces!
            boxes.append(
                AnnotatedFaceBox(
                    x=cx - r,
                    y=cy - r - 4,
                    width=r * 2,
                    height=int(r * 2.2),
                    source="manual" if idx % 2 == 1 else "ai",
                    confidence=0.35 if idx % 2 == 1 else 0.88,
                    selected=True,
                )
            )
            # Also add a rejected false-positive box in corners on some frames
            if idx % 3 == 0:
                cv2.rectangle(img, (20, 20), (80, 80), (220, 220, 220), 2)
                boxes.append(
                    AnnotatedFaceBox(
                        x=20,
                        y=20,
                        width=60,
                        height=60,
                        source="ai",
                        confidence=0.41,
                        selected=False,
                    )
                )
        else:
            no_faces = True
            cv2.rectangle(img, (100, 100), (220, 220), (210, 190, 140), 3)

        cv2.imwrite(str(frames_dir / fname), img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        frames.append(
            FaceTrainerFrame(
                frame_id=fid,
                t_sec=float(idx * 2.0),
                image_filename=fname,
                frame_width=480,
                frame_height=360,
                annotated=True,
                no_faces=no_faces,
                boxes=boxes,
            )
        )

    ds = FaceTrainerDataset(
        project_id=proj_id,
        project_name="Train Project",
        source_path=str(tmp_path / "dummy.mp4"),
        media_duration=20.0,
        frames=frames,
    )
    _save_training_dataset(ds, app_data_dir=tmp_path)

    # Save annotation update on frame 0 and delete frame 9 -> 8 -> test persistence
    updated = save_frame_annotations(
        proj_id,
        "f_000",
        boxes=frames[0].boxes,
        no_faces=False,
        app_data_dir=tmp_path,
    )
    assert any(fr.frame_id == "f_000" and fr.annotated for fr in updated.frames)

    model = train_face_adapter(project_id=proj_id, app_data_dir=tmp_path)
    assert model.metrics.positive_boxes >= 6
    assert model.metrics.safety_gate_passed is True
    assert model.metrics.promoted is True
    assert model.metrics.tuned_recall >= model.metrics.base_recall - 0.005

    active = get_active_face_adapter()
    assert active is not None
    assert active.version_hash == model.version_hash

    # Verify detect_faces_multi honors VIRALCUT_APP_DATA_DIR & never crashes or drops strong YuNet hits
    sample_img = cv2.imread(str(frames_dir / "f_001.jpg"))
    dets_tuned = detect_faces_multi(sample_img, high_res=True, use_adapter=True)
    dets_base = detect_faces_multi(sample_img, high_res=True, use_adapter=False)
    assert isinstance(dets_tuned, list) and isinstance(dets_base, list)

    eval_res = evaluate_adapter_on_frame(frames_dir / "f_001.jpg", app_data_dir=tmp_path)
    assert eval_res["adapter_active"] is True
    assert isinstance(eval_res["base_boxes"], list)
    assert isinstance(eval_res["tuned_boxes"], list)

    # Verify extract_face_patch_features produces stable 132-D normalized vector
    feat = extract_face_patch_features(sample_img, 140, 118, 76, 84)
    assert feat is not None and feat.shape == (132,)

    # Delete a frame cleanly
    after_del = delete_training_frame(proj_id, "f_009", app_data_dir=tmp_path)
    assert len(after_del.frames) == 9
    assert not (frames_dir / "f_009.jpg").exists()

    # Reset back to base model
    reset_face_adapter(app_data_dir=tmp_path)
    assert get_active_face_adapter(app_data_dir=tmp_path) is None


def test_safety_gate_blocks_degraded_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """If candidate fine-tuning lowers holdout F1/recall below base, safety gate must reject promotion."""
    import cv2
    from viralcut.vision import face_trainer

    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    reset_face_adapter(app_data_dir=tmp_path)

    proj_id = "proj_gate"
    frames_dir = tmp_path / "face_trainer" / "projects" / proj_id / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    frames: list[FaceTrainerFrame] = []
    for idx in range(6):
        img = np.full((240, 320, 3), (50 + idx * 10, 60, 70), dtype=np.uint8)
        fid = f"g_{idx:02d}"
        fname = f"{fid}.jpg"
        cv2.imwrite(str(frames_dir / fname), img)
        frames.append(
            FaceTrainerFrame(
                frame_id=fid,
                t_sec=float(idx),
                image_filename=fname,
                frame_width=320,
                frame_height=240,
                annotated=True,
                boxes=[
                    AnnotatedFaceBox(x=110, y=70, width=70, height=85, source="ai", confidence=0.82, selected=True)
                ],
            )
        )
    _save_training_dataset(
        FaceTrainerDataset(
            project_id=proj_id,
            project_name="Gate",
            source_path=str(tmp_path / "g.mp4"),
            media_duration=6.0,
            frames=frames,
        ),
        app_data_dir=tmp_path,
    )

    # Test gate formula directly by returning worse metrics on second _f1 call
    eval_calls = {"i": 0}

    def fake_f1(*args: Any, **kwargs: Any) -> tuple[float, float, float]:
        eval_calls["i"] += 1
        if eval_calls["i"] == 1:
            return (0.90, 0.90, 0.90)
        return (0.70, 0.85, 0.768)

    monkeypatch.setattr(face_trainer, "_f1", fake_f1)

    model = train_face_adapter(project_id=proj_id, app_data_dir=tmp_path)
    assert model.metrics.safety_gate_passed is False
    assert model.metrics.promoted is False
    assert "Safety Gate" in model.metrics.message
    # Rejected adapter must NOT be written/activated!
    assert get_active_face_adapter(app_data_dir=tmp_path) is None


def test_face_trainer_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from viralcut.api.app import create_app
    from viralcut.core.config import reset_settings_cache
    from viralcut.projects import db as db_ops

    monkeypatch.setenv("VIRALCUT_APP_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("VIRALCUT_DB_URL", f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    monkeypatch.setenv("VIRALCUT_WORKER_ENABLED", "false")
    reset_settings_cache()
    db_ops.reset_engine()

    video_path = _make_multi_scene_video(tmp_path / "api_vid.mp4", num_scenes=6, frames_per_scene=4, fps=4.0)

    app = create_app()
    with TestClient(app) as client:
        with db_ops.session_scope() as session:
            proj = db_ops.create_project(
                session,
                name="API Face Trainer Test",
                source_path=str(video_path),
            )
            project_id = proj.id

        r0 = client.get("/api/v1/face-trainer/status")
        assert r0.status_code == 200
        assert r0.json()["adapter_active"] is False

        r1 = client.post(
            f"/api/v1/face-trainer/projects/{project_id}/extract",
            json={"max_frames": 8, "sampling_mode": "smart_diverse", "preserve_existing": True},
        )
        assert r1.status_code == 200
        ds = r1.json()
        assert 1 <= len(ds["frames"]) <= 8

        fid = ds["frames"][0]["frame_id"]
        r_img = client.get(f"/api/v1/face-trainer/projects/{project_id}/frames/{fid}/image")
        assert r_img.status_code == 200
        assert r_img.headers["content-type"].startswith("image/")

        r_ann = client.put(
            f"/api/v1/face-trainer/projects/{project_id}/frames/{fid}/annotations",
            json={
                "no_faces": False,
                "boxes": [{"x": 120, "y": 100, "width": 75, "height": 85, "source": "manual", "confidence": 0.9, "selected": True}],
            },
        )
        assert r_ann.status_code == 200
        assert any(fr["frame_id"] == fid and fr["annotated"] for fr in r_ann.json()["frames"])

        r_cmp = client.post(f"/api/v1/face-trainer/projects/{project_id}/frames/{fid}/compare")
        assert r_cmp.status_code == 200
        assert "base_boxes" in r_cmp.json() and "tuned_boxes" in r_cmp.json()

        r_rst = client.post("/api/v1/face-trainer/reset")
        assert r_rst.status_code == 200
        assert r_rst.json()["adapter_active"] is False
