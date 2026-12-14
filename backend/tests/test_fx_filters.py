"""Tests for the FX -> FFmpeg filter translation (Phase 3, offline/fast).

These cover the pure string builders in :mod:`viralcut.editing.fx_render`:
video effect fragments, the six transitions, grade looks, audio-bus wiring,
generated censor bleeps, SFX injection, caption look/animation selection and
Windows-safe path escaping. No FFmpeg process is started here.
"""

from __future__ import annotations

from pathlib import Path

from viralcut.editing.captions import (
    CAPTION_PRESETS,
    build_caption_track,
    escape_ffmpeg_filter_path,
)
from viralcut.editing.fx_render import (
    FX_RENDER_VERSION,
    TRANSITION_TYPES,
    animation_tags_for,
    build_audio_fx_filters,
    build_bleep_overlay_windows,
    build_caption_ass,
    build_ffmpeg_complex,
    build_transition_chain,
    build_video_fx_filters,
    caption_config_for,
    describe_scene,
    hook_window_f,
    remap_cues_to_kept,
    remap_track_to_f,
    scene_has_audio_fx,
    scene_has_video_fx,
    sfx_requests,
)
from viralcut.fx.audio_bus import LOUDNESS_TARGET
from viralcut.fx.contracts import (
    AccentCue,
    BleepCue,
    DesaturateCue,
    FxCaptionStyle,
    FxHookTitle,
    FxScene,
    GlitchCue,
    ShakeCue,
    TransitionCue,
    SfxCue,
    ZoomCue,
)
from viralcut.core.schemas import TranscriptWord

WIDTH = 1080
HEIGHT = 1920


