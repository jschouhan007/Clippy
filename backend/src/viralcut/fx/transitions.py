"""FFmpeg transition builder supporting both multi-segment xfade and clip transitions."""

from __future__ import annotations

from typing import Sequence

__all__ = [
    "ALL_TRANSITION_IDS",
    "XFADE_TRANSITION_MAP",
    "build_single_clip_transition_filters",
    "build_xfade_concat_chains",
    "resolve_xfade_name",
]

#: Maps ClipCat transition ids to FFmpeg ``xfade=transition=...`` names.
XFADE_TRANSITION_MAP: dict[str, str | None] = {
    "cut": None,
    "fade": "fade",
    "fade_fast": "fadefast",
    "fade_slow": "fadeslow",
    "fade_grays": "fadegrays",
    "cross_dissolve": "dissolve",
    "film_dissolve": "fade",
    "morph_cross": "fade",
    "dip_black": "fadeblack",
    "dip_white": "fadewhite",
    "blur_dissolve": "hblur",
    "slide_left": "slideleft",
    "slide_right": "slideright",
    "slide_up": "slideup",
    "slide_down": "slidedown",
    "push_left": "smoothleft",
    "push_right": "smoothright",
    "push_up": "smoothup",
    "push_down": "smoothdown",
    "cover_reveal": "coverleft",
    "cover_right": "coverright",
    "cover_up": "coverup",
    "cover_down": "coverdown",
    "reveal_left": "revealleft",
    "reveal_right": "revealright",
    "reveal_up": "revealup",
    "reveal_down": "revealdown",
    "wipe_left": "wipeleft",
    "wipe_right": "wiperight",
    "wipe_up": "wipeup",
    "wipe_down": "wipedown",
    "wipe_tl": "wipetl",
    "wipe_tr": "wipetr",
    "wipe_bl": "wipebl",
    "wipe_br": "wipebr",
    "split_screen": "horzopen",
    "split_close": "horzclose",
    "curtain": "horzopen",
    "curtain_v": "vertopen",
    "squeeze_h": "squeezeh",
    "squeeze_v": "squeezev",
    "wind_left": "hlwind",
    "wind_right": "hrwind",
    "wind_up": "vuwind",
    "wind_down": "vdwind",
    "zoom_in": "zoomin",
    "zoom_out": "circleclose",
    "zoom_blur": "zoomin",
    "zoom_punch": "zoomin",
    "zoom_through": "zoomin",
    "spin": "radial",
    "flip_h": "horzopen",
    "flip_v": "vertopen",
    "whip_pan": "slideleft",
    "whip_zoom": "zoomin",
    "motion_blur_tx": "smoothleft",
    "glitch_tx": "pixelize",
    "rgb_split_tx": "hlslice",
    "flash_tx": "fadewhite",
    "light_leak": "fadewhite",
    "film_burn": "fadeblack",
    "ripple_tx": "radial",
    "wave_tx": "diagtr",
    "mask_wipe": "diagtl",
    "diag_tr": "diagtr",
    "diag_bl": "diagbl",
    "diag_br": "diagbr",
    "circle_wipe": "circleopen",
    "circle_close": "circleclose",
    "circle_crop": "circlecrop",
    "geometric_wipe": "rectcrop",
    "distance": "distance",
    "shatter_tx": "vuslice",
    "sword_slash": "diagtl",
    "blinds": "hlslice",
    "blinds_v": "vdslice",
    "page_turn": "coverleft",
    "ink_wipe": "dissolve",
    "luma_wipe": "radial",
    "pixel_tx": "pixelize",
    "pixel_dissolve": "pixelize",
    "shake_cut": "hblur",
    "liquid_tx": "smoothright",
    "morph_tx": "dissolve",
    # Spec ID aliases (Manhwa Reel Creator Effects Library Spec Section 3)
    "tr_whip": "slideleft",
    "tr_zoom_punch": "zoomin",
    "tr_glitch": "pixelize",
    "tr_flash": "fadewhite",
    "tr_flash_black": "fadeblack",
    "tr_shake_cut": "hblur",
    "tr_spin": "radial",
    "tr_shatter": "vuslice",
    "tr_pixel_dissolve": "pixelize",
    "tr_ink_wipe": "dissolve",
    "tr_page_turn": "coverleft",
    "tr_slice_diag": "diagtl",
    "tr_sword_slash": "diagtr",
    "tr_zoom_through": "zoomin",
    "tr_blinds": "hlslice",
    "tr_film_burn": "fadeblack",
    "tr_luma_wipe": "radial",
    "tr_rgb_split": "hlslice",
    "tr_morph_cross": "hblur",
    "tr_curtain": "horzopen",
    # Legacy short slugs from earlier FX versions
    "whip": "slideleft",
    "zoom": "zoomin",
    "slide": "slideleft",
    "wipe": "wipeleft",
}

