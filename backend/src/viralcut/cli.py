"""Command-line interface for ViralCut AI.

Provides the ``viralcut`` console script:

* ``viralcut --version`` / ``viralcut version`` — print the package version.
* ``viralcut doctor`` — report resolved tools and directories.
* ``viralcut run <video>`` — run the full pipeline end-to-end: ingest →
  transcribe → candidate generation → ranking → edit plan → FFmpeg render →
  QA, then print a concise summary of the rendered (vertical ``1080x1920``)
  clips and their QA verdicts. Fully resumable: re-running an unchanged source
  skips every completed stage (including already-rendered clips).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from viralcut import __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="viralcut",
        description="ViralCut AI - local-first autonomous short-form video editing (foundation).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"viralcut {__version__}",
        help="Print the ViralCut AI version and exit.",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("version", help="Print the ViralCut AI version.")

    doctor = subparsers.add_parser(
        "doctor",
        help="Report detected external tools and resolved directories.",
    )
    doctor.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of a table.",
    )

    run = subparsers.add_parser(
        "run",
        help=(
            "Run the full pipeline (ingest → transcribe → candidates → rank → "
            "render → QA) on a video."
        ),
    )
    run.add_argument("video", help="Path to the source video file.")
    run.add_argument(
        "--clips",
        type=int,
        default=None,
        help="Target number of final clips (overrides VIRALCUT_CLIP_COUNT; default 5).",
    )
    run.add_argument(
        "--outdir",
        default=None,
        help="Directory for rendered clips (overrides VIRALCUT_EXPORTS_DIR).",
    )
    run.add_argument(
        "--captions",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Burn captions into rendered clips (default: on).",
    )
    run.add_argument(
        "--thumbnail",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Extract a representative thumbnail per clip (default: on).",
    )
    run.add_argument(
        "--preset",
        default=None,
        help="x264 preset (e.g. veryfast, medium); overrides the default.",
    )
    return parser


def _cmd_version() -> int:
    print(f"viralcut {__version__}")
    return 0


def _cmd_doctor(as_json: bool) -> int:
    from viralcut.core.config import get_settings
    from viralcut.core.doctor import detect_all, platform_summary
    from viralcut.core.logging import get_logger

    get_logger("cli.doctor")
    tools = detect_all()
    summary = platform_summary()
    settings = get_settings()

    directories = {
        "app_data": str(settings.resolved_app_data_dir()),
        "cache": str(settings.resolved_cache_dir()),
        "temp": str(settings.resolved_temp_dir()),
        "log": str(settings.resolved_log_dir()),
        "projects": str(settings.resolved_projects_dir()),
        "exports": str(settings.resolved_exports_dir()),
        "database": settings.resolved_database_url(),
    }

    if as_json:
        import json

        payload = {
            "viralcut_version": __version__,
            "platform": summary,
            "tools": [tool.as_dict() for tool in tools],
            "directories": directories,
            "local_only": settings.local_only,
        }
        print(json.dumps(payload, indent=2))
        return 0

    print(f"viralcut {__version__} - doctor")
    print("=" * 60)
    print("Platform")
    for key, value in summary.items():
        print(f"  {key:<12}: {value}")
    print()
    print("External tools")
    for tool in tools:
        if tool.present:
            print(f"  [ok]   {tool.name:<10} {tool.version}  ({tool.path})")
        else:
            print(f"  [MISS] {tool.name:<10} {tool.error or 'not found'}")
    print()
    print("Directories")
    for key, value in directories.items():
        print(f"  {key:<10}: {value}")
    print()
    print(f"Local-only mode: {settings.local_only}")
    return 0


def _cmd_run(
    video: str,
    clips: int | None,
    *,
    outdir: str | None = None,
    captions: bool = True,
    thumbnail: bool = True,
    preset: str | None = None,
) -> int:
    """Run the full pipeline (ingest → transcribe → candidates → rank → render → QA)."""
    from pathlib import Path

    from viralcut.core.cache import StageCache
    from viralcut.core.config import get_settings
    from viralcut.core.hashing import hash_file
    from viralcut.core.logging import get_logger
    from viralcut.editing.render import RenderConfig
    from viralcut.editing.stage import RenderResult, RenderStage
    from viralcut.ingest.stage import IngestResult, IngestStage
    from viralcut.intelligence.stage import (
        CandidateResult,
        CandidateStage,
        RankResult,
        RankStage,
    )
    from viralcut.projects.db import (
        create_project,
        get_project_by_source_hash,
        init_db,
        session_scope,
    )
    from viralcut.quality.stage import QAResult, QAStage
    from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
    from viralcut.workers.stage import PipelineContext

    logger = get_logger("cli.run")
    settings = get_settings()

    source = Path(video)
    if not source.is_file():
        print(f"error: source video not found: {source}", file=sys.stderr)
        return 2

    logger.info(
        "Received request to process '%s' (clips=%s, captions=%s, thumbnail=%s)",
        source,
        clips,
        captions,
        thumbnail,
    )

    source_hash = hash_file(source)
    database_url = settings.resolved_database_url()
    init_db(database_url)
    with session_scope(database_url) as session:
        existing = get_project_by_source_hash(session, source_hash)
        if existing is not None:
            project_id = existing.id
            logger.info("Reusing project %s for unchanged source (resume)", project_id)
        else:
            project = create_project(
                session,
                name=source.stem,
                source_path=str(source.resolve()),
                source_hash=source_hash,
            )
            project_id = project.id

    cache = StageCache(settings.resolved_cache_dir())
    ctx = PipelineContext(
        project_id=project_id,
        source_path=source.resolve(),
        source_hash=source_hash,
        cache=cache,
        database_url=database_url,
    )

    print("=" * 60)
    print(f"viralcut run: {source.name}")
    print("=" * 60)
    print(f"project_id : {project_id}")
    print(f"source_hash: {source_hash[:16]}...")
    print()

    render_result: RenderResult | None = None
    qa_result: QAResult | None = None

    try:
        ingest_stage = IngestStage()
        ingest_result = ingest_stage.run(ctx)
        if not isinstance(ingest_result, IngestResult):  # pragma: no cover - defensive
            raise RuntimeError("ingest stage returned an unexpected result")
        media = ingest_result.media
        print("[ingest] " + ("skipped (cached)" if ingest_result.skipped else "done"))
        print(f"  duration    : {media.duration:.2f}s")
        print(f"  resolution  : {media.width}x{media.height}")
        print(f"  fps         : {media.fps}")
        print(f"  video codec : {media.codec}")
        print(f"  audio       : {media.audio_codec} ({media.channel_layout})")
        print(f"  rotation    : {media.rotation}  vfr: {media.is_vfr}")
        print(f"  audio file  : {ingest_result.audio_path}")
        print(f"  cache key   : {ingest_stage.cache_key(ctx).digest()}")
        print()

        transcribe_stage = TranscriptionStage()
        transcript_result = transcribe_stage.run(ctx)
        if not isinstance(transcript_result, TranscriptResult):  # pragma: no cover - defensive
            raise RuntimeError("transcription stage returned an unexpected result")
        transcript = transcript_result.transcript
        print("[transcribe] " + ("skipped (cached)" if transcript_result.skipped else "done"))
        print(f"  language    : {transcript.language}")
        print(f"  model       : {transcript.model}")
        print(f"  segments    : {transcript_result.segment_count}")
        print(f"  words       : {transcript_result.word_count}")
        print(f"  cache key   : {transcribe_stage.cache_key(ctx).digest()}")
        print()

        candidate_stage = CandidateStage()
        candidate_result = candidate_stage.run(ctx)
        if not isinstance(candidate_result, CandidateResult):  # pragma: no cover - defensive
            raise RuntimeError("candidate stage returned an unexpected result")
        print("[candidates] " + ("skipped (cached)" if candidate_result.skipped else "done"))
        print(f"  topic units : {candidate_result.unit_count}")
        print(f"  candidates  : {candidate_result.count}")
        print(f"  cache key   : {candidate_stage.cache_key(ctx).digest()}")
        print()

        if clips is not None:
            settings = settings.model_copy(update={"clip_count": max(1, int(clips))})
            ctx.settings = settings
        rank_stage = RankStage()
        rank_result = rank_stage.run(ctx)
        if not isinstance(rank_result, RankResult):  # pragma: no cover - defensive
            raise RuntimeError("rank stage returned an unexpected result")
        ranked = sorted(
            rank_result.candidates,
            key=lambda candidate: candidate.scores.get("final", 0.0),
            reverse=True,
        )
        print("[rank] " + ("skipped (cached)" if rank_result.skipped else "done"))
        scoring_path = "LLM + rules" if rank_result.llm_used else "rules (deterministic)"
        print(f"  scoring path: {scoring_path}")
        if rank_result.llm_used:
            print(f"  llm coverage: {rank_result.llm_coverage} candidate(s)")
        elif rank_result.llm_reason:
            print(f"  llm note    : {rank_result.llm_reason}")
        print(f"  selected    : {rank_result.count} clip(s)")
        print(f"  cache key   : {rank_stage.cache_key(ctx).digest()}")
        print()

        print("Ranked candidates")
        if not ranked:
            print("  (none — the source may be too short or contain no speech)")
        for position, candidate in enumerate(ranked, start=1):
            duration = candidate.end - candidate.start
            score = candidate.scores.get("final", 0.0)
            snippet = (candidate.text or "").strip()
            if len(snippet) > 60:
                snippet = snippet[:57] + "..."
            print(
                f"  {position}. [{candidate.start:7.2f} - {candidate.end:7.2f}s]"
                f" {duration:5.1f}s  score={score:.3f}  {snippet}"
            )
        print()
        exports_dir = Path(outdir) if outdir else settings.resolved_exports_dir()
        render_kwargs: dict[str, Any] = {}
        if preset:
            render_kwargs["preset"] = preset
        render_config = RenderConfig(
            burn_captions=bool(captions),
            thumbnail=bool(thumbnail),
            **render_kwargs,
        )
        render_stage = RenderStage(
            render_config=render_config,
            captions=bool(captions),
            thumbnails=bool(thumbnail),
            exports_dir=exports_dir,
        )
        render_result = render_stage.run(ctx)
        if not isinstance(render_result, RenderResult):  # pragma: no cover - defensive
            raise RuntimeError("render stage returned an unexpected result")
        print("[render] " + ("skipped (cached)" if render_result.skipped else "done"))
        print(f"  clips       : {render_result.count}")
        print(f"  exports dir : {render_result.exports_dir}")
        print(f"  cache key   : {render_stage.cache_key(ctx).digest()}")
        print()

        qa_stage = QAStage(
            render_config=render_config,
            exports_dir=exports_dir,
            require_captions=bool(captions),
        )
        qa_result = qa_stage.run(ctx)
        if not isinstance(qa_result, QAResult):  # pragma: no cover - defensive
            raise RuntimeError("QA stage returned an unexpected result")
        print("[qa] " + ("skipped (cached)" if qa_result.skipped else "done"))
        print(f"  clips passed: {qa_result.count - qa_result.failed_count}/{qa_result.count}")
        if qa_result.report_path:
            print(f"  report      : {qa_result.report_path}")
        print(f"  cache key   : {qa_stage.cache_key(ctx).digest()}")
        print()

        print("Rendered clips")
        if not render_result.clips:
            print("  (none — the source may be too short or contain no speech)")
        verdicts = {summary.clip_id: summary.passed for summary in qa_result.clips}
        for position, clip in enumerate(render_result.clips, start=1):
            verdict = "PASS" if verdicts.get(clip.clip_id, False) else "FAIL"
            print(
                f"  {position}. {Path(clip.output_path).name}  "
                f"[{clip.in_point:7.2f} - {clip.out_point:7.2f}s] "
                f"{clip.duration:5.1f}s  "
                f"{render_config.width}x{render_config.height}  QA:{verdict}"
            )
        print()
        if not qa_result.passed:
            print("WARNING: one or more clips failed QA (see the report above).")
            print()
    except Exception as exc:  # surfaced cleanly with a non-zero exit code
        print(f"error: {exc}", file=sys.stderr)
        logger.error("Pipeline failed: %s", exc)
        return 1

    if render_result is None or qa_result is None:  # pragma: no cover - defensive
        print("error: pipeline produced no render/QA result", file=sys.stderr)
        return 1

    print("Summary")
    print(f"  output folder: {render_result.exports_dir}")
    print(f"  clips        : {render_result.count}")
    print(f"  qa           : {'PASS' if qa_result.passed else 'FAIL'}")
    print()
    print("Artifacts")
    print(f"  cache dir    : {settings.resolved_cache_dir()}")
    print(f"  database     : {database_url}")
    if qa_result.report_path:
        print(f"  qa report    : {qa_result.report_path}")
    return 0 if qa_result.passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point. Returns a process exit code."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse exits for ``--version`` / ``-h``; surface the code cleanly.
        return int(exc.code) if exc.code is not None else 0

    if args.command == "version":
        return _cmd_version()
    if args.command == "doctor":
        return _cmd_doctor(args.json)
    if args.command == "run":
        return _cmd_run(
            args.video,
            args.clips,
            outdir=args.outdir,
            captions=args.captions,
            thumbnail=args.thumbnail,
            preset=args.preset,
        )

    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
