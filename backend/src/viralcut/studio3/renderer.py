"""Studio 3 Edit Engine & AMD GPU FFmpeg Renderer (Phases 4, 6 & 7).

Builds ``timeline.json`` aligned to spoken narration, prepares zero-black-bar
focal-anchored motion shots, composites ASS subtitles + VFX + mood music
(auto-ducked via sidechaincompress) + emotion SFX, and encodes to 9:16/1:1/16:9
MP4 (h264_amf hardware encoder with CPU fallback, yuv420p, -14 LUFS, +faststart).
"""

from __future__ import annotations

import math
import os
import shutil
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from viralcut.core.config import Settings, get_settings
from viralcut.core.ffmpeg import (
    FFmpegCancelledError,
    active_render_job,
    detect_hw_encoder,
    get_clean_mp4_metadata_args,
    get_hw_decoder_args,
    get_hw_encoder_args,
    run_ffmpeg,
)
from viralcut.core.logging import get_logger
from viralcut.core.resources import (
    get_cpu_thread_budget,
    get_ffmpeg_thread_cap,
    low_priority_worker_context,
)
from viralcut.editing.captions import escape_ffmpeg_filter_path
from viralcut.fx.color_grading import build_color_grade_filters
from viralcut.fx.transitions import build_xfade_concat_chains
from viralcut.studio3.audio_fx import (
    SFX_LICENSE,
    get_sfx_path,
    pick_sfx_for_emotion,
    resolve_music_track,
)
from viralcut.studio3.captions_ass import build_studio3_subtitles
from viralcut.studio3.extras import (
    generate_cover_image,
    generate_post_pack,
    run_retention_check,
)
from viralcut.studio3.panels import _crop_bgr_to_aspect_focal
from viralcut.studio3.presets import get_preset_pack
from viralcut.studio3.schemas import (
    CaptionRenderConfig,
    HookVariantResult,
    MotionEffect,
    NarrationScript,
    PanelRecord,
    Studio3AspectRatio,
    Studio3RenderOutputs,
    TimelineEdit,
    TimelineMusicTrack,
    TimelinePanelClip,
    TimelineSfxCue,
    TransitionEffect,
    VfxOverlay,
)
from viralcut.studio3.storage import (
    clear_studio3_cancellation,
    get_studio3_job_dirs,
    is_studio3_cancelled,
    load_script,
    load_studio3_job,
    load_timeline,
    save_studio3_job,
    save_timeline,
    update_studio3_job_status,
)
from viralcut.studio3.voice import synthesize, synthesize_script_lines

__all__ = [
    "RenderError",
    "build_timeline_from_script",
    "render_studio3_video",
]

_logger = get_logger("studio3.renderer")

_STUDIO3_TX_TO_XFADE: dict[str, str] = {
    "cut": "cut",
    "fade": "fade",
    "fade_fast": "fade_fast",
    "fade_slow": "fade_slow",
    "fade_grays": "fade_grays",
    "cross_dissolve": "cross_dissolve",
    "blur_dissolve": "blur_dissolve",
    "morph_cross": "morph_cross",
    "dip_black": "dip_black",
    "dip_white": "dip_white",
    "flash": "flash_tx",
    "whip_pan": "whip_pan",
    "zoom_in": "zoom_in",
    "zoom_out": "zoom_out",
    "zoom_punch": "zoom_punch",
    "zoom_through": "zoom_through",
    "slide": "slide_left",
    "slide_right": "slide_right",
    "slide_up": "slide_up",
    "slide_down": "slide_down",
    "push_left": "push_left",
    "push_right": "push_right",
    "cover_reveal": "cover_reveal",
    "reveal_left": "reveal_left",
    "circle_wipe": "circle_wipe",
    "circle_close": "circle_close",
    "spin": "spin",
    "glitch": "glitch_tx",
    "slash_wipe": "shatter_tx",
    "sword_slash": "sword_slash",
    "diag_wipe": "mask_wipe",
    "rgb_split": "rgb_split_tx",
    "split_open": "split_screen",
    "curtain": "curtain",
    "blinds": "blinds",
    "pixel_dissolve": "pixel_dissolve",
    "shatter_tx": "shatter_tx",
    "ink_wipe": "ink_wipe",
    "page_turn": "page_turn",
    "film_burn": "film_burn",
    "light_leak": "light_leak",
    "shake_cut": "shake_cut",
    "squeeze_h": "squeeze_h",
    "wind_left": "wind_left",
    "ripple_tx": "ripple_tx",
}

_IMPACT_TRANSITIONS: tuple[TransitionEffect, ...] = (
    "flash",
    "zoom_punch",
    "zoom_through",
    "slash_wipe",
    "sword_slash",
    "glitch",
    "spin",
    "rgb_split",
    "shake_cut",
    "shatter_tx",
    "pixel_dissolve",
)

_FLOW_TRANSITIONS: tuple[TransitionEffect, ...] = (
    "whip_pan",
    "slide",
    "slide_right",
    "slide_up",
    "slide_down",
    "push_left",
    "push_right",
    "cover_reveal",
    "diag_wipe",
    "circle_wipe",
    "cross_dissolve",
    "blur_dissolve",
    "morph_cross",
    "split_open",
    "curtain",
    "blinds",
    "page_turn",
    "ink_wipe",
    "film_burn",
    "light_leak",
    "wind_left",
    "fade",
    "dip_black",
)


class RenderError(RuntimeError):
    """Raised when timeline compilation or video rendering fails cleanly."""


class RenderCancelledError(RenderError):
    """Raised when user cancels active Studio 3 rendering."""


def _dimensions_for_aspect(aspect: Studio3AspectRatio, preview: bool) -> tuple[int, int]:
    if preview:
        if aspect == "1:1":
            return 480, 480
        if aspect == "16:9":
            return 640, 360
        return 480, 854
    if aspect == "1:1":
        return 1080, 1080
    if aspect == "16:9":
        return 1920, 1080
    return 1080, 1920


