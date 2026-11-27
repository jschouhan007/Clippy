# Heuristic Scoring Signals Specification

> Derived from Master Plan v2 §3.7. Offline deterministic ranking of candidate moments.
> Weights below mirror the implemented `RuleWeights` in
> [`backend/src/viralcut/intelligence/scoring_rules.py`](../backend/src/viralcut/intelligence/scoring_rules.py)
> and are the single source of truth.

The transcript-only additive signals sum to **0.95**. The blueprint's remaining
**0.05** is the **reserved visual-engagement weight**, owned by a future vision
stage; until that stage contributes a sub-score the combined value tops out just
below `1.0` (the combined score is still clamped to `[0, 1]`).

| Signal | Description | Extraction Method | Weight |
|---|---|---|---|
| **Hook** | Opening sentence strength | Question words + hook/curiosity lexicons | 0.20 |
| **Completeness** | Self-contained start/end (clean sentence boundaries) | Boundary punctuation & sentence heuristics | 0.20 |
| **Emotion** | Emotional / charged language | Emotion lexicon hits | 0.15 |
| **Information** | Information density (numbers, specifics) | Number / entity / content-word ratio | 0.15 |
| **Clarity** | Lexical clarity vs. filler noise | Content ratio & filler density | 0.10 |
| **Delivery** | Pacing proxy from speech rate | Words/second vs. ideal (2.4 wps, σ 1.3) | 0.10 |
| **Length Fit** | Proximity to the ideal clip length | Gaussian around 30s (σ 20s) | 0.05 |
| **Visual Engagement** | *(reserved — not yet implemented)* | Future vision stage | 0.05 (reserved) |

Subtracted penalties (applied after the weighted sum, then clamped to `[0, 1]`):

| Penalty | Description | Weight |
|---|---|---|
| **Filler** | Density of filler words (um, uh, er, …) | 0.60 |
| **Repetition** | Repeated tokens / low lexical diversity | 0.60 |

These signals are computed purely locally without any network access or LLM
dependency. An optional LLM judgement can be blended on top via
`VIRALCUT_LLM_WEIGHT` (default `0.45`) but is never required.