def _scene(*cues: object, **kwargs: object) -> FxScene:
    """Build a 1080x1920 E-clock scene with the given cues."""
    return FxScene(
        scene_id="s1",
        width=WIDTH,
        height=HEIGHT,
        duration_e=float(kwargs.pop("duration_e", 6.0)),
        duration_f=float(kwargs.pop("duration_f", 6.0)),
        cues=list(cues),  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# Video effect fragments
# ---------------------------------------------------------------------------
def test_version_and_transition_table() -> None:
    assert FX_RENDER_VERSION == "1.0"
    assert TRANSITION_TYPES == ("cut", "fade", "zoom", "whip", "slide", "wipe")


def test_zoom_filter_is_time_gated_centre_crop() -> None:
    scene = _scene(ZoomCue(cue_id="z1", clock="E", start=0.5, end=1.5, intensity=0.5))
    filters = build_video_fx_filters(scene, WIDTH, HEIGHT)
    assert len(filters) == 1
    fragment = filters[0]
    # zoom = 1.05 + 0.12 * 0.5 == 1.11
    assert "crop=w='if(between(t\\,0.500\\,1.500),iw/1.110,iw)'" in fragment
    assert "h='if(between(t\\,0.500\\,1.500),ih/1.110,ih)'" in fragment
    assert "x='(iw-ow)/2'" in fragment
    assert f"scale={WIDTH}:{HEIGHT}" in fragment
    assert fragment.endswith("setsar=1")


def test_shake_filter_uses_sinusoidal_jitter() -> None:
    scene = _scene(ShakeCue(cue_id="sh", clock="E", start=0.5, end=1.0, intensity=0.5))
    fragment = build_video_fx_filters(scene, WIDTH, HEIGHT)[0]
    assert f"crop={WIDTH}:{HEIGHT}" in fragment
    assert "between(t\\,0.500\\,1.000)" in fragment
    assert "sin(50*t)" in fragment
    assert "sin(37*t)" in fragment


def test_flash_desaturate_glitch_accent_fragments() -> None:
    scene = _scene(
        AccentCue(cue_id="a1", clock="E", start=0.0, end=0.4),
        DesaturateCue(cue_id="d1", clock="E", start=1.0, end=2.0),
        GlitchCue(cue_id="g1", clock="E", start=2.0, end=2.2),
        ShakeCue(cue_id="s1", clock="E", start=3.0, end=3.2),
    )
    joined = "\n".join(build_video_fx_filters(scene, WIDTH, HEIGHT))
    assert "eq=saturation=" in joined
    assert "hue=s=0:enable='between(t\\,1.000\\,2.000)'" in joined
    assert "chromashift=cbh=" in joined
    assert "enable='between(t\\,2.000\\,2.200)'" in joined


def test_filters_are_ordered_by_start_then_id() -> None:
    scene = _scene(
        ZoomCue(cue_id="z-late", clock="E", start=0.9, end=1.4),
        AccentCue(cue_id="a-early", clock="E", start=0.2, end=0.4),
    )
    filters = build_video_fx_filters(scene, WIDTH, HEIGHT)
    assert filters[0].startswith("eq=saturation=")  # accent at 0.2
    assert filters[1].startswith("crop=w='if(between(t\\,0.900")


def test_grade_look_only_applies_to_grade_accents() -> None:
    plain = _scene(AccentCue(cue_id="a", clock="E", start=0.0, end=0.4))
    assert not any("vignette" in f for f in build_video_fx_filters(plain, WIDTH, HEIGHT))

    graded = _scene(
        AccentCue(
            cue_id="grade",
            clock="E",
            start=0.0,
            end=0.4,
            params={"purpose": "grade", "look": "vignette"},
        )
    )
    graph = build_ffmpeg_complex(graded, has_audio=True)
    assert "vignette=angle=PI/5" in graph.filter_complex


def test_scene_has_video_fx_detects_cues_and_hooks() -> None:
    assert scene_has_video_fx(_scene()) is False
    assert scene_has_video_fx(
        _scene(TransitionCue(cue_id="t", clock="E", start=0.5))
    ) is False
    assert scene_has_video_fx(
        _scene(ZoomCue(cue_id="z", clock="E", start=0.5, end=1.0))
    ) is True
    assert scene_has_video_fx(
        _scene(hook=FxHookTitle(text="HOOK", e_start=0.0, e_end=1.0))
    ) is True


# ---------------------------------------------------------------------------
# Transitions
# ---------------------------------------------------------------------------
def test_transition_cut_is_a_null_passthrough() -> None:
    assert build_transition_chain("cut", offset=1.0) == ["[vpre]null[vtrans]"]
    assert build_transition_chain("nonsense", offset=1.0) == ["[vpre]null[vtrans]"]


def test_all_six_transitions_render_distinct_chains() -> None:
    for name in TRANSITION_TYPES:
        chains = build_transition_chain(name, offset=0.5)
        assert len(chains) == 1
        assert chains[0].startswith("[vpre]")
        assert chains[0].endswith("[vtrans]")

    assert "fade=t=in:st=0.500:d=0.300:color=black" in build_transition_chain(
        "fade", offset=0.5
    )[0]
    assert "rotate=a=" in build_transition_chain("whip", offset=0.5)[0]
    assert "zoompan=z=" in build_transition_chain("zoom", offset=0.5)[0]
    assert "alpha=1" in build_transition_chain("wipe", offset=0.5)[0]
    assert "color=white" in build_transition_chain("slide", offset=0.5)[0]


def test_transition_chain_custom_labels() -> None:
    chains = build_transition_chain("fade", offset=1.0, in_label="src", out_label="dst")
    assert chains[0].startswith("[src]fade=")
    assert chains[0].endswith("[dst]")


def test_transition_cue_selects_first_type() -> None:
    scene = _scene(
        TransitionCue(cue_id="t1", clock="E", start=0.5, params={"type": "wipe"}),
        TransitionCue(cue_id="t2", clock="E", start=2.0, params={"type": "fade"}),
    )
    graph = build_ffmpeg_complex(scene, has_audio=True)
    assert graph.transition == "wipe"
    assert graph.transition_offset == 0.5
    assert "alpha=1" in graph.filter_complex


# ---------------------------------------------------------------------------
# Full graph assembly + escaping
# ---------------------------------------------------------------------------
def test_caption_path_is_windows_escaped(tmp_path: Path) -> None:
    caption = tmp_path / "captions dir" / "clip 01.ass"
    scene = _scene()
    graph = build_ffmpeg_complex(scene, has_audio=True, caption_path=caption)
    escaped = escape_ffmpeg_filter_path(caption)
    assert f"[vout]ass={escaped}[vfinal]" in graph.chains
    assert graph.video_label == "vfinal"
    assert escaped.startswith("'") and escaped.endswith("'")
    # A drive letter / separator colon must be escaped for the filter parser.
    assert "\\:" in escaped


def test_base_filter_precedes_spatial_fx(tmp_path: Path) -> None:
    scene = _scene(ZoomCue(cue_id="z", clock="E", start=0.5, end=1.0))
    graph = build_ffmpeg_complex(
        scene, has_audio=True, base_video_filter="scale=1080:1920,setsar=1"
    )
    first = graph.chains[0]
    assert first.startswith("[0:v]scale=1080:1920,setsar=1,")
    assert "crop=w='if(between" in first
    assert first.endswith("[vfx]")


def test_select_expression_trims_video_and_audio() -> None:
    scene = _scene()
    graph = build_ffmpeg_complex(
        scene, has_audio=True, select_expression="between(t,0.000,1.000)"
    )
    assert "[0:v]fps=30,setpts=PTS-STARTPTS[vtnorm]" in graph.chains
    assert "[vtnorm]trim=start_frame=0:end_frame=30,setpts=PTS-STARTPTS[vfx]" in graph.chains
    assert "[atnorm]atrim=start=0.000000:end=1.000000,asetpts=PTS-STARTPTS[atight]" in graph.chains
    assert not any("aselect=" in chain for chain in graph.chains)


def test_multi_range_tightener_pairs_video_and_audio_with_concat() -> None:
    scene = _scene()
    graph = build_ffmpeg_complex(
        scene,
        has_audio=True,
        framing_mode="shot_mixed",
        keep_ranges=[(0.0, 1.0), (2.0, 3.0)],
    )
    joined = graph.filter_complex
    assert "split=2" in joined
    assert "asplit=2" in joined
    assert "concat=n=2:v=1:a=1[vfx][atight]" in joined
    assert not any("aselect=" in chain for chain in graph.chains)


def test_audio_graph_normalises_to_short_form_target() -> None:
    scene = _scene()
    graph = build_ffmpeg_complex(scene, has_audio=True)
    assert graph.audio_label == "aout"
    assert graph.filter_complex.count("loudnorm=") == 1
    assert "loudnorm=I=-14:TP=-1:LRA=11" in graph.filter_complex
    assert LOUDNESS_TARGET == (-14.0, -1.0)


def test_no_audio_source_generates_silent_bus() -> None:
    graph = build_ffmpeg_complex(_scene(), has_audio=False)
    # A muted source still yields a valid, fully-named audio stream.
    assert graph.audio_label == "aout"
    assert "anullsrc=channel_layout=stereo" in graph.filter_complex
    assert "[asil]loudnorm=" in graph.filter_complex


def test_music_bed_is_ducked_when_present(tmp_path: Path) -> None:
    music = tmp_path / "bed.mp3"
    music.write_bytes(b"cc0 music stub")
    graph = build_ffmpeg_complex(_scene(), has_audio=True, music_path=music)
    assert graph.extra_inputs == ["-stream_loop", "-1", "-i", str(music)]
    assert "sidechaincompress=" in graph.filter_complex
    assert "amix=inputs=2" in graph.filter_complex


def test_missing_music_degrades_gracefully(tmp_path: Path) -> None:
    graph = build_ffmpeg_complex(
        _scene(), has_audio=True, music_path=tmp_path / "absent.mp3"
    )
    assert graph.extra_inputs == []
    assert "sidechaincompress=" not in graph.filter_complex


def test_sfx_cue_injects_sample_input(tmp_path: Path) -> None:
    sfx_dir = tmp_path / "sfx"
    sfx_dir.mkdir()
    (sfx_dir / "impact.wav").write_bytes(b"cc0 sfx stub")
    scene = _scene(
        SfxCue(cue_id="hit", clock="E", start=0.5, params={"sample": "impact"})
    )
    hits = sfx_requests(scene)
    assert [(hit.sample, hit.start_f) for hit in hits] == [("impact", 0.5)]

    graph = build_ffmpeg_complex(scene, has_audio=True, sfx_dir=sfx_dir)
    assert "-i" in graph.extra_inputs
    assert str(sfx_dir / "impact.wav") in graph.extra_inputs
    assert "adelay=" in graph.filter_complex


def test_sfx_without_asset_is_skipped(tmp_path: Path) -> None:
    scene = _scene(
        SfxCue(cue_id="hit", clock="E", start=0.5, params={"sample": "missing"})
    )
    graph = build_ffmpeg_complex(scene, has_audio=True, sfx_dir=tmp_path)
    assert graph.extra_inputs == []


def test_bleep_cue_generates_sine_tone_and_audio_filter() -> None:
    scene = _scene(BleepCue(cue_id="b", clock="E", start=0.4, end=0.6))
    graph = build_ffmpeg_complex(scene, has_audio=True)
    assert "sine=frequency=1000" in graph.filter_complex
    assert "[gen0]adelay=" in graph.filter_complex

    filters = build_audio_fx_filters(scene, duration_f=6.0)
    assert any("volume=0:enable='between(t\\,0.400\\,0.600)'" in f for f in filters)
    assert filters[-1].startswith("loudnorm=")


def test_bleep_overlay_windows_follow_the_f_clock() -> None:
    scene = _scene(BleepCue(cue_id="b", clock="E", start=0.4, end=0.9))
    windows = build_bleep_overlay_windows(scene)
    assert windows == [(0.4, 0.9)]
    assert scene_has_audio_fx(scene) is True


# ---------------------------------------------------------------------------
# Caption look / animation / hook
# ---------------------------------------------------------------------------
def test_caption_config_defaults_without_style() -> None:
    assert caption_config_for(None) == CAPTION_PRESETS["default"]


def test_caption_config_honours_punchy_look() -> None:
    config = caption_config_for(FxCaptionStyle(template="fx-punchy", intensity=0.7))
    assert config.font_size == 54
    assert config.outline == 4
    assert config.karaoke is True
    assert config.uppercase is True


def test_animation_tags_for_pop_and_fade() -> None:
    pop = animation_tags_for(FxCaptionStyle(template="fx-punchy", animation="pop", intensity=1.0))
    assert pop.startswith("{\\fscx90\\fscy90")
    fade = animation_tags_for(FxCaptionStyle(template="fx-cinematic", animation="fade"))
    assert fade == "{\\fad(120,120)}"
    assert animation_tags_for(FxCaptionStyle(template="fx-clean", animation="none")) == ""


def test_build_caption_ass_applies_animation_and_hook(tmp_path: Path) -> None:
    track = build_caption_track(
        [TranscriptWord(text="hello", start=0.0, end=0.5)], 0.0, 1.0
    )
    scene = _scene(
        duration_e=2.0,
        duration_f=2.0,
        caption=FxCaptionStyle(template="fx-punchy", animation="pop", intensity=1.0),
        hook=FxHookTitle(text="WATCH THIS", style="slam", e_start=0.0, e_end=1.0),
    )
    ass = build_caption_ass(scene, track)
    assert "[V4+ Styles]" in ass
    assert "Style: HookTitle" in ass
    assert "WATCH THIS" in ass
    assert "\\fscx90" in ass
    assert hook_window_f(scene) == (0.0, 1.0)


def test_remap_track_to_f_is_identity_without_warp() -> None:
    track = build_caption_track(
        [TranscriptWord(text="hi", start=0.2, end=0.8)], 0.0, 1.0
    )
    mapped = remap_track_to_f(track, None)
    assert mapped.lines[0].start == track.lines[0].start
    assert mapped.lines[0].end == track.lines[0].end


# ---------------------------------------------------------------------------
# Tightener cue remap + summary
# ---------------------------------------------------------------------------
def test_remap_cues_to_kept_shifts_and_drops() -> None:
    scene = _scene(
        ZoomCue(cue_id="kept", clock="E", start=1.0, end=2.0),
        ZoomCue(cue_id="cut", clock="E", start=3.0, end=3.5),
    )
    # Keep 0..2.5 then 4..6: the first cue survives shifted by 0; the second
    # (inside 2.5..4) is removed entirely.
    remapped = remap_cues_to_kept(
        scene.cues, [(0.0, 2.5), (4.0, 6.0)]
    )
    ids = [cue.cue_id for cue in remapped]
    assert ids == ["kept"]
    assert remapped[0].start == 1.0


def test_remap_cues_to_kept_clips_and_compresses() -> None:
    scene = _scene(ZoomCue(cue_id="z", clock="E", start=1.0, end=2.0))
    # 0..1.5 kept then 2.0..2.5 kept => cue 1.0-2.0 becomes 1.0-1.5 clipped.
    remapped = remap_cues_to_kept(scene.cues, [(0.0, 1.5), (2.0, 3.0)])
    assert len(remapped) == 1
    assert remapped[0].start == 1.0
    assert remapped[0].end == 1.5


def test_describe_scene_summary() -> None:
    scene = _scene(
        ZoomCue(cue_id="z", clock="E", start=0.5, end=1.0),
        SfxCue(cue_id="s", clock="E", start=1.5, params={"sample": "whoosh"}),
    )
    summary = describe_scene(scene)
    assert summary["scene_id"] == "s1"
    assert summary["style"] == "clean"
    assert summary["cue_kinds"] == ["sfx", "zoom"]
    assert summary["video_filters"] == 1
    assert summary["sfx"] == 1
    assert summary["has_hook"] is False
    assert summary["has_warp"] is False


def test_fx_aud_01_02_03_04_regressions(tmp_path: Path, monkeypatch: object) -> None:
    """FX-AUD-01..04: music asplit, tmix 5-weight, xfade hard-cut + audio mismatch, lazy cv2."""
    import importlib
    import sys
    import pytest

    from viralcut.core.ffmpeg import run_ffmpeg
    from viralcut.fx.audio_bus import build_music_chain
    from viralcut.fx.transitions import build_xfade_concat_chains
    from viralcut.fx.visual_fx import build_visual_fx_chain

    # FX-AUD-01: duck=True splits main_label before sidechaincompress + amix
    mchains = build_music_chain(music_label="1:a", main_label="asafe", out_label="aout", duration_f=1.0, duck=True)
    joined_m = ";".join(mchains)
    assert "[asafe]asplit=2[asafe_mk][asafe_mix]" in joined_m
    assert "[mbed][asafe_mk]sidechaincompress=" in joined_m
    assert "[asafe_mix][mduck]amix=" in joined_m

    # FX-AUD-02: high intensity motion_blur matches 5 frames with 5 weights
    blur_hi = build_visual_fx_chain("motion_blur", intensity=0.9)
    assert blur_hi == ["tmix=frames=5:weights='1 2 3 2 1'"]

    # FX-AUD-03: preserve hard cut in mixed transitions & reject mismatched audio_labels
    xf_chains, xv, xa, tot = build_xfade_concat_chains(
        ["v0", "v1", "v2"],
        [2.0, 2.0, 2.0],
        transitions=["cut", "cross_dissolve"],
        audio_labels=["a0", "a1", "a2"],
    )
    assert any("concat=n=2:v=1:a=1" in c for c in xf_chains)
    assert any("xfade=transition=dissolve" in c for c in xf_chains)
    with pytest.raises(ValueError, match="audio_labels"):
        build_xfade_concat_chains(["v0", "v1"], [1.0, 1.0], audio_labels=["a0"])

    # FX-AUD-04: fx.overlays and fx.timeline_compiler import cleanly without cv2
    monkeypatch.setitem(sys.modules, "cv2", None)
    sys.modules.pop("viralcut.fx.overlays", None)
    sys.modules.pop("viralcut.fx.timeline_compiler", None)
    tl_mod = importlib.import_module("viralcut.fx.timeline_compiler")
    assert hasattr(tl_mod, "compile_timeline_plan")

    # Execute music duck + high-intensity motion_blur graph through real FFmpeg when available
    try:
        out = tmp_path / "fx_aud.mp4"
        run_ffmpeg([
            "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=15:duration=0.6",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.6",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=0.6",
            "-filter_complex",
            f"[0:v]{blur_hi[0]}[vout];[1:a]anull[asafe];" + ";".join(
                build_music_chain(music_label="2:a", main_label="asafe", out_label="aout", duration_f=0.6, duck=True)
            ),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            str(out),
        ])
        assert out.is_file() and out.stat().st_size > 0
    except Exception as exc:
        if "not found" in str(exc).lower() or "unavailable" in str(exc).lower():
            pytest.skip("ffmpeg unavailable")
        raise


def test_color_grade_stability_no_double_stack_and_eval_frame() -> None:
    """Whole-clip color grades never double-stack or split around tightener trims, and animated eq evaluates per frame."""
    from viralcut.fx.ai_director import ClipTimelinePlan, TimelineEffectEvent
    from viralcut.fx.audio_analysis import build_audio_reactive_filter_chains
    from viralcut.fx.color_grading import (
        COLOR_LOOKS,
        build_color_grade_filters,
        resolve_color_look_name,
    )
    from viralcut.fx.timeline_compiler import compile_timeline_plan
    from viralcut.fx.transitions import build_single_clip_transition_filters
    from viralcut.fx.visual_fx import build_visual_fx_chain

    assert resolve_color_look_name("bw") == "noir_bw"
    assert resolve_color_look_name("noir") == "noir"
    assert "noir_bw" in COLOR_LOOKS

    cinematic = build_color_grade_filters(look="cinematic", intensity=0.5)
    assert len(cinematic) >= 3
    assert cinematic[0] == "format=yuv420p"
    assert cinematic[-1] == "format=yuv420p"

    suppressed = compile_timeline_plan(
        ClipTimelinePlan(clip_id="c1", color_look="vibrant"),
        clip_duration=10.0,
        suppress_base_color_look=True,
    )
    assert suppressed.color_filters == []

    sub_span = compile_timeline_plan(
        ClipTimelinePlan(
            clip_id="c1",
            events=[
                TimelineEffectEvent(
                    id="e1",
                    effect_id="color_teal_orange",
                    category="color_grade",
                    start=2.0,
                    end=5.0,
                    intensity=0.6,
                )
            ],
        ),
        clip_duration=10.0,
    )
    assert any(r":enable='between(t\,2.000\,5.000)'" in f for f in sub_span.color_filters)

    whole_span = compile_timeline_plan(
        ClipTimelinePlan(
            clip_id="c1",
            events=[
                TimelineEffectEvent(
                    id="e1",
                    effect_id="color_teal_orange",
                    category="color_grade",
                    start=0.0,
                    end=10.0,
                    intensity=0.6,
                )
            ],
        ),
        clip_duration=10.0,
    )
    assert whole_span.color_filters
    assert not any(":enable=" in f for f in whole_span.color_filters)

    graph = build_ffmpeg_complex(
        _scene(duration_e=4.5, duration_f=4.5),
        has_audio=True,
        post_video_filters=["format=yuv420p,hue=s=0,format=yuv420p"],
        timeline_plan=ClipTimelinePlan(clip_id="c1", color_look="vibrant"),
        keep_ranges=[(0.0, 2.0), (2.5, 4.0)],
    )
    fc = graph.filter_complex
    assert fc.count("hue=s=0") == 1
    assert "concat=" in fc
    assert fc.index("concat=") < fc.index("hue=s=0")
    assert "saturation=1.28" not in fc

    flash = build_visual_fx_chain("screen_flash", start=0.5, end=1.0)
    assert flash and ":eval=frame" in flash[0]

    beat = build_audio_reactive_filter_chains(
        "aud_beat_flash", beats=[1.0], in_video="v", in_audio=None, out_video="o"
    )
    assert beat and ":eval=frame" in beat[0]

    dip = build_single_clip_transition_filters("dip_black", offset=0.5, duration=0.4)
    assert dip and ":eval=frame" in dip[0]
