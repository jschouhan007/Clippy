"""Tests for the intelligence layer (segmentation, candidates, scoring, LLM, diversity).

Everything here is deterministic and fully offline by default: the LLM router is
exercised with an injected fake client, so no network call is ever made. A single
opt-in ``integration`` test is gated behind ``VIRALCUT_LLM_PROVIDER``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from viralcut.core.cache import StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import ViralCutError
from viralcut.core.schemas import CandidateClip, Transcript, TranscriptSegment, TranscriptWord
from viralcut.intelligence.candidates import (
    HARD_MAX_DURATION,
    CandidateConfig,
    generate_candidates,
    snap_to_words,
    windows_to_clips,
)
from viralcut.intelligence.diversity import (
    DiversityConfig,
    jaccard_similarity,
    overlap_ratio,
    select_diverse,
)
from viralcut.intelligence.llm import (
    PROMPT_VERSION,
    CandidateExcerpt,
    LLMJudgement,
    LLMRouter,
    _extract_json,
    build_request,
    candidate_set_hash,
)
from viralcut.intelligence.scoring import CandidateScorer, ScoringPath
from viralcut.intelligence.scoring_rules import (
    TEXT_FEATURE_NAMES,
    RuleScorer,
    RuleWeights,
)
from viralcut.intelligence.segmenter import (
    SegmentationConfig,
    SegmentationResult,
    TextUnit,
    WordToken,
    segment_transcript,
)
from viralcut.intelligence.stage import CandidateResult, CandidateStage, RankResult, RankStage
from viralcut.projects.db import create_project, get_candidates, init_db, session_scope
from viralcut.transcription.stage import TranscriptResult
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext

# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------

_WORD_SECONDS = 0.45
_WORD_GAP = 0.05


def _clip(clip_id: str, start: float, end: float, text: str) -> CandidateClip:
    return CandidateClip(id=clip_id, start=start, end=end, text=text)


def _make_words(tokens: list[str], *, start: float = 0.0) -> list[TranscriptWord]:
    words: list[TranscriptWord] = []
    cursor = start
    for token in tokens:
        words.append(TranscriptWord(text=token, start=cursor, end=cursor + _WORD_SECONDS))
        cursor += _WORD_SECONDS + _WORD_GAP
    return words


def _make_transcript(sentences: list[str]) -> Transcript:
    segments: list[TranscriptSegment] = []
    cursor = 0.0
    for index, sentence in enumerate(sentences):
        words = _make_words(sentence.split(), start=cursor)
        segments.append(
            TranscriptSegment(
                id=index,
                start=words[0].start,
                end=words[-1].end,
                text=sentence,
                words=words,
            )
        )
        cursor = words[-1].end + _WORD_GAP
    return Transcript(language="en", segments=segments)


def _sentences(count: int, words_each: int) -> list[str]:
    return [
        " ".join(f"s{i}w{j}" for j in range(words_each)) + "." for i in range(count)
    ]


def _flat_segmentation(count: int, *, step: float = 0.5) -> SegmentationResult:
    words = [
        WordToken(index=i, text=f"w{i}", start=i * step, end=i * step + step * 0.9)
        for i in range(count)
    ]
    unit = TextUnit(
        id=0,
        start=words[0].start,
        end=words[-1].end,
        text=" ".join(w.text for w in words),
        word_indices=tuple(range(count)),
        sentence_count=1,
        ends_sentence=True,
    )
    return SegmentationResult(words=words, units=[unit])


# ---------------------------------------------------------------------------
# Segmenter
# ---------------------------------------------------------------------------

def test_segmenter_is_deterministic() -> None:
    transcript = _make_transcript(["Hello there friend.", "This is another one."])
    first = segment_transcript(transcript)
    second = segment_transcript(transcript)
    assert first.words == second.words
    assert first.units == second.units


def test_segmenter_groups_sentences_into_units() -> None:
    transcript = _make_transcript(["Hello there friend.", "This is another one."])
    result = segment_transcript(transcript)
    assert result.word_count == 7
    # Sentences are grouped into topic units; the default budget keeps both
    # sentences together but the unit records that it holds two sentences.
    assert result.unit_count == 1
    assert result.units[0].sentence_count == 2
    assert result.units[0].word_indices == (0, 1, 2, 3, 4, 5, 6)
    assert result.units[0].ends_sentence is True


def test_segmenter_merges_tiny_units() -> None:
    transcript = _make_transcript(["Hello there friend.", "Bye."])
    result = segment_transcript(transcript)
    # The one-word "Bye." sentence is merged into the preceding unit.
    assert result.unit_count == 1
    assert result.units[0].num_words == 4


def test_segmenter_respects_word_budget() -> None:
    transcript = _make_transcript(["one two.", "three four.", "five six."])
    default = segment_transcript(transcript)
    assert default.unit_count == 1  # the default budget merges all three
    budgeted = segment_transcript(transcript, SegmentationConfig(max_unit_words=5))
    assert budgeted.unit_count == 2  # the third sentence breaks the budget


def test_segmenter_synthesises_words_when_missing() -> None:
    segment = TranscriptSegment(id=0, start=0.0, end=1.0, text="alpha beta gamma")
    transcript = Transcript(language="en", segments=[segment])
    result = segment_transcript(transcript)
    assert result.word_count == 3
    assert result.units[0].num_words == 3


# ---------------------------------------------------------------------------
# Candidate generation + snapping
# ---------------------------------------------------------------------------

def test_snap_to_words_returns_none_for_empty_words() -> None:
    assert snap_to_words(0.0, 1.0, [], CandidateConfig()) is None


def test_snap_to_words_never_cuts_mid_word() -> None:
    words = _make_words(["a", "b", "c", "d", "e"])
    config = CandidateConfig(lead_padding=0.15, tail_padding=0.2)
    snapped = snap_to_words(words[1].start + 0.05, words[3].end - 0.05, words, config)
    assert snapped is not None
    snapped_start, snapped_end, first, last = snapped
    assert first == 1
    assert last == 3
    assert words[first].start - config.lead_padding <= snapped_start <= words[first].start
    assert words[last].end <= snapped_end <= words[last + 1].start


def test_snap_padding_is_bounded_by_neighbouring_words() -> None:
    words = _make_words(["a", "b", "c", "d", "e", "f"])
    config = CandidateConfig(lead_padding=5.0, tail_padding=5.0)
    snapped = snap_to_words(words[2].start + 0.05, words[4].end - 0.05, words, config)
    assert snapped is not None
    snapped_start, snapped_end, first, last = snapped
    # Padding is clamped so it never crosses the previous / next word boundary.
    assert snapped_start >= words[first - 1].end
    assert snapped_end <= words[last + 1].start


def test_generate_candidates_is_deterministic() -> None:
    transcript = _make_transcript(["one two three four.", "five six seven eight."])
    segmentation = segment_transcript(transcript)
    config = CandidateConfig(min_duration=1.0, max_duration=3.0, absolute_min_duration=1.0)
    first = generate_candidates(segmentation, source_hash="abc", config=config)
    second = generate_candidates(segmentation, source_hash="abc", config=config)
    assert [w.id for w in first] == [w.id for w in second]
    assert first


def test_generate_candidates_enforces_hard_max_duration() -> None:
    segmentation = _flat_segmentation(200, step=0.5)  # ~100s of speech
    config = CandidateConfig(min_duration=15.0, max_duration=50.0)
    windows = generate_candidates(segmentation, source_hash="long", config=config)
    assert windows
    assert all(window.duration < HARD_MAX_DURATION for window in windows)


def test_windows_to_clips_leaves_scores_empty() -> None:
    segmentation = _flat_segmentation(40, step=0.5)
    config = CandidateConfig(min_duration=2.0, max_duration=10.0, absolute_min_duration=2.0)
    windows = generate_candidates(segmentation, source_hash="x", config=config)
    clips = windows_to_clips(windows)
    assert len(clips) == len(windows)
    assert all(clip.scores == {} for clip in clips)
    assert clips[0].id == windows[0].id


# ---------------------------------------------------------------------------
# Rule scorer
# ---------------------------------------------------------------------------

def test_rule_weights_are_normalised() -> None:
    weights = RuleWeights()
    # 0.95 because the blueprint's 0.05 visual weight is reserved for a later
    # vision stage (transcript-only scoring here).
    assert weights.additive_total() == pytest.approx(0.95)
    assert "hook" in TEXT_FEATURE_NAMES
    assert "filler_penalty" in TEXT_FEATURE_NAMES


def test_rule_scorer_is_deterministic() -> None:
    candidate = _clip("c", 0.0, 20.0, "Here is why this is useful information.")
    scorer = RuleScorer()
    first = scorer.score(candidate)
    second = scorer.score(candidate)
    assert first.sub_scores == second.sub_scores
    assert first.combined == second.combined
    assert first.rationale == second.rationale


def test_rule_scorer_bounds_all_scores() -> None:
    candidate = _clip("c", 0.0, 30.0, "Some ordinary words in a normal sentence.")
    score = RuleScorer().score(candidate)
    assert 0.0 <= score.combined <= 1.0
    assert all(0.0 <= value <= 1.0 for value in score.sub_scores.values())


def test_rule_scorer_rewards_strong_hook() -> None:
    scorer = RuleScorer()
    strong = scorer.score(_clip("a", 0.0, 10.0, "Here's why this matters so much."))
    weak = scorer.score(_clip("b", 0.0, 10.0, "and then we continued with the plan."))
    assert strong.sub_scores["hook"] > weak.sub_scores["hook"]


def test_rule_scorer_length_fit_peaks_near_ideal() -> None:
    scorer = RuleScorer()
    ideal = scorer.score(_clip("a", 0.0, 30.0, "some words here now"))
    too_long = scorer.score(_clip("b", 0.0, 58.0, "some words here now"))
    assert ideal.sub_scores["length_fit"] > too_long.sub_scores["length_fit"]


def test_rule_scorer_flags_filler() -> None:
    score = RuleScorer().score(_clip("f", 0.0, 10.0, "um you know like basically um uh actually"))
    assert "filler_heavy" in score.flags


# ---------------------------------------------------------------------------
# Diversity / overlap
# ---------------------------------------------------------------------------

def test_overlap_ratio_and_jaccard() -> None:
    a = _clip("a", 0.0, 10.0, "alpha beta")
    b = _clip("b", 5.0, 15.0, "gamma delta")
    assert overlap_ratio(a, b) == pytest.approx(0.5)
    assert jaccard_similarity("a b c", "a b c") == pytest.approx(1.0)
    assert jaccard_similarity("a b", "c d") == pytest.approx(0.0)


def test_select_diverse_respects_top_n() -> None:
    candidates = [
        _clip(f"c{i}", i * 100.0, i * 100.0 + 20.0, f"unique text number {i}") for i in range(5)
    ]
    result = select_diverse(candidates, DiversityConfig(top_n=2))
    assert result.count == 2
    assert len(result.rejected_ids) == 3


def test_select_diverse_rejects_temporal_overlap() -> None:
    a = _clip("a", 0.0, 20.0, "alpha beta gamma delta epsilon zeta eta theta")
    b = _clip("b", 1.0, 21.0, "alpha beta gamma delta epsilon zeta eta theta")
    result = select_diverse([a, b], DiversityConfig(top_n=5))
    assert result.count == 1


def test_select_diverse_rejects_similar_text() -> None:
    text = "the quick brown fox jumps over the lazy dog once again"
    a = _clip("a", 0.0, 20.0, text)
    b = _clip("b", 100.0, 120.0, text)
    result = select_diverse([a, b], DiversityConfig(top_n=5))
    assert result.count == 1


def test_select_diverse_is_deterministic() -> None:
    candidates = [
        _clip(f"c{i}", i * 50.0, i * 50.0 + 20.0, f"distinct content {i}") for i in range(4)
    ]
    first = select_diverse(candidates, DiversityConfig(top_n=3))
    second = select_diverse(candidates, DiversityConfig(top_n=3))
    assert [c.id for c in first.selected] == [c.id for c in second.selected]


def test_select_diverse_zero_top_n() -> None:
    candidates = [_clip("c0", 0.0, 10.0, "x")]
    result = select_diverse(candidates, DiversityConfig(top_n=0))
    assert result.count == 0
    assert result.rejected_ids == ["c0"]


# ---------------------------------------------------------------------------
# LLM router (fake client only; never network)
# ---------------------------------------------------------------------------

_VALID_RESPONSE = (
    '{"scores":[{"index":0,"score":0.9,"hook_quality":0.8,"clarity":0.7,'
    '"emotion":0.3,"value":0.6,"label":"hook","reason":"strong opener"}]}'
)


class _FakeClient:
    """Records calls and returns (or raises) a canned response."""

    def __init__(self, response: str | Exception) -> None:
        self.response = response
        self.calls = 0

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        self.calls += 1
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _remote_router(client: _FakeClient, *, local_only: bool) -> LLMRouter:
    return LLMRouter(
        provider="openai-compatible",
        model="test-model",
        base_url="http://localhost:1234/v1",
        api_key="secret",
        local_only=local_only,
        client_factory=lambda: client,
    )


def test_extract_json_tolerates_code_fence() -> None:
    assert _extract_json('```json\n{"scores": []}\n```') == '{"scores": []}'


def test_build_request_uses_indices_and_text_only() -> None:
    excerpts = [
        CandidateExcerpt(index=0, text="Hello world"),
        CandidateExcerpt(index=1, text="Again now"),
    ]
    system, user = build_request(excerpts)
    assert "[0] Hello world" in user
    assert "[1] Again now" in user
    assert "timestamp" in system.lower()


def test_candidate_set_hash_is_order_independent() -> None:
    a = [CandidateExcerpt(index=0, text="x"), CandidateExcerpt(index=1, text="y")]
    b = [CandidateExcerpt(index=1, text="y"), CandidateExcerpt(index=0, text="x")]
    assert candidate_set_hash(a) == candidate_set_hash(b)


def test_prompt_version_is_exposed() -> None:
    assert LLMRouter.prompt_version == PROMPT_VERSION


def test_router_unavailable_reasons() -> None:
    assert "disabled" in (LLMRouter(provider="none").unavailability_reason() or "")
    incomplete = LLMRouter(provider="openai-compatible", model="m")
    assert incomplete.unavailability_reason() is not None
    assert LLMRouter(provider="bogus").unavailability_reason() is not None


def test_local_only_blocks_remote_without_network() -> None:
    client = _FakeClient(_VALID_RESPONSE)
    router = _remote_router(client, local_only=True)
    assert router.unavailability_reason() is not None
    candidates = [_clip("c0", 0.0, 10.0, "Hello world")]
    assert router.judge(candidates) is None
    assert client.calls == 0  # the client was never even constructed


def test_judge_parses_valid_response() -> None:
    client = _FakeClient(_VALID_RESPONSE)
    router = _remote_router(client, local_only=False)
    candidates = [_clip("c0", 0.0, 10.0, "Hello world")]
    judgement = router.judge(candidates)
    assert isinstance(judgement, LLMJudgement)
    assert judgement.scores[0].score == pytest.approx(0.9)
    assert judgement.by_index()[0].label == "hook"
    assert client.calls == 1


def test_judge_returns_none_on_invalid_json() -> None:
    router = _remote_router(_FakeClient("not json at all"), local_only=False)
    assert router.judge([_clip("c0", 0.0, 10.0, "Hello")]) is None


def test_judge_returns_none_on_schema_violation() -> None:
    bad = '{"scores":[{"index":0,"score":2.0}]}'  # score must be <= 1
    router = _remote_router(_FakeClient(bad), local_only=False)
    assert router.judge([_clip("c0", 0.0, 10.0, "Hello")]) is None


def test_judge_returns_none_on_client_error() -> None:
    router = _remote_router(_FakeClient(RuntimeError("boom")), local_only=False)
    assert router.judge([_clip("c0", 0.0, 10.0, "Hello")]) is None


def test_judge_returns_none_for_empty_candidates() -> None:
    router = _remote_router(_FakeClient(_VALID_RESPONSE), local_only=False)
    assert router.judge([]) is None


# ---------------------------------------------------------------------------
# Scoring orchestration
# ---------------------------------------------------------------------------

def test_scoring_rules_only_without_router() -> None:
    scorer = CandidateScorer(router=None)
    outcome = scorer.score([_clip("c0", 0.0, 20.0, "A complete sentence of value.")])
    assert outcome.path is ScoringPath.RULES
    assert outcome.llm_used is False
    assert outcome.llm_reason is not None
    assert outcome.candidates[0].scores["final"] == pytest.approx(
        outcome.candidates[0].scores["rule"]
    )


def test_scoring_local_only_falls_back_to_rules() -> None:
    client = _FakeClient(_VALID_RESPONSE)
    scorer = CandidateScorer(router=_remote_router(client, local_only=True))
    outcome = scorer.score([_clip("c0", 0.0, 20.0, "A complete sentence of value.")])
    assert outcome.path is ScoringPath.RULES
    assert client.calls == 0


def test_scoring_merges_llm_judgement() -> None:
    client = _FakeClient(_VALID_RESPONSE)
    scorer = CandidateScorer(router=_remote_router(client, local_only=False))
    outcome = scorer.score([_clip("c0", 0.0, 20.0, "Hello world of insight.")])
    assert outcome.path is ScoringPath.LLM
    assert outcome.llm_used is True
    assert outcome.llm_coverage == 1
    enriched = outcome.candidates[0]
    assert enriched.scores["llm_score"] == pytest.approx(0.9)
    assert enriched.rationale is not None and "llm(" in enriched.rationale


def test_scoring_uses_cache_for_repeat_runs(tmp_path: Path) -> None:
    client = _FakeClient(_VALID_RESPONSE)
    scorer = CandidateScorer(
        router=_remote_router(client, local_only=False),
        cache=StageCache(tmp_path / "cache"),
    )
    candidates = [_clip("c0", 0.0, 20.0, "Hello world of insight.")]
    first = scorer.score(candidates)
    assert first.llm_used is True
    assert client.calls == 1
    second = scorer.score(candidates)
    assert second.llm_used is True
    assert client.calls == 1  # served from the cache, no second call


# ---------------------------------------------------------------------------
# Stage integration (candidate generation + ranking)
# ---------------------------------------------------------------------------

def _project(tmp_path: Path, source_hash: str) -> tuple[str, str]:
    database_url = f"sqlite:///{(tmp_path / 'viralcut.db').as_posix()}"
    init_db(database_url)
    with session_scope(database_url) as session:
        project = create_project(
            session, name="p", source_path="video.mp4", source_hash=source_hash
        )
        project_id = project.id
    return database_url, project_id


def _ctx_for(
    tmp_path: Path,
    database_url: str,
    project_id: str,
    source_hash: str,
    *,
    transcript: Transcript | None = None,
) -> PipelineContext:
    settings = Settings(
        app_data_dir=tmp_path / "appdata",
        cache_dir=tmp_path / "cache",
        local_only=True,
        llm_provider="none",
    )
    ctx = PipelineContext(
        project_id=project_id,
        source_path=tmp_path / "video.mp4",
        source_hash=source_hash,
        cache=StageCache(settings.resolved_cache_dir()),
        settings=settings,
        database_url=database_url,
    )
    if transcript is not None:
        ctx.artifacts["transcribe"] = TranscriptResult(transcript=transcript)
    return ctx


def _candidate_stage() -> CandidateStage:
    return CandidateStage(
        segment_config=SegmentationConfig(max_unit_words=8),
        candidate_config=CandidateConfig(
            min_duration=2.0, max_duration=10.0, absolute_min_duration=2.0
        ),
    )


def _sample_transcript() -> Transcript:
    return _make_transcript(_sentences(4, 8))


def test_candidate_stage_generates_and_persists(tmp_path: Path) -> None:
    source_hash = "hash-cand"
    database_url, project_id = _project(tmp_path, source_hash)
    ctx = _ctx_for(tmp_path, database_url, project_id, source_hash, transcript=_sample_transcript())

    result = _candidate_stage().run(ctx)
    assert isinstance(result, CandidateResult)
    assert result.skipped is False
    assert result.count >= 1
    assert result.unit_count == 4

    queue = StageQueue(project_id, source_hash, database_url=database_url)
    assert queue.is_done("candidates", CandidateStage.version) is True

    with session_scope(database_url) as session:
        rows = get_candidates(session, project_id)
    assert len(rows) == result.count


def test_candidate_stage_resumes(tmp_path: Path) -> None:
    source_hash = "hash-resume"
    database_url, project_id = _project(tmp_path, source_hash)
    ctx = _ctx_for(tmp_path, database_url, project_id, source_hash, transcript=_sample_transcript())
    first = _candidate_stage().run(ctx)
    assert first.skipped is False

    ctx2 = _ctx_for(tmp_path, database_url, project_id, source_hash)  # no transcript artifact
    rerun = _candidate_stage().run(ctx2)
    assert rerun.skipped is True
    assert rerun.count == first.count


def test_candidate_stage_requires_transcript(tmp_path: Path) -> None:
    source_hash = "hash-missing"
    database_url, project_id = _project(tmp_path, source_hash)
    ctx = _ctx_for(tmp_path, database_url, project_id, source_hash)
    with pytest.raises(ViralCutError):
        _candidate_stage().run(ctx)


def test_rank_stage_selects_diverse_top_n(tmp_path: Path) -> None:
    source_hash = "hash-rank"
    database_url, project_id = _project(tmp_path, source_hash)
    ctx = _ctx_for(tmp_path, database_url, project_id, source_hash, transcript=_sample_transcript())

    _candidate_stage().run(ctx)
    rank = RankStage(diversity_config=DiversityConfig(top_n=2))
    result = rank.run(ctx)
    assert isinstance(result, RankResult)
    assert result.count == 2
    assert result.scoring_path == ScoringPath.RULES.value
    assert result.llm_used is False

    queue = StageQueue(project_id, source_hash, database_url=database_url)
    assert queue.is_done("rank", RankStage.version) is True

    with session_scope(database_url) as session:
        rows = get_candidates(session, project_id)
    assert len(rows) == 2


def test_rank_stage_resumes(tmp_path: Path) -> None:
    source_hash = "hash-rank-resume"
    database_url, project_id = _project(tmp_path, source_hash)
    ctx = _ctx_for(tmp_path, database_url, project_id, source_hash, transcript=_sample_transcript())
    _candidate_stage().run(ctx)
    first = RankStage(diversity_config=DiversityConfig(top_n=2)).run(ctx)
    assert first.skipped is False

    ctx2 = _ctx_for(tmp_path, database_url, project_id, source_hash)
    rerun = RankStage(diversity_config=DiversityConfig(top_n=2)).run(ctx2)
    assert rerun.skipped is True
    assert rerun.count == first.count


def test_rank_stage_requires_candidates(tmp_path: Path) -> None:
    source_hash = "hash-rank-missing"
    database_url, project_id = _project(tmp_path, source_hash)
    ctx = _ctx_for(tmp_path, database_url, project_id, source_hash)
    with pytest.raises(ViralCutError):
        RankStage(diversity_config=DiversityConfig(top_n=2)).run(ctx)


# ---------------------------------------------------------------------------
# Opt-in integration (real provider; deselected by default)
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_real_llm_router_integration() -> None:  # pragma: no cover - opt-in
    provider = os.environ.get("VIRALCUT_LLM_PROVIDER")
    if not provider or provider == "none":
        pytest.skip("set VIRALCUT_LLM_PROVIDER to opt in")
    router = LLMRouter.from_settings(Settings())
    reason = router.unavailability_reason()
    if reason is not None:
        pytest.skip(f"router unavailable: {reason}")
    candidates = [_clip("c0", 0.0, 10.0, "Here is why this matters to you.")]
    judgement = router.judge(candidates)
    assert judgement is None or judgement.scores
