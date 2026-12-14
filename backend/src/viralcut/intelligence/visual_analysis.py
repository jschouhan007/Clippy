"""Privacy-gated, memory-bounded visual frame sampling & Pydantic response contracts.

Strictly enforces:
* Zero face crops, zero face embeddings, zero audio streams, zero identity inference.
* Local face detection privacy gate before JPEG encoding/upload (uncertain/face frames are skipped).
* Source-hash-bound explicit user consent check before allowing cloud transport.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.config import Settings
from viralcut.core.hashing import hash_dict, short_hash
from viralcut.core.logging import get_logger
from viralcut.core.resources import apply_opencv_thread_cap
from viralcut.core.schemas import Transcript
from viralcut.vision.tracker import HardCutDetector, detect_faces_multi

_logger = get_logger("intelligence.visual_analysis")

VISUAL_PROMPT_VERSION = "1.0.0"
VISUAL_ANALYSIS_VERSION = "1.0.0"
PRIVACY_POLICY_VERSION = "nemotron-free-strict-v1"

_SENSITIVE_ATTR_RE = re.compile(
    r"\b(identified as|person's name is|looks \d+ years old|ethnicity|race|political|religion|medical diagnosis)\b",
    re.IGNORECASE,
)


class ProjectVisualConsent(BaseModel):
    """Per-project opt-in privacy declaration for cloud visual analysis (secrets never stored here)."""

    model_config = ConfigDict(extra="ignore")

    approved: bool = False
    acknowledged_disclosure: bool = False
    approved_for_source_hash: str = ""
    recorded_at: str | None = None
    revoked_at: str | None = None


class SampledVisualFrame(BaseModel):
    """Metadata + compressed JPEG payload for a single locally privacy-checked frame."""

    frame_index: int = Field(ge=0)
    t_sec: float = Field(ge=0.0)
    image_hash: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    jpeg_b64: str = ""
    reason: str = "scene_diverse"


class FrameSamplingSummary(BaseModel):
    """Bounded sampling outcome including counts of privacy-skipped frames."""

    frames: list[SampledVisualFrame] = Field(default_factory=list)
    candidate_frames_checked: int = 0
    skipped_face_frames: int = 0
    skipped_uncertain_frames: int = 0
    combined_frame_hash: str = ""


class VisualObservationItem(BaseModel):
    """Single scene/object/action observation reported by the multimodal model."""

    model_config = ConfigDict(extra="forbid")

    description: str = Field(..., min_length=2, max_length=240)
    category: Literal["action_or_scene", "object", "setting", "composition", "continuity"] = "action_or_scene"
    model_reported_confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class AnalyzedFrameResult(BaseModel):
    """Validated per-frame observations aligned back to the local timestamp."""

    model_config = ConfigDict(extra="forbid")

    frame_index: int = Field(ge=0)
    t_sec: float | None = None  # Attached strictly by local extraction metadata, never trusted from model
    observations: list[VisualObservationItem] = Field(default_factory=list, max_length=8)
    composition: str = Field(default="", max_length=80)
    salient_objects: list[str] = Field(default_factory=list, max_length=12)
    visual_continuity_notes: list[str] = Field(default_factory=list, max_length=6)


class VisualAnalysisArtifact(BaseModel):
    """Stored output of the resumable VisualAnalysisStage."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "skipped", "failed"] = "skipped"
    skip_reason: str | None = None
    provider: str = "openrouter_nemotron"
    model: str = "nvidia/nemotron-3.5-super-vl:free"
    prompt_version: str = VISUAL_PROMPT_VERSION
    analysis_version: str = VISUAL_ANALYSIS_VERSION
    privacy_policy_version: str = PRIVACY_POLICY_VERSION
    source_hash: str = ""
    frames_sent: int = 0
    frames_skipped_privacy: int = 0
    batches_completed: int = 0
    batches_total: int = 0
    summary: str = Field(default="", max_length=600)
    limitations: list[str] = Field(default_factory=list, max_length=10)
    frames: list[AnalyzedFrameResult] = Field(default_factory=list)
    request_id: str | None = None


def evaluate_visual_privacy_gate(
    settings: Settings,
    *,
    consent: ProjectVisualConsent | dict[str, Any] | None,
    source_hash: str,
) -> tuple[bool, str | None]:
    """Fail-closed check determining whether cloud visual frame upload is permitted."""
    if settings.local_only:
        return False, "Blocked: VIRALCUT_LOCAL_ONLY=true keeps all visual analysis local."
    if settings.visual_provider == "none":
        return False, "Skipped: visual_provider is disabled (none)."
    if not settings.cloud_visual_enabled:
        return False, "Skipped: Cloud visual analysis is disabled globally (VIRALCUT_CLOUD_VISUAL_ENABLED=false)."
    if not settings.resolved_openrouter_api_key():
        return False, "Skipped: VIRALCUT_OPENROUTER_API_KEY is not configured."

    if settings.cloud_visual_require_project_consent:
        parsed: ProjectVisualConsent | None = None
        if isinstance(consent, ProjectVisualConsent):
            parsed = consent
        elif isinstance(consent, dict):
            try:
                parsed = ProjectVisualConsent.model_validate(consent)
            except Exception:
                return False, "Blocked: Invalid project visual privacy consent metadata."

        if parsed is None or not parsed.approved or not parsed.acknowledged_disclosure:
            return False, "Blocked: Explicit project consent & disclosure acknowledgement required before sending frames."
        if not source_hash or parsed.approved_for_source_hash != source_hash:
            return (
                False,
                "Blocked: Project media changed or has no fresh safety confirmation; re-approve cloud visual consent.",
            )

    return True, None


