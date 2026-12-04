"""Caption look descriptors for the FX render path (clean-room, pure).

Translates a resolved :class:`~viralcut.fx.contracts.FxCaptionStyle` into concrete
ASS styling values plus the animation tags that make a caption "pop", "bounce" or
"fade". It is intentionally dependency-free (no ``viralcut.editing`` import) so the
``fx`` package stays a pure data + math layer; the editing package converts the
:class:`CaptionLook` into a :class:`~viralcut.editing.captions.CaptionConfig`.

The *intensity look* (subtle/bold/max) is expressed through the chosen
:data:`LOOKS` preset (font size, outline weight, highlight colour) while the
*animation* is expressed through ASS override tags produced by
:func:`animation_tags`.
"""

from __future__ import annotations

from dataclasses import dataclass

from viralcut.fx.contracts import FxCaptionStyle

__all__ = [
    "ANIMATIONS",
    "HOOK_STYLES",
    "LOOKS",
    "CaptionLook",
    "animation_tags",
    "hook_style_index",
    "look_for",
]

#: Supported caption animations (classic + expanded entrance/emphasis behaviors).
ANIMATIONS = (
    "none",
    "karaoke",
    "pop",
    "fade",
    "bounce",
    "slide_up",
    "blur_reveal",
    "glitch_reveal",
    "typewriter",
    "pulse",
    "wiggle",
)

#: Supported hook-title styles (mirror of the contract literal).
HOOK_STYLES = ("stack", "outline", "slam", "neon")

_MIN_INTENSITY = 0.0
_MAX_INTENSITY = 1.0


@dataclass(frozen=True)
class CaptionLook:
    """Concrete ASS styling values for one caption look."""

    template: str
    font_size: int
    outline: int
    primary_colour: str
    highlight_colour: str
    outline_colour: str
    margin_v: int
    alignment: int
    karaoke: bool
    uppercase: bool
    animation: str


#: Look per resolver caption template. ``fx-clean`` is the safe fallback.
LOOKS: dict[str, CaptionLook] = {
    "fx-clean": CaptionLook(
        template="clean_white",
        font_size=46,
        outline=3,
        primary_colour="&H00FFFFFF",
        highlight_colour="&H0000FFFF",
        outline_colour="&H00000000",
        margin_v=280,
        alignment=2,
        karaoke=False,
        uppercase=False,
        animation="none",
    ),
    "fx-punchy": CaptionLook(
        template="hormozi",
        font_size=54,
        outline=4,
        primary_colour="&H00FFFFFF",
        highlight_colour="&H0000FF00",
        outline_colour="&H00000000",
        margin_v=300,
        alignment=2,
        karaoke=True,
        uppercase=True,
        animation="pop",
    ),
    "fx-cinematic": CaptionLook(
        template="minimal",
        font_size=44,
        outline=2,
        primary_colour="&H00FFFFFF",
        highlight_colour="&H00E0E0E0",
        outline_colour="&H00000000",
        margin_v=240,
        alignment=2,
        karaoke=False,
        uppercase=False,
        animation="fade",
    ),
    "fx-chaotic": CaptionLook(
        template="mrbeast",
        font_size=56,
        outline=5,
        primary_colour="&H0000FFFF",
        highlight_colour="&H000000FF",
        outline_colour="&H00000000",
        margin_v=320,
        alignment=2,
        karaoke=True,
        uppercase=True,
        animation="bounce",
    ),
}


def look_for(style: FxCaptionStyle) -> CaptionLook:
    """Return the concrete :class:`CaptionLook` for a caption descriptor.

    Unknown templates fall back to ``fx-clean``; the descriptor's ``animation``
    and ``uppercase`` flags are honoured when valid so an LLM/edge tweak still
    lands on a renderable look.
    """
    base = LOOKS.get(style.template, LOOKS["fx-clean"])
    animation = style.animation if style.animation in ANIMATIONS else base.animation
    return CaptionLook(
        template=base.template,
        font_size=base.font_size,
        outline=base.outline,
        primary_colour=base.primary_colour,
        highlight_colour=base.highlight_colour,
        outline_colour=base.outline_colour,
        margin_v=base.margin_v,
        alignment=base.alignment,
        karaoke=base.karaoke or animation == "karaoke",
        uppercase=base.uppercase or style.uppercase,
        animation=animation,
    )


def animation_tags(animation: str, intensity: float = 0.5) -> str:
    """Return the ASS override-tag prefix that animates a caption event."""
    name = (animation or "none").lower()
    strength = max(_MIN_INTENSITY, min(_MAX_INTENSITY, float(intensity)))
    if name == "pop":
        scale = round(70 + 20 * strength)
        return (
            "{\\fscx" + str(scale) + "\\fscy" + str(scale)
            + "\\t(0,140,\\fscx100\\fscy100)}"
        )
    if name == "bounce":
        peak = round(108 + 8 * strength)
        return (
            "{\\fscx100\\fscy100\\t(0,110,\\fscx" + str(peak) + "\\fscy" + str(peak)
            + ")\\t(110,220,\\fscx100\\fscy100)}"
        )
    if name == "fade":
        return "{\\fad(120,120)}"
    if name == "slide_up":
        return "{\\fad(90,60)\\fscy85\\t(0,140,\\fscy100)}"
    if name == "blur_reveal":
        blur_px = max(2, round(6 * strength))
        return f"{{\\be{blur_px}\\fad(120,90)\\t(0,180,\\be0)}}"
    if name == "glitch_reveal":
        return "{\\fscx108\\frz2\\t(0,70,\\fscx96\\frz-2)\\t(70,140,\\fscx100\\frz0)}"
    if name == "pulse":
        peak = round(105 + 10 * strength)
        return f"{{\\t(0,160,\\fscx{peak}\\fscy{peak})\\t(160,340,\\fscx100\\fscy100)}}"
    if name == "wiggle":
        ang = max(1, round(3 * strength))
        return f"{{\\frz{ang}\\t(0,90,\\frz-{ang})\\t(90,180,\\frz0)}}"
    return ""


def hook_style_index(style: str) -> int:
    """Return the index of ``style`` in :data:`HOOK_STYLES` (0 when unknown)."""
    try:
        return HOOK_STYLES.index(style)
    except ValueError:
        return 0