def build_timeline_from_script(
    job_id: str,
    *,
    preset_pack_id: str | None = None,
    aspect_ratio: Studio3AspectRatio | None = None,
    fps: int | None = None,
    color_look: str | None = None,
    music_track: str | None = None,
    sfx_enabled: bool | None = None,
    beat_sync: bool | None = None,
    parallax_25d: bool | None = None,
    end_card_text: str | None = None,
    caption_config: CaptionRenderConfig | None = None,
    settings: Settings | None = None,
) -> TimelineEdit:
    """Compile a voice-synced ``TimelineEdit`` (``timeline.json``) from script, panels, and preset pack."""
    cfg = settings or get_settings()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise RenderError(f"Studio 3 job {job_id!r} not found.")
    script = load_script(job_id, cfg)
    if script is None or not script.lines:
        raise RenderError("Generate a script before building the timeline.")

    active_panels = [p for p in job.panels if p.kept] or list(job.panels)
    if not active_panels:
        raise RenderError("No active panels available for timeline.")

    pack = get_preset_pack(preset_pack_id or job.settings.preset_pack_id or "action_hype", cfg)
    eff_aspect: Studio3AspectRatio = aspect_ratio or job.settings.aspect_ratio or "9:16"
    eff_fps = int(fps or 30)
    eff_look = color_look if color_look is not None else pack.color_look
    eff_music_id = music_track if music_track is not None else pack.music_mood
    eff_sfx = pack.sfx_enabled if sfx_enabled is None else bool(sfx_enabled)
    eff_beat_sync = pack.beat_sync if beat_sync is None else bool(beat_sync)

    _m_path, bpm, m_license = resolve_music_track(eff_music_id, settings=cfg)
    beat_interval = 60.0 / float(max(60, bpm))

    by_id: dict[str, PanelRecord] = {p.id: p for p in active_panels}

    cap_cfg = caption_config or CaptionRenderConfig(
        style=pack.caption_style,
        position=pack.caption_position,
        highlight_color=pack.highlight_color,
    )

    clips: list[TimelinePanelClip] = []
    sfx_cues: list[TimelineSfxCue] = []
    cursor = 0.0
    motion_pal = pack.motion_palette or ["ken_burns", "zoom_in", "punch_zoom"]
    tx_pal = pack.transition_palette or ["cut", "cut", "whip_pan"]
    vfx_pal: list[VfxOverlay] = [v for v in (pack.vfx_overlays or []) if v != "none"]
    fallback_panel_idx = 0
    panel_idx_by_id = {p.id: idx for idx, p in enumerate(active_panels)}

    # Precompute earliest panel index claimed by later beats so sub-cuts never spoil future scenes
    beat_claimed_min: list[int | None] = []
    for beat in script.lines:
        idxs = [panel_idx_by_id[pid] for pid in beat.panel_ids if pid in panel_idx_by_id]
        beat_claimed_min.append(min(idxs) if idxs else None)

    for b_idx, beat in enumerate(script.lines):
        # Resolve duration from real voiced WAV if available, else word count estimate
        words_ct = max(2, len((beat.text or "").split()))
        beat_dur = float(beat.audio_duration or max(1.2, words_ct / 2.6))
        pause_after = float(beat.pause_after_sec or 0.14)
        total_slot = max(0.85, beat_dur + pause_after)

        linked = [by_id[pid] for pid in beat.panel_ids if pid in by_id]
        if not linked:
            linked = [active_panels[fallback_panel_idx % len(active_panels)]]
            fallback_panel_idx += 1

        next_beat_panel_limit = next(
            (m for m in beat_claimed_min[b_idx + 1 :] if m is not None),
            len(active_panels),
        )

        # Split holds > 2.8s across multiple cuts so screen never goes static >3s
        sub_count = max(len(linked), int(math.ceil(total_slot / 2.65)))
        sub_count = min(4, sub_count)
        sub_dur = total_slot / float(sub_count)

        # Optional gentle beat-sync quantization on cut spacing
        if eff_beat_sync and sub_count == 1 and b_idx < len(script.lines) - 1:
            snapped = round((cursor + total_slot) / beat_interval) * beat_interval
            if abs(snapped - (cursor + total_slot)) <= 0.16 and snapped > cursor + 0.75:
                total_slot = snapped - cursor
                sub_dur = total_slot

        for s_i in range(sub_count):
            if s_i < len(linked):
                pan = linked[s_i]
            else:
                # Only advance to an unassigned intermediate panel strictly BEFORE the next beat's panel;
                # otherwise stay on this beat's own panel with varied camera motion so dialogue stays 100% synced.
                base_idx = panel_idx_by_id.get(linked[-1].id, 0)
                cand_idx = base_idx + (s_i - len(linked) + 1)
                if cand_idx < next_beat_panel_limit and cand_idx < len(active_panels):
                    pan = active_panels[cand_idx]
                else:
                    pan = linked[s_i % len(linked)]

            if pan.is_tall:
                motion: MotionEffect = "pan_vertical"
            elif parallax_25d and (pan.has_clear_faces or pan.is_hero):
                motion = "parallax_25d"
            elif s_i > 0 and pan.id == linked[0].id:
                # Alternate motion on same-panel sub-cuts so visuals stay dynamic without stealing future panels
                alt_motions: tuple[MotionEffect, ...] = ("zoom_in", "ken_burns", "zoom_out", "slight_rotate")
                motion = alt_motions[(len(clips) + s_i) % len(alt_motions)]
            elif beat.role in {"hook", "twist"} or (beat.emotion or "").lower() in {"shock", "hype", "anger"}:
                motion = "punch_zoom" if "punch_zoom" in motion_pal else motion_pal[0]
            else:
                motion = motion_pal[(len(clips)) % len(motion_pal)]

            # Auto-select varied transitions based on beat role, emotion, and preset palette
            emo_low = (beat.emotion or "").lower()
            if len(clips) == 0:
                tx: TransitionEffect = "cut"
            elif s_i > 0 and pan.id == linked[0].id:
                # Same-panel motion continuation stays seamless
                tx = "cut"
            elif beat.role in {"twist", "cliffhanger"} or emo_low in {"shock", "anger", "hype"}:
                non_cuts = [t for t in tx_pal if t != "cut"]
                pool: list[TransitionEffect] = list(dict.fromkeys([*non_cuts, *_IMPACT_TRANSITIONS]))
                tx = pool[(b_idx + len(clips)) % len(pool)]
            elif len(clips) % 3 == 0:
                tx = "cut"
            else:
                flow_pool: list[TransitionEffect] = list(dict.fromkeys([*(t for t in tx_pal if t != "cut"), *_FLOW_TRANSITIONS]))
                tx = flow_pool[len(clips) % len(flow_pool)]

            vfx: VfxOverlay = "none"
            if vfx_pal and (pan.is_hero or beat.role in {"hook", "twist"} or len(clips) % 3 == 0):
                vfx = vfx_pal[len(clips) % len(vfx_pal)]

            clips.append(
                TimelinePanelClip(
                    id=f"c_{len(clips) + 1:03d}",
                    panel_id=pan.id,
                    beat_id=beat.id,
                    speaker=beat.speaker,
                    start=round(cursor, 3),
                    duration=round(sub_dur, 3),
                    motion=motion,
                    transition_in=tx,
                    vfx=vfx,
                    focal_x=float(pan.focal_x),
                    focal_y=float(pan.focal_y),
                    is_tall=bool(pan.is_tall),
                )
            )
            cursor += sub_dur

        # Trigger SFX cues from script emotion / role (capped cleanly)
        if eff_sfx and (beat.role in {"hook", "twist"} or (beat.emotion or "").lower() in {"shock", "hype", "anger", "comedy"} or b_idx % 2 == 1):
            sfx_name = pick_sfx_for_emotion(beat.emotion, beat.role)
            sfx_t = round(clips[-sub_count].start, 3)
            sfx_cues.append(
                TimelineSfxCue(
                    id=f"sfx_{len(sfx_cues) + 1}",
                    name=sfx_name,
                    time=sfx_t,
                    volume=0.40 if sfx_name in {"boom", "slash"} else 0.34,
                    emotion=beat.emotion,
                    license_source=SFX_LICENSE,
                )
            )

    end_txt = (end_card_text if end_card_text is not None else "").strip()
    if end_txt:
        last_pan = active_panels[-1]
        clips.append(
            TimelinePanelClip(
                id=f"c_{len(clips) + 1:03d}",
                panel_id=last_pan.id,
                beat_id="",
                speaker="Narrator",
                start=round(cursor, 3),
                duration=1.6,
                motion="zoom_in",
                transition_in="fade",
                vfx="vignette",
                focal_x=float(last_pan.focal_x),
                focal_y=float(last_pan.focal_y),
                is_tall=False,
            )
        )
        cursor += 1.6

    tl = TimelineEdit(
        job_id=job_id,
        preset_pack_id=pack.id,
        aspect_ratio=eff_aspect,
        fps=eff_fps,
        duration=round(cursor, 3),
        color_look=eff_look,
        global_vfx=list(pack.vfx_overlays or []),
        parallax_25d=bool(parallax_25d),
        progress_bar=True,
        end_card_text=end_txt,
        caption_config=cap_cfg,
        clips=clips,
        sfx_cues=sfx_cues[:14],
        music=TimelineMusicTrack(
            track_id=eff_music_id,
            volume=pack.music_volume,
            auto_duck=True,
            beat_sync=eff_beat_sync,
            bpm=bpm,
            license_source=m_license or SFX_LICENSE,
        ),
    )
    save_timeline(job_id, tl, cfg)
    job.settings.preset_pack_id = pack.id
    job.settings.aspect_ratio = eff_aspect
    job.has_timeline = True
    save_studio3_job(job, cfg)
    return tl


