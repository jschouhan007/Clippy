"""Searchable, typed, versioned Effects Library Registry for ClipCat AI.

Every entry in :data:`EFFECT_REGISTRY` represents a genuinely implemented
transition, caption animation, camera/motion filter, speed/time warp, visual
effect, color grade, motion graphic, mask, social emphasis, or audio-reactive
behavior with explicit AI applicability & conflict guardrails.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

EffectCategory = Literal[
    "transitions",
    "text_captions",
    "camera_motion",
    "speed_time",
    "visual_fx",
    "color_grade",
    "motion_graphics",
    "masks",
    "social_engagement",
    "audio_reactive",
]

PreviewMode = Literal["css_canvas", "server_clip_preview", "ass_overlay"]
RenderBackend = Literal[
    "transitions",
    "captions",
    "motion",
    "warp",
    "visual_fx",
    "color_grade",
    "overlays",
    "masks",
    "audio_reactive",
]


class EffectParamSpec(BaseModel):
    """Schema & UI metadata for one effect parameter."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str
    type: Literal["float", "int", "bool", "string", "color", "select"] = "float"
    default: Any
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: list[str] = Field(default_factory=list)
    description: str = ""


class AiRuleSpec(BaseModel):
    """Constraints governing autonomous AI selection for an effect."""

    model_config = ConfigDict(extra="forbid")

    allow_auto: bool = True
    requires_confirmation: bool = False
    suitable_profiles: list[str] = Field(default_factory=list)
    incompatible_profiles: list[str] = Field(default_factory=list)
    trigger_events: list[str] = Field(default_factory=list)
    conflicts_with: list[str] = Field(default_factory=list)
    min_intensity: float = 0.2
    max_intensity: float = 0.85
    max_per_clip: int = 2
    cost_tier: Literal["low", "medium", "high"] = "low"


