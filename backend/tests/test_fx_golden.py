"""Golden-snapshot tests for the deterministic FX resolver (Phase 2).

Each case under :mod:`tests._fx_golden` compares the *live* resolver output against
a self-authored JSON snapshot in :file:`tests/fixtures/fx_golden/`. Comparison is
on canonical JSON bytes (sorted keys, compact separators, UTF-8), so formatting
and key order never affect the result - only the resolver's decisions do.

If a deliberate change to the resolver (or to the seeded RNG) alters these
snapshots, the failing message tells you exactly how to regenerate them.
"""

from __future__ import annotations

import json

import pytest

from tests._fx_golden import CASES, GoldenCase, canonical, filename_for, path_for, render_case

_REGENERATE_HINT = (
    "regenerate with `cd backend && .venv\\Scripts\\python.exe -m tests._fx_golden` "
    "and review the diff before committing"
)


def _case_id(case: GoldenCase) -> str:
    return case.name


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_golden_file_exists(case: GoldenCase) -> None:
    fixture = path_for(case)
    assert fixture.exists(), f"missing golden {filename_for(case)}; {_REGENERATE_HINT}"


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_golden_is_valid_json(case: GoldenCase) -> None:
    fixture = path_for(case)
    if not fixture.exists():  # covered by test_golden_file_exists
        pytest.skip(f"{filename_for(case)} missing")
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)


@pytest.mark.parametrize("case", CASES, ids=_case_id)
def test_golden_matches_live_resolver(case: GoldenCase) -> None:
    fixture = path_for(case)
    if not fixture.exists():  # covered by test_golden_file_exists
        pytest.skip(f"{filename_for(case)} missing")
    expected = json.loads(fixture.read_text(encoding="utf-8"))
    actual = render_case(case)
    assert canonical(actual) == canonical(expected), (
        f"resolver output changed for {case.name}; if intentional, {_REGENERATE_HINT}"
    )


def test_every_golden_targets_a_known_scope() -> None:
    scopes = {case.scope for case in CASES}
    assert scopes <= {"scene", "plan"}
    assert len({case.name for case in CASES}) == len(CASES)