ALL_TRANSITION_IDS: tuple[str, ...] = tuple(XFADE_TRANSITION_MAP.keys())


def resolve_xfade_name(transition: str | None) -> str | None:
    """Return FFmpeg ``xfade`` transition name, or ``None`` for a hard cut."""
    key = (transition or "cut").strip().lower()
    return XFADE_TRANSITION_MAP.get(key)


def build_single_clip_transition_filters(
    transition: str,
    *,
    offset: float,
    duration: float = 0.35,
    intensity: float = 0.7,
    direction: str = "left",
    width: int = 1080,
    height: int = 1920,
    clip_duration: float = 10.0,
) -> list[str]:
    """Return single-stream FFmpeg filter fragments for entrance/exit/accent transitions."""
    name = (transition or "cut").strip().lower()
    if name == "cut" or duration <= 0.0:
        return []

    st = max(0.0, float(offset))
    d = max(0.12, min(2.0, float(duration)))
    en = round(st + d, 4)
    strength = max(0.1, min(1.0, float(intensity)))
    mid = st + 0.5 * d

    if name in ("fade", "cross_dissolve", "film_dissolve"):
        kind = "out" if st >= max(0.5, clip_duration - d - 0.15) else "in"
        return [f"fade=t={kind}:st={st:.3f}:d={d:.3f}:color=black"]

    if name == "dip_black":
        half = max(0.06, d * 0.5)
        return [
            f"eq=brightness='if(between(t\\,{st:.3f}\\,{en:.3f})\\,-{0.95*strength:.3f}*(1-abs(t-{mid:.3f})/{half:.3f})\\,0)':eval=frame"
        ]

    if name in ("dip_white", "flash_tx"):
        half = max(0.05, d * 0.5)
        peak = (0.9 if name == "dip_white" else 0.7) * strength
        return [
            f"eq=brightness='if(between(t\\,{st:.3f}\\,{en:.3f})\\,{peak:.3f}*(1-abs(t-{mid:.3f})/{half:.3f})\\,0)':eval=frame"
        ]

    if name == "blur_dissolve" or name == "motion_blur_tx":
        sigma = round(4.0 + 18.0 * strength, 2)
        return [
            f"gblur=sigma={sigma}:enable='between(t\\,{st:.3f}\\,{en:.3f})'"
        ]

    if name in ("zoom_in", "zoom_punch", "zoom_blur", "zoom_through", "whip_zoom", "zoom"):
        bump = (0.14 if name == "zoom_in" else 0.28) * strength
        half = max(0.05, d * 0.5)
        z = f"(1+{bump:.3f}*(1-abs(t-{mid:.3f})/{half:.3f}))"
        return [
            f"crop=w='if(between(t\\,{st:.3f}\\,{en:.3f})\\,trunc(iw/{z}/2)*2\\,iw)':"
            f"h='if(between(t\\,{st:.3f}\\,{en:.3f})\\,trunc(ih/{z}/2)*2\\,ih)':"
            "x='(iw-ow)/2':y='(ih-oh)/2',"
            f"scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
        ]

    if name == "zoom_out":
        bump = 0.22 * strength
        z = f"(1+{bump:.3f}*max(0\\,1-(t-{st:.3f})/{d:.3f}))"
        return [
            f"crop=w='if(between(t\\,{st:.3f}\\,{en:.3f})\\,trunc(iw/{z}/2)*2\\,iw)':"
            f"h='if(between(t\\,{st:.3f}\\,{en:.3f})\\,trunc(ih/{z}/2)*2\\,ih)':"
            "x='(iw-ow)/2':y='(ih-oh)/2',"
            f"scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
        ]

    if name in ("spin", "whip", "whip_pan"):
        dir_sign = -1.0 if direction == "right" else 1.0
        if name == "spin":
            angle = f"if(between(t\\,{st:.3f}\\,{en:.3f})\\,{dir_sign}*2*PI*(t-{st:.3f})/{d:.3f}\\,0)"
            return [f"rotate=a='{angle}':ow=iw:oh=ih:c=black"]
        # Whip pan: rapid horizontal crop pan + subtle tilt
        shift = max(16, int(width * 0.08 * strength))
        return [
            f"crop=w=iw-{shift*2}:h=ih:x='{shift}+{dir_sign}*{shift}*if(between(t\\,{st:.3f}\\,{en:.3f})\\,sin(PI*(t-{st:.3f})/{d:.3f})\\,0)':y=0,"
            f"scale={width}:{height}:flags=lanczos+accurate_rnd+full_chroma_int"
        ]

    if name in ("flip_h", "flip_v"):
        scale_expr = f"max(0.08\\,abs(cos(PI*(t-{st:.3f})/{d:.3f})))"
        if name == "flip_h":
            return [
                f"scale=w='if(between(t\\,{st:.3f}\\,{en:.3f})\\,max(2\\,trunc(iw*{scale_expr}/2)*2)\\,iw)':h={height}:eval=frame,"
                f"pad={width}:{height}:(ow-iw)/2:0:color=black"
            ]
        return [
            f"scale=w={width}:h='if(between(t\\,{st:.3f}\\,{en:.3f})\\,max(2\\,trunc(ih*{scale_expr}/2)*2)\\,ih)':eval=frame,"
            f"pad={width}:{height}:0:(oh-ih)/2:color=black"
        ]

    if name in ("glitch_tx", "rgb_split_tx"):
        px = max(4, int(round(18 * strength)))
        return [
            f"rgbashift=rh={px}:bh=-{px}:enable='between(t\\,{st:.3f}\\,{en:.3f})'",
            f"chromashift=cbh={px//2}:crh=-{px//2}:enable='between(t\\,{st:.3f}\\,{en:.3f})'",
        ]

    if name in ("light_leak", "film_burn"):
        half = max(0.05, d * 0.5)
        warmth = 0.28 * strength
        return [
            f"eq=brightness='if(between(t\\,{st:.3f}\\,{en:.3f})\\,{0.42*strength:.3f}*(1-abs(t-{mid:.3f})/{half:.3f})\\,0)':eval=frame,"
            f"colorbalance=rs={warmth:.3f}:bs=-{warmth*0.8:.3f}:enable='between(t\\,{st:.3f}\\,{en:.3f})'"
        ]

    if name in ("pixel_tx", "shatter_tx"):
        blk = max(8, int(round(28 * strength)))
        return [f"pixelize=w={blk}:h={blk}:enable='between(t\\,{st:.3f}\\,{en:.3f})'"]

    if name in ("slide_left", "slide_right", "slide_up", "slide_down", "push_left", "push_right", "cover_reveal", "slide"):
        # Clean directional reveal/push crop & pad envelope
        p = f"clip((t-{st:.3f})/{d:.3f}\\,0\\,1)"
        if name in ("slide_up",):
            return [
                f"crop=w=iw:h='if(between(t\\,{st:.3f}\\,{en:.3f})\\,max(2\\,trunc(ih*{p}/2)*2)\\,ih)':x=0:y=0,"
                f"pad={width}:{height}:0:{height}-ih:color=black"
            ]
        return [
            f"crop=w='if(between(t\\,{st:.3f}\\,{en:.3f})\\,max(2\\,trunc(iw*{p}/2)*2)\\,iw)':h=ih:x=0:y=0,"
            f"pad={width}:{height}:({width}-iw)/2:0:color=black"
        ]

    if name in ("circle_wipe", "mask_wipe", "geometric_wipe", "wipe", "split_screen", "ripple_tx", "wave_tx", "liquid_tx"):
        p = f"clip((t-{st:.3f})/{d:.3f}\\,0\\,1)"
        return [
            f"crop=w='if(between(t\\,{st:.3f}\\,{en:.3f})\\,max(2\\,trunc(iw*{p}/2)*2)\\,iw)':"
            f"h='if(between(t\\,{st:.3f}\\,{en:.3f})\\,max(2\\,trunc(ih*{p}/2)*2)\\,ih)':"
            "x='(iw-ow)/2':y='(ih-oh)/2',"
            f"pad={width}:{height}:({width}-iw)/2:({height}-ih)/2:color=black"
        ]

    # Fallback clean black fade
    return [f"fade=t=in:st={st:.3f}:d={d:.3f}:color=black"]


