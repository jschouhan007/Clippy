"""Local offline export bundle helper (ZIP of rendered clips, captions, and manifest)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

__all__ = ["create_export_zip"]


def create_export_zip(
    *,
    zip_path: Path,
    project_name: str,
    output_paths: list[str],
    metadata: dict[str, Any] | None = None,
) -> Path:
    """Create a local ZIP containing rendered MP4s, matching SRT/ASS captions, and manifest."""
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = zip_path.with_suffix(".zip.tmp")

    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, raw_mp4 in enumerate(output_paths):
            mp4 = Path(raw_mp4)
            if mp4.is_file():
                zf.write(mp4, arcname=mp4.name)
                captions_dir = mp4.parent / "captions"
                stem = f"clip_{idx + 1:02d}"
                for ext in (".srt", ".ass"):
                    candidates_sub = [
                        captions_dir / f"{mp4.stem}{ext}",
                        captions_dir / f"{stem}{ext}",
                        mp4.with_suffix(ext),
                    ]
                    if captions_dir.is_dir():
                        for entry in sorted(captions_dir.glob(f"*{ext}")):
                            if entry.stem in mp4.stem or mp4.stem.startswith(entry.stem):
                                candidates_sub.insert(1, entry)
                                break
                    sub_file = next((p for p in candidates_sub if p.is_file()), None)
                    if sub_file is not None:
                        zf.write(sub_file, arcname=f"captions/{mp4.stem}{ext}")

        manifest = {
            "project_name": project_name,
            "clip_count": len(output_paths),
            "files": [Path(p).name for p in output_paths],
            "metadata": metadata or {},
        }
        zf.writestr("export_manifest.json", json.dumps(manifest, indent=2))

    tmp_zip.replace(zip_path)
    return zip_path