def _build_master_voice_wav(
    script: NarrationScript,
    clips: list[TimelinePanelClip],
    total_dur: float,
    out_wav: Path,
) -> Path:
    """Assemble per-line WAVs at exact beat start offsets into a 48kHz stereo PCM WAV."""
    sr = 48000
    n_total = max(int(sr * 1.0), int(round(total_dur * sr)))
    buf = np.zeros((n_total, 2), dtype=np.float32)

    beat_start: dict[str, float] = {}
    for cl in clips:
        if cl.beat_id and cl.beat_id not in beat_start:
            beat_start[cl.beat_id] = float(cl.start)

    cursor = 0.0
    for beat in script.lines:
        t0 = beat_start.get(beat.id, cursor)
        wp = Path(beat.audio_path) if beat.audio_path else None
        if wp and wp.is_file():
            try:
                with wave.open(str(wp), "rb") as wf:
                    ch = wf.getnchannels()
                    rate = wf.getframerate()
                    pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                if ch == 1:
                    st = np.column_stack([pcm, pcm])
                else:
                    st = pcm.reshape(-1, ch)[:, :2]
                if rate != sr and st.shape[0] > 4:
                    new_n = max(4, int(round(st.shape[0] * (sr / float(rate)))))
                    xp = np.linspace(0, st.shape[0] - 1, new_n)
                    x0 = np.arange(st.shape[0])
                    st = np.column_stack([np.interp(xp, x0, st[:, 0]), np.interp(xp, x0, st[:, 1])])
                start_i = max(0, int(round(t0 * sr)))
                end_i = min(n_total, start_i + st.shape[0])
                take = max(0, end_i - start_i)
                if take > 0:
                    buf[start_i:end_i, :] += st[:take, :]
            except Exception:
                pass
        cursor = max(cursor, t0 + float(beat.audio_duration or 1.2) + float(beat.pause_after_sec or 0.14))

    peak = float(np.max(np.abs(buf))) if buf.size else 0.0
    if peak > 0.94:
        buf *= 0.94 / peak
    pcm_out = np.clip(buf * 32767.0, -32768, 32767).astype(np.int16)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_out.tobytes())
    return out_wav


