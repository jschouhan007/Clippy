"""Face Trainer API routes — real-frame annotation, diverse long-video sampling & safe fine-tuning."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from viralcut.api.deps import (
    get_current_settings,
    get_db,
    require_owned_project,
    require_subscribed_user,
)
from viralcut.core.config import Settings
from viralcut.core.logging import get_logger
from viralcut.projects import db as db_ops
from viralcut.vision.face_trainer import (
    AnnotatedFaceBox,
    FaceAdapterModel,
    FaceTrainerDataset,
    delete_training_frame,
    evaluate_adapter_on_frame,
    extract_training_frames,
    get_active_face_adapter,
    get_training_frame_path,
    list_training_datasets,
    load_training_dataset,
    reset_face_adapter,
    save_frame_annotations,
    train_face_adapter,
)

_logger = get_logger("api.face_trainer")

router = APIRouter(tags=["face_trainer"])


class ExtractFramesRequest(BaseModel):
    max_frames: int = Field(default=20, ge=6, le=48)
    sampling_mode: str = Field(default="smart_diverse")  # "smart_diverse" | "uniform"
    preserve_existing: bool = True


class SaveAnnotationsRequest(BaseModel):
    boxes: list[AnnotatedFaceBox] = Field(default_factory=list)
    no_faces: bool = False


class TrainModelRequest(BaseModel):
    project_id: str | None = None


@router.get("/face-trainer/status")
def get_face_trainer_status(
    user: db_ops.User = Depends(require_subscribed_user),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Return active fine-tuned FaceAdapter status, safety metrics, and local datasets."""
    app_data = settings.resolved_app_data_dir()
    adapter = get_active_face_adapter(app_data_dir=app_data)
    datasets = list_training_datasets(app_data_dir=app_data)

    total_frames = sum(len(d.frames) for d in datasets)
    annotated_frames = sum(
        sum(
            1
            for fr in d.frames
            if fr.annotated or fr.no_faces or any(b.source == "manual" or not b.selected for b in fr.boxes)
        )
        for d in datasets
    )
    total_pos_boxes = sum(
        sum(sum(1 for b in fr.boxes if b.selected and not fr.no_faces) for fr in d.frames)
        for d in datasets
    )

    return {
        "adapter_active": adapter is not None,
        "adapter": adapter.model_dump(mode="json") if adapter is not None else None,
        "datasets_count": len(datasets),
        "total_frames": total_frames,
        "annotated_frames": annotated_frames,
        "total_positive_boxes": total_pos_boxes,
        "datasets": [
            {
                "project_id": d.project_id,
                "project_name": d.project_name,
                "media_duration": d.media_duration,
                "frames_count": len(d.frames),
                "annotated_count": sum(1 for fr in d.frames if fr.annotated or fr.no_faces),
                "updated_at": d.updated_at,
            }
            for d in datasets
        ],
    }


