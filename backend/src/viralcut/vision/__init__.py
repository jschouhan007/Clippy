"""Vision stage package: multi-cascade detection, persistent tracking, and shot-level crop planning."""

from __future__ import annotations

from viralcut.vision.crop_planner import (
    MotionLimits,
    ProtectedBox,
    ShotCropSolution,
    compute_feasible_interval_for_union,
    evaluate_piecewise_crop_at,
    expand_face_to_protected_head,
    plan_shot_crop,
    solve_constrained_camera_path,
    validate_shot_crop_containment,
)
from viralcut.vision.face_tracker import (
    CropOverride,
    FaceBox,
    FaceObservation,
    FaceTrackResult,
    FramingInspection,
    detect_faces_in_frame,
    detect_people_in_frame,
    inspect_clip_framing,
    keyframes_for_framing,
    track_face_crop_box,
    track_face_crop_keyframes,
    track_motion_region,
)
from viralcut.vision.tracker import (
    ByteStyleTracker,
    CutDecision,
    Detection,
    HardCutDetector,
    RealtimeSceneFaceTracker,
    map_box_to_source,
    normalize_frame_orientation,
)

__all__ = [
    "ByteStyleTracker",
    "CropOverride",
    "CutDecision",
    "Detection",
    "FaceBox",
    "FaceObservation",
    "FaceTrackResult",
    "FramingInspection",
    "HardCutDetector",
    "MotionLimits",
    "ProtectedBox",
    "RealtimeSceneFaceTracker",
    "ShotCropSolution",
    "compute_feasible_interval_for_union",
    "detect_faces_in_frame",
    "detect_people_in_frame",
    "evaluate_piecewise_crop_at",
    "expand_face_to_protected_head",
    "inspect_clip_framing",
    "keyframes_for_framing",
    "map_box_to_source",
    "normalize_frame_orientation",
    "plan_shot_crop",
    "solve_constrained_camera_path",
    "track_face_crop_box",
    "track_face_crop_keyframes",
    "track_motion_region",
    "validate_shot_crop_containment",
]
