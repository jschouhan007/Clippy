"""Pipeline stage interfaces.

This module defines the contract shared by every concrete stage: a
:class:`PipelineStage` exposes a ``name``, a ``version`` and a ``run(ctx)``
method, and receives a :class:`PipelineContext` carrying shared state. Concrete
stages (ingest, transcription, vision, scoring, editing, rendering, QA) live in
their own modules and implement this interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings, get_settings


@dataclass
class PipelineContext:
    """Shared state passed to every :class:`PipelineStage`.

    ``artifacts`` is a free-form bag for stages to exchange intermediate values
    (e.g. a transcript object) without a rigid coupling to the orchestrator.

    ``database_url`` optionally overrides the SQLite URL used by
    :class:`~viralcut.workers.queue.StageQueue`; when ``None`` the
    settings-provided URL is used.
    """

    project_id: str
    source_path: Path
    source_hash: str
    cache: StageCache
    settings: Settings = field(default_factory=get_settings)
    artifacts: dict[str, Any] = field(default_factory=dict)
    database_url: str | None = None


@runtime_checkable
class Stage(Protocol):
    """Structural protocol implemented by all pipeline stages."""

    name: str
    version: str

    def run(self, ctx: PipelineContext) -> Any:  # pragma: no cover - protocol
        ...


class PipelineStage(ABC):
    """Base class for pipeline stages.

    A stage has a stable ``name`` (used in cache keys and stage status rows) and
    a ``version`` (bump when behaviour changes so the cache invalidates). The
    default :meth:`cache_key` ties a stage to a source and its params.
    """

    #: Unique, stable stage identifier (e.g. ``"transcribe"``).
    name: str = "stage"
    #: Semantic version of the stage implementation; bump to invalidate cache.
    version: str = "0.0.1"

    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        """Return parameters that affect this stage's output (for cache keys).

        Subclasses should override to include relevant params (model size,
        language, thresholds, ...). Defaults to an empty mapping.
        """
        return {}

    def cache_key(self, ctx: PipelineContext) -> Any:
        """Build the :class:`~viralcut.core.cache.CacheKey` for this stage."""
        from viralcut.core.cache import CacheKey

        return CacheKey.from_params(
            source_hash=ctx.source_hash,
            stage_name=self.name,
            stage_version=self.version,
            params=self.cache_params(ctx),
        )

    @abstractmethod
    def run(self, ctx: PipelineContext) -> Any:
        """Execute the stage and return its output.

        Implemented by each concrete stage (for example
        ``viralcut.transcription.stage.TranscriptionStage`` or
        ``viralcut.editing.stage.RenderStage``).
        """
        raise NotImplementedError
