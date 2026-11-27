"""ViralCut AI backend package.

Local-first, AI-assisted autonomous short-form video editing.

The package contains the full local pipeline: configuration, logging, paths,
versioned schemas, storage, hashing, a stage cache and resumable stage queue,
plus the concrete stages (ingest, transcription, vision, intelligence, editing,
rendering, quality/QA) and the FastAPI service that orchestrates them.
"""

from __future__ import annotations

__all__ = ["SCHEMA_VERSION", "__version__"]

__version__ = "0.1.0"

#: Version of the persisted pipeline schemas. Bumped when the contract changes.
SCHEMA_VERSION = "1.0.0"
