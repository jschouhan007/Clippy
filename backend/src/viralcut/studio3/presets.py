"""Studio 3 JSON Preset Pack Loader & Custom Pack Persistence."""

from __future__ import annotations

import json
import re
from pathlib import Path

from viralcut.core.config import Settings, get_settings
from viralcut.studio3.schemas import Studio3PresetPack

__all__ = [
    "BUILTIN_PRESET_PACKS_DIR",
    "get_preset_pack",
    "list_preset_packs",
    "save_user_preset_pack",
]

BUILTIN_PRESET_PACKS_DIR = Path(__file__).resolve().parent / "preset_packs"


def _user_packs_dir(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    d = cfg.resolved_app_data_dir() / "studio3_preset_packs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_preset_packs(settings: Settings | None = None) -> list[Studio3PresetPack]:
    """Load built-in JSON packs from ``preset_packs/`` merged with user custom packs."""
    by_id: dict[str, Studio3PresetPack] = {}
    if BUILTIN_PRESET_PACKS_DIR.is_dir():
        for p in sorted(BUILTIN_PRESET_PACKS_DIR.glob("*.json")):
            try:
                pack = Studio3PresetPack.model_validate_json(p.read_text(encoding="utf-8"))
                pack.is_custom = False
                by_id[pack.id] = pack
            except Exception:
                continue

    user_dir = _user_packs_dir(settings)
    for p in sorted(user_dir.glob("*.json")):
        try:
            pack = Studio3PresetPack.model_validate_json(p.read_text(encoding="utf-8"))
            pack.is_custom = True
            by_id[pack.id] = pack
        except Exception:
            continue

    ordered_builtin = [
        "viral_shorts",
        "action_hype",
        "dark_revenge",
        "dark_fantasy",
        "emotional",
        "romance_dreamy",
        "horror_thriller",
        "cyber_scifi",
        "retro_anime",
        "comedy",
        "clean_recap",
    ]
    out: list[Studio3PresetPack] = []
    for k in ordered_builtin:
        if k in by_id:
            out.append(by_id.pop(k))
    for k in sorted(by_id.keys()):
        out.append(by_id[k])
    return out


def get_preset_pack(pack_id: str, settings: Settings | None = None) -> Studio3PresetPack:
    packs = list_preset_packs(settings)
    for pk in packs:
        if pk.id == pack_id:
            return pk
    return packs[0] if packs else Studio3PresetPack(id="action_hype", name="Action Hype")


def save_user_preset_pack(
    pack: Studio3PresetPack,
    settings: Settings | None = None,
) -> Studio3PresetPack:
    """Save or overwrite a user-authored preset pack JSON file."""
    safe_id = re.sub(r"[^a-z0-9_-]", "_", (pack.id or pack.name).lower()).strip("_") or "custom_pack"
    saved = pack.model_copy(update={"id": safe_id, "is_custom": True})
    path = _user_packs_dir(settings) / f"{safe_id}.json"
    path.write_text(json.dumps(saved.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return saved
