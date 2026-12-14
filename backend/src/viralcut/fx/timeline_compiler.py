"""Compiles a unified :class:`ClipTimelinePlan` into deterministic FFmpeg graphs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from viralcut.core.paths import default_paths
from viralcut.editing.punch_in import PunchInConfig, build_punch_in_crop_filter
from viralcut.fx.ai_director import ClipTimelinePlan, TimelineEffectEvent
from viralcut.fx.audio_analysis import build_audio_reactive_filter_chains
from viralcut.fx.color_grading import build_color_grade_filters, resolve_color_look_name
from viralcut.fx.contracts import FreezeSpan, RateSegment, WarpPlan
from viralcut.fx.keyframes import KeyframeTrack, compile_ffmpeg_expr
from viralcut.fx.overlays import (
    build_mask_filter_chains,
    build_progress_bar_filter,
    render_motion_graphic_png,
)
from viralcut.fx.transitions import build_single_clip_transition_filters
from viralcut.fx.visual_fx import (
    PARTICLE_KINDS,
    build_visual_fx_chain,
    generate_particle_overlay_mov,
)
from viralcut.fx.warp import (
    build_special_time_effect_chains,
    build_speed_ramp_plan,
)

__all__ = [
    "CompiledTimelineFilters",
    "OverlaySpec",
    "compile_timeline_plan",
]


@dataclass
class OverlaySpec:
    """An image or looping MOV overlay composited via FFmpeg ``overlay``."""

    path: Path
    is_looping_video: bool
    x_expr: str
    y_expr: str
    start: float
    end: float
    opacity: float = 0.95
    scale_w: int | None = None


@dataclass
class CompiledTimelineFilters:
    """FFmpeg-ready fragments compiled deterministically from :class:`ClipTimelinePlan`."""

    spatial_filters: list[str] = field(default_factory=list)
    color_filters: list[str] = field(default_factory=list)
    mask_requests: list[dict[str, Any]] = field(default_factory=list)
    overlays: list[OverlaySpec] = field(default_factory=list)
    transition_filters: list[str] = field(default_factory=list)
    extra_warp: WarpPlan | None = None
    optical_flow: bool = False
    special_time_effects: list[tuple[str, float, float]] = field(default_factory=list)
    audio_reactive_events: list[TimelineEffectEvent] = field(default_factory=list)
    progress_bar_filter: str | None = None


def _resolve_graphic_geometry(
    effect_id: str,
    width: int,
    height: int,
    params: dict[str, Any],
) -> tuple[int, int, str, str]:
    """Return ``(gfx_w, gfx_h, x_expr, y_expr)`` respecting safe portrait zones."""
    eid = effect_id.lower()
    if eid in ("gfx_lower_third", "gfx_social_handle"):
        gw = max(240, int(width * 0.72))
        gh = max(84, int(height * 0.085))
        return gw, gh, f"{int(width * 0.06)}", f"{int(height * 0.76)}"
    if eid == "gfx_stat_counter":
        gw = max(200, int(width * 0.48))
        gh = max(90, int(height * 0.085))
        return gw, gh, "(W-w)/2", f"{int(height * 0.16)}"
    if eid == "gfx_cta_pill":
        gw = max(240, int(width * 0.56))
        gh = max(82, int(height * 0.075))
        return gw, gh, "(W-w)/2", f"{int(height * 0.80)}"
    if eid in ("gfx_arrow", "soc_object_pointer"):
        gw = max(160, int(width * 0.30))
        gh = max(90, int(height * 0.10))
        return gw, gh, f"{int(width * 0.56)}", f"{int(height * 0.42)}"
    if eid == "gfx_circle_highlight":
        sz = max(160, int(min(width, height) * 0.36))
        return sz, sz, "(W-w)/2", "(H-h)/2"
    if eid == "gfx_frame_border":
        return width, height, "0", "0"
    gw = max(180, int(width * 0.44))
    gh = max(80, int(height * 0.08))
    return gw, gh, "(W-w)/2", f"{int(height * 0.14)}"


def compile_timeline_plan(
    plan: ClipTimelinePlan,
    *,
    clip_duration: float,
    width: int = 1080,
    height: int = 1920,
    source_width: int | None = None,
    source_height: int | None = None,
    cache_dir: Path | None = None,
    suppress_base_color_look: bool = False,
) -> CompiledTimelineFilters:
    """Compile a :class:`ClipTimelinePlan` into FFmpeg filters, warps, and overlays."""
    resolved_cache = Path(cache_dir) if cache_dir is not None else default_paths().cache_dir
    dur = max(0.25, float(clip_duration))
    out = CompiledTimelineFilters()

    enabled_events = sorted(
        (ev for ev in plan.events if ev.enabled),
        key=lambda e: (e.start, e.id),
    )

    # 1. Track color grading & custom keyframed color sliders
    color_tracks: list[KeyframeTrack] = [
        t for t in plan.keyframe_tracks if t.property in ("brightness", "contrast", "saturation")
    ]
    custom_color_kw: dict[str, Any] = {}
    look_name: str | None = (
        None
        if suppress_base_color_look
        else (
            resolve_color_look_name(plan.color_look)
            if plan.color_look and plan.color_look != "none"
            else None
        )
    )
    if look_name == "none":
        look_name = None

    color_intensity = 1.0
    color_span: tuple[float, float] | None = None

    for ev in enabled_events:
        eid = ev.effect_id.lower()
        if eid.startswith("color_"):
            ev_s = max(0.0, float(ev.start))
            ev_e = min(dur, float(ev.end))
            # Treat spans covering nearly the entire clip as whole-clip grading (no per-frame enable gate)
            is_sub_span = (ev_s > 0.08 or (ev_e > 0.0 and ev_e < dur - 0.15)) and (ev_e - ev_s) >= 0.2
            color_span = (ev_s, ev_e) if is_sub_span else None

            if eid == "color_custom_eq":
                custom_color_kw.update({
                    "brightness": ev.params.get("brightness", 0.0),
                    "contrast": ev.params.get("contrast", 1.0),
                    "saturation": ev.params.get("saturation", 1.0),
                    "temperature": ev.params.get("temperature", 6500.0),
                    "vignette_strength": ev.params.get("vignette", 0.0),
                })
                color_intensity = float(ev.intensity)
            else:
                resolved_ev_look = resolve_color_look_name(eid.removeprefix("color_"))
                if resolved_ev_look != "none":
                    look_name = resolved_ev_look
                    color_intensity = float(ev.intensity)
                    # Carry any manual slider adjustments placed on top of a named look preset;
                    # ignore legacy 1.06/1.08 defaults if unmodified or apply delta cleanly.
                    b_val = float(ev.params.get("brightness", 0.0) or 0.0)
                    c_val = float(ev.params.get("contrast", 1.0) or 1.0)
                    s_val = float(ev.params.get("saturation", 1.0) or 1.0)
                    t_val = float(ev.params.get("temperature", 6500.0) or 6500.0)
                    v_val = float(ev.params.get("vignette", 0.0) or 0.0)
                    if abs(b_val) > 1e-3:
                        custom_color_kw["brightness"] = b_val
                    if abs(c_val - 1.0) > 1e-3 and abs(c_val - 1.06) > 1e-4:
                        custom_color_kw["contrast"] = c_val
                    if abs(s_val - 1.0) > 1e-3 and abs(s_val - 1.08) > 1e-4:
                        custom_color_kw["saturation"] = s_val
                    if abs(t_val - 6500.0) > 120.0:
                        custom_color_kw["temperature"] = t_val
                    if v_val > 0.01:
                        custom_color_kw["vignette_strength"] = v_val
        color_tracks.extend(
            t for t in ev.keyframes if t.property in ("brightness", "contrast", "saturation")
        )

    out.color_filters.extend(
        build_color_grade_filters(
            look=look_name,
            intensity=color_intensity,
            keyframe_tracks=color_tracks or None,
            start=color_span[0] if color_span else None,
            end=color_span[1] if color_span else None,
            **custom_color_kw,
        )
    )

    # 2. Global spatial keyframe tracks (crop_zoom / scale / rotation)
    all_tracks: list[KeyframeTrack] = list(plan.keyframe_tracks)
    for ev in enabled_events:
        all_tracks.extend(ev.keyframes)

    max_zoom = 2.2
    if source_width and source_height and width > 0 and height > 0:
        # Avoid excessive digital upscaling when source pixels barely cover target frame
        pixel_headroom = min(source_width / float(width), source_height / float(height))
        max_zoom = round(max(1.06, min(2.2, pixel_headroom)), 3)

    zoom_tracks = [t for t in all_tracks if t.enabled and t.keyframes and t.property in ("crop_zoom", "scale")]
    for zt in zoom_tracks[:2]:
        z_expr = f"max(1.0\\,min({max_zoom}\\,{compile_ffmpeg_expr(zt, default=1.0)}))"
        out.spatial_filters.append(
            f"crop=w='trunc((iw/({z_expr}))/2)*2':h='trunc((ih/({z_expr}))/2)*2':"
            f"x='(iw-ow)/2':y='(ih-oh)/2':exact=1,scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int,setsar=1"
        )

    rot_tracks = [t for t in all_tracks if t.enabled and t.keyframes and t.property == "rotation"]
    for rt in rot_tracks[:1]:
        deg_expr = compile_ffmpeg_expr(rt, default=0.0)
        out.spatial_filters.append(f"rotate=a='({deg_expr})*PI/180':ow=iw:oh=ih:c=black")

    # 3. Compile individual timeline events
    rate_segs: list[RateSegment] = []
    freezes: list[FreezeSpan] = []

    for ev in enabled_events:
        eid = ev.effect_id.lower()
        s = max(0.0, float(ev.start))
        e = min(dur, max(s + 0.12, float(ev.end)))
        intensity = float(ev.intensity)

        # Skip duplicating zoom_tracks if event already brought keyframes
        if eid in ("cam_smart_zoom", "soc_punch_zoom") and not any(t.property in ("crop_zoom", "scale") for t in ev.keyframes):
            raw_z = 1.06 + (0.14 if eid == "soc_punch_zoom" else 0.08) * intensity
            z = round(min(max_zoom, raw_z), 3)
            out.spatial_filters.append(
                build_punch_in_crop_filter(
                    PunchInConfig(zoom=z, start=s, duration=max(0.4, e - s), ease_duration=0.35),
                    width,
                    height,
                )
            )
        elif eid in ("cam_push_in", "cam_pull_out", "cam_pan_left", "cam_tilt", "cam_drift"):
            if eid in ("cam_push_in", "cam_pull_out") and any(t.property in ("crop_zoom", "scale") for t in ev.keyframes):
                continue
            span = max(0.4, e - s)
            if eid == "cam_push_in":
                peak = min(max_zoom, 1.0 + 0.14 * intensity)
                z = f"if(between(t\\,{s:.3f}\\,{e:.3f})\\,1+{peak-1:.3f}*clip((t-{s:.3f})/{span:.3f}\\,0\\,1)\\,1)"
                out.spatial_filters.append(
                    f"crop=w='trunc((iw/({z}))/2)*2':h='trunc((ih/({z}))/2)*2':x='(iw-ow)/2':y='(ih-oh)/2':exact=1,scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
                )
            elif eid == "cam_pull_out":
                peak = min(max_zoom, 1.0 + 0.14 * intensity)
                z = f"if(between(t\\,{s:.3f}\\,{e:.3f})\\,{peak:.3f}-{peak-1:.3f}*clip((t-{s:.3f})/{span:.3f}\\,0\\,1)\\,1)"
                out.spatial_filters.append(
                    f"crop=w='trunc((iw/({z}))/2)*2':h='trunc((ih/({z}))/2)*2':x='(iw-ow)/2':y='(ih-oh)/2':exact=1,scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
                )
            elif eid == "cam_drift":
                amp = max(4, int(round(10 * intensity)))
                out.spatial_filters.append(
                    f"crop=w=iw-{amp*2}:h=ih-{amp*2}:x='{amp}+{amp}*sin(t*0.8)':y='{amp}+{amp}*cos(t*0.6)',scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
                )
            else:
                amp = max(10, int(round(28 * intensity)))
                dx = f"{amp}+{amp}*sin(PI*clip((t-{s:.3f})/{span:.3f}\\,0\\,1))"
                dy = f"{amp}" if eid == "cam_pan_left" else f"{amp}+{amp}*sin(PI*clip((t-{s:.3f})/{span:.3f}\\,0\\,1))"
                out.spatial_filters.append(
                    f"crop=w=iw-{amp*2}:h=ih-{amp*2}:x='{dx if eid == 'cam_pan_left' else amp}':y='{dy}',scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
                )
        elif eid == "cam_rotation":
            if not any(t.property == "rotation" for t in ev.keyframes):
                deg = round(4.0 * intensity * (-1.0 if ev.direction == "right" else 1.0), 2)
                out.spatial_filters.append(
                    f"rotate=a='if(between(t\\,{s:.3f}\\,{e:.3f})\\,{deg}*PI/180*sin(PI*(t-{s:.3f})/{max(0.2,e-s):.3f})\\,0)':ow=iw:oh=ih:c=black"
                )
        elif eid in ("cam_shake", "cam_handheld", "cam_directional_blur", "cam_radial_blur"):
            short = eid.removeprefix("cam_")
            if short == "shake":
                short = "camera_shake"
            out.spatial_filters.extend(
                build_visual_fx_chain(short, intensity=intensity, start=s, end=e, width=width, height=height)
            )
        elif eid == "cam_background_blur":
            out.mask_requests.append({"kind": "background_blur", "start": s, "end": e, "size": 0.72, "feather": intensity, "invert": False})
        elif eid.startswith("mask_"):
            out.mask_requests.append({
                "kind": eid,
                "start": s,
                "end": e,
                "size": 0.72,
                "feather": float(ev.params.get("feather", 0.25)),
                "invert": bool(ev.params.get("invert", False)),
            })
        elif eid.startswith("vfx_particles_"):
            p_kind = eid.removeprefix("vfx_particles_")
            if p_kind in PARTICLE_KINDS:
                try:
                    mov_path = generate_particle_overlay_mov(
                        p_kind, cache_dir=resolved_cache, width=min(540, width), height=min(960, height)  # type: ignore[arg-type]
                    )
                    out.overlays.append(
                        OverlaySpec(
                            path=mov_path,
                            is_looping_video=True,
                            x_expr="0",
                            y_expr="0",
                            start=s,
                            end=e,
                            scale_w=width,
                        )
                    )
                except Exception:
                    pass
        elif eid.startswith("vfx_"):
            short = eid.removeprefix("vfx_")
            out.spatial_filters.extend(
                build_visual_fx_chain(short, intensity=intensity, start=s, end=e, width=width, height=height)
            )
        elif eid == "gfx_progress_bar":
            out.progress_bar_filter = build_progress_bar_filter(
                dur,
                color=str(ev.params.get("color", "#C1FB79")),
                opacity=max(0.35, intensity),
            )
        elif eid.startswith("gfx_") or eid in ("soc_comic_impact", "soc_object_pointer"):
            g_kind = eid.removeprefix("gfx_").removeprefix("soc_")
            if g_kind == "object_pointer":
                g_kind = "arrow"
            gw, gh, x_ex, y_ex = _resolve_graphic_geometry(eid, width, height, ev.params)
            try:
                png = render_motion_graphic_png(
                    g_kind,
                    text=str(ev.params.get("text", "KEY POINT")),
                    color=str(ev.params.get("color", "#C1FB79")),
                    cache_dir=resolved_cache,
                    width=gw,
                    height=gh,
                )
                out.overlays.append(
                    OverlaySpec(
                        path=png,
                        is_looping_video=False,
                        x_expr=x_ex,
                        y_expr=y_ex,
                        start=s,
                        end=e,
                    )
                )
            except Exception:
                pass
        elif eid in ("speed_slow_mo", "speed_fast_mo"):
            rate = float(ev.params.get("rate", 0.65 if eid == "speed_slow_mo" else 1.45))
            if eid == "speed_slow_mo" and ev.params.get("optical_flow", True):
                out.optical_flow = True
            if not any(seg.e_start < e and seg.e_end > s for seg in rate_segs):
                rate_segs.append(RateSegment(e_start=s, e_end=e, rate=max(0.25, min(4.0, rate))))
        elif eid == "speed_ramp":
            peak = float(ev.params.get("rate", 1.65))
            ramp = build_speed_ramp_plan(s, e, peak_rate=peak)
            for seg in ramp.rate_segments:
                if not any(ex.e_start < seg.e_end and ex.e_end > seg.e_start for ex in rate_segs):
                    rate_segs.append(seg)
        elif eid in ("speed_freeze", "soc_dramatic_pause"):
            hold = max(0.25, min(2.0, float(e - s)))
            if not any(abs(f.at_e - s) < 0.3 for f in freezes):
                freezes.append(FreezeSpan(at_e=round(s, 3), hold_f=round(hold, 3)))
        elif eid in ("speed_reverse", "speed_boomerang", "speed_stutter", "speed_frame_blend"):
            out.special_time_effects.append((eid, s, e))
        elif eid.startswith("aud_"):
            out.audio_reactive_events.append(ev)
        elif eid.startswith("tx_"):
            tx_slug = eid.removeprefix("tx_")
            out.transition_filters.extend(
                build_single_clip_transition_filters(
                    tx_slug,
                    offset=s,
                    duration=max(0.15, min(1.5, e - s)),
                    intensity=intensity,
                    direction=ev.direction,
                    width=width,
                    height=height,
                    clip_duration=dur,
                )
            )

    if rate_segs or freezes:
        out.extra_warp = WarpPlan(rate_segments=rate_segs, freezes=freezes)

    # Entrance & exit transitions configured on ClipTimelinePlan
    if plan.transition_in and plan.transition_in != "cut":
        out.transition_filters.extend(
            build_single_clip_transition_filters(
                plan.transition_in,
                offset=0.0,
                duration=0.35,
                intensity=0.7,
                width=width,
                height=height,
                clip_duration=dur,
            )
        )
    if plan.transition_out and plan.transition_out != "cut" and dur >= 1.0:
        out.transition_filters.extend(
            build_single_clip_transition_filters(
                plan.transition_out,
                offset=max(0.0, dur - 0.35),
                duration=0.35,
                intensity=0.7,
                width=width,
                height=height,
                clip_duration=dur,
            )
        )

    return out
