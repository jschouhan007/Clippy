"""QA pipeline stage: validate rendered clips and persist a report artifact.

:class:`QAStage` (``name="qa"``) runs :func:`viralcut.quality.validator.validate_clip`
over every rendered clip, aggregates the per-clip
:class:`~viralcut.core.schemas.QAReport` objects into a single batch report, writes
that report as a JSON artifact into both the stage cache and the exports
directory, and records an overall pass/fail summary. It is resumable: a completed
run is skipped via the stage queue + cache.

QA failures never delete output; they are reported so a user (or the CLI) can see
exactly which clips failed and why.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import ViralCutError
from viralcut.core.logging import get_logger
from viralcut.core.schemas import QAReport
from viralcut.editing.render import RenderConfig
from viralcut.editing.stage import RenderResult, RenderStage
from viralcut.projects.db import init_db
from viralcut.quality.validator import QASpec, validate_clip
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext, PipelineStage

__all__ = ["QAClipSummary", "QAResult", "QAStage"]

_logger = get_logger("quality.stage")


class QAClipSummary(BaseModel):
    """Aggregated QA outcome for one rendered clip."""

    model_config = ConfigDict(extra="forbid")

    clip_id: str
    path: str
    passed: bool
    fatal_failures: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    report: QAReport

    @property
    def details(self) -> dict[str, str]:
        """Convenience accessor forwarding :attr:`QAReport.details`."""
        return dict(self.report.details or {})


class QAResult(BaseModel):
    """Outcome of the QA stage across all clips."""

    model_config = ConfigDict(extra="forbid")

    clips: list[QAClipSummary] = Field(default_factory=list)
    passed: bool = False
    report_path: str | None = None
    skipped: bool = False

    @property
    def count(self) -> int:
        return len(self.clips)

    @property
    def failed_count(self) -> int:
        return sum(1 for clip in self.clips if not clip.passed)


class QAStage(PipelineStage):
    """Validate rendered clips and write a QA report artifact."""

    name = "qa"
    version = "1.0.0"

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
        render_config: RenderConfig | None = None,
        require_captions: bool | None = None,
        exports_dir: Path | None = None,
        force: bool = False,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url
        self._render_config_override = render_config
        self._require_captions = require_captions
        self._exports_dir = exports_dir
        self._force = force

    # -- resolution helpers ------------------------------------------------
    def _resolve_settings(self, ctx: PipelineContext) -> Settings:
        return self._settings or ctx.settings

    def _cache_for(self, ctx: PipelineContext) -> StageCache:
        return self._cache or ctx.cache

    def _database_url_for(self, ctx: PipelineContext) -> str | None:
        return self._database_url or ctx.database_url

    def _exports_dir_for(self, ctx: PipelineContext) -> Path:
        if self._exports_dir is not None:
            return Path(self._exports_dir)
        return self._resolve_settings(ctx).resolved_exports_dir()

    def _render_config(self) -> RenderConfig:
        return self._render_config_override or RenderConfig()

    def _captions_required(self, render_result: RenderResult) -> bool:
        if self._require_captions is not None:
            return self._require_captions
        return any(clip.caption_ass for clip in render_result.clips)

    def _resolve_render(self, ctx: PipelineContext, cache: StageCache) -> RenderResult:
        existing = ctx.artifacts.get("render")
        if isinstance(existing, RenderResult):
            return existing
        render_stage = RenderStage(
            cache=cache,
            settings=self._resolve_settings(ctx),
            database_url=self._database_url_for(ctx),
            render_config=self._render_config_override,
            captions=(True if self._require_captions is None else bool(self._require_captions)),
            exports_dir=self._exports_dir,
        )
        cached = cache.get(render_stage.cache_key(ctx))
        if isinstance(cached, dict) and cached.get("clips") is not None:
            return RenderResult.model_validate(cached)
        raise ViralCutError(
            "No rendered clips available; run the render stage before QA."
        )

    # -- cache params ------------------------------------------------------
    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        render = self._render_config()
        return {
            "width": render.width,
            "height": render.height,
            "require_captions": self._require_captions,
        }

    # -- main --------------------------------------------------------------
    def run(self, ctx: PipelineContext) -> QAResult:
        """Validate rendered clips; resumable via cache + stage queue."""
        database_url = self._database_url_for(ctx)
        init_db(database_url)
        cache = self._cache_for(ctx)
        key = self.cache_key(ctx)
        queue = StageQueue(ctx.project_id, ctx.source_hash, database_url=database_url)

        if (
            not self._force
            and queue.is_done(self.name, self.version)
            and cache.exists(key)
        ):
            cached = cache.get(key)
            if isinstance(cached, dict):
                _logger.info("QA: skipping (already done) for %s", ctx.project_id)
                result = QAResult.model_validate(cached)
                result.skipped = True
                ctx.artifacts["qa"] = result
                return result

        render_result = self._resolve_render(ctx, cache)
        render_config = self._render_config()
        exports_dir = self._exports_dir_for(ctx)
        require_captions = self._captions_required(render_result)

        queue.mark_running(self.name, self.version)
        try:
            summaries: list[QAClipSummary] = []
            for clip in render_result.clips:
                spec = QASpec(
                    clip_id=clip.clip_id,
                    expected_width=render_config.width,
                    expected_height=render_config.height,
                    expected_duration=clip.duration,
                    require_audio=clip.has_audio,
                    require_captions=require_captions and bool(clip.caption_ass),
                    caption_path=clip.caption_ass,
                    expected_fps=render_config.fps,
                    check_black_frames=True,
                )
                report = validate_clip(clip.output_path, spec=spec)
                summaries.append(self._summarise(clip.clip_id, clip.output_path, report))

            passed = all(summary.passed for summary in summaries) and bool(summaries)
            result = QAResult(clips=summaries, passed=passed)

            report_path = self._write_report(ctx, exports_dir, result)
            result.report_path = str(report_path)

            cache.set(key, result.model_dump(mode="json"))
        except Exception as exc:
            queue.mark_failed(self.name, self.version, str(exc))
            raise

        queue.mark_done(self.name, self.version)
        ctx.artifacts["qa"] = result
        _logger.info(
            "QA: %d/%d clips passed (%d failed)",
            result.count - result.failed_count,
            result.count,
            result.failed_count,
        )
        return result

    def _summarise(self, clip_id: str, path: str, report: QAReport) -> QAClipSummary:
        fatal_failures = [
            check.name for check in report.checks if not check.passed and check.fatal
        ]
        warnings = [
            check.name for check in report.checks if not check.passed and not check.fatal
        ]
        return QAClipSummary(
            clip_id=clip_id,
            path=str(path),
            passed=report.passed,
            fatal_failures=fatal_failures,
            warnings=warnings,
            report=report,
        )

    def _write_report(
        self, ctx: PipelineContext, exports_dir: Path, result: QAResult
    ) -> Path:
        from viralcut.core.paths import sanitize_name

        safe_project = sanitize_name(ctx.project_id, fallback="project")
        report_dir = Path(exports_dir) / safe_project
        report_dir.mkdir(parents=True, exist_ok=True)
        report_path = report_dir / "qa_report.json"
        payload = result.model_dump(mode="json")
        with open(report_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        return report_path
