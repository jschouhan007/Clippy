"""Shared, self-authored fixtures for the Phase 2 FX resolver tests.

These builders are plain functions (not pytest fixtures) so they can be imported
by name from the golden harness, the resolver tests and the render test, keeping
the same inputs everywhere. Everything here is original to this repository; no
SupoClip schema, fixture or golden image is referenced.

The transcript is intentionally short and hand-written so the golden JSON stays
small, human-reviewable and stable.
"""

from __future__ import annotations

from viralcut.core.schemas import (
    ClipEditInstruction,
    EditPlan,
    Transcript,
    TranscriptSegment,
    TranscriptWord,
)

SOURCE_HASH = "fx-golden-source-0001"


def demo_transcript() -> Transcript:
    """Return a two-segment, six-word transcript spanning 0..6s."""
    return Transcript(
        language="en",
        model="fixture",
        version="1",
        source_hash=SOURCE_HASH,
        segments=[
            TranscriptSegment(
                id=0,
                start=0.0,
                end=2.8,
                text="the quick brown fox",
                words=[
                    TranscriptWord(text="the", start=0.10, end=0.35, confidence=0.99),
                    TranscriptWord(text="quick", start=0.40, end=0.90, confidence=0.98),
                    TranscriptWord(text="brown", start=1.10, end=1.60, confidence=0.97),
                    TranscriptWord(text="fox", start=2.20, end=2.70, confidence=0.96),
                ],
            ),
            TranscriptSegment(
                id=1,
                start=3.0,
                end=5.8,
                text="jumps over the dog",
                words=[
                    TranscriptWord(text="jumps", start=3.05, end=3.60, confidence=0.95),
                    TranscriptWord(text="over", start=3.80, end=4.20, confidence=0.94),
                    TranscriptWord(text="the", start=4.60, end=4.85, confidence=0.99),
                    TranscriptWord(text="dog", start=5.20, end=5.70, confidence=0.93),
                ],
            ),
        ],
    )


def demo_plan() -> EditPlan:
    """Return a single-clip plan over the whole demo transcript."""
    return EditPlan(
        source_hash=SOURCE_HASH,
        clips=[
            ClipEditInstruction(clip_id="clip01", in_point=0.0, out_point=6.0),
        ],
    )


def demo_multi_clip_plan() -> EditPlan:
    """Return a two-clip plan (one clip per demo segment)."""
    return EditPlan(
        source_hash=SOURCE_HASH,
        clips=[
            ClipEditInstruction(clip_id="clip01", in_point=0.0, out_point=3.0),
            ClipEditInstruction(clip_id="clip02", in_point=3.0, out_point=6.0),
        ],
    )
