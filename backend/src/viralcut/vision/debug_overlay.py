"""Visual debug overlay renderer showing track IDs, protected head boxes, crop rect, and fallbacks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from viralcut.core.ffmpeg import detect_hw_encoder, get_hw_encoder_args, run_ffmpeg
from viralcut.vision.face_tracker import (
    FaceObservation,
    FramingInspection,
    normalize_frame_orientation,
)

__all__ = ["draw_debug_frame", "render_debug_overlay_video"]


def draw_debug_frame(frame: Any, obs: FaceObservation | None, inspection: FramingInspection) -> Any:
    """Draw track IDs, raw boxes, protected head boxes, actual crop rectangle, and fallback info."""
    import cv2

    canvas = frame.copy()
    h_img, w_img = canvas.shape[:2]

    if obs is None:
        return canvas

    # 1. Darken area outside actual crop window (when layout is 'crop')
    act = obs.actual_crop_box
    if act is not None and obs.shot_layout != "padded":
        overlay = canvas.copy()
        cv2.rectangle(overlay, (0, 0), (w_img, h_img), (0, 0, 0), -1)
        # Keep crop inside un-darkened
        cx0, cy0 = max(0, act.x), max(0, act.y)
        cx1, cy1 = min(w_img, act.x + act.width), min(h_img, act.y + act.height)
        canvas = cv2.addWeighted(canvas, 0.55, overlay, 0.45, 0)
        canvas[cy0:cy1, cx0:cx1] = frame[cy0:cy1, cx0:cx1]
        cv2.rectangle(canvas, (cx0, cy0), (cx1 - 1, cy1 - 1), (99, 102, 241), 3)
        cv2.putText(
            canvas,
            f"CROP {act.width}x{act.height} @ ({act.x},{act.y})",
            (cx0 + 8, max(24, cy0 + 24)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (180, 190, 255),
            2,
        )

    # 2. Draw raw detection + protected head boxes + Track IDs
    for idx, box in enumerate(obs.boxes):
        is_act = obs.active_index == idx
        tid_label = f"T{box.track_id}" if box.track_id is not None else f"#{idx + 1}"
        src_tag = " [interp]" if box.interpolated else ""
        spk_tag = " SPEAKING" if box.is_speaking else ""
        clip_tag = " CLIPPED" if box.partially_clipped else ""

        # Raw box
        raw_color = (60, 220, 120) if box.is_speaking else ((0, 200, 255) if is_act else (180, 180, 180))
        cv2.rectangle(canvas, (box.x, box.y), (box.x + box.width, box.y + box.height), raw_color, 2)

        # Protected head box (forehead, hair, ears, chin margins)
        hb = box.head_box
        if hb is not None:
            cv2.rectangle(canvas, (hb.x, hb.y), (hb.x + hb.width, hb.y + hb.height), (255, 220, 40), 2)

        label = f"{tid_label} {box.kind}{spk_tag}{src_tag}{clip_tag}"
        ty = (hb.y - 6) if hb is not None else (box.y - 6)
        cv2.putText(canvas, label, (box.x, max(18, ty)), cv2.FONT_HERSHEY_SIMPLEX, 0.48, raw_color, 2)

    # 3. Protected union rectangle
    if obs.protected_union is not None:
        ul, ut, ur, ub = obs.protected_union
        cv2.rectangle(canvas, (ul, ut), (ur, ub), (0, 165, 255), 1)

    # 4. Header HUD: Scene/Shot ID, layout, tracking mode, feasible range & fallback reason
    shot = next((s for s in inspection.shots if s.shot_id == obs.shot_id), None)
    fb_text = (shot.fallback_reason if shot and shot.fallback_reason else inspection.fallback_reason) or ""
    hud1 = (
        f"Shot {obs.shot_id} | Scene {obs.scene_id} | Layout: {obs.shot_layout.upper()} | "
        f"Mode: {inspection.tracking_mode} | t={obs.t:.2f}s"
    )
    cv2.rectangle(canvas, (0, 0), (w_img, 54 if fb_text else 30), (15, 23, 42), -1)
    cv2.putText(canvas, hud1, (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (240, 244, 255), 1)
    if fb_text:
        cv2.putText(canvas, f"Reason: {fb_text[:110]}", (10, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (80, 200, 255), 1)

    return canvas


def render_debug_overlay_video(
    source_path: str | Path,
    inspection: FramingInspection,
    output_path: str | Path,
    *,
    in_point: float = 0.0,
    out_point: float | None = None,
    rotation: int = 0,
) -> Path:
    """Export an MP4 showing every frame annotated with track IDs, head boxes, crop box & fallbacks."""
    import cv2

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_avi = out.with_suffix(".raw.avi")

    cap = cv2.VideoCapture(str(source_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for debug overlay: {source_path}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    if fps <= 1.0 or fps > 120.0:
        fps = 25.0
    sw = inspection.source_width
    sh = inspection.source_height

    if in_point > 0.1:
        cap.set(cv2.CAP_PROP_POS_MSEC, in_point * 1000.0)

    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    writer = cv2.VideoWriter(str(tmp_avi), fourcc, min(fps, 30.0), (sw, sh))

    obs_list = inspection.observations
    obs_idx = 0
    frame_idx = 0
    while True:
        ret, raw = cap.read()
        if not ret or raw is None:
            break
        pts_abs = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0) / 1000.0
        if frame_idx > 0 and pts_abs <= 0.0:
            pts_abs = in_point + frame_idx / fps
        frame_idx += 1
        if pts_abs < in_point - 0.015:
            continue
        if out_point is not None and pts_abs > out_point + 0.02:
            break

        t_rel = pts_abs - in_point
        while obs_idx + 1 < len(obs_list) and abs(obs_list[obs_idx + 1].t - t_rel) <= abs(obs_list[obs_idx].t - t_rel):
            obs_idx += 1
        cur_obs = obs_list[obs_idx] if obs_list else None

        oriented = normalize_frame_orientation(raw, sw, sh, rotation=rotation)
        if oriented.shape[1] != sw or oriented.shape[0] != sh:
            oriented = cv2.resize(oriented, (sw, sh))
        annotated = draw_debug_frame(oriented, cur_obs, inspection)
        writer.write(annotated)

    cap.release()
    writer.release()

    hw_enc = detect_hw_encoder("h264")
    enc_args = get_hw_encoder_args(hw_enc, 23, "veryfast", video_codec="h264")
    run_ffmpeg([
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(tmp_avi),
        *enc_args,
        str(out),
    ])
    tmp_avi.unlink(missing_ok=True)
    return out