def build_xfade_concat_chains(
    video_labels: Sequence[str],
    durations: Sequence[float],
    transitions: Sequence[str] | None = None,
    *,
    audio_labels: Sequence[str] | None = None,
    transition_duration: float = 0.30,
    v_out: str = "vxout",
    a_out: str = "axout",
) -> tuple[list[str], str, str | None, float]:
    """Concatenate segment streams using real FFmpeg ``xfade`` + ``acrossfade`` across boundaries.

    Returns ``(chains, final_video_label, final_audio_label, total_output_duration)``.
    Safely clamps overlap duration so short segments never fail FFmpeg offset checks.
    """
    n = len(video_labels)
    if n == 0:
        raise ValueError("build_xfade_concat_chains requires at least 1 segment")
    if len(durations) != n:
        raise ValueError(
            f"build_xfade_concat_chains duration count ({len(durations)}) != video_labels count ({n})"
        )
    if audio_labels is not None and len(audio_labels) != n:
        raise ValueError(
            f"build_xfade_concat_chains audio_labels count ({len(audio_labels)}) != video_labels count ({n})"
        )
    if n == 1:
        a_lbl = audio_labels[0] if audio_labels else None
        return [], video_labels[0], a_lbl, float(durations[0])

    # Determine whether any boundary uses a genuine xfade (otherwise standard fast concat)
    tx_list = list(transitions or ())
    while len(tx_list) < n - 1:
        tx_list.append("cut")

    has_any_xfade = any(resolve_xfade_name(t) is not None for t in tx_list[: n - 1])
    if not has_any_xfade:
        chains: list[str] = []
        if audio_labels:
            paired = "".join(f"[{v}][{a}]" for v, a in zip(video_labels, audio_labels, strict=True))
            chains.append(f"{paired}concat=n={n}:v=1:a=1[{v_out}][{a_out}]")
            return chains, v_out, a_out, float(sum(durations))
        joined = "".join(f"[{v}]" for v in video_labels)
        chains.append(f"{joined}concat=n={n}:v=1:a=0[{v_out}]")
        return chains, v_out, None, float(sum(durations))

    chains = []
    cur_v = video_labels[0]
    cur_a = audio_labels[0] if audio_labels else None
    acc_dur = float(durations[0])

    for i in range(n - 1):
        next_v = video_labels[i + 1]
        next_dur = float(durations[i + 1])
        tx_name = resolve_xfade_name(tx_list[i])
        out_v = v_out if i == n - 2 else f"xfv_{i}"
        out_a = a_out if i == n - 2 else f"xfa_{i}"

        if tx_name is None:
            # Preserve intentional hard cut cleanly without injecting a synthetic dissolve
            if cur_a is not None and audio_labels is not None:
                next_a = audio_labels[i + 1]
                chains.append(
                    f"[{cur_v}][{cur_a}][{next_v}][{next_a}]concat=n=2:v=1:a=1[{out_v}][{out_a}]"
                )
                cur_a = out_a
            else:
                chains.append(f"[{cur_v}][{next_v}]concat=n=2:v=1:a=0[{out_v}]")
            cur_v = out_v
            acc_dur = acc_dur + next_dur
            continue

        # Safe overlap: never exceed 40% of either adjacent clip
        d = max(0.08, min(float(transition_duration), acc_dur * 0.4, next_dur * 0.4))
        offset = max(0.0, acc_dur - d)
        chains.append(
            f"[{cur_v}][{next_v}]xfade=transition={tx_name}:duration={d:.4f}:offset={offset:.4f}[{out_v}]"
        )
        cur_v = out_v

        if cur_a is not None and audio_labels is not None:
            next_a = audio_labels[i + 1]
            chains.append(
                f"[{cur_a}][{next_a}]acrossfade=d={d:.4f}:c1=tri:c2=tri[{out_a}]"
            )
            cur_a = out_a

        acc_dur = acc_dur + next_dur - d

    return chains, cur_v, cur_a, round(max(0.05, acc_dur), 6)
