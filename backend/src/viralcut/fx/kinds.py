"""FX cue-kind taxonomy (clean-room).

This module defines the vocabulary of *kinds* of effects a resolved FX scene can
carry. It is deliberately tiny and dependency-free so it can be imported by
contracts, the clock helpers, the (future) resolver and the render layer without
pulling in FFmpeg, OpenCV or any I/O.

The taxonomy is our own re-implementation of the *idea* of a typed cue
enumeration (the concept is borrowed from the SupoClip analysis document; no code
or schema was copied). Thirteen kinds are defined:

``accent``, ``zoom``, ``shake``, ``flash``, ``glitch``, ``desaturate``,
``transition``, ``sfx``, ``bleep``, ``speed``, ``freeze``, ``sticker``,
``reaction``.

Three of them are **instant** kinds - they are pinned to a single point on the
timeline rather than a span, so their cues must not carry an end time:

* :attr:`FxCueKind.SFX` - a one-shot sound effect sample,
* :attr:`FxCueKind.FREEZE` - a frame hold,
* :attr:`FxCueKind.TRANSITION` - a cut/boundary effect between two clips.

``instant_is_safe(kind)`` is the canonical predicate for this property.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "BUDGET_FIELDS",
    "INSTANT_KINDS",
    "OPTIONAL_SPAN_KINDS",
    "Budget",
    "FxCueKind",
    "instant_is_safe",
]


class FxCueKind(StrEnum):
    """The 13 effect families a cue can express.

    Values are lower-case snake strings so they serialise cleanly to JSON and
    remain stable across releases (they are part of the persisted contract).
    """

    ACCENT = "accent"
    ZOOM = "zoom"
    SHAKE = "shake"
    FLASH = "flash"
    GLITCH = "glitch"
    DESATURATE = "desaturate"
    TRANSITION = "transition"
    SFX = "sfx"
    BLEEP = "bleep"
    SPEED = "speed"
    FREEZE = "freeze"
    STICKER = "sticker"
    REACTION = "reaction"


#: Kinds pinned to an instant on the timeline (``start == end``, so ``end`` is
#: forbidden). Kept as a ``frozenset`` so membership tests are O(1) and the
#: collection cannot be mutated at runtime.
INSTANT_KINDS: frozenset[FxCueKind] = frozenset(
    {FxCueKind.SFX, FxCueKind.FREEZE, FxCueKind.TRANSITION}
)

#: Kinds that may be expressed EITHER as a span (with an ``end``) or as an
#: instant point (``end is None``). A bleep is the canonical case: it can mask a
#: whole phrase or a single utterance. These are neither fully instant nor
#: strictly span-bound, so they relax the end-required guard in
#: :class:`viralcut.fx.contracts.FxCue`.
OPTIONAL_SPAN_KINDS: frozenset[FxCueKind] = frozenset({FxCueKind.BLEEP})


def instant_is_safe(kind: FxCueKind) -> bool:
    """Return ``True`` when ``kind`` is an instant (point-in-time) cue kind.

    Instant kinds may be placed without a duration and must not carry an ``end``
    value. This mirrors the :data:`INSTANT_KINDS` contract and is the helper the
    validators and clock conversion both consult.
    """
    return kind in INSTANT_KINDS


# ---------------------------------------------------------------------------
# Per-tier effect budgets
# ---------------------------------------------------------------------------
#: The names of every :class:`Budget` field, in declaration order. Exposed so the
#: resolver (and its tests) can iterate budgets generically without reflecting on
#: the dataclass.
BUDGET_FIELDS: tuple[str, ...] = (
    "max_punches",
    "max_shakes",
    "max_transitions",
    "max_callouts",
    "allow_glitch",
    "allow_flash",
)


@dataclass(frozen=True)
class Budget:
    """The maximum number of each effect a resolved scene may contain.

    A budget is the resolver's guard-rail: it clamps how *many* punches (zoom
    accents), shakes, transitions and callouts (stickers/reactions) one scene may
    carry, and whether the "loud" glitch and flash effects are permitted at all.
    Counts are non-negative; the two ``allow_*`` flags are hard gates (a ``0``
    count already forbids a kind, but an explicit flag documents intent and keeps
    the table readable).

    This is engine-independent pure data - no I/O, no randomness. The per-style
    table lives in :mod:`viralcut.fx.budgets` (kept separate to avoid the
    ``contracts -> kinds`` import cycle).
    """

    max_punches: int = 1
    max_shakes: int = 0
    max_transitions: int = 0
    max_callouts: int = 2
    allow_glitch: bool = False
    allow_flash: bool = False

    def __post_init__(self) -> None:
        for field_name in BUDGET_FIELDS[:4]:
            value = getattr(self, field_name)
            if value < 0:
                raise ValueError(
                    f"Budget.{field_name} must be non-negative (got {value})."
                )

    def count_limits(self) -> dict[str, int]:
        """Return the ``{field: limit}`` mapping for the four counted effects."""
        return {name: getattr(self, name) for name in BUDGET_FIELDS[:4]}

    def total_cues(self) -> int:
        """Return the maximum number of *counted* cues this budget permits."""
        return sum(self.count_limits().values())
