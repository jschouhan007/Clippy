"""Tests for AI clickbait dialogue extraction, retention anchoring, and hook captions."""

from __future__ import annotations

from pathlib import Path

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.schemas import (
    CandidateClip,
    MediaInfo,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)
from viralcut.editing.stage import RenderStage
from viralcut.ingest.stage import IngestResult
from viralcut.intelligence.candidates import CandidateConfig
from viralcut.intelligence.clickbait import (
    distill_clickbait_caption,
    extract_dialogue_hooks,
    generate_clickbait_anchored_windows,
    score_clickbait_retention,
)
from viralcut.intelligence.segmenter import SegmentationConfig, segment_transcript
from viralcut.intelligence.stage import CandidateStage, RankResult, RankStage
from viralcut.projects.db import get_candidates, init_db, save_candidates, session_scope
from viralcut.transcription.stage import TranscriptResult
from viralcut.workers.stage import PipelineContext


def _timed_transcript(lines: list[tuple[str, float, float]]) -> Transcript:
    segments: list[TranscriptSegment] = []
    for seg_id, (text, start, end) in enumerate(lines):
        tokens = text.split()
        step = (end - start) / max(1, len(tokens))
        words = [
            TranscriptWord(
                text=tok,
                start=round(start + i * step, 3),
                end=round(start + (i + 1) * step, 3),
            )
            for i, tok in enumerate(tokens)
        ]
        segments.append(TranscriptSegment(id=seg_id, start=start, end=end, text=text, words=words))
    return Transcript(language="en", segments=segments)


def test_extract_dialogue_hooks_prefers_high_retention_lines() -> None:
    transcript = _timed_transcript(
        [
            ("Okay so yesterday morning we checked the calendar for meetings.", 0.0, 6.0),
            ("Then we walked down the hallway to grab coffee.", 6.2, 12.0),
            ("Nobody talks about how I lost $50,000 in 24 hours!", 12.5, 19.0),
            ("Wait until you hear the real reason they fired everyone.", 19.2, 26.0),
        ]
    )
    seg = segment_transcript(transcript, SegmentationConfig())
    hooks = extract_dialogue_hooks(seg, min_score=0.26)
    assert hooks
    top_texts = [h.text for h in hooks[:2]]
    assert any("$50,000" in t or "fired" in t for t in top_texts)
    assert all("grab coffee" not in h.text for h in hooks[:2])


def test_anchored_windows_start_on_clickbait_dialogue() -> None:
    transcript = _timed_transcript(
        [
            ("Hey guys welcome back today we wanted to cover a quick topic.", 0.0, 8.0),
            ("We sat down on Tuesday morning and reviewed some routine emails.", 8.2, 16.0),
            ("Stop doing this one thing because everybody gets it 100% wrong!", 16.5, 22.0),
            ("Last year I spent six months testing every setup and caught the real mistake.", 22.2, 30.0),
            ("That single change doubled our speed overnight.", 30.2, 35.0),
        ]
    )
    seg = segment_transcript(transcript, SegmentationConfig())
    windows, hooks = generate_clickbait_anchored_windows(
        seg,
        source_hash="cb-anchor",
        config=CandidateConfig(min_duration=15.0, max_duration=35.0, target_duration=20.0),
        media_duration=36.0,
    )
    assert hooks
    assert any(
        abs(w.start - 16.5) <= 0.35 and w.text.startswith("Stop doing")
        for w in windows
    )


def test_distill_clickbait_caption_strips_fillers_and_grounds_quotes() -> None:
    caption, highlights = distill_clickbait_caption(
        "Um yeah so nobody talks about the secret reason why 99% fail overnight! "
        "We also reviewed regular notes later."
    )
    assert caption
    assert not caption.startswith(("UM ", "YEAH ", "SO "))
    assert "NOBODY" in caption or "99%" in caption or "SECRET" in caption
    assert len(caption.split()) <= 8
    assert highlights
    assert "99%" in highlights[0] or "nobody" in highlights[0].lower()


def test_candidate_and_rank_stage_clickbait_mode_and_db_persistence(tmp_path: Path) -> None:
    src = tmp_path / "source.mp4"
    src.write_bytes(b"video")
    db_url = f"sqlite:///{tmp_path / 'clipcat.db'}"
    cache = StageCache(tmp_path / "cache")

    transcript = _timed_transcript(
        [
            ("Today we look at routine weekly planning sheets on the desk.", 0.0, 9.0),
            ("Next week has normal schedules and ordinary calendar invites.", 9.2, 18.0),
            ("Nobody tells you the truth about why 99% quit in 30 days!", 20.0, 28.0),
            ("Here is what happened after I lost $50,000 overnight and caught the mistake.", 28.2, 38.0),
        ]
    )

    settings = Settings(
        local_only=True,
        llm_provider="none",
        clip_count=1,
        target_clip_duration=18.0,
        clickbait_hooks=True,
        cache_dir=tmp_path / "cache",
        database_url=db_url,
    )
    ctx = PipelineContext(
        project_id="proj-cb-1",
        source_path=src,
        source_hash="hashcb01",
        cache=cache,
        database_url=db_url,
        settings=settings,
    )
    ctx.artifacts["ingest"] = IngestResult(
        media=MediaInfo(path=str(src), duration=40.0, width=1920, height=1080, has_audio=True),
        audio_path=tmp_path / "audio.wav",
    )
    ctx.artifacts["transcribe"] = TranscriptResult(transcript=transcript)

    cand_res = CandidateStage().run(ctx)
    assert cand_res.count >= 1
    assert any(c.hook_caption for c in cand_res.candidates)

    rank_res = RankStage().run(ctx)
    assert rank_res.count == 1
    winner = rank_res.candidates[0]
    assert "clickbait_hook" in winner.scores
    assert "retention_arc" in winner.scores
    assert winner.hook_caption
    assert winner.retention_highlights
    assert ("$50,000" in (winner.text or "")) or ("99%" in (winner.text or ""))

    init_db(db_url)
    with session_scope(db_url) as sess:
        from viralcut.projects.db import Project

        sess.add(Project(id="proj-cb-1", name="Test", source_path=str(src), source_hash="hashcb01"))
        sess.flush()
        save_candidates(sess, "proj-cb-1", rank_res.candidates)
        rows = list(get_candidates(sess, "proj-cb-1"))
    assert len(rows) == 1
    assert rows[0].topic == winner.hook_caption[:255]
    assert rows[0].warnings_json == winner.retention_highlights


def test_render_stage_burn_hook_uses_candidate_hook_caption_when_no_override(tmp_path: Path) -> None:
    src = tmp_path / "clip_src.mp4"
    src.write_bytes(b"fake")
    cache = StageCache(tmp_path / "cache")
    cand = CandidateClip(
        id="c1",
        start=0.0,
        end=16.0,
        text="Nobody tells you the truth about this mistake!",
        hook_caption="NOBODY TELLS YOU THE TRUTH!",
    )
    ctx = PipelineContext(
        project_id="proj-hook-burn",
        source_path=src,
        source_hash="hashhb01",
        cache=cache,
        settings=Settings(local_only=True, clickbait_hooks=True),
    )
    ctx.artifacts["ingest"] = IngestResult(
        media=MediaInfo(path=str(src), duration=20.0, width=1280, height=720, has_audio=False),
        audio_path=tmp_path / "audio.wav",
    )
    ctx.artifacts["rank"] = RankResult(candidates=[cand])

    stage = RenderStage(burn_hook=True, cache=cache)
    plan = stage._resolve_plan(ctx, cache)
    assert plan.clips[0].hook_text == "NOBODY TELLS YOU THE TRUTH!"