def _prepare_clip_image(
    panel: PanelRecord,
    clip: TimelinePanelClip,
    *,
    out_w: int,
    out_h: int,
    end_card_text: str,
    dest_path: Path,
) -> Path:
    """Pre-crop panel cleanly around focal point with zero black bars + ~12% motion headroom."""
    src_path = panel.cleaned_path if (panel.cleaned_path and Path(panel.cleaned_path).is_file()) else panel.panel_path
    im = cv2.imread(src_path, cv2.IMREAD_COLOR)
    if im is None:
        im = np.full((out_h, out_w, 3), 24, dtype=np.uint8)

    if clip.motion == "pan_vertical" and im.shape[0] > int(im.shape[1] * 1.45):
        # Tall panel pan: preserve full vertical height cropped to width ratio
        scale_w = int(round(out_w * 1.08))
        scale_w += scale_w % 2
        new_h = max(int(round(out_h * 1.25)), int(round(im.shape[0] * (scale_w / float(max(1, im.shape[1]))))))
        new_h += new_h % 2
        prepared = cv2.resize(im, (scale_w, new_h), interpolation=cv2.INTER_AREA if scale_w < im.shape[1] else cv2.INTER_LANCZOS4)
    else:
        head_w = int(round(out_w * 1.14))
        head_h = int(round(out_h * 1.14))
        head_w += head_w % 2
        head_h += head_h % 2
        prepared = _crop_bgr_to_aspect_focal(
            im,
            target_w_over_h=out_w / float(max(1, out_h)),
            focal_x=float(clip.focal_x),
            focal_y=float(clip.focal_y),
            out_width=head_w,
            out_height=head_h,
        )

    if end_card_text and not clip.beat_id:
        # Paint dark overlay + bold Follow/Part-2 End Card banner
        rgb = cv2.cvtColor(prepared, cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(rgb).convert("RGBA")
        dim = Image.new("RGBA", pil.size, (8, 12, 10, 155))
        pil = Image.alpha_composite(pil, dim)
        draw = ImageDraw.Draw(pil)
        pw, ph = pil.size
        from viralcut.studio3.extras import _load_font

        font = _load_font(max(28, int(pw * 0.055)))
        draw.text(
            (pw // 2, ph // 2),
            end_card_text.upper()[:64],
            font=font,
            fill=(193, 251, 121, 255),
            anchor="mm",
            stroke_width=6,
            stroke_fill=(0, 0, 0, 255),
        )
        prepared = cv2.cvtColor(np.array(pil.convert("RGB")), cv2.COLOR_RGB2BGR)

    cv2.imwrite(str(dest_path), prepared, [int(cv2.IMWRITE_JPEG_QUALITY), 93])
    return dest_path


def _ensure_speedlines_overlay_png(out_png: Path, width: int, height: int) -> Path:
    """Create a crisp radial anime speed-lines RGBA overlay once for VFX compositing."""
    if out_png.is_file():
        return out_png
    im = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    cx, cy = width // 2, height // 2
    r_inner = min(width, height) * 0.36
    r_outer = max(width, height) * 0.90
    for deg in range(0, 360, 5):
        rad = math.radians(deg)
        r0 = r_inner + (deg % 15) * 3.5
        x0 = cx + math.cos(rad) * r0
        y0 = cy + math.sin(rad) * r0
        x1 = cx + math.cos(rad) * r_outer
        y1 = cy + math.sin(rad) * r_outer
        alpha = 115 if deg % 10 == 0 else 65
        draw.line([(x0, y0), (x1, y1)], fill=(255, 255, 255, alpha), width=2 if deg % 10 == 0 else 1)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_png, format="PNG")
    return out_png


def _build_motion_vf(
    clip: TimelinePanelClip,
    *,
    target_w: int,
    target_h: int,
    fps: int,
    dur: float,
) -> str:
    """Build lightweight FFmpeg motion expression on an overscaled image -> exact target_w x target_h."""
    d = max(0.25, float(dur))
    m = clip.motion
    if m in {"pan_vertical", "pan_down"}:
        y_expr = f"(ih-{target_h})*clip(t/{d:.4f}\\,0\\,1)"
        core = f"crop={target_w}:{target_h}:(iw-{target_w})/2:'{y_expr}'"
    elif m == "pan_up":
        y_expr = f"(ih-{target_h})*(1-clip(t/{d:.4f}\\,0\\,1))"
        core = f"crop={target_w}:{target_h}:(iw-{target_w})/2:'{y_expr}'"
    elif m == "pan_lr":
        x_expr = f"(iw-{target_w})*clip(t/{d:.4f}\\,0\\,1)"
        core = f"crop={target_w}:{target_h}:'{x_expr}':(ih-{target_h})/2"
    elif m in {"zoom_out", "zoom_out_reveal"}:
        peak = 1.18 if m == "zoom_out_reveal" else 1.12
        z_expr = f"({peak:.2f}-{peak - 1.01:.2f}*clip(t/{d:.4f}\\,0\\,1))"
        core = (
            f"scale=w='max({target_w}\\,trunc({target_w}*{z_expr}/2)*2)':"
            f"h='max({target_h}\\,trunc({target_h}*{z_expr}/2)*2)':eval=frame:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"
        )
    elif m in {"punch_zoom", "pop_in", "crash_zoom", "pulse_zoom"}:
        peak = 1.18 if m == "crash_zoom" else 1.11
        ramp = 0.16 if m == "crash_zoom" else 0.24
        z_expr = (
            f"(1.0+0.06*abs(sin(t*3.2)))"
            if m == "pulse_zoom"
            else f"(1.0+{peak - 1.0:.3f}*clip(t/{ramp:.2f}\\,0\\,1))"
        )
        core = (
            f"scale=w='max({target_w}\\,trunc({target_w}*{z_expr}/2)*2)':"
            f"h='max({target_h}\\,trunc({target_h}*{z_expr}/2)*2)':eval=frame:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"
        )
    elif m in {"shake", "handheld"}:
        amp_x = 0.004 if m == "handheld" else 0.008
        amp_y = 0.003 if m == "handheld" else 0.005
        freq = 9 if m == "handheld" else 36
        x_expr = f"(iw-{target_w})/2+{max(3, int(target_w*amp_x))}*sin(t*{freq})"
        y_expr = f"(ih-{target_h})/2+{max(3, int(target_h*amp_y))}*cos(t*{freq + 5})"
        core = f"crop={target_w}:{target_h}:'{x_expr}':'{y_expr}'"
    elif m == "orbit":
        rx = max(6, int(target_w * 0.015))
        ry = max(6, int(target_h * 0.010))
        x_expr = f"(iw-{target_w})/2+{rx}*cos(t*1.6)"
        y_expr = f"(ih-{target_h})/2+{ry}*sin(t*1.6)"
        core = f"crop={target_w}:{target_h}:'{x_expr}':'{y_expr}'"
    elif m == "diagonal":
        x_expr = f"(iw-{target_w})*clip(t/{d:.4f}\\,0\\,1)"
        y_expr = f"(ih-{target_h})*clip(t/{d:.4f}\\,0\\,1)"
        core = f"crop={target_w}:{target_h}:'{x_expr}':'{y_expr}'"
    elif m == "whip_pan_motion":
        x_expr = f"(iw-{target_w})*clip(t/0.24\\,0\\,1)"
        core = f"crop={target_w}:{target_h}:'{x_expr}':(ih-{target_h})/2,gblur=sigma=6:enable='lt(t,0.22)'"
    elif m == "bounce":
        y_expr = f"(ih-{target_h})/2-{max(5, int(target_h*0.012))}*abs(sin(t*5.5))"
        core = f"crop={target_w}:{target_h}:(iw-{target_w})/2:'{y_expr}'"
    elif m == "slight_rotate":
        core = f"rotate=0.018*sin(t*1.6):ow={target_w}:oh={target_h}:c=black@0"
    elif m in {"ken_burns", "zoom_in", "parallax_25d", "dolly_zoom"}:
        peak = 1.14 if m == "dolly_zoom" else (1.11 if m == "parallax_25d" else 1.09)
        z_expr = f"(1.0+{peak - 1.0:.4f}*clip(t/{d:.4f}\\,0\\,1))"
        x_shift = f"(iw-{target_w})*0.5*(1+0.18*sin(t*0.9))"
        core = (
            f"scale=w='max({target_w}\\,trunc({target_w}*{z_expr}/2)*2)':"
            f"h='max({target_h}\\,trunc({target_h}*{z_expr}/2)*2)':eval=frame:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:'{x_shift}':(ih-{target_h})/2"
        )
    else:
        core = f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"

    vfx_parts: list[str] = [f"fps={fps}", core]
    if clip.vfx == "bw_to_color":
        vfx_parts.append("hue=s=0:enable='lt(t,0.35)'")
    elif clip.vfx == "vignette":
        vfx_parts.append("vignette=angle=PI/5")
    elif clip.vfx == "glow":
        vfx_parts.append("eq=brightness=0.02:saturation=1.10")
    elif clip.vfx == "impact_frame":
        vfx_parts.append("eq=contrast=1.25:enable='lt(t,0.16)'")
    elif clip.vfx == "film_grain":
        vfx_parts.append("noise=alls=7:allf=t")
    elif clip.vfx in {"chroma_aberration", "glitch_rgb"}:
        sh = 6 if clip.vfx == "glitch_rgb" else 3
        vfx_parts.append(f"chromashift=cbh={sh}:crh=-{sh}")
    elif clip.vfx == "light_leak":
        vfx_parts.append("colorbalance=rs=0.09:gs=0.03:bs=-0.06,eq=brightness=0.03")
    elif clip.vfx == "scanlines":
        vfx_parts.append("drawgrid=w=iw:h=4:t=1:c=black@0.22")
    elif clip.vfx == "letterbox":
        bar_h = max(40, int(round(target_h * 0.11)))
        vfx_parts.append(f"drawbox=x=0:y=0:w=iw:h={bar_h}:color=black:t=fill,drawbox=x=0:y=ih-{bar_h}:w=iw:h={bar_h}:color=black:t=fill")
    elif clip.vfx == "flicker":
        vfx_parts.append("eq=brightness='0.05*sin(t*18)':eval=frame")
    elif clip.vfx == "embers":
        vfx_parts.append("colorbalance=rs=0.08:bs=-0.06,eq=contrast=1.08:saturation=1.14")
    elif clip.vfx == "rain":
        vfx_parts.append("eq=contrast=1.08:brightness=-0.04:saturation=0.82,vignette=angle=PI/5")

    vfx_parts.append("settb=AVTB,setsar=1,format=yuv420p")
    return ",".join(vfx_parts)


def render_studio3_video(
    job_id: str,
    *,
    preview_mode: bool = False,
    preset_pack_id: str | None = None,
    aspect_ratio: Studio3AspectRatio | None = None,
    fps: int = 30,
    color_look: str | None = None,
    parallax_25d: bool = False,
    end_card_text: str = "",
    hook_variant_indices: list[int] | None = None,
    generate_cover: bool = True,
    generate_post: bool = True,
    burn_captions: bool | None = None,
    settings: Settings | None = None,
) -> Studio3RenderOutputs:
    """Compile timeline (if needed), synthesize missing audio, and render MP4 via AMD/CPU FFmpeg."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    clear_studio3_cancellation(job_id)

    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise RenderError(f"Studio 3 job {job_id!r} not found.")
    script = load_script(job_id, cfg)
    if script is None or not script.lines:
        raise RenderError("Generate a script before rendering video.")

    update_studio3_job_status(
        job_id,
        status="rendering",
        progress=0.05,
        stage_message="Preparing audio & timeline...",
        clear_errors=True,
        settings=cfg,
    )

    try:
        # Ensure all script beats have real WAV audio files on disk
        missing_audio = [b.id for b in script.lines if not b.audio_path or not Path(b.audio_path).is_file()]
        if missing_audio:
            script = synthesize_script_lines(job_id, line_ids=missing_audio, settings=cfg)
            update_studio3_job_status(
                job_id,
                status="rendering",
                progress=0.18,
                stage_message="Building timeline & ASS subtitles...",
                settings=cfg,
            )

        timeline = load_timeline(job_id, cfg)
        if (
            timeline is None
            or preset_pack_id is not None
            or aspect_ratio is not None
            or color_look is not None
            or end_card_text
            or parallax_25d != timeline.parallax_25d
            or not timeline.clips
        ):
            timeline = build_timeline_from_script(
                job_id,
                preset_pack_id=preset_pack_id,
                aspect_ratio=aspect_ratio,
                fps=fps,
                color_look=color_look,
                parallax_25d=parallax_25d,
                end_card_text=end_card_text or None,
                settings=cfg,
            )

        eff_fps = 24 if preview_mode else int(timeline.fps or fps or 30)
        out_w, out_h = _dimensions_for_aspect(timeline.aspect_ratio, preview_mode)
        ff_threads = get_ffmpeg_thread_cap(getattr(cfg, "ffmpeg_threads", 0) or None)
        try:
            hw_enc = detect_hw_encoder("h264")
        except Exception:
            hw_enc = "libx264"
        enc_args = get_hw_encoder_args(
            hw_enc,
            24 if preview_mode else 19,
            "ultrafast" if preview_mode else "veryfast",
            video_codec="h264",
            prefer_cpu_quality=False,
        )

        # Build optional subtitles (skip completely when captions are disabled)
        captions_on = (
            (timeline.burn_captions if burn_captions is None else bool(burn_captions))
            and (getattr(timeline.caption_config, "style", "") or "").strip().lower() != "none"
        )
        ass_path: Path | None = dirs.output_dir / "captions.ass" if captions_on else None
        srt_path: Path | None = dirs.output_dir / "captions.srt" if captions_on else None
        if captions_on and ass_path is not None and srt_path is not None:
            build_studio3_subtitles(
                script,
                timeline.clips,
                cfg=timeline.caption_config,
                width=out_w,
                height=out_h,
                ass_path=ass_path,
                srt_path=srt_path,
            )

        panel_by_id = {p.id: p for p in job.panels}
        fallback_panel = job.panels[0]

        temp_root = cfg.resolved_temp_dir()
        temp_root.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=f"s3_ren_{job_id}_", dir=str(temp_root)))
        try:
            # 1+2. Heterogeneous Overlap: build -14 LUFS master voice track in parallel with
            # thread-capped image crop/overscale prep so CPU/IO finish before GPU encoding starts.
            max_prep_workers = max(1, min(3, get_cpu_thread_budget()))

            def _prep_one(args: tuple[int, TimelinePanelClip]) -> tuple[int, Path, TimelinePanelClip]:
                idx, cl = args
                if is_studio3_cancelled(job_id):
                    raise RenderCancelledError("Render cancelled by user.")
                pan = panel_by_id.get(cl.panel_id, fallback_panel)
                prep = _prepare_clip_image(
                    pan,
                    cl,
                    out_w=out_w,
                    out_h=out_h,
                    end_card_text=timeline.end_card_text,
                    dest_path=work_dir / f"prep_{idx:03d}.jpg",
                )
                return idx, prep, cl

            with low_priority_worker_context(low_priority=True):
                with ThreadPoolExecutor(max_workers=max_prep_workers + 1) as pool:
                    voice_future = pool.submit(
                        _build_master_voice_wav,
                        script,
                        timeline.clips,
                        timeline.duration,
                        work_dir / "master_voice.wav",
                    )
                    prep_results = list(pool.map(_prep_one, enumerate(timeline.clips)))
                voice_wav = voice_future.result()
            prepared_imgs: list[tuple[Path, TimelinePanelClip]] = [
                (prep, cl) for _, prep, cl in sorted(prep_results, key=lambda r: r[0])
            ]

            update_studio3_job_status(
                job_id,
                status="rendering",
                progress=0.35,
                stage_message=f"Rendering panel motion & transitions via {hw_enc}...",
                settings=cfg,
            )

            chunk_size = 8
            chunk_specs: list[tuple[int, list[tuple[Path, TimelinePanelClip]]]] = [
                (idx_c, prepared_imgs[c_start : c_start + chunk_size])
                for idx_c, c_start in enumerate(range(0, len(prepared_imgs), chunk_size))
            ]

            def _render_chunk(item: tuple[int, list[tuple[Path, TimelinePanelClip]]], *, chunk_threads: int) -> tuple[int, Path]:
                c_idx, sub = item
                if is_studio3_cancelled(job_id):
                    raise RenderCancelledError("Render cancelled by user.")
                tx_dur = 0.22
                inputs_c: list[str] = []
                filters_c: list[str] = []
                v_labels: list[str] = []
                v_durs: list[float] = []
                tx_seq: list[str] = []

                for i, (img_p, cl) in enumerate(sub):
                    extra = 0.0
                    if i < len(sub) - 1:
                        next_tx = _STUDIO3_TX_TO_XFADE.get(sub[i + 1][1].transition_in, "cut")
                        if next_tx != "cut" and min(cl.duration, sub[i + 1][1].duration) >= 0.7:
                            extra = tx_dur
                    trim_d = cl.duration + extra
                    inputs_c.extend(["-loop", "1", "-t", f"{trim_d:.4f}", "-i", str(img_p)])
                    vf = _build_motion_vf(cl, target_w=out_w, target_h=out_h, fps=eff_fps, dur=trim_d)
                    filters_c.append(f"[{i}:v]{vf}[vc_{i}]")
                    v_labels.append(f"vc_{i}")
                    v_durs.append(trim_d)
                    if i < len(sub) - 1:
                        tx_seq.append(_STUDIO3_TX_TO_XFADE.get(sub[i + 1][1].transition_in, "cut"))

                xf_chains, v_joined, _, _ = build_xfade_concat_chains(
                    v_labels,
                    v_durs,
                    tx_seq,
                    audio_labels=None,
                    transition_duration=tx_dur,
                    v_out="vchunk",
                )
                filters_c.extend(xf_chains)
                chunk_out = work_dir / f"chunk_{c_idx:02d}.mp4"
                run_ffmpeg(
                    [
                        "-hide_banner", "-loglevel", "error", "-y",
                        "-threads", str(chunk_threads),
                        *inputs_c,
                        "-filter_complex", ";".join(filters_c),
                        "-map", f"[{v_joined}]",
                        *enc_args,
                        "-an",
                        str(chunk_out),
                    ]
                )
                return c_idx, chunk_out

            with low_priority_worker_context(low_priority=True), active_render_job(job_id):
                chunk_workers = (
                    min(3, len(chunk_specs))
                    if (hw_enc in ("h264_nvenc", "hevc_nvenc") and len(chunk_specs) > 1)
                    else 1
                )
                if chunk_workers <= 1:
                    chunk_mp4s = [_render_chunk(spec, chunk_threads=ff_threads)[1] for spec in chunk_specs]
                else:
                    with ThreadPoolExecutor(max_workers=chunk_workers) as chunk_pool:
                        done_chunks = list(
                            chunk_pool.map(lambda s: _render_chunk(s, chunk_threads=1), chunk_specs)
                        )
                    chunk_mp4s = [p for _, p in sorted(done_chunks, key=lambda r: r[0])]

                # Concatenate chunks if more than 1 chunk
                if len(chunk_mp4s) == 1:
                    raw_video = chunk_mp4s[0]
                else:
                    concat_txt = work_dir / "chunks.txt"
                    concat_txt.write_text(
                        "\n".join(f"file '{p.as_posix()}'" for p in chunk_mp4s),
                        encoding="utf-8",
                    )
                    raw_video = work_dir / "merged_video.mp4"
                    run_ffmpeg(
                        [
                            "-hide_banner", "-loglevel", "error", "-y",
                            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                            "-c", "copy",
                            str(raw_video),
                        ]
                    )

                update_studio3_job_status(
                    job_id,
                    status="rendering",
                    progress=0.72,
                    stage_message=f"Mixing -14 LUFS voice, SFX, music & captions via {hw_enc}...",
                    settings=cfg,
                )

                # 3. Final Compositing Pass: Speed Lines + Color Grade + ASS + Sidechain Music + SFX + -14 LUFS
                hw_dec_args = get_hw_decoder_args(enabled=getattr(cfg, "ffmpeg_hwaccel", True))
                final_inputs: list[str] = [*hw_dec_args, "-i", str(raw_video), "-i", str(voice_wav)]
                next_inp = 2

                music_path, _, _ = resolve_music_track(
                    timeline.music.track_id,
                    timeline.music.custom_path,
                    settings=cfg,
                )
                music_inp_idx: int | None = None
                if music_path and music_path.is_file() and timeline.music.volume > 0.005:
                    final_inputs.extend(["-stream_loop", "-1", "-i", str(music_path)])
                    music_inp_idx = next_inp
                    next_inp += 1

                sfx_inp_list: list[tuple[int, float, float]] = []
                for cue in timeline.sfx_cues[:8]:
                    sp = get_sfx_path(cue.name, cfg)
                    if sp and sp.is_file():
                        final_inputs.extend(["-i", str(sp)])
                        sfx_inp_list.append((next_inp, float(cue.time), float(cue.volume)))
                        next_inp += 1

                speed_inp_idx: int | None = None
                if "speed_lines" in (timeline.global_vfx or []):
                    sl_png = _ensure_speedlines_overlay_png(work_dir / "speed_lines.png", out_w, out_h)
                    final_inputs.extend(["-loop", "1", "-t", f"{timeline.duration:.3f}", "-i", str(sl_png)])
                    speed_inp_idx = next_inp
                    next_inp += 1

                comp_filters: list[str] = []
                v_cur = "[0:v]"
                if speed_inp_idx is not None:
                    comp_filters.append(f"{v_cur}[{speed_inp_idx}:v]overlay=0:0:shortest=1[v_sl]")
                    v_cur = "[v_sl]"

                grade_filters = build_color_grade_filters(look=timeline.color_look, intensity=0.85)
                v_tail: list[str] = []
                if grade_filters:
                    v_tail.extend(grade_filters)
                if ass_path is not None:
                    v_tail.append(f"ass={escape_ffmpeg_filter_path(ass_path)}")
                v_tail.append("format=yuv420p")
                comp_filters.append(f"{v_cur}" + ",".join(v_tail) + "[vout]")

                # Audio Graph: Voice + Sidechain-ducked Music + Delayed SFX + -14 LUFS loudnorm
                comp_filters.append("[1:a]aresample=48000,aformat=channel_layouts=stereo,volume=1.18[avoice]")
                a_mix_parts = ["[avoice]"]

                if music_inp_idx is not None:
                    if timeline.music.auto_duck:
                        comp_filters.append("[avoice]asplit[av_sc][av_main]")
                        a_mix_parts[0] = "[av_main]"
                        comp_filters.append(
                            f"[{music_inp_idx}:a]atrim=duration={timeline.duration:.3f},asetpts=PTS-STARTPTS,"
                            f"aresample=48000,aformat=channel_layouts=stereo,volume={timeline.music.volume:.3f}[amus_raw];"
                            "[amus_raw][av_sc]sidechaincompress=threshold=0.04:ratio=5:attack=18:release=260[amus_duck]"
                        )
                        a_mix_parts.append("[amus_duck]")
                    else:
                        comp_filters.append(
                            f"[{music_inp_idx}:a]atrim=duration={timeline.duration:.3f},asetpts=PTS-STARTPTS,"
                            f"aresample=48000,aformat=channel_layouts=stereo,volume={timeline.music.volume:.3f}[amus_duck]"
                        )
                        a_mix_parts.append("[amus_duck]")

                for s_i, (inp_i, cue_t, cue_vol) in enumerate(sfx_inp_list):
                    ms = max(0, int(round(cue_t * 1000)))
                    comp_filters.append(
                        f"[{inp_i}:a]aresample=48000,aformat=channel_layouts=stereo,"
                        f"volume={cue_vol:.2f},adelay={ms}|{ms}[asfx_{s_i}]"
                    )
                    a_mix_parts.append(f"[asfx_{s_i}]")

                if len(a_mix_parts) == 1:
                    comp_filters.append(
                        f"{a_mix_parts[0]}loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
                    )
                else:
                    comp_filters.append(
                        f"{''.join(a_mix_parts)}amix=inputs={len(a_mix_parts)}:duration=first:normalize=0,"
                        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
                    )

                out_name = "preview.mp4" if preview_mode else "final_short.mp4"
                target_mp4 = dirs.output_dir / out_name
                fd, tmp_out = tempfile.mkstemp(prefix=".s3_ren_", suffix=".mp4", dir=str(dirs.output_dir))
                os.close(fd)
                tmp_mp4 = Path(tmp_out)

                try:
                    run_ffmpeg(
                        [
                            "-hide_banner", "-loglevel", "error", "-y",
                            "-threads", str(ff_threads),
                            *final_inputs,
                            "-filter_complex", ";".join(comp_filters),
                            "-map", "[vout]",
                            "-map", "[aout]",
                            *enc_args,
                            "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
                            "-t", f"{timeline.duration:.3f}",
                            *get_clean_mp4_metadata_args(with_audio=True, bitexact=True),
                            "-movflags", "+faststart",
                            str(tmp_mp4),
                        ]
                    )
                    os.replace(tmp_mp4, target_mp4)
                except Exception:
                    tmp_mp4.unlink(missing_ok=True)
                    raise

                # 4. Optional Hook A/B Variants (fast splice replacing opening hook audio/text)
                hook_variants: list[HookVariantResult] = []
                if not preview_mode and hook_variant_indices and script.hook_options:
                    hook_dur = max(1.2, float(script.lines[0].audio_duration or 2.4) + float(script.lines[0].pause_after_sec or 0.14))
                    body_mp4 = work_dir / "body_nohook.mp4"
                    if timeline.duration > hook_dur + 1.0:
                        run_ffmpeg(
                            [
                                "-hide_banner", "-loglevel", "error", "-y",
                                *hw_dec_args,
                                "-ss", f"{hook_dur:.3f}", "-i", str(target_mp4),
                                *enc_args,
                                "-c:a", "aac", "-ar", "48000",
                                str(body_mp4),
                            ]
                        )
                    for h_idx in hook_variant_indices[:3]:
                        if h_idx < 0 or h_idx >= len(script.hook_options) or h_idx == script.selected_hook_index:
                            continue
                        hk_text = script.hook_options[h_idx]
                        hk_wav = work_dir / f"hook_var_{h_idx}.wav"
                        v_res = synthesize(
                            hk_text,
                            voice=script.voice_id,
                            speed=script.voice_speed,
                            emotion=script.lines[0].emotion,
                            pitch_semitones=script.voice_pitch_semitones,
                            language=script.language,
                            preferred_provider=script.voice_engine,
                            pronunciation_dict=script.pronunciation_dict,
                            out_wav=hk_wav,
                            settings=cfg,
                        )
                        hk_dur = max(1.0, float(v_res.duration) + 0.14)
                        hk_pan = panel_by_id.get(timeline.clips[0].panel_id, fallback_panel)
                        hk_img = _prepare_clip_image(
                            hk_pan, timeline.clips[0], out_w=out_w, out_h=out_h, end_card_text="", dest_path=work_dir / f"hk_img_{h_idx}.jpg"
                        )
                        hk_seg = work_dir / f"hk_seg_{h_idx}.mp4"
                        hk_vf = _build_motion_vf(timeline.clips[0], target_w=out_w, target_h=out_h, fps=eff_fps, dur=hk_dur)
                        run_ffmpeg(
                            [
                                "-hide_banner", "-loglevel", "error", "-y",
                                "-loop", "1", "-t", f"{hk_dur:.3f}", "-i", str(hk_img),
                                "-i", str(hk_wav),
                                "-vf", hk_vf,
                                "-af", "aresample=48000,aformat=channel_layouts=stereo,loudnorm=I=-14:TP=-1.5:LRA=11",
                                *enc_args,
                                "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
                                "-shortest",
                                str(hk_seg),
                            ]
                        )
                        var_mp4 = dirs.output_dir / f"hook_variant_{h_idx + 1}.mp4"
                        if body_mp4.is_file():
                            clist = work_dir / f"clist_{h_idx}.txt"
                            clist.write_text(f"file '{hk_seg.as_posix()}'\nfile '{body_mp4.as_posix()}'\n", encoding="utf-8")
                            run_ffmpeg(
                                [
                                    "-hide_banner", "-loglevel", "error", "-y",
                                    "-f", "concat", "-safe", "0", "-i", str(clist),
                                    "-c", "copy",
                                    *get_clean_mp4_metadata_args(with_audio=True, bitexact=False),
                                    "-movflags", "+faststart",
                                    str(var_mp4),
                                ]
                            )
                        else:
                            shutil.copy2(hk_seg, var_mp4)
                        hook_variants.append(
                            HookVariantResult(
                                hook_index=h_idx,
                                hook_text=hk_text,
                                mp4_path=str(var_mp4),
                                duration=round(max(hk_dur, timeline.duration), 2),
                            )
                        )

            # 5. Generate Cover + Post Pack + Retention Warnings
            cover_p: Path | None = None
            if generate_cover:
                try:
                    cover_p = generate_cover_image(job_id, settings=cfg)
                except Exception as exc:
                    _logger.warning("Cover image generation warning for %s: %s", job_id, exc)

            pack_obj = None
            post_p: Path | None = None
            if generate_post:
                try:
                    pack_obj, post_p = generate_post_pack(job_id, settings=cfg)
                except Exception as exc:
                    _logger.warning("Post pack generation warning for %s: %s", job_id, exc)

            warnings = run_retention_check(job_id, timeline=timeline, settings=cfg)

            prev_out = Studio3RenderOutputs.model_validate(job.render_outputs) if job.render_outputs else Studio3RenderOutputs()
            if preview_mode:
                prev_out.preview_mp4 = str(target_mp4)
            else:
                prev_out.final_mp4 = str(target_mp4)
            if hook_variants:
                prev_out.hook_variants = hook_variants
            if cover_p and cover_p.is_file():
                prev_out.cover_path = str(cover_p)
            if post_p and post_p.is_file():
                prev_out.post_txt_path = str(post_p)
            if pack_obj:
                prev_out.post_pack = pack_obj
            prev_out.retention_warnings = warnings
            prev_out.ass_path = str(ass_path) if ass_path else None
            prev_out.srt_path = str(srt_path) if srt_path else None
            prev_out.duration = round(timeline.duration, 2)
            prev_out.width = out_w
            prev_out.height = out_h
            prev_out.fps = eff_fps
            prev_out.encoder = hw_enc

            refreshed = load_studio3_job(job_id, cfg) or job
            refreshed.has_timeline = True
            refreshed.has_render = True
            refreshed.render_outputs = prev_out.model_dump(mode="json")
            refreshed.status = "done"
            refreshed.progress = 1.0
            refreshed.stage_message = (
                f"Fast preview ready ({out_w}x{out_h}, {hw_enc})"
                if preview_mode
                else f"Exported {out_w}x{out_h} MP4 (-14 LUFS via {hw_enc})"
            )
            refreshed.error = None
            save_studio3_job(refreshed, cfg)
            return prev_out

        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    except (RenderCancelledError, FFmpegCancelledError) as exc:
        update_studio3_job_status(
            job_id,
            status="cancelled",
            stage_message="Render cancelled by user.",
            error=str(exc),
            settings=cfg,
        )
        raise RenderCancelledError(str(exc)) from exc
    except Exception as exc:
        update_studio3_job_status(
            job_id,
            status="failed",
            stage_message="Render failed",
            error=str(exc),
            settings=cfg,
        )
        raise RenderError(str(exc)) from exc
