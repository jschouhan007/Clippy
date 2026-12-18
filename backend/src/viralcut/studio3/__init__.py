"""Studio 3: Manhwa Story Studio package.

Turns manhwa/webtoon chapters (from chapter links or manual image/ZIP/PDF
uploads) into narrated vertical story shorts while reusing ClipCat's existing
LLM/Vision/TTS/FFmpeg/SendToPhone infrastructure.
"""

from __future__ import annotations

__all__ = [
    "models_config",
    "schemas",
    "storage",
    "fetcher",
]
