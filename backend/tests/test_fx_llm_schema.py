"""Tests for the word-id-only LLM schema and its conversions (Phase 1).

The LLM boundary must accept hints that reference words by id and resolve them to
internal ``Beat``/``FxCue`` objects using the transcript, while rejecting any
timestamp-bearing input outright.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from viralcut.core.schemas import Transcript, TranscriptSegment, TranscriptWord
from viralcut.fx.contracts import EditStyle
from viralcut.fx.kinds import FxCueKind
from viralcut.fx.llm_schema import (
    BeatHintLLM,
    CalloutHintLLM,
    CensorHintLLM,
    EditPlanLLM,
    EmphasisHintLLM,
    HookHintLLM,
    index_transcript_words,
    resolve_llm_hints,
    to_llm,
)


def _transcript() -> Transcript:
    words = [
        TranscriptWord(text="hello", start=1.0, end=1.5),
        TranscriptWord(text="world", start=1.5, end=2.0),
        TranscriptWord(text="again", start=2.0, end=2.5),
    ]
    segment = TranscriptSegment(
        id=0, start=1.0, end=2.5, text="hello world again", words=words
    )
    return Transcript(language="en", segments=[segment])


def _plan() -> EditPlanLLM:
    return EditPlanLLM(
        style=EditStyle.PUNCHY,
        mood="hype",
        sensitivity=0.7,
        beats=[BeatHintLLM(beat_id="b1", word_ids=["0", "1"])],
        hooks=[HookHintLLM(hint_id="h1", beat_id="b1", text="HELLO WORLD")],
        emphasis=[EmphasisHintLLM(hint_id="e1", word_ids=["2"], kind=FxCueKind.ZOOM)],
        censors=[CensorHintLLM(hint_id="c1", word_ids=["1"], cover="bar")],
        callouts=[CalloutHintLLM(hint_id="k1", beat_id="b1", emoji="🔥", kind="sticker")],
    )


# ---------------------------------------------------------------------------
# Timestamp rejection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["start", "end", "timestamp", "duration", "offset", "t"])
def test_rejects_timestamp_like_fields(field: str) -> None:
    with pytest.raises(ValidationError):
        EditPlanLLM(**{"style": "clean", field: 1.23})  # type: ignore[arg-type]


def test_rejects_nested_timestamp_field() -> None:
    with pytest.raises(ValidationError):
        BeatHintLLM(beat_id="b1", word_ids=["0"], end=2.0)  # type: ignore[call-arg]


def test_allows_non_timestamp_text_field() -> None:
    # ``text`` is a legitimate field and must not be rejected by the guard.
    plan = EditPlanLLM(
        style="clean",
        beats=[BeatHintLLM(beat_id="b", word_ids=["0"])],
        hooks=[HookHintLLM(hint_id="h", beat_id="b", text="hi")],
    )
    assert plan.hooks[0].text == "hi"


def test_forbids_unknown_field() -> None:
    with pytest.raises(ValidationError):
        EmphasisHintLLM(hint_id="e1", word_ids=["0"], bogus=1)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Reference / memory guards
# ---------------------------------------------------------------------------


def test_hook_must_reference_known_beat() -> None:
    with pytest.raises(ValidationError):
        EditPlanLLM(style="clean", hooks=[HookHintLLM(hint_id="h", beat_id="ghost", text="x")])


def test_word_ids_are_capped() -> None:
    with pytest.raises(ValidationError):
        BeatHintLLM(beat_id="b1", word_ids=[str(i) for i in range(100)])


def test_beats_capped() -> None:
    beats = [BeatHintLLM(beat_id=f"b{i}", word_ids=["0"]) for i in range(300)]
    with pytest.raises(ValidationError):
        EditPlanLLM(style="clean", beats=beats)


# ---------------------------------------------------------------------------
# Word indexing / resolution
# ---------------------------------------------------------------------------


def test_index_transcript_words_is_flat_and_ordered() -> None:
    index = index_transcript_words(_transcript())
    assert list(index) == ["0", "1", "2"]
    assert index["2"].text == "again"


def test_resolve_maps_word_ids_to_e_clock_beats() -> None:
    hints = resolve_llm_hints(_plan(), _transcript())
    beat = hints.beats.beats[0]
    assert beat.word_ids == ["0", "1"]
    assert beat.e_start == pytest.approx(1.0)
    assert beat.e_end == pytest.approx(2.0)


def test_resolve_applies_clip_start_offset() -> None:
    hints = resolve_llm_hints(_plan(), _transcript(), clip_start=1.0)
    beat = hints.beats.beats[0]
    assert beat.e_start == pytest.approx(0.0)
    assert beat.e_end == pytest.approx(1.0)


def test_resolve_builds_cues_with_word_ids_in_params() -> None:
    hints = resolve_llm_hints(_plan(), _transcript())
    kinds = {cue.kind for cue in hints.cues}
    assert FxCueKind.ZOOM in kinds
    assert FxCueKind.BLEEP in kinds
    assert FxCueKind.STICKER in kinds
    for cue in hints.cues:
        assert "word_ids" in cue.params or cue.params.get("origin") == "llm.callout"


def test_resolve_rejects_unknown_word_id() -> None:
    plan = _plan()
    plan.beats[0].word_ids = ["999"]
    with pytest.raises(ValueError):
        resolve_llm_hints(plan, _transcript())


def test_resolve_sets_hook_title() -> None:
    hints = resolve_llm_hints(_plan(), _transcript())
    assert hints.hook_title is not None
    assert hints.hook_title.text == "HELLO WORLD"
    assert hints.beats.hook_beat_id == "b1"


# ---------------------------------------------------------------------------
# Round-trip (word ids preserved; no timestamps emitted)
# ---------------------------------------------------------------------------


def test_round_trip_preserves_word_ids_and_emits_no_timestamps() -> None:
    original = _plan()
    hints = resolve_llm_hints(original, _transcript())
    restored = to_llm(hints)
    assert restored.beats == original.beats
    assert restored.emphasis == original.emphasis
    assert restored.censors == original.censors
    assert restored.callouts == original.callouts
    assert restored.hooks == original.hooks
    assert restored.style == original.style
    dumped = restored.model_dump_json()
    assert "start" not in dumped
    assert "end" not in dumped
    assert "timestamp" not in dumped


def test_llm_plan_json_round_trip() -> None:
    original = _plan()
    restored = EditPlanLLM.model_validate_json(original.model_dump_json())
    assert restored == original