def extract_safe_visual_frames(
    source_path: str | Path,
    *,
    max_frames: int = 20,
    max_edge: int = 1024,
    rotation: int = 0,
    face_detector_fn: Any = None,
) -> FrameSamplingSummary:
    """Extract representative non-face frames in bounded RAM without storing full frames."""
    import base64
    import cv2

    src = Path(source_path)
    if not src.is_file():
        return FrameSamplingSummary()

    apply_opencv_thread_cap()
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return FrameSamplingSummary()

    budget = max(1, min(32, int(max_frames or 20)))
    edge_cap = max(256, min(1280, int(max_edge or 1024)))
    detector = face_detector_fn or detect_faces_multi

    selected: list[SampledVisualFrame] = []
    skipped_face = 0
    skipped_uncertain = 0
    checked = 0

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        if not (1.0 <= fps <= 240.0):
            fps = 25.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = (total_frames / fps) if total_frames > 0 else 60.0

        # Sample evenly across timeline (~max 28 probes) using grab/retrieve to avoid RAM spikes
        max_probes = min(max(budget * 2, 12), 28)
        step_frames = max(1, total_frames // max_probes) if total_frames > max_probes else max(1, int(round(fps * 2.5)))

        cut_detector = HardCutDetector()
        last_hist: Any = None
        f_idx = 0
        while len(selected) < budget:
            ok = cap.grab()
            if not ok:
                break
            if f_idx % step_frames != 0:
                f_idx += 1
                continue
            ok_ret, frame = cap.retrieve()
            if not ok_ret or frame is None:
                f_idx += 1
                continue

            if rotation == 90:
                frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
            elif rotation == 270:
                frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
            elif rotation == 180:
                frame = cv2.rotate(frame, cv2.ROTATE_180)

            checked += 1
            t_sec = round(min(duration, f_idx / fps), 3)

            # Visual deduplication via tiny HSV histogram + cut detector
            tiny = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
            hsv = cv2.cvtColor(tiny, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [12, 8], [0, 180, 0, 256])
            cv2.normalize(hist, hist, 0, 1, cv2.NORM_MINMAX)
            diff = float(cv2.compareHist(last_hist, hist, cv2.HISTCMP_BHATTACHARYYA)) if last_hist is not None else 1.0
            cut_dec = cut_detector.evaluate(tiny, frame_id=f_idx, timestamp_s=t_sec)
            is_cut = bool(cut_dec.is_cut)
            del tiny, hsv

            if last_hist is not None and not is_cut and diff < 0.16 and len(selected) > 0:
                f_idx += 1
                del frame
                continue

            # Privacy gate: run local face detection; skip frame if face found or detector uncertain/errors
            fh, fw = frame.shape[:2]
            try:
                faces = detector(frame, source_width=fw, source_height=fh, high_res=False, allow_haar=True, use_adapter=False)
            except Exception as exc:
                _logger.debug("Privacy face gate uncertain at %.2fs (%s); skipping frame", t_sec, exc)
                skipped_uncertain += 1
                f_idx += 1
                del frame
                continue

            if faces:
                skipped_face += 1
                f_idx += 1
                del frame
                continue

            # Resize to bounded longest edge & JPEG compress; immediately discard pixel buffer
            scale = min(1.0, edge_cap / float(max(fw, fh)))
            if scale < 0.999:
                nw = max(64, int(round(fw * scale)))
                nh = max(64, int(round(fh * scale)))
                resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
            else:
                nw, nh = fw, fh
                resized = frame
            del frame

            ok_jpg, jpg_buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            del resized
            if not ok_jpg:
                skipped_uncertain += 1
                f_idx += 1
                continue

            jpg_bytes = jpg_buf.tobytes()
            img_hash = hashlib.sha256(jpg_bytes).hexdigest()[:16]
            selected.append(
                SampledVisualFrame(
                    frame_index=len(selected),
                    t_sec=t_sec,
                    image_hash=img_hash,
                    width=nw,
                    height=nh,
                    jpeg_b64=base64.b64encode(jpg_bytes).decode("ascii"),
                    reason="scene_cut" if is_cut else "timeline_diverse",
                )
            )
            last_hist = hist
            f_idx += 1
    finally:
        cap.release()

    combined = short_hash(hash_dict({"hashes": [f.image_hash for f in selected]}), length=16) if selected else ""
    return FrameSamplingSummary(
        frames=selected,
        candidate_frames_checked=checked,
        skipped_face_frames=skipped_face,
        skipped_uncertain_frames=skipped_uncertain,
        combined_frame_hash=combined,
    )


def transcript_excerpt_for_visual(transcript: Transcript | None, *, max_chars: int = 1600) -> str:
    """Compact text-only transcript summary (no PII/file paths) to give scene context."""
    if transcript is None or not transcript.segments:
        return ""
    lines = [seg.text.strip() for seg in transcript.segments if seg.text and seg.text.strip()]
    joined = " ".join(lines)
    return joined[:max_chars]


def contains_prohibited_identity_claim(text: str) -> bool:
    return bool(_SENSITIVE_ATTR_RE.search(text or ""))
