"""Per-style effect budgets for the deterministic FX resolver (clean-room).

A :class:`~viralcut.fx.kinds.Budget` caps how many of each effect family a single
resolved scene may contain. This module binds one budget to each
:class:`~viralcut.fx.contracts.EditStyle`, giving the resolver a single lookup:

    budget = BUDGETS[style]

The table is the *policy* half of the resolver: :mod:`viralcut.fx.resolver` owns
the mechanism (which beats get a cue) and :mod:`viralcut.fx.budgets` owns the
limits (how many are allowed, and which "loud" effects are permitted at all).

Why a separate module?
----------------------
:mod:`viralcut.fx.contracts` imports :class:`~viralcut.fx.kinds.FxCueKind` from
:mod:`viralcut.fx.kinds`, so ``kinds`` can never import ``EditStyle`` back from
``contracts`` at module scope without creating an import cycle. Keeping the
``Budget`` value type dependency-free in ``kinds`` and the ``EditStyle``-keyed
table here (which may import both) breaks the cycle cleanly. Nothing in
``contracts`` or ``kinds`` imports this module, so the direction of the
dependency graph stays one-way.

Tier intent
-----------
* ``CLEAN`` - restrained: one punch-in, zero auto-shakes, no transitions, quiet.
* ``PUNCHY`` - short-form default: more punches/transitions and callouts;
  glitch and flash are permitted; shakes remain strictly opt-in.
* ``CINEMATIC`` - transitions lead, punches are rare, shakes are absent.
* ``CHAOTIC`` - maximal: punches/transitions/callouts/glitch/flash at high counts;
  shakes remain strictly opt-in.

All values are engine-independent pure data; there is no I/O or randomness here.
This is an original design informed only by the *concept* of per-intensity
budgets (see :file:`docs/analysis-supoclip.md`); no SupoClip code, schema or
table of values was copied.
"""

from __future__ import annotations

from viralcut.fx.contracts import EditStyle
from viralcut.fx.kinds import Budget

__all__ = [
    "BUDGETS",
    "DEFAULT_BUDGET",
    "budget_for",
]

#: The budget applied when an unknown/absent style is supplied.
DEFAULT_BUDGET = Budget(
    max_punches=1,
    max_shakes=0,
    max_transitions=0,
    max_callouts=2,
    allow_glitch=False,
    allow_flash=False,
)

#: The per-style budget table. Keys are :class:`EditStyle` members so lookups with
#: a plain string (``BUDGETS["punchy"]``) work too, since ``EditStyle`` is a
#: :class:`~enum.StrEnum`.
BUDGETS: dict[EditStyle, Budget] = {
    EditStyle.CLEAN: Budget(
        max_punches=1,
        max_shakes=0,
        max_transitions=0,
        max_callouts=2,
        allow_glitch=False,
        allow_flash=False,
    ),
    EditStyle.PUNCHY: Budget(
        max_punches=3,
        max_shakes=0,
        max_transitions=2,
        max_callouts=4,
        allow_glitch=True,
        allow_flash=True,
    ),
    EditStyle.CINEMATIC: Budget(
        max_punches=1,
        max_shakes=0,
        max_transitions=3,
        max_callouts=1,
        allow_glitch=False,
        allow_flash=False,
    ),
    EditStyle.CHAOTIC: Budget(
        max_punches=5,
        max_shakes=0,
        max_transitions=4,
        max_callouts=6,
        allow_glitch=True,
        allow_flash=True,
    ),
}


def budget_for(style: EditStyle | str | None) -> Budget:
    """Return the :class:`Budget` for ``style``, falling back to a safe default.

    A ``None`` or unrecognised style yields :data:`DEFAULT_BUDGET` rather than
    raising, so a caller that has not resolved a style yet still gets a valid,
    restrained budget.
    """
    if style is None:
        return DEFAULT_BUDGET
    try:
        return BUDGETS[EditStyle(style)]
    except (KeyError, ValueError):
        return DEFAULT_BUDGET
