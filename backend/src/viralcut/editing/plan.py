"""Engine-independent edit-plan construction and validation.

Turns the final ranked :class:`~viralcut.core.schemas.CandidateClip` objects into a
validated :class:`~viralcut.core.schemas.EditPlan`. The plan records, per clip:

* source ``in_point`` / ``out_point`` (seconds in the *source* timeline),
* the vertical target geometry (``9:16``, ``1080x1920`` by default),
* a concrete ``crop_box`` in source coordinates (or the full frame when padding),
* the resolved ``crop_strategy`` (``center`` when cropping, ``pad`` when fitting),
* a caption-style reference and the generated subtitle sidecar filename.

Nothing here touches FFmpeg: the plan is pure data so a later renderer (FFmpeg
now, OTIO/NLE later) can interpret it. :func:`validate_plan` enforces the core
invariants so a malformed plan never reaches the renderer.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from viralcut.core.exceptions import EditPlanError
from viralcut.core.logging import get_logger
from viralcut.core.schemas import (
    DEFAULT_ASPECT_RATIO,
    DEFAULT_CAPTION_STYLE_REF,
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    CandidateClip,
    ClipEditInstruction,
    CropBox,
    CropStrategy,
    EditPlan,
    MediaInfo,
    ShotFramingPlan,
)
from viralcut.fx.kinds import INSTANT_KINDS, FxCueKind

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids a runtime import cycle
    from pathlib import Path

    from viralcut.core.schemas import Transcript
    from viralcut.fx.contracts import EditStyle

_logger = get_logger("editing.plan")

#: All valid FX cue kinds (used to assert a cue's kind is in the taxonomy).
_ALL_KINDS = frozenset(FxCueKind)

__all__ = [
    "PlanConfig",
    "attach_fx_plan",
    "build_edit_plan",
    "compute_crop_box",
    "fx_scene_id_for",
    "resolve_crop_strategy",
    "validate_plan",
]

#: Tolerance (seconds) allowed around duration / boundary comparisons.
DURATION_TOLERANCE = 0.5

_DEFAULT_MAX_DURATION = 180.0


@dataclass(frozen=True)
class PlanConfig:
    """Geometry and duration bounds for an edit plan."""

    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    aspect_ratio: str = DEFAULT_ASPECT_RATIO
    #: Requested strategy; ``AUTO`` resolves to ``center``/``pad`` per clip.
    crop_strategy: CropStrategy = CropStrategy.AUTO
    caption_style_ref: str = DEFAULT_CAPTION_STYLE_REF
    min_duration: float = 1.0
    max_duration: float = _DEFAULT_MAX_DURATION
    #: Opt-in (default ``False`` keeps the legacy single-speaker keyframe path
    #: byte-for-byte unchanged): when ``True``, :func:`build_edit_plan` also
    #: computes the :class:`~viralcut.fx.framing.FramingPolicy` for each clip and
    #: lets a non-``SINGLE_SPEAKER`` policy override the fixed smart-face crop,
    #: recording the chosen policy on ``ClipEditInstruction.visual_effect``.
    framing_policy: bool = False
    #: When ``True``, two-person scenes use stacked split framing automatically.
    split_two_speakers: bool = False
    #: Global default framing mode: ``auto`` (crop with padded blurred fallback),
    #: ``cropped`` (always vertical full-bleed crop), ``blurred_fit``, ``interview_split``, or ``center``.
    default_framing_mode: str = "auto"
    #: Optional CharacterFocusPlan serialized dict controlling selected characters,
    #: timeline focus rules, and smoothness preset.
    character_focus: dict[str, Any] | None = None

    def resolved_bounds(self) -> tuple[float, float]:
        return (max(0.0, self.min_duration), max(self.min_duration, self.max_duration))


def resolve_crop_strategy(
    strategy: CropStrategy,
    source_width: int | None,
    source_height: int | None,
    target_width: int,
    target_height: int,
) -> CropStrategy:
    """Return the effective ``center`` / ``pad`` strategy for one clip.

    ``AUTO`` selects ``center`` when the source is wider than the target aspect
    (there is horizontal slack to crop) and ``pad`` otherwise. Explicit requests
    are honoured; when the source dimensions are unknown we default to ``center``
    (the safe common case and the documented renderer default).
    """
    if strategy != CropStrategy.AUTO:
        return strategy
    if not source_width or not source_height or target_height <= 0:
        return CropStrategy.CENTER
    source_aspect = source_width / source_height
    target_aspect = target_width / target_height
    # Source wider than target -> crop horizontally; otherwise pad.
    if source_aspect >= target_aspect:
        return CropStrategy.CENTER
    return CropStrategy.PAD


def compute_crop_box(
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
    strategy: CropStrategy,
) -> CropBox:
    """Return the source rectangle to keep for a vertical target frame.

    For ``center`` on a wider-than-target source this is the largest centred
    rectangle matching the target aspect ratio (full height). For ``pad`` (or a
    source already narrower than the target) the whole frame is kept and the
    renderer scales-to-fit and pads the remainder.
    """
    if source_width <= 0 or source_height <= 0:  # pragma: no cover - defensive
        raise EditPlanError("Source dimensions must be positive to compute a crop box.")
    if target_width <= 0 or target_height <= 0:  # pragma: no cover - defensive
        raise EditPlanError("Target dimensions must be positive to compute a crop box.")

    target_aspect = target_width / target_height
    source_aspect = source_width / source_height

    if strategy == CropStrategy.PAD or source_aspect <= target_aspect:
        # Nothing to crop: keep the full frame; the renderer pads to target.
        return CropBox(x=0, y=0, width=source_width, height=source_height)

    # Centre-crop horizontally to the target aspect ratio, full height.
    crop_width = round(source_height * target_aspect)
    crop_width = max(1, min(crop_width, source_width))
    x = (source_width - crop_width) // 2
    return CropBox(x=x, y=0, width=crop_width, height=source_height)


def _display_dimensions(media: MediaInfo | None) -> tuple[int | None, int | None]:
    """Return effective display ``(width, height)`` matching FFmpeg autorotate."""
    if media is None or not media.width or not media.height:
        return (None, None)
    rot = abs(int(getattr(media, "rotation", 0) or 0)) % 360
    if rot in (90, 270):
        return (media.height, media.width)
    return (media.width, media.height)


def _effective_strategy_and_box(
    config: PlanConfig, media: MediaInfo | None
) -> tuple[CropStrategy, CropBox | None]:
    disp_w, disp_h = _display_dimensions(media)
    if disp_w is None or disp_h is None:
        strategy = resolve_crop_strategy(
            config.crop_strategy, None, None, config.width, config.height
        )
        return strategy, None
    effective = resolve_crop_strategy(
        config.crop_strategy, disp_w, disp_h, config.width, config.height
    )
    box = compute_crop_box(
        disp_w, disp_h, config.width, config.height, effective
    )
    return effective, box


def _fx_face_samples(
    result: Any,
    source_width: int,
    source_height: int,
    crop_width: int,
) -> list[Any]:
    """Convert a pixel-space :class:`FaceTrackResult` into normalised FX samples.

    The FX :class:`~viralcut.fx.contracts.FaceSample` boxes are normalised
    ``0..1``; the tracker works in source pixels. The pixel focal point is
    projected to a heuristic quarter-frame box (enough for policy selection to
    count faces) and clamped into ``0..1`` so the pydantic validators are happy.
    """
    from viralcut.fx.contracts import FaceBox as _FxFaceBox
    from viralcut.fx.contracts import FaceSample as _FxFaceSample

    samples: list[Any] = []
    for keyframe in getattr(result, "keyframes", None) or []:
        t = max(0.0, float(getattr(keyframe, "t", 0.0)))
        if not getattr(keyframe, "face_detected", False):
            samples.append(_FxFaceSample(t=t, boxes=[]))
            continue
        focal = float(getattr(keyframe, "focal_x", 0.0) or 0.0)
        if focal <= 0.0:
            focal = float(getattr(keyframe, "crop_x", 0) or 0) + crop_width / 2.0
        box_w = max(1.0, source_width * 0.25)
        box_h = max(1.0, source_height * 0.25)
        left = max(0.0, min(focal - box_w / 2.0, source_width - box_w))
        top = max(0.0, min(source_height / 2.0 - box_h / 2.0, source_height - box_h))
        samples.append(
            _FxFaceSample(
                t=t,
                boxes=[
                    _FxFaceBox(
                        x=left / source_width,
                        y=top / source_height,
                        width=box_w / source_width,
                        height=box_h / source_height,
                    )
                ],
            )
        )
    return samples


def build_edit_plan(
    candidates: Iterable[CandidateClip],
    *,
    source_hash: str,
    source_path: Path | str | None = None,
    media: MediaInfo | None = None,
    config: PlanConfig | None = None,
    clip_order: list[str] | None = None,
    enable_face_tracking: bool = True,
    cache: Any | None = None,
    crop_overrides: dict[str, dict[str, Any]] | None = None,
    hook_texts: dict[str, str] | None = None,
    audio_wav_path: Path | str | None = None,
) -> EditPlan:
    """Build an :class:`EditPlan` from selected candidates.

    ``clip_order`` (a list of candidate ids) may be supplied to preserve the
    ranking order; otherwise candidates are used in the given iteration order.
    When ``source_path`` is provided and face tracking is enabled, each clip's
    crop box dynamically frames active speakers, people, or moving regions.
    Results are cached in ``StageCache`` when ``cache`` is passed so repeated
    exports & A/B variants skip redundant frame analysis.
    """
    resolved = config or PlanConfig()
    media_duration = float(media.duration) if media is not None else None
    disp_w, disp_h = _display_dimensions(media)
    media_rot = abs(int(getattr(media, "rotation", 0) or 0)) % 360 if media is not None else 0
    effective_strategy, crop_box = _effective_strategy_and_box(resolved, media)

    ordered = list(candidates)
    if clip_order is not None:
        rank = {clip_id: index for index, clip_id in enumerate(clip_order)}
        ordered.sort(key=lambda candidate: rank.get(candidate.id, len(rank)))

    clips: list[ClipEditInstruction] = []
    min_dur, _max_dur = resolved.resolved_bounds()
    for index, candidate in enumerate(ordered):
        clip_box = crop_box
        clip_strategy = effective_strategy
        clip_tracking_mode = effective_strategy.value
        clip_fallback_reason: str | None = None
        clip_framing_mode = "single_speaker"
        clip_safe_margin_v: int | None = None
        clip_shot_plans: list[ShotFramingPlan] | None = None
        clip_character_focus_used: list[str] | None = None

        in_pt = max(0.0, float(candidate.start))
        out_pt = float(candidate.end)
        if media_duration is not None and out_pt > media_duration:
            _logger.warning(
                "Candidate clip %s out_point %.3f exceeds media duration %.3f; "
                "clamping to media duration.",
                candidate.id,
                out_pt,
                media_duration,
            )
            out_pt = round(media_duration, 4)
            if out_pt - in_pt < min_dur:
                in_pt = max(0.0, round(out_pt - min_dur, 4))
        elif media_duration is not None:
            out_pt = round(min(out_pt, media_duration), 4)

        if in_pt >= out_pt:
            in_pt = max(0.0, round(out_pt - min_dur, 4))

        clip_keyframes = None
        clip_visual_effect = "none"
        raw_override = (crop_overrides or {}).get(candidate.id) or {}
        req_mode_raw = (
            str(raw_override.get("framing_mode"))
            if (raw_override and raw_override.get("framing_mode"))
            else (resolved.default_framing_mode or "auto")
        )
        req_mode = "cropped" if req_mode_raw in ("cropped", "crop_only") else req_mode_raw

        if (
            enable_face_tracking
            and source_path is not None
            and media is not None
            and disp_w
            and disp_h
            and (effective_strategy != CropStrategy.PAD or raw_override or req_mode != "auto")
        ):
            try:
                from viralcut.core.cache import CacheKey
                from viralcut.core.schemas import CropKeyframe as _CropKeyframe
                from viralcut.vision.face_tracker import (
                    CropOverride,
                    inspect_clip_framing,
                )

                if raw_override:
                    override_obj = CropOverride(
                        lock_x=raw_override.get("lock_x"),
                        lock_y=raw_override.get("lock_y"),
                        target_face_index=raw_override.get("target_face_index"),
                        framing_mode=req_mode,
                        focal_bias_x=float(raw_override.get("focal_bias_x", 0.0) or 0.0),
                    )
                elif req_mode != "auto":
                    override_obj = CropOverride(framing_mode=req_mode)
                else:
                    override_obj = None

                insp_data: dict[str, Any] | None = None
                cache_key = None
                if cache is not None and source_hash:
                    cache_params: dict[str, Any] = {
                        "in": round(in_pt, 3),
                        "out": round(out_pt, 3),
                        "tw": resolved.width,
                        "th": resolved.height,
                        "rot": media_rot,
                        "override": raw_override or None,
                    }
                    if req_mode != "auto":
                        cache_params["framing_mode"] = req_mode
                    if resolved.character_focus:
                        cache_params["character_focus"] = {
                            "selected": list(resolved.character_focus.get("selected_character_ids") or []),
                            "rules": list(resolved.character_focus.get("timeline_rules") or []),
                            "preset": resolved.character_focus.get("smoothness_preset", "ultra_steady"),
                            "chars": [
                                (c.get("id"), round(float(c.get("avg_x_ratio", 0.5)), 3))
                                for c in (resolved.character_focus.get("characters") or [])
                                if isinstance(c, dict)
                            ],
                        }
                    try:
                        from viralcut.vision.face_trainer import get_active_face_adapter

                        _adp = get_active_face_adapter()
                        cache_params["adapter_ver"] = _adp.version_hash if _adp is not None else "base"
                    except Exception:
                        cache_params["adapter_ver"] = "base"
                    cache_key = CacheKey.from_params(
                        source_hash=source_hash,
                        stage_name="face_track",
                        stage_version="4.4.0",
                        params=cache_params,
                    )
                    cached_insp = cache.get(cache_key)
                    if isinstance(cached_insp, dict) and "tracking_mode" in cached_insp:
                        insp_data = cached_insp

                if insp_data is None:
                    inspection = inspect_clip_framing(
                        source_path=source_path,
                        in_point=in_pt,
                        out_point=out_pt,
                        source_width=disp_w,
                        source_height=disp_h,
                        target_width=resolved.width,
                        target_height=resolved.height,
                        sample_rate_fps=4.0,
                        smoothing=0.80,
                        override=override_obj,
                        rotation=media_rot,
                        character_focus=resolved.character_focus,
                        audio_wav_path=audio_wav_path,
                    )
                    insp_data = {
                        "tracking_mode": inspection.tracking_mode,
                        "fallback_reason": inspection.fallback_reason,
                        "is_two_person": inspection.is_two_person,
                        "faces_in_caption_zone": inspection.faces_in_caption_zone,
                        "character_focus_used": inspection.character_focus_used,
                        "crop_box": inspection.crop_box.model_dump(mode="json"),
                        "keyframes": [kf.model_dump(mode="json") for kf in inspection.keyframes],
                        "shots": [
                            {
                                "shot_id": s.shot_id,
                                "scene_id": s.scene_id,
                                "start_t": round(s.start_t, 4),
                                "end_t": round(s.end_t, 4),
                                "layout": s.layout,
                                "tracking_mode": s.tracking_mode,
                                "fallback_reason": s.fallback_reason,
                                "crop_box": s.crop_box.model_dump(mode="json"),
                                "keyframes": [kf.model_dump(mode="json") for kf in s.keyframes],
                                "validation_passed": s.validation_passed,
                            }
                            for s in inspection.shots
                        ],
                    }
                    if cache is not None and cache_key is not None:
                        cache.set(cache_key, insp_data)

                clip_tracking_mode = str(insp_data["tracking_mode"])
                clip_fallback_reason = insp_data.get("fallback_reason")
                is_two_person = bool(insp_data.get("is_two_person", False))
                if insp_data.get("faces_in_caption_zone"):
                    clip_safe_margin_v = int(resolved.height * 0.24)
                raw_shots = insp_data.get("shots") or []
                if raw_shots:
                    clip_shot_plans = [ShotFramingPlan.model_validate(s) for s in raw_shots]
                raw_focus_used = insp_data.get("character_focus_used")
                if raw_focus_used:
                    clip_character_focus_used = list(raw_focus_used)

                all_padded = bool(clip_shot_plans) and all(s.layout == "padded" for s in clip_shot_plans)
                any_padded = bool(clip_shot_plans) and any(s.layout == "padded" for s in clip_shot_plans)
                any_crop = bool(clip_shot_plans) and any(s.layout == "crop" for s in clip_shot_plans)

                if req_mode == "blurred_fit":
                    clip_framing_mode = "blurred_fit"
                    clip_box = CropBox(x=0, y=0, width=disp_w, height=disp_h)
                    clip_strategy = CropStrategy.PAD
                    clip_keyframes = None
                elif req_mode == "interview_split" or (
                    req_mode == "auto" and resolved.split_two_speakers and is_two_person and resolved.height > resolved.width
                ):
                    clip_framing_mode = "interview_split"
                    clip_box = CropBox(x=0, y=0, width=disp_w, height=disp_h)
                    clip_strategy = CropStrategy.PAD
                    clip_keyframes = None
                elif req_mode == "center":
                    clip_framing_mode = "center"
                    clip_box = crop_box
                    clip_strategy = CropStrategy.CENTER
                    clip_keyframes = None
                elif req_mode in ("cropped", "single_speaker"):
                    clip_framing_mode = "single_speaker"
                    kfs = [_CropKeyframe.model_validate(k) for k in insp_data.get("keyframes", [])]
                    parsed_box = CropBox.model_validate(insp_data["crop_box"])
                    # Ensure cropped mode never emits full uncropped frame box on aspect mismatch
                    clip_box = (
                        crop_box
                        if (parsed_box.width == disp_w and parsed_box.height == disp_h and disp_w > crop_box.width)
                        else parsed_box
                    )
                    if len(kfs) >= 2:
                        clip_strategy = CropStrategy.SMART_FACE
                        clip_keyframes = kfs
                    else:
                        clip_strategy = CropStrategy.SMART_FACE
                        clip_keyframes = None
                elif req_mode == "auto" and all_padded:
                    # Shot-level containment / feasibility triggered whole-shot blurred padded fit
                    clip_framing_mode = "blurred_fit"
                    clip_box = CropBox(x=0, y=0, width=disp_w, height=disp_h)
                    clip_strategy = CropStrategy.PAD
                    clip_keyframes = None
                elif req_mode == "auto" and any_padded and any_crop:
                    # Mixed shots within one clip: render each shot cleanly with its own layout
                    clip_framing_mode = "shot_mixed"
                    clip_strategy = CropStrategy.SMART_FACE
                    clip_box = CropBox.model_validate(insp_data["crop_box"])
                    clip_keyframes = [_CropKeyframe.model_validate(k) for k in insp_data.get("keyframes", [])]
                elif clip_tracking_mode in ("native_aspect", "center_override"):
                    clip_box = CropBox.model_validate(insp_data["crop_box"])
                    clip_strategy = CropStrategy.CENTER
                    clip_keyframes = None
                else:
                    kfs = [_CropKeyframe.model_validate(k) for k in insp_data.get("keyframes", [])]
                    detected = [kf for kf in kfs if kf.face_detected]
                    clip_box = CropBox.model_validate(insp_data["crop_box"])
                    if detected or len(kfs) >= 2:
                        clip_strategy = CropStrategy.SMART_FACE
                        clip_keyframes = kfs
                    else:
                        clip_strategy = CropStrategy.CENTER
                        clip_keyframes = None
            except Exception as _exc:
                _logger.debug("Dynamic face tracking failed: %s", _exc)
                clip_box = crop_box
                clip_fallback_reason = f"Tracking unavailable ({_exc}); centered crop used."

        # Opt-in Phase 4 framing-policy layer
        if (
            resolved.framing_policy
            and source_path is not None
            and media is not None
            and disp_w
            and disp_h
        ):
            try:
                from viralcut.fx.framing import choose_framing
                from viralcut.vision.face_tracker import (
                    keyframes_for_framing,
                    track_face_crop_box,
                )

                target_aspect = resolved.width / resolved.height
                tracking = track_face_crop_box(
                    source_path=source_path,
                    in_point=in_pt,
                    out_point=out_pt,
                    source_width=disp_w,
                    source_height=disp_h,
                    target_width=resolved.width,
                    target_height=resolved.height,
                    rotation=media_rot,
                )
                _cw = max(1, min(round(disp_h * target_aspect), disp_w))
                samples = _fx_face_samples(tracking, disp_w, disp_h, _cw)
                policy = choose_framing(None, samples, target_aspect)
                if not clip_visual_effect:
                    clip_visual_effect = policy.value

                policy_keyframes = keyframes_for_framing(
                    source_path=source_path,
                    in_point=in_pt,
                    out_point=out_pt,
                    source_width=disp_w,
                    source_height=disp_h,
                    framing_policy=policy,
                    target_width=resolved.width,
                    target_height=resolved.height,
                    sample_rate_fps=4.0,
                    smoothing=0.80,
                )
                if policy_keyframes:
                    clip_box = tracking.crop_box
                    clip_keyframes = policy_keyframes
                    clip_strategy = CropStrategy.SMART_FACE
                    clip_tracking_mode = tracking.tracking_mode
                    clip_fallback_reason = tracking.fallback_reason
                else:
                    clip_box = CropBox(x=0, y=0, width=disp_w, height=disp_h)
                    clip_strategy = CropStrategy.PAD
            except Exception as _exc:
                _logger.debug("Framing policy selection failed: %s", _exc)
                clip_box = crop_box

        clip_hook = (hook_texts or {}).get(candidate.id)
        clips.append(
            ClipEditInstruction(
                clip_id=candidate.id,
                in_point=in_pt,
                out_point=out_pt,
                crop_box=clip_box,
                crop_keyframes=clip_keyframes,
                crop_strategy=clip_strategy,
                caption_style_ref=resolved.caption_style_ref,
                caption_file=f"clip_{index + 1:02d}.srt",
                visual_effect=clip_visual_effect,
                tracking_mode=clip_tracking_mode,
                fallback_reason=clip_fallback_reason,
                hook_text=clip_hook,
                framing_mode=clip_framing_mode,
                caption_safe_margin_v=clip_safe_margin_v,
                shot_plans=clip_shot_plans,
                character_focus_used=clip_character_focus_used,
            )
        )

    plan = EditPlan(
        source_hash=source_hash,
        aspect_ratio=resolved.aspect_ratio,
        width=resolved.width,
        height=resolved.height,
        clips=clips,
    )
    validate_plan(
        plan,
        media_duration=media_duration,
        source_width=disp_w,
        source_height=disp_h,
        config=resolved,
    )
    return plan


def validate_plan(
    plan: EditPlan,
    *,
    media_duration: float | None = None,
    source_width: int | None = None,
    source_height: int | None = None,
    config: PlanConfig | None = None,
) -> None:
    """Validate ``plan`` invariants, raising :class:`EditPlanError` on failure.

    Enforced invariants:

    * the plan references a ``source_hash`` and a non-empty ``clips`` list;
    * every clip has ``in_point >= 0`` and ``out_point > in_point``;
    * when ``media_duration`` is known, ``out_point`` lies within it (tolerance);
    * clip duration is within ``[min_duration, max_duration]`` (tolerance);
    * when a ``crop_box`` is present and source dimensions are known, the box is
      non-empty and lies fully within the source frame;
    * when an FX plan is attached, its scenes/cues are internally consistent
      (unique cue ids, valid kinds, clock consistency against the warp).
    """
    if not plan.source_hash:
        raise EditPlanError("Edit plan is missing a source_hash.")
    if not plan.clips:
        raise EditPlanError("Edit plan contains no clips.")
    if plan.width <= 0 or plan.height <= 0:
        raise EditPlanError("Edit plan target dimensions must be positive.")

    resolved = config or PlanConfig(
        width=plan.width, height=plan.height, aspect_ratio=plan.aspect_ratio
    )
    min_duration, max_duration = resolved.resolved_bounds()

    seen_ids: set[str] = set()
    for clip in plan.clips:
        if clip.clip_id in seen_ids:
            raise EditPlanError(f"Duplicate clip id in edit plan: {clip.clip_id!r}")
        seen_ids.add(clip.clip_id)

        if clip.in_point < 0:
            raise EditPlanError(
                f"Clip {clip.clip_id!r} has a negative in_point ({clip.in_point})."
            )
        if clip.out_point <= clip.in_point:
            raise EditPlanError(
                f"Clip {clip.clip_id!r} has out_point <= in_point "
                f"({clip.in_point} >= {clip.out_point})."
            )
        if media_duration is not None and clip.out_point > media_duration + DURATION_TOLERANCE:
            raise EditPlanError(
                f"Clip {clip.clip_id!r} out_point {clip.out_point} exceeds media "
                f"duration {media_duration}."
            )

        duration = clip.out_point - clip.in_point
        if duration + DURATION_TOLERANCE < min_duration:
            raise EditPlanError(
                f"Clip {clip.clip_id!r} duration {duration:.2f}s is below the "
                f"minimum {min_duration:.2f}s."
            )
        if duration > max_duration + DURATION_TOLERANCE:
            raise EditPlanError(
                f"Clip {clip.clip_id!r} duration {duration:.2f}s exceeds the "
                f"maximum {max_duration:.2f}s."
            )

        _validate_crop_box(clip, source_width, source_height)

    _validate_fx(plan)


def _validate_crop_box(
    clip: ClipEditInstruction,
    source_width: int | None,
    source_height: int | None,
) -> None:
    box = clip.crop_box
    if box is None:
        return
    if box.width <= 0 or box.height <= 0:
        raise EditPlanError(
            f"Clip {clip.clip_id!r} crop box has non-positive size "
            f"({box.width}x{box.height})."
        )
    if box.x < 0 or box.y < 0:
        raise EditPlanError(
            f"Clip {clip.clip_id!r} crop box origin is negative ({box.x},{box.y})."
        )
    if source_width is not None and box.x + box.width > source_width:
        raise EditPlanError(
            f"Clip {clip.clip_id!r} crop box exceeds source width "
            f"({box.x}+{box.width} > {source_width})."
        )
    if source_height is not None and box.y + box.height > source_height:
        raise EditPlanError(
            f"Clip {clip.clip_id!r} crop box exceeds source height "
            f"({box.y}+{box.height} > {source_height})."
        )


def _validate_fx(plan: EditPlan) -> None:
    """Validate the optional FX layer attached to ``plan``.

    Enforced invariants (complementing the per-scene Pydantic validators, which
    cannot see the plan's clip list):

    * every clip's ``fx_scene_id`` (when set) references a scene in ``plan.fx``;
    * every FX cue uses one of the thirteen known kinds;
    * ``INSTANT_KINDS`` cues carry no ``end`` and span cues do;
    * ``F``-clock cues only appear when the scene has a ``WarpPlan``;
    * cue bounds stay within the scene's clock duration (bounds check).
    """
    fx = plan.fx
    if fx is None:
        return

    scene_ids = {scene.scene_id for scene in fx.scenes}
    for clip in plan.clips:
        if clip.fx_scene_id is not None and clip.fx_scene_id not in scene_ids:
            raise EditPlanError(
                f"Clip {clip.clip_id!r} references unknown fx scene "
                f"{clip.fx_scene_id!r}."
            )

    for scene in fx.scenes:
        for cue in scene.cues:
            if cue.kind not in _ALL_KINDS:
                raise EditPlanError(
                    f"FX cue {cue.cue_id!r} has unknown kind {cue.kind!r}."
                )
            instant = cue.kind in INSTANT_KINDS
            if instant and cue.end is not None:
                raise EditPlanError(
                    f"Instant FX cue {cue.cue_id!r} must not carry an end."
                )
            if not instant and cue.end is None:
                raise EditPlanError(
                    f"Span FX cue {cue.cue_id!r} must carry an end."
                )
            if cue.clock == "F" and scene.warp is None:
                raise EditPlanError(
                    f"F-clock FX cue {cue.cue_id!r} requires a WarpPlan."
                )
            limit = scene.duration_f if cue.clock == "F" else scene.duration_e
            if cue.start > limit:
                raise EditPlanError(
                    f"FX cue {cue.cue_id!r} start {cue.start} exceeds "
                    f"{cue.clock}-clock duration {limit}."
                )
            if cue.end is not None and cue.end > limit:
                raise EditPlanError(
                    f"FX cue {cue.cue_id!r} end {cue.end} exceeds "
                    f"{cue.clock}-clock duration {limit}."
                )


# ---------------------------------------------------------------------------
# FX-layer wiring (Phase 2)
# ---------------------------------------------------------------------------
def fx_scene_id_for(clip_id: str) -> str:
    """Return the canonical FX scene id for ``clip_id``.

    Centralised so the planner, the resolver and any cache all agree on the
    naming scheme (``<clip_id>.fx``) rather than each re-deriving it.
    """
    return f"{clip_id}.fx"


def attach_fx_plan(
    plan: EditPlan,
    transcript: Transcript,
    *,
    style: EditStyle | None = None,
    seed: int | None = None,
) -> EditPlan:
    """Resolve the FX layer for ``plan`` and return an updated copy.

    This is the *opt-in* bridge between the pure planner and the deterministic
    resolver. It is deliberately **not** called from :func:`build_edit_plan` so
    that behaviour is byte-for-byte unchanged when the FX layer is off (see
    :attr:`viralcut.core.config.Settings.fx_enabled`); callers that want FX invoke
    it explicitly::

        if settings.fx_enabled:
            plan = attach_fx_plan(plan, transcript, style=style, seed=settings.fx_seed)

    Every clip is resolved with
    :func:`viralcut.fx.resolver.resolve_fx_scene`; each clip's ``fx_scene_id`` is
    set to :func:`fx_scene_id_for`, and the resulting :class:`FxPlan` is attached
    as ``plan.fx``. The returned plan is re-validated (including the FX
    invariants in :func:`_validate_fx`) and its ``version`` is bumped, so a
    downstream renderer can trust it.

    ``style`` defaults to ``CLEAN``; ``seed`` defaults to a stable value derived
    from ``plan.source_hash`` and the style, mirroring
    :func:`viralcut.fx.resolver.resolve_fx_plan`.
    """
    # Imported lazily: ``viralcut.fx.contracts`` is engine-independent but the
    # resolver pulls in budgets/rng, and keeping this import local preserves the
    # "planning never needs FX" import graph (and avoids any cycle through
    # ``core.schemas`` -> ``fx.contracts``).
    from viralcut.fx.contracts import EditStyle as _EditStyle
    from viralcut.fx.contracts import FxPlan as _FxPlan
    from viralcut.fx.resolver import resolve_fx_scene as _resolve_fx_scene
    from viralcut.fx.rng import seed_from as _seed_from

    resolved_style = _EditStyle(style if style is not None else _EditStyle.CLEAN)
    resolved_seed = (
        int(seed) if seed is not None else _seed_from(plan.source_hash, resolved_style.value)
    )

    scenes = []
    clips: list[ClipEditInstruction] = []
    for clip in plan.clips:
        scene = _resolve_fx_scene(
            plan, clip, transcript, style=resolved_style, seed=resolved_seed
        )
        scenes.append(scene)
        clips.append(clip.model_copy(update={"fx_scene_id": fx_scene_id_for(clip.clip_id)}))

    updated = plan.model_copy(
        update={
            "clips": clips,
            "fx": _FxPlan(default_style=resolved_style, scenes=scenes),
            "version": plan.version + 1,
        }
    )
    # No source geometry is available here, so crop-box bounds are not re-checked;
    # the FX/cue invariants (the point of this pass) are always validated.
    validate_plan(updated)
    return updated