@router.get("/face-trainer/projects/{project_id}/frames", response_model=FaceTrainerDataset)
def get_project_trainer_frames(
    project_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FaceTrainerDataset:
    """Return existing extracted training frames & annotations for ``project_id``."""
    project = require_owned_project(db, project_id, user)
    app_data = settings.resolved_app_data_dir()
    existing = load_training_dataset(project_id, app_data_dir=app_data)
    if existing is not None:
        return existing
    return FaceTrainerDataset(
        project_id=project.id,
        project_name=project.name,
        source_path=project.source_path or "",
        media_duration=float(project.duration or 0.0),
        frames=[],
    )


@router.post("/face-trainer/projects/{project_id}/extract", response_model=FaceTrainerDataset)
def extract_project_trainer_frames(
    project_id: str,
    payload: ExtractFramesRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FaceTrainerDataset:
    """Extract smart diverse frames directly from the full original source video."""
    project = require_owned_project(db, project_id, user)
    if not project.source_path:
        raise HTTPException(status_code=404, detail="Project source video missing.")
    source = Path(project.source_path)
    if not source.is_file():
        raise HTTPException(status_code=404, detail=f"Original video '{source}' not found on disk.")

    rotation = 0
    try:
        from viralcut.ingest.probe import probe_media

        probed = probe_media(source)
        rotation = abs(int(getattr(probed, "rotation", 0) or 0)) % 360
    except Exception:
        pass

    try:
        return extract_training_frames(
            source,
            project_id=project.id,
            project_name=project.name,
            max_frames=payload.max_frames,
            sampling_mode=payload.sampling_mode,
            rotation=rotation,
            app_data_dir=settings.resolved_app_data_dir(),
            preserve_existing_annotations=payload.preserve_existing,
        )
    except Exception as exc:
        _logger.exception("Frame extraction failed for %s: %s", project_id, exc)
        raise HTTPException(status_code=500, detail=f"Could not extract training frames: {exc}") from exc


@router.get("/face-trainer/projects/{project_id}/frames/{frame_id}/image")
def get_trainer_frame_image(
    project_id: str,
    frame_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FileResponse:
    """Stream extracted JPEG frame from the original source video."""
    require_owned_project(db, project_id, user)
    app_data = settings.resolved_app_data_dir()
    ds = load_training_dataset(project_id, app_data_dir=app_data)
    if ds is None:
        raise HTTPException(status_code=404, detail="Trainer dataset not found.")
    frame = next((f for f in ds.frames if f.frame_id == frame_id), None)
    if frame is None:
        raise HTTPException(status_code=404, detail="Frame not found.")
    img_path = get_training_frame_path(project_id, frame.image_filename, app_data_dir=app_data)
    if not img_path.is_file():
        raise HTTPException(status_code=404, detail="Extracted image file missing.")
    return FileResponse(path=str(img_path), media_type="image/jpeg")


@router.put("/face-trainer/projects/{project_id}/frames/{frame_id}/annotations", response_model=FaceTrainerDataset)
def put_trainer_frame_annotations(
    project_id: str,
    frame_id: str,
    payload: SaveAnnotationsRequest,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FaceTrainerDataset:
    """Save selected/drawn face boxes or mark No Faces on a training frame."""
    require_owned_project(db, project_id, user)
    try:
        return save_frame_annotations(
            project_id,
            frame_id,
            boxes=payload.boxes,
            no_faces=payload.no_faces,
            app_data_dir=settings.resolved_app_data_dir(),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/face-trainer/projects/{project_id}/frames/{frame_id}", response_model=FaceTrainerDataset)
def remove_trainer_frame(
    project_id: str,
    frame_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> FaceTrainerDataset:
    """Remove a noisy or unneeded frame from the training dataset."""
    require_owned_project(db, project_id, user)
    try:
        return delete_training_frame(project_id, frame_id, app_data_dir=settings.resolved_app_data_dir())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/face-trainer/projects/{project_id}/frames/{frame_id}/compare")
def compare_trainer_frame(
    project_id: str,
    frame_id: str,
    user: db_ops.User = Depends(require_subscribed_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Compare Base YuNet vs active Fine-Tuned FaceAdapter live on one frame."""
    require_owned_project(db, project_id, user)
    app_data = settings.resolved_app_data_dir()
    ds = load_training_dataset(project_id, app_data_dir=app_data)
    if ds is None:
        raise HTTPException(status_code=404, detail="Trainer dataset not found.")
    frame = next((f for f in ds.frames if f.frame_id == frame_id), None)
    if frame is None:
        raise HTTPException(status_code=404, detail="Frame not found.")
    img_path = get_training_frame_path(project_id, frame.image_filename, app_data_dir=app_data)
    if not img_path.is_file():
        raise HTTPException(status_code=404, detail="Extracted image missing.")
    return evaluate_adapter_on_frame(img_path, app_data_dir=app_data)


@router.post("/face-trainer/train", response_model=FaceAdapterModel)
def train_face_trainer_model(
    payload: TrainModelRequest | None = None,
    user: db_ops.User = Depends(require_subscribed_user),
    settings: Settings = Depends(get_current_settings),
) -> FaceAdapterModel:
    """Fine-tune the non-degrading local FaceAdapterModel on annotated frames."""
    try:
        return train_face_adapter(
            project_id=(payload.project_id if payload else None),
            app_data_dir=settings.resolved_app_data_dir(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        _logger.exception("Face trainer fine-tuning failed: %s", exc)
        raise HTTPException(status_code=500, detail=f"Training failed: {exc}") from exc


@router.post("/face-trainer/reset")
def reset_face_trainer_model(
    user: db_ops.User = Depends(require_subscribed_user),
    settings: Settings = Depends(get_current_settings),
) -> dict[str, Any]:
    """Revert cleanly back to the unmodified base face detector."""
    reset_face_adapter(app_data_dir=settings.resolved_app_data_dir())
    return {"status": "reset", "adapter_active": False}
