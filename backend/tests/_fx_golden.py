"""Golden-snapshot harness for the Phase 2 FX resolver.

The golden files under :file:`tests/fixtures/fx_golden/` are self-authored JSON
snapshots of resolved :class:`~viralcut.fx.contracts.FxScene` payloads. They pin
the resolver's *decision policy* so an accidental change to the algorithm (or to
the seeded RNG) fails loudly instead of silently altering everyone's edits.

Regenerating
------------
After an intentional change to the resolver you must refresh the snapshots and
review the diff::

    cd backend
    .venv\\Scripts\\python.exe -m tests._fx_golden

(or ``python tests/_fx_golden.py``). The command rewrites every fixture in place.
The matching pytest test,
:mod:`tests.test_fx_golden`, compares against these files byte-for-byte after
canonical JSON normalisation.

No SupoClip fixture, golden image or table value is present here; every case is
an original input authored for this repository.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from tests._fx_fixtures import demo_multi_clip_plan, demo_plan, demo_transcript
from viralcut.core.hashing import canonical_json_bytes
from viralcut.fx.contracts import EditStyle
from viralcut.fx.resolver import resolve_fx_plan, resolve_fx_scene

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "fx_golden"


@dataclass(frozen=True)
class GoldenCase:
    """One named resolver scenario pinned by a golden file."""

    name: str
    style: EditStyle
    seed: int
    #: ``scene`` resolves the first clip of the single-clip plan; ``plan`` resolves
    #: every clip of the multi-clip plan.
    scope: str = "scene"


#: The scenarios captured as goldens. Seeds are fixed so the snapshots are stable.
CASES: tuple[GoldenCase, ...] = (
    GoldenCase("clean_seed0", EditStyle.CLEAN, 0),
    GoldenCase("punchy_seed0", EditStyle.PUNCHY, 0),
    GoldenCase("cinematic_seed7", EditStyle.CINEMATIC, 7),
    GoldenCase("chaotic_seed42", EditStyle.CHAOTIC, 42),
    GoldenCase("punchy_multi_seed0", EditStyle.PUNCHY, 0, scope="plan"),
)


def filename_for(case: GoldenCase) -> str:
    """Return the fixture filename for ``case`` (deterministic, no paths)."""
    return f"{case.name}.json"


def path_for(case: GoldenCase) -> Path:
    """Return the absolute fixture path for ``case``."""
    return FIXTURES_DIR / filename_for(case)


def render_case(case: GoldenCase) -> dict[str, object]:
    """Return the resolved payload for ``case`` as a JSON-ready dict."""
    transcript = demo_transcript()
    if case.scope == "plan":
        plan = demo_multi_clip_plan()
        fx_plan = resolve_fx_plan(plan, transcript, style=case.style, seed=case.seed)
        return fx_plan.model_dump(mode="json")

    plan = demo_plan()
    scene = resolve_fx_scene(
        plan, plan.clips[0], transcript, style=case.style, seed=case.seed
    )
    return scene.model_dump(mode="json")


def canonical(payload: object) -> bytes:
    """Return the canonical JSON bytes used for comparison and writing."""
    return canonical_json_bytes(payload)


def regenerate() -> list[Path]:
    """(Re)write every golden fixture and return the written paths."""
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for case in CASES:
        payload = render_case(case)
        # ``indent=2`` keeps the human review diff readable; comparison always
        # happens on canonical bytes so formatting never affects the test.
        text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
        path = path_for(case)
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


__all__ = [
    "CASES",
    "FIXTURES_DIR",
    "GoldenCase",
    "canonical",
    "filename_for",
    "path_for",
    "regenerate",
    "render_case",
]


if __name__ == "__main__":  # pragma: no cover - manual regeneration entry point
    paths = regenerate()
    print(f"Wrote {len(paths)} FX golden fixture(s) to {FIXTURES_DIR}:")
    for written_path in paths:
        print(f"  - {written_path.name}")
