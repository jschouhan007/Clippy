"""Cross-platform (Windows-first) directory resolution.

All directories live under a single app-data root. Directory names are resolved
per-OS so the same code runs on Windows 11, macOS and Linux. Nothing here
requires elevation and no machine-specific absolute paths are hardcoded.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

#: Sub-directory names used beneath the app data root.
_SUBDIRS = {
    "cache": "cache",
    "temp": "temp",
    "logs": "logs",
    "projects": "projects",
    "exports": "exports",
}

_UNSAFE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _platform_app_data_root(app_name: str = "ViralCut") -> Path:
    """Return the base per-user data directory for the current platform."""
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return base / app_name
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app_name
    # Linux / other POSIX
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / app_name


@dataclass(frozen=True)
class AppPaths:
    """Resolved set of application directories."""

    app_data_dir: Path
    cache_dir: Path
    temp_dir: Path
    log_dir: Path
    projects_dir: Path
    exports_dir: Path

    def ensure(self) -> AppPaths:
        """Create every directory if missing and return ``self``."""
        for directory in (
            self.app_data_dir,
            self.cache_dir,
            self.temp_dir,
            self.log_dir,
            self.projects_dir,
            self.exports_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    def as_dict(self) -> dict[str, str]:
        """Return a plain ``{name: path}`` mapping (useful for ``doctor``)."""
        return {
            "app_data": str(self.app_data_dir),
            "cache": str(self.cache_dir),
            "temp": str(self.temp_dir),
            "log": str(self.log_dir),
            "projects": str(self.projects_dir),
            "exports": str(self.exports_dir),
        }


def default_paths(app_name: str = "ViralCut") -> AppPaths:
    """Build the default :class:`AppPaths` for this machine (not yet created)."""
    root = _platform_app_data_root(app_name)
    return AppPaths(
        app_data_dir=root,
        cache_dir=root / _SUBDIRS["cache"],
        temp_dir=root / _SUBDIRS["temp"],
        log_dir=root / _SUBDIRS["logs"],
        projects_dir=root / _SUBDIRS["projects"],
        exports_dir=root / _SUBDIRS["exports"],
    )


def resolve_paths(
    *,
    app_data_dir: Path | None = None,
    cache_dir: Path | None = None,
    temp_dir: Path | None = None,
    log_dir: Path | None = None,
    projects_dir: Path | None = None,
    exports_dir: Path | None = None,
    create: bool = True,
) -> AppPaths:
    """Resolve the application paths, optionally creating them.

    Any explicitly supplied directory overrides the per-OS default.
    """
    defaults = default_paths()
    paths = AppPaths(
        app_data_dir=app_data_dir or defaults.app_data_dir,
        cache_dir=cache_dir or defaults.cache_dir,
        temp_dir=temp_dir or defaults.temp_dir,
        log_dir=log_dir or defaults.log_dir,
        projects_dir=projects_dir or defaults.projects_dir,
        exports_dir=exports_dir or defaults.exports_dir,
    )
    if create:
        paths.ensure()
    return paths


def sanitize_name(name: str, *, fallback: str = "item", max_length: int = 80) -> str:
    """Return a filesystem-safe slug derived from ``name``.

    Handles characters illegal on Windows, reserved device names, trailing
    dots/spaces, and path traversal attempts.
    """
    cleaned = _UNSAFE_CHARS.sub("_", name).strip().strip(".")
    cleaned = cleaned.replace(" ", "_")
    # Collapse any traversals left behind.
    cleaned = cleaned.replace("..", "_")
    if not cleaned:
        cleaned = fallback
    if cleaned.split(".")[0].upper() in _RESERVED_WINDOWS_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:max_length] or fallback


def project_dir(projects_root: Path, project_id: str) -> Path:
    """Return the safe, project-scoped directory path (not created)."""
    safe_id = sanitize_name(project_id, fallback="project")
    return projects_root / safe_id


def ensure_project_dir(projects_root: Path, project_id: str) -> Path:
    """Return (creating it if needed) the project-scoped directory."""
    directory = project_dir(projects_root, project_id)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def project_artifact_path(
    projects_root: Path,
    project_id: str,
    *,
    filename: str,
    extra_dirs: tuple[str, ...] = (),
) -> Path:
    """Return a safe path for an artifact inside a project directory.

    ``filename`` is sanitised and nested under any ``extra_dirs`` (also
    sanitised). Parent directories are created so callers can write directly.
    """
    directory = ensure_project_dir(projects_root, project_id)
    for part in extra_dirs:
        directory = directory / sanitize_name(part, fallback="dir")
    safe_name = sanitize_name(filename, fallback="artifact")
    directory.mkdir(parents=True, exist_ok=True)
    return directory / safe_name