class EffectDefinition(BaseModel):
    """Complete metadata & parameter definition for a ClipCat AI effect."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    category: EffectCategory
    description: str
    version: str = "1.0.0"
    min_duration: float = 0.15
    max_duration: float = 60.0
    default_duration: float = 1.5
    preview_mode: PreviewMode = "server_clip_preview"
    render_backend: RenderBackend
    supports_keyframes: bool = True
    supports_direction: bool = False
    parameters: list[EffectParamSpec] = Field(default_factory=list)
    ai_rules: AiRuleSpec = Field(default_factory=AiRuleSpec)
    tags: list[str] = Field(default_factory=list)


def _std_params(
    *,
    intensity_default: float = 0.65,
    direction: bool = False,
    color: bool = False,
    text: bool = False,
    speed: bool = False,
) -> list[EffectParamSpec]:
    params = [
        EffectParamSpec(
            name="intensity",
            label="Intensity",
            type="float",
            default=intensity_default,
            min=0.05,
            max=1.0,
            step=0.05,
            description="Effect strength multiplier",
        )
    ]
    if direction:
        params.append(
            EffectParamSpec(
                name="direction",
                label="Direction",
                type="select",
                default="left",
                options=["left", "right", "up", "down"],
                description="Movement or wipe direction",
            )
        )
    if color:
        params.append(
            EffectParamSpec(
                name="color",
                label="Accent Color",
                type="color",
                default="#C1FB79",
                description="Primary highlight color",
            )
        )
    if text:
        params.append(
            EffectParamSpec(
                name="text",
                label="Display Text",
                type="string",
                default="KEY POINT",
                description="Text shown inside graphic overlay",
            )
        )
    if speed:
        params.append(
            EffectParamSpec(
                name="rate",
                label="Speed Factor",
                type="float",
                default=1.35,
                min=0.25,
                max=4.0,
                step=0.05,
                description="Playback speed multiplier (<1 slower, >1 faster)",
            )
        )
    return params


def _build_registry() -> dict[str, EffectDefinition]:
    defs: list[EffectDefinition] = []

    def add(item: EffectDefinition) -> None:
        defs.append(item)

    # --- A. Video Transitions ---
    tx_specs = [
        ("tx_cut", "Hard Cut", "Clean instant cut with zero visual disruption.", 0.05, 0.2, 0.05, False, True, False, []),
        ("tx_fade", "Fade In / Out", "Smooth fade from or to black across boundaries.", 0.2, 1.5, 0.35, False, True, False, []),
        ("tx_cross_dissolve", "Cross Dissolve", "Smooth opacity blend across adjacent cut segments.", 0.2, 1.5, 0.35, False, True, False, []),
        ("tx_film_dissolve", "Film Dissolve", "Warm organic filmic transition across cuts.", 0.25, 1.5, 0.4, False, True, False, []),
        ("tx_dip_black", "Dip to Black", "Dramatic dip to black between statements.", 0.2, 1.2, 0.35, False, True, False, ["emotional_pause", "chapter_shift"]),
        ("tx_dip_white", "Dip to White", "Clean bright flash dip between high-energy thoughts.", 0.15, 0.8, 0.28, False, True, False, ["topic_shift"]),
        ("tx_blur_dissolve", "Blur Dissolve", "Gaussian defocus sweep bridging two shots cleanly.", 0.2, 1.0, 0.35, False, True, False, ["scene_cut"]),
        ("tx_slide_left", "Slide Left", "Directional slide-left transition.", 0.15, 0.9, 0.3, True, True, False, ["list_item"]),
        ("tx_slide_right", "Slide Right", "Directional slide-right transition.", 0.15, 0.9, 0.3, True, True, False, ["list_item"]),
        ("tx_slide_up", "Slide Up", "Vertical upward push reveal.", 0.15, 0.9, 0.3, True, True, False, ["list_item"]),
        ("tx_slide_down", "Slide Down", "Vertical downward cover slide.", 0.15, 0.9, 0.3, True, False, False, []),
        ("tx_push_left", "Smooth Push", "Smooth eased lateral push across cut.", 0.2, 1.0, 0.32, True, True, False, ["scene_cut"]),
        ("tx_cover_reveal", "Cover Reveal", "Incoming segment covers outgoing frame cleanly.", 0.2, 1.0, 0.32, True, False, False, []),
        ("tx_split_screen", "Split Reveal", "Horizontal center-out split wipe.", 0.2, 1.0, 0.35, False, False, True, []),
        ("tx_zoom_in", "Zoom In", "Forward focal zoom-in transition.", 0.2, 0.9, 0.3, False, True, False, ["reveal", "hook"]),
        ("tx_zoom_out", "Zoom Out", "Pull-back zoom release transition.", 0.2, 0.9, 0.3, False, True, False, ["context_switch"]),
        ("tx_zoom_punch", "Zoom Punch", "Snappy punch-in pulse on emphasis.", 0.15, 0.7, 0.25, False, True, False, ["beat_drop", "surprise"]),
        ("tx_whip_pan", "Whip Pan", "Rapid directional lateral whip sweep.", 0.15, 0.6, 0.24, True, True, False, ["fast_cut"]),
        ("tx_whip_zoom", "Whip Zoom", "Fast zoom surge into punchline or action.", 0.15, 0.6, 0.24, False, True, False, ["beat_drop"]),
        ("tx_spin", "Spin Rotation", "360-degree spin cut between high-energy segments.", 0.2, 0.7, 0.3, True, False, True, ["gaming", "music_clip"]),
        ("tx_flip_h", "Flip Horizontal", "3D horizontal card-flip transition.", 0.2, 0.8, 0.35, False, False, True, []),
        ("tx_flip_v", "Flip Vertical", "3D vertical card-flip transition.", 0.2, 0.8, 0.35, False, False, True, []),
        ("tx_glitch_tx", "Glitch Transition", "RGB & chroma tear cut for gaming/hype edits.", 0.15, 0.7, 0.25, False, False, True, ["beat_drop", "surprise"]),
        ("tx_rgb_split_tx", "RGB Split Cut", "Chromatic channel split slice transition.", 0.15, 0.7, 0.25, False, False, True, ["beat_drop"]),
        ("tx_flash_tx", "Flash Cut", "Brief bright strobe flash bridging cuts.", 0.12, 0.5, 0.2, False, True, False, ["reveal", "beat_drop"]),
        ("tx_light_leak", "Light Leak Burn", "Warm golden lens flare wash across cut.", 0.25, 1.0, 0.4, False, True, False, ["story_peak"]),
        ("tx_film_burn", "Film Burn", "Warm orange organic exposure burn cut.", 0.25, 1.0, 0.4, False, False, False, ["story_peak"]),
        ("tx_circle_wipe", "Circle Wipe", "Iris radial circle transition.", 0.2, 1.0, 0.35, False, False, False, []),
        ("tx_mask_wipe", "Diagonal Mask Wipe", "Sharp diagonal mask sweep across cut.", 0.2, 1.0, 0.35, False, True, False, ["scene_cut"]),
        ("tx_geometric_wipe", "Geometric Crop Wipe", "Rectilinear aperture wipe transition.", 0.2, 1.0, 0.35, False, False, False, []),
        ("tx_pixel_tx", "Pixelate Cut", "Digital pixel dissolve across cut.", 0.2, 0.8, 0.3, False, False, True, ["gaming"]),
        ("tx_ripple_tx", "Radial Ripple", "Concentric radial transition sweep.", 0.2, 1.0, 0.35, False, False, True, []),
        ("tx_sword_slash", "Sword Slash Cut", "Razor-sharp diagonal anime slash across adjacent scenes.", 0.15, 0.6, 0.24, True, True, False, ["beat_drop", "anime_edit"]),
        ("tx_shatter_tx", "Glass Shatter Slice", "High-energy vertical shard fracture cut.", 0.15, 0.65, 0.25, False, False, True, ["beat_drop"]),
        ("tx_blinds", "Venetian Blinds", "Multi-slat horizontal shutter wipe transition.", 0.2, 0.8, 0.3, False, True, False, ["scene_cut"]),
        ("tx_page_turn", "Manga Page Turn", "Book/manhwa page cover reveal transition.", 0.2, 0.9, 0.32, True, True, False, ["story_peak"]),
        ("tx_ink_wipe", "Ink Splash Wipe", "Dark fantasy ink dissolve across scenes.", 0.2, 0.9, 0.35, False, True, False, ["chapter_shift"]),
        ("tx_shake_cut", "Impact Shake Cut", "Motion blur jolt slam cut between high-action moments.", 0.15, 0.6, 0.22, False, True, False, ["beat_drop"]),
        ("tx_curtain", "Curtain Reveal", "Theatrical two-half outward curtain open transition.", 0.2, 0.9, 0.32, False, False, False, []),
        ("tx_wind_left", "Wind Streak Wipe", "Directional wind-streaked swipe across cuts.", 0.18, 0.75, 0.28, True, True, False, ["fast_cut"]),
        ("tx_squeeze_h", "Elastic Squeeze", "Horizontal compression squash cut.", 0.18, 0.7, 0.26, False, False, True, ["surprise"]),
    ]
    for eid, name, desc, dmin, dmax, ddef, has_dir, auto_ok, confirm, triggers in tx_specs:
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="transitions",
                description=desc,
                min_duration=dmin,
                max_duration=dmax,
                default_duration=ddef,
                preview_mode="server_clip_preview",
                render_backend="transitions",
                supports_direction=has_dir,
                parameters=_std_params(direction=has_dir),
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    requires_confirmation=confirm,
                    trigger_events=triggers,
                    incompatible_profiles=["documentary", "news"] if confirm else [],
                    max_per_clip=3,
                ),
                tags=["transition", "cut", "boundary"],
            )
        )

    # --- B. Text & Caption Animations ---
    cap_anims = [
        ("cap_karaoke", "Karaoke Word Sync", "Exact speech-synced active-word color highlight & scale.", "word_sync"),
        ("cap_pop", "Word Pop Scale", "Punchy scale-up entrance synchronized to spoken phrases.", "entrance"),
        ("cap_bounce", "Elastic Bounce", "Energetic overshoot bounce on active caption lines.", "entrance"),
        ("cap_fade", "Smooth Fade", "Soft cross-fade entrance & exit for clean storytelling.", "entrance"),
        ("cap_slide_up", "Slide Up Reveal", "Clean upward motion slide aligned to line onset.", "entrance"),
        ("cap_typewriter", "Typewriter / Word Reveal", "Progressive word-by-word text appearance matching speech.", "word_sync"),
        ("cap_blur_reveal", "Blur Reveal", "Soft focus-in text reveal for documentary & educational clips.", "entrance"),
        ("cap_glitch_reveal", "Glitch Text Reveal", "Chromatic flicker entrance for gaming/tech hooks.", "entrance"),
        ("cap_keyword_spotlight", "Keyword Spotlight", "Emphasizes high-impact numbers & power words automatically.", "emphasis"),
        ("cap_pulse", "Glow Pulse Emphasis", "Rhythmic luminance & scale pulse on emphasized lines.", "emphasis"),
    ]
    for eid, name, desc, kind_tag in cap_anims:
        confirm = eid == "cap_glitch_reveal"
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="text_captions",
                description=desc,
                min_duration=0.3,
                max_duration=60.0,
                default_duration=4.0,
                preview_mode="ass_overlay",
                render_backend="captions",
                parameters=_std_params(intensity_default=0.7, color=True),
                ai_rules=AiRuleSpec(
                    allow_auto=not confirm,
                    requires_confirmation=confirm,
                    trigger_events=["speech_emphasis", "keyword"],
                    max_per_clip=1,
                ),
                tags=["caption", "subtitle", kind_tag],
            )
        )

    # --- C. Camera & Motion Effects ---
    cam_specs = [
        ("cam_smart_zoom", "Smart Eased Zoom", "Smooth eased focal zoom-in and return on key statements.", 0.8, 8.0, 2.6, False, True, False, ["hook", "revelation", "statistic"]),
        ("cam_push_in", "Slow Push In", "Gradual cinematic creep closer to the speaker.", 1.5, 15.0, 4.0, False, True, False, ["story_peak", "speech_emphasis"]),
        ("cam_pull_out", "Slow Pull Out", "Smooth pull-back to reveal full context.", 1.5, 15.0, 3.5, False, True, False, ["context_switch", "payoff"]),
        ("cam_pan_left", "Smooth Pan Sweep", "Gentle horizontal camera pan across the frame.", 1.0, 10.0, 3.0, True, True, False, ["broll"]),
        ("cam_tilt", "Vertical Tilt Sweep", "Gentle upward or downward framing tilt.", 1.0, 10.0, 3.0, True, False, False, []),
        ("cam_rotation", "Subtle Dutch Tilt", "Dynamic slight camera tilt angle sweep.", 0.5, 6.0, 1.8, True, False, True, ["music_clip", "anime_edit"]),
        ("cam_drift", "Ambient Camera Drift", "Organic floating micro-drift keeping talking heads dynamic.", 2.0, 30.0, 6.0, False, False, True, []),
        ("cam_shake", "Impact Camera Shake", "High-frequency energy shake triggered by impacts or drops.", 0.2, 2.5, 0.5, False, False, True, ["impact", "beat_drop"]),
        ("cam_handheld", "Handheld Simulation", "Natural documentary-style organic handheld motion.", 2.0, 60.0, 8.0, False, False, True, []),
        ("cam_directional_blur", "Directional Speed Blur", "Horizontal motion blur emphasizing rapid movement.", 0.25, 3.0, 0.7, False, False, True, ["sports", "gaming"]),
        ("cam_radial_blur", "Zoom / Radial Focus Blur", "Soft focus blur during rapid transitions or shock beats.", 0.25, 2.5, 0.6, False, False, True, []),
        ("cam_background_blur", "Subject Focus Blur", "Keeps center subject sharp while softly defocusing edges.", 1.5, 60.0, 8.0, False, True, False, ["talking_head", "product_demo"]),
    ]
    for eid, name, desc, dmin, dmax, ddef, has_dir, auto_ok, confirm, triggers in cam_specs:
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="camera_motion",
                description=desc,
                min_duration=dmin,
                max_duration=dmax,
                default_duration=ddef,
                preview_mode="css_canvas",
                render_backend="motion",
                supports_direction=has_dir,
                parameters=_std_params(direction=has_dir),
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    requires_confirmation=confirm,
                    trigger_events=triggers,
                    conflicts_with=["speed_freeze", "speed_reverse"] if "shake" in eid else [],
                    max_per_clip=4,
                    cost_tier="low",
                ),
                tags=["camera", "motion", "zoom"],
            )
        )

    # --- D. Speed & Time Effects ---
    speed_specs = [
        ("speed_slow_mo", "Smooth Slow Motion", "Slows action (<1.0x) with optional optical-flow motion interpolation.", 0.6, 15.0, 2.0, 0.65, False, True),
        ("speed_fast_mo", "Fast Motion / Time-Lapse", "Accelerates setup/filler footage (>1.2x) with chained pitch-safe audio.", 0.8, 20.0, 2.5, 1.45, True, False),
        ("speed_ramp", "Dynamic Speed Ramp", "Ramps smoothly from normal speed up and back down.", 1.5, 12.0, 3.0, 1.5, True, False),
        ("speed_freeze", "Freeze / Hold Frame", "Holds dramatic reaction or punchline frame with silent beat.", 0.25, 2.5, 0.5, 1.0, True, False),
        ("speed_reverse", "Reverse Playback", "Reverses visual + audio span cleanly for comedic/action rewind.", 0.5, 8.0, 1.5, 1.0, False, True),
        ("speed_boomerang", "Boomerang Loop", "Plays forward then immediately reverses back cleanly.", 0.6, 6.0, 1.5, 1.0, False, True),
        ("speed_stutter", "Beat Stutter", "Repeats short micro-beat frames for hype/music drop moments.", 0.4, 3.0, 0.9, 1.0, False, True),
        ("speed_frame_blend", "Frame Blending Trail", "Temporal frame blending (`tmix`) for dreamy or fast motion.", 0.5, 15.0, 2.5, 1.0, True, False),
    ]
    for eid, name, desc, dmin, dmax, ddef, rate_def, auto_ok, confirm in speed_specs:
        params = _std_params(speed=eid in ("speed_slow_mo", "speed_fast_mo", "speed_ramp"))
        if eid == "speed_slow_mo":
            for p in params:
                if p.name == "rate":
                    p.default = rate_def
                    p.min = 0.25
                    p.max = 0.95
            params.append(
                EffectParamSpec(
                    name="optical_flow",
                    label="Optical Flow Interpolation",
                    type="bool",
                    default=True,
                    description="Synthesize intermediate frames using FFmpeg minterpolate",
                )
            )
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="speed_time",
                description=desc,
                min_duration=dmin,
                max_duration=dmax,
                default_duration=ddef,
                preview_mode="server_clip_preview",
                render_backend="warp",
                parameters=params,
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    requires_confirmation=confirm,
                    trigger_events=["joke", "climax", "transition_gap"] if auto_ok else ["manual"],
                    incompatible_profiles=["news", "documentary", "podcast"] if confirm else [],
                    conflicts_with=["cam_shake", "vfx_glitch"] if eid in ("speed_freeze", "speed_reverse") else [],
                    max_per_clip=2,
                    cost_tier="high" if eid in ("speed_slow_mo", "speed_reverse", "speed_boomerang") else "medium",
                ),
                tags=["speed", "time", "warp"],
            )
        )

    # --- E. Visual Effects ---
    vfx_specs = [
        ("vfx_glow", "Soft Glow / Bloom", "Subtle luminous highlight bloom preserving face clarity.", 0.5, 60.0, 4.0, True, False, "low"),
        ("vfx_lens_flare", "Warm Lens Flare", "Brief golden optical flare across punch moments.", 0.3, 4.0, 0.9, True, False, "low"),
        ("vfx_light_leak", "Light Leak Wash", "Organic amber light leak accent wash.", 0.4, 5.0, 1.1, True, False, "low"),
        ("vfx_film_grain", "35mm Film Grain", "Fine organic analog film texture.", 1.0, 60.0, 10.0, True, False, "low"),
        ("vfx_vignette", "Cinematic Vignette", "Soft dark perimeter focus framing.", 1.0, 60.0, 10.0, True, False, "low"),
        ("vfx_rgb_split", "RGB Split / Chromatic", "Red/blue channel offset burst on impact.", 0.2, 3.0, 0.45, True, False, "low"),
        ("vfx_glitch", "Digital Glitch", "RGB offset + grain tear spike on shocking lines.", 0.15, 2.0, 0.4, False, True, "low"),
        ("vfx_vhs", "Retro VHS Tape", "Analog scanline, chroma bleed & tape texture.", 1.0, 60.0, 5.0, False, True, "medium"),
        ("vfx_crt", "CRT Monitor", "Curved tube barrel distortion + scanline overlay.", 1.0, 60.0, 5.0, False, True, "medium"),
        ("vfx_fisheye", "Wide Fisheye Lens", "Playful barrel lens warp for comedy & skate/gaming.", 0.4, 15.0, 2.0, False, True, "low"),
        ("vfx_blur", "Gaussian Blur", "Controllable smooth focus blur for reveals or b-roll.", 0.3, 30.0, 2.0, True, False, "low"),
        ("vfx_sharpen", "Crisp Sharpen", "Detail-enhancing unsharp mask clarity boost.", 1.0, 60.0, 10.0, True, False, "low"),
        ("vfx_pixelation", "Pixel Mosaic", "Stylized pixelation burst or retro effect.", 0.3, 10.0, 1.5, False, True, "low"),
        ("vfx_halftone", "Comic Halftone", "High-contrast stylized print look.", 0.4, 15.0, 2.0, False, True, "low"),
        ("vfx_screen_flash", "Impact Screen Flash", "Short crisp brightness flash synced to beat/hit.", 0.15, 0.8, 0.28, True, False, "low"),
        ("vfx_particles_dust", "Floating Dust Particles", "Cached transparent golden dust overlay.", 1.5, 60.0, 8.0, True, False, "medium"),
        ("vfx_particles_rain", "Rain Particle Overlay", "Cached transparent atmospheric rain overlay.", 1.5, 60.0, 8.0, False, True, "medium"),
        ("vfx_particles_snow", "Snowfall Particle Overlay", "Cached transparent winter snow overlay.", 1.5, 60.0, 8.0, False, True, "medium"),
        ("vfx_particles_confetti", "Celebration Confetti", "Cached transparent confetti burst for wins/milestones.", 1.5, 12.0, 3.5, True, False, "medium"),
        ("vfx_particles_sparkles", "Sparkles Overlay", "Cached transparent twinkling highlight sparkles.", 1.0, 30.0, 4.0, True, False, "medium"),
        ("vfx_particles_smoke", "Atmospheric Smoke Haze", "Cached transparent drifting smoke band overlay.", 2.0, 60.0, 8.0, False, True, "medium"),
    ]
    for eid, name, desc, dmin, dmax, ddef, auto_ok, confirm, cost in vfx_specs:
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="visual_fx",
                description=desc,
                min_duration=dmin,
                max_duration=dmax,
                default_duration=ddef,
                preview_mode="server_clip_preview",
                render_backend="visual_fx",
                parameters=_std_params(intensity_default=0.55),
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    requires_confirmation=confirm,
                    incompatible_profiles=["news", "documentary"] if confirm else [],
                    max_per_clip=2,
                    cost_tier=cost,
                ),
                tags=["vfx", "texture", "overlay"],
            )
        )

    # --- F. Color & Cinematic Effects ---
    color_specs = [
        ("color_cinematic", "Cinematic Film", "Balanced contrast with subtle warm highlights and cool shadows."),
        ("color_teal_orange", "Teal & Orange", "Blockbuster dual-tone separation preserving natural skin tones."),
        ("color_vintage", "Warm Vintage", "Nostalgic warm analog color balance."),
        ("color_noir_bw", "Noir Monochrome", "Dramatic black-and-white contrast with soft vignette."),
        ("color_warm_sunset", "Warm Golden Temp", "7800K warm golden color temperature lift."),
        ("color_cool_cyber", "Cool Cyber Tone", "5200K crisp cool grading with blue shadow accent."),
        ("color_vibrant", "Social Vibrant Pop", "Punchy saturation & clarity tuned for mobile feeds."),
        ("color_high_contrast", "Crisp High Contrast", "Sharp micro-contrast boost for educational/studio shots."),
        ("color_kodak_film", "Kodak Classic", "Filmic muted saturation with balanced shadow warmth."),
        ("color_custom_eq", "Manual Color Controls", "Fine-tune brightness, contrast, saturation, temperature & vignette."),
    ]
    for eid, name, desc in color_specs:
        is_custom = eid == "color_custom_eq"
        c_params = [
            EffectParamSpec(name="brightness", label="Brightness", type="float", default=0.0, min=-0.35, max=0.35, step=0.02),
            EffectParamSpec(name="contrast", label="Contrast", type="float", default=1.06 if is_custom else 1.0, min=0.6, max=1.8, step=0.04),
            EffectParamSpec(name="saturation", label="Saturation", type="float", default=1.08 if is_custom else 1.0, min=0.0, max=2.0, step=0.05),
            EffectParamSpec(name="temperature", label="Temperature (K)", type="float", default=6500.0, min=3200.0, max=10000.0, step=100.0),
            EffectParamSpec(name="vignette", label="Vignette", type="float", default=0.0, min=0.0, max=0.8, step=0.05),
        ]
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="color_grade",
                description=desc,
                min_duration=0.5,
                max_duration=180.0,
                default_duration=60.0,
                preview_mode="css_canvas",
                render_backend="color_grade",
                parameters=c_params,
                ai_rules=AiRuleSpec(allow_auto=True, max_per_clip=1, cost_tier="low"),
                tags=["color", "grade", "lut"],
            )
        )

    # --- G. Stickers & Motion Graphics ---
    gfx_specs = [
        ("gfx_progress_bar", "Retention Progress Bar", "Sleek animated timeline progress bar synced to clip end.", False, True, True),
        ("gfx_lower_third", "Speaker Lower Third", "Branded name/topic bar sliding cleanly in lower safe zone.", True, True, True),
        ("gfx_stat_counter", "Animated Stat Counter", "Emphasizes key metrics or dollar numbers spoken in clip.", True, True, True),
        ("gfx_cta_pill", "Follow / Subscribe CTA", "Animated call-to-action pill badge near clip payoff.", True, True, True),
        ("gfx_social_handle", "Creator Handle Tag", "Subtle branded @handle badge overlay.", True, True, False),
        ("gfx_arrow", "Highlight Arrow", "Pointing graphic arrow highlighting an object or phrase.", True, False, False),
        ("gfx_circle_highlight", "Focus Ring Circle", "Highlight ring isolating important visual detail.", True, False, False),
        ("gfx_frame_border", "Accent Frame Border", "Glowing edge border matching your brand color.", True, False, True),
        ("gfx_sticker", "Reaction Sticker Badge", "Animated pop badge synced to emotional peaks.", True, True, True),
    ]
    for eid, name, desc, has_text, has_color, auto_ok in gfx_specs:
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="motion_graphics",
                description=desc,
                min_duration=0.8,
                max_duration=180.0,
                default_duration=3.0,
                preview_mode="css_canvas",
                render_backend="overlays",
                parameters=_std_params(color=has_color, text=has_text),
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    trigger_events=["statistic", "payoff", "speaker_intro"] if auto_ok else ["manual"],
                    max_per_clip=2,
                    cost_tier="low",
                ),
                tags=["graphic", "overlay", "sticker"],
            )
        )

    # --- H. Masking & Reveal Effects ---
    mask_specs = [
        ("mask_circle", "Iris / Circle Mask", "Soft circular vignette spotlight around subject."),
        ("mask_rectangle", "Cinematic Letterbox Mask", "Animated widescreen or framed rectangular crop mask."),
        ("mask_wipe", "Animated Mask Reveal", "Smooth timed crop wipe reveal across frame."),
        ("mask_gradient", "Gradient Spotlight Mask", "Smooth radial gradient vignette feather."),
        ("mask_luma", "High-Contrast Luma Mask", "Punchy contrast separation mask."),
    ]
    for eid, name, desc in mask_specs:
        params = _std_params(intensity_default=0.7) + [
            EffectParamSpec(name="feather", label="Feather", type="float", default=0.25, min=0.05, max=1.0, step=0.05),
            EffectParamSpec(name="invert", label="Invert Mask", type="bool", default=False),
        ]
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="masks",
                description=desc,
                min_duration=0.4,
                max_duration=60.0,
                default_duration=2.0,
                preview_mode="server_clip_preview",
                render_backend="masks",
                parameters=params,
                ai_rules=AiRuleSpec(allow_auto=False, requires_confirmation=False, max_per_clip=2),
                tags=["mask", "reveal"],
            )
        )

    # --- I. Social Media & Engagement Effects ---
    social_specs = [
        ("soc_punch_zoom", "Reaction / Hook Punch Zoom", "Immediate high-retention punch-in zoom on hooks & surprises.", True, False),
        ("soc_dramatic_pause", "Dramatic Freeze Emphasis", "Brief freeze-frame + SFX beat highlighting a joke or shock.", True, False),
        ("soc_comic_impact", "Comic Impact Stamp", "Brief stylized impact badge (`WAIT WHAT?!` / `100%`) + flash.", False, True),
        ("soc_object_pointer", "Pointer Arrow Callout", "Directional highlight arrow calling attention to key moment.", False, True),
    ]
    for eid, name, desc, auto_ok, confirm in social_specs:
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="social_engagement",
                description=desc,
                min_duration=0.25,
                max_duration=5.0,
                default_duration=1.2,
                preview_mode="server_clip_preview",
                render_backend="overlays",
                parameters=_std_params(color=True, text=True),
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    requires_confirmation=confirm,
                    trigger_events=["hook", "joke", "surprise"],
                    incompatible_profiles=["documentary", "news"],
                    max_per_clip=2,
                ),
                tags=["social", "engagement", "retention"],
            )
        )

    # --- J. Audio-Reactive Effects ---
    audio_specs = [
        ("aud_beat_zoom", "Beat-Synced Micro Zoom", "Subtle zoom pulses locked cleanly to detected audio beats.", True, False),
        ("aud_beat_shake", "Bass-Reactive Shake", "Crisp micro-shake triggered on strong bass/onset hits.", False, True),
        ("aud_beat_flash", "Beat Flash Pulse", "Subtle exposure pulse on detected rhythm peaks.", False, True),
        ("aud_waveform_bar", "Audio Waveform Visualizer", "Sleek live audio waveform bar across lower frame (`showwaves`).", True, False),
        ("aud_spectrum_viz", "Audio Spectrum Bars", "Live frequency spectrum visualizer (`showfreqs`).", False, True),
    ]
    for eid, name, desc, auto_ok, confirm in audio_specs:
        add(
            EffectDefinition(
                id=eid,
                name=name,
                category="audio_reactive",
                description=desc,
                min_duration=0.5,
                max_duration=180.0,
                default_duration=6.0,
                preview_mode="server_clip_preview",
                render_backend="audio_reactive",
                parameters=_std_params(color=True),
                ai_rules=AiRuleSpec(
                    allow_auto=auto_ok,
                    requires_confirmation=confirm,
                    trigger_events=["beat_drop", "music_peak"],
                    suitable_profiles=["music_clip", "podcast", "gaming", "anime_edit", "motivational"],
                    max_per_clip=2,
                    cost_tier="medium",
                ),
                tags=["audio", "beat", "visualizer"],
            )
        )

    return {d.id: d for d in defs}


EFFECT_REGISTRY: dict[str, EffectDefinition] = _build_registry()


def get_effect(effect_id: str) -> EffectDefinition | None:
    """Return an effect definition by exact id."""
    return EFFECT_REGISTRY.get(effect_id.strip().lower())


def list_effects(
    *,
    category: str | None = None,
    query: str | None = None,
    profile: str | None = None,
    ai_auto_only: bool = False,
) -> list[EffectDefinition]:
    """Filter effects deterministically by category, text search, profile, and AI policy."""
    q = (query or "").strip().lower()
    cat = (category or "").strip().lower()
    prof = (profile or "").strip().lower()
    results: list[EffectDefinition] = []
    for item in EFFECT_REGISTRY.values():
        if cat and item.category != cat:
            continue
        if ai_auto_only and not item.ai_rules.allow_auto:
            continue
        if prof and prof in item.ai_rules.incompatible_profiles:
            continue
        if q:
            hay = f"{item.id} {item.name} {item.description} {' '.join(item.tags)}".lower()
            if q not in hay:
                continue
        results.append(item)
    return results


def validate_effect_params(effect_id: str, params: dict[str, Any] | None) -> dict[str, Any]:
    """Validate & clamp supplied parameters against the registered effect schema."""
    defn = get_effect(effect_id)
    if defn is None:
        raise ValueError(f"Unknown effect id: {effect_id!r}")
    raw = params or {}
    clean: dict[str, Any] = {}
    for spec in defn.parameters:
        val = raw.get(spec.name, spec.default)
        if spec.type == "float":
            fval = float(val if val is not None else spec.default)
            if spec.min is not None:
                fval = max(float(spec.min), fval)
            if spec.max is not None:
                fval = min(float(spec.max), fval)
            clean[spec.name] = round(fval, 4)
        elif spec.type == "int":
            ival = int(val if val is not None else spec.default)
            if spec.min is not None:
                ival = max(int(spec.min), ival)
            if spec.max is not None:
                ival = min(int(spec.max), ival)
            clean[spec.name] = ival
        elif spec.type == "bool":
            clean[spec.name] = bool(val)
        elif spec.type == "select":
            sval = str(val if val is not None else spec.default)
            clean[spec.name] = sval if (not spec.options or sval in spec.options) else str(spec.default)
        else:
            clean[spec.name] = str(val if val is not None else spec.default)[:120]
    return clean


def check_effect_compatibility(
    effect_id: str,
    active_ids: list[str],
    profile_id: str | None = None,
) -> tuple[bool, str | None]:
    """Return ``(compatible, reason)`` checking profile rules & conflicts."""
    defn = get_effect(effect_id)
    if defn is None:
        return False, f"Unknown effect '{effect_id}'."
    prof = (profile_id or "").strip().lower()
    if prof and prof in defn.ai_rules.incompatible_profiles:
        return False, f"'{defn.name}' is unsuitable for '{prof}' content."
    conflicts = set(defn.ai_rules.conflicts_with)
    for other_id in active_ids:
        if other_id in conflicts:
            return False, f"'{defn.name}' conflicts with active '{other_id}'."
        other_def = get_effect(other_id)
        if other_def and effect_id in other_def.ai_rules.conflicts_with:
            return False, f"'{defn.name}' conflicts with active '{other_def.name}'."
    return True, None


__all__ = [
    "EFFECT_REGISTRY",
    "AiRuleSpec",
    "EffectCategory",
    "EffectDefinition",
    "EffectParamSpec",
    "PreviewMode",
    "RenderBackend",
    "check_effect_compatibility",
    "get_effect",
    "list_effects",
    "validate_effect_params",
]
