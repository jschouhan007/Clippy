"""Hygiene guard: no hardcoded secrets and required deps are declared.

Phase 0 of the supoclip integration removes the leaked OpenRouter key and
promotes previously undeclared runtime dependencies into ``pyproject.toml``.
These tests fail loudly if either regresses.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

# backend/tests/test_no_hardcoded_secrets.py -> parents: [0]=tests,
# [1]=backend, [2]=repository root.
_REPO_ROOT = Path(__file__).resolve().parents[2]
_WEB_SRC = _REPO_ROOT / "apps" / "web" / "src"
_PYPROJECT = _REPO_ROOT / "backend" / "pyproject.toml"

#: OpenRouter keys are prefixed with this; any literal occurrence is a leak.
_SECRET_MARKER = "sk-or-v1-"


def _iter_text_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [p for p in root.rglob("*") if p.is_file()]


def test_web_src_tree_is_present() -> None:
    """Sanity check so the guard cannot silently pass on a missing tree."""
    assert _WEB_SRC.is_dir(), f"expected web source tree at {_WEB_SRC}"


def test_no_hardcoded_openrouter_key_under_web_src() -> None:
    """No ``sk-or-v1-`` literal may exist anywhere under ``apps/web/src``."""
    offenders: list[str] = []
    for path in _iter_text_files(_WEB_SRC):
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            # Binary or unreadable file: not a source secret.
            continue
        if _SECRET_MARKER in text:
            offenders.append(str(path.relative_to(_REPO_ROOT)))

    assert not offenders, (
        "Hardcoded OpenRouter key literal found in: "
        + ", ".join(offenders)
        + " — read the key from OPENROUTER_API_KEY instead."
    )


def _load_pyproject() -> dict:
    with _PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)


def test_pyproject_is_valid_toml() -> None:
    data = _load_pyproject()
    assert data["project"]["name"] == "viralcut-backend"


def test_runtime_and_optional_dependencies_declared() -> None:
    project = _load_pyproject()["project"]

    deps = project["dependencies"]
    deps_blob = " ".join(deps).lower()
    assert "yt-dlp" in deps_blob, "yt-dlp must be a declared runtime dependency"

    optional = project.get("optional-dependencies", {})
    vision = optional.get("vision")
    assert vision is not None, "a 'vision' optional-extra must be declared"
    assert any("opencv-python" in dep.lower() for dep in vision), (
        "opencv-python must be declared in the 'vision' extra"
    )
