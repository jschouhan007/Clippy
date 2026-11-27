# ClipForge AI (ViralCut) — SupoClip Integration Plan

> **Status:** Planning document (no code changes accompany this file).
> **Goal:** Re-implement the *highest-value patterns* observed in the `supoclip`
> reference repo into the existing `viralcut` codebase so we approach
> best-in-class AI clip making, while staying 100% zero-cost and Windows-11-native.
> **Deliverable of the present effort:** this single plan file. Implementation
> happens in later mode-specific tasks.

---

## 1. Guiding Principles & Constraints

### 1.1 AGENTS.md non-negotiables (restated verbatim in intent)

| # | Rule | How this plan honors it |
|---|------|--------------------------|
| 1 | **Zero-Cost First** — no required paid APIs, subscriptions, or cloud GPUs. | All ports use local FFmpeg, local Whisper, local Python. LLM use stays on the existing *optional, free-tier* OpenRouter path and is never required for rendering. |
| 2 | **Never Overwrite Source** — source videos are never overwritten, re-encoded in place, or altered. | Every render writes to a new output path via the existing atomic `.part.mp4` → `os.replace` pattern in [`render_clip()`](backend/src/viralcut/editing/render.py:401). |
| 3 | **Engine-Independent Edit Plan** — AI decisions serialize to the Pydantic `EditPlan`, never raw shell strings. | All FX decisions become new Pydantic models attached to [`EditPlan`](backend/src/viralcut/core/schemas.py:203). The resolver emits *structured cues*; only the render layer turns cues into FFmpeg args. |
| 4 | **Resumable Operations** — stages must check `StageCache` and skip completed work. | The FX resolver is a pure function of `(EditPlan, seed, transcript)`, so its output is cacheable under the existing [`StageCache`](backend/src/viralcut/core/cache.py:72) + [`StageQueue`](backend/src/viralcut/workers/queue.py:39) mechanism. |
| 5 | **Windows 11 Compatibility** — all FFmpeg paths escaped via `escape_ffmpeg_filter_path`. | Any new filter argument that carries a filesystem path (ASS subs, LUTs, SFX, emoji PNGs) must pass through [`escape_ffmpeg_filter_path()`](backend/src/viralcut/editing/captions.py:485). |
| 6 | **No Mocking in Production** — tests may mock external services, production paths execute real logic. | Golden fixtures test the *real* resolver and *real* FFmpeg filter graph; only true externals (network LLM) are mocked, and never in the render path. |

### 1.2 License constraint (hard blocker — read first)

The `supoclip` reference repository is licensed under a **Noncommercial Source
License v1.1** (see `reference_repos/supoclip/LICENSE`). We therefore treat it as a
**read-only design reference**, not a code source.

> **Clean-room rule:** We re-implement *ideas, data-model concepts, and observable
> behavior* from scratch. We **do not copy, translate, vendor, or adapt supoclip
> source files, schemas, JSON fixtures, or assets.** Any JSON/Pydantic shape below
> is written fresh from our own understanding of the *concept*.

Consequences:

- **No files** under `reference_repos/supoclip/**` are copied into `backend/` or `apps/`.
- **No golden PNGs / fixtures** from `shared/fx/golden/` or `shared/fx/fixtures/` are imported. We author our **own** fixtures (§Phase 2).
- **Assets** (music, SFX, emoji, doodles) must come from **CC0 / public-domain** sources or be generated programmatically (e.g. simple vector shapes drawn by Pillow/FFmpeg `drawtext`). No supoclip asset bytes.
- The **Deno/TypeScript** FX runtime in supoclip is POSIX-oriented and pulls a third-party JS toolchain; our port stays **Python + FFmpeg only** (Windows 11 native) and does not adopt Deno.
- If any future contributor wants to reuse supoclip code directly, that is **out of scope** and requires an explicit licensing decision by the project owner.

### 1.3 "Re-implement ideas, not code" — what that means concretely

| Concept we borrow (idea) | Our independent implementation |
|--------------------------|-------------------------------|
| Contract-first FX data model | New `viralcut.fx.contracts` Pydantic module written by us |
| Three-clock time model (S/E/F) | Our own clock field semantics + conversion helpers |
| Seeded determinism for random-ish effects | Our own `hash01`/`cue_seed` functions in `viralcut.fx.rng` |
| Per-tier edit budgets | Our own `BUDGETS` table keyed by our own `EditStyle` enum |
| Word-id (not timestamp) LLM schema | Our own `EditPlanLLM` model referencing `TranscriptWord` ids |
| Golden-image regression | Our own fixture generator + comparator (§Phase 2) |

---

## 2. Target Architecture After Porting

### 2.1 Where new code lives

All new backend code is a **new self-contained package**, `backend/src/viralcut/fx/`,
which depends only on `core/` and `editing/` (never the reverse). This keeps the FX
engine testable in isolation and preserves the existing modular-monolith shape
(see [`docs/decisions/ADR-001-modular-monolith.md`](docs/decisions/ADR-001-modular-monolith.md)).

```
backend/src/viralcut/
├── core/
│   ├── schemas.py            # MODIFY: EditPlan gains `fx: FxPlan | None`
│   └── config.py             # MODIFY: add fx/seed/hook settings
├── fx/                       # NEW PACKAGE
│   ├── __init__.py
│   ├── contracts.py          # FxPlan, FxScene, EditStyle, Beat, cue union
│   ├── kinds.py              # FxCueKind enum, INSTANT_KINDS, budget tiers
│   ├── clocks.py             # S/E/F clock conversion helpers
│   ├── rng.py                # hash01(), cue_seed() — deterministic
│   ├── resolver.py           # resolve_fx_scene() → FxScene (seeded, budgeted)
│   ├── llm_schema.py         # EditPlanLLM (word-id based, strict)
│   ├── captions_style.py     # animated/intensity caption style descriptors
│   ├── censor.py             # profanity → bleep/censor spans (text + audio)
│   ├── warp.py               # speed ramps + freezes (F-clock output)
│   ├── audio_bus.py          # music bed + ducking + loudness normalize curve
│   └── framing.py            # blurred-fit / speaker-aware framing policies
├── editing/
│   ├── fx_render.py          # NEW: FxScene → FFmpeg/ASS filter arguments
│   ├── plan.py               # MODIFY: attach fx to EditPlan
│   ├── captions.py           # MODIFY: animated caption styles
│   └── render.py             # MODIFY: consume fx filter chain
├── quality/
│   └── reframe_check.py      # NEW: reframe validation (port of validate_reframing idea)
└── workers/
    └── fx_cache.py           # NEW: cache params for the fx resolution stage
```

### 2.2 Data-flow after porting

```mermaid
flowchart TD
    A[Source video] --> B[Ingest stage]
    B --> C[Transcribe stage]
    C --> D[Candidates stage]
    D --> E[Rank stage]
    E --> F[build_edit_plan]
    F --> G[EditPlan with optional style + word ids]
    G --> H[FX resolver pure seeded function]
    H --> I[FxScene resolved cues S/E/F]
    I --> J[StageCache FxScene artifact]
    I --> K[fx_render to FFmpeg filter graph]
    K --> L[render_clip atomic output]
    L --> M[QA validator]
    M --> N[QAReport]
```

### 2.3 Integration surfaces (existing symbols we must touch)

| Existing symbol | File | Change |
|-----------------|------|--------|
| [`EditPlan`](backend/src/viralcut/core/schemas.py:203) | `core/schemas.py` | Add optional `fx: FxPlan \| None = None` field (backwards compatible). |
| [`ClipEditInstruction`](backend/src/viralcut/core/schemas.py:178) | `core/schemas.py` | Add optional `fx_scene_id: str \| None` linking a clip to its resolved scene. |
| [`build_edit_plan()`](backend/src/viralcut/editing/plan.py:146) | `editing/plan.py` | Accept an `EditStyle` and emit word-id-based style hints. |
| [`build_video_filter()`](backend/src/viralcut/editing/render.py:258) | `editing/render.py` | Chain the new `fx_render.build_fx_filters()` output. |
| [`_build_command()`](backend/src/viralcut/editing/render.py:329) | `editing/render.py` | Extend with fx audio bus + warp + transition args. |
| [`RenderStage`](backend/src/viralcut/editing/stage.py:100) | `editing/stage.py` | Resolve + cache the `FxScene`, pass into render. |
| [`RenderConfig`](backend/src/viralcut/editing/render.py:76) | `editing/render.py` | Add fx-related toggles (music, loudness, transitions). |
| [`CaptionConfig`](backend/src/viralcut/editing/captions.py:46) | `editing/captions.py` | Add animated/intensity style fields. |
| [`Settings`](backend/src/viralcut/core/config.py:27) | `core/config.py` | Add `fx_enabled`, `fx_seed`, `hook_enabled`, `music_path`, `loudness_target_lufs`. |
| [`CacheKey`](backend/src/viralcut/core/cache.py:21) | `core/cache.py` | Reuse as-is for the new `fx` stage. |
| [`validate_clip()`](backend/src/viralcut/quality/validator.py:137) | `quality/validator.py` | Call new reframe checks. |

---

## 3. Phased Task Breakdown

Each phase lists: goal, ordered tasks, exact files, re-implemented interfaces,
integration points, and named tests. Phases are written so a later Code-mode task
can execute them independently.

---

### Phase 0 — Hygiene & Foundations

**Goal:** Remove blockers and pay down known debt *before* layering FX on top, so
the FX work builds on a correct base. (Mirrors the GAPS list in
[`docs/analysis-existing-project.md`](docs/analysis-existing-project.md) §7.)

**Tasks (ordered):**

1. **Remove the hardcoded OpenRouter key.**
   - File: [`apps/web/src/lib/openrouter.ts`](apps/web/src/lib/openrouter.ts:1).
   - Delete the literal `sk-or-v1-a96f...` fallback so the chain reads
     `process.env.OPENROUTER_API_KEY || process.env.VIRALCUT_OPENROUTER_API_KEY`
     and throws a clear `Error` if neither is set.
   - Add `OPENROUTER_API_KEY` to `.env.example` (blank) and document it in
     `backend/README.md`.
2. **Declare missing runtime dependencies.**
   - File: [`backend/pyproject.toml`](backend/pyproject.toml:21).
   - Add `yt-dlp` and `opencv-python` to `[project].dependencies` (they are
     imported by the ingest/downloader and [`face_tracker.py`](backend/src/viralcut/vision/face_tracker.py:1) but undeclared).
   - Optionally move `opencv-python` to an `[project.optional-dependencies].vision`
     extra and guard the import (it already degrades gracefully), to keep installs light.
3. **Wire accepted-but-ignored batch options.**
   - File: [`backend/src/viralcut/api/routes/renders.py`](backend/src/viralcut/api/routes/renders.py:55).
   - Extend `_run_autopilot_task(...)` signature to accept
     `punch_in: bool`, `tighten_silence: bool`, `platform: str`.
   - Pass them from [`batch_render_clips()`](backend/src/viralcut/api/routes/renders.py:328) (`BatchRenderRequest` already carries `punch_in`, `tighten_silence`, `platform`).
   - Apply `punch_in` via the existing [`build_punch_in_crop_filter()`](backend/src/viralcut/editing/punch_in.py:33), and `tighten_silence` via [`plan_tightened_cuts()`](backend/src/viralcut/editing/tightener.py:64) (see Phase 3 for full tightener wiring).
4. **Reconcile stale docs / docstrings.**
   - [`backend/src/viralcut/workers/stage.py`](backend/src/viralcut/workers/stage.py:1) docstring: drop "thin foundation stubs" wording (interfaces are live).
   - [`backend/README.md`](backend/README.md): change "(future)" labels for vision/intelligence/editing/quality/api to delivered.
   - [`docs/scoring-signals.md`](docs/scoring-signals.md) and [`PLAN.md`](PLAN.md): align weights with the implemented `RuleWeights`; state the reserved 0.05 visual weight explicitly.
5. **Add a hygiene regression guard.**
   - Add a test asserting no `sk-or-v1-` literal exists under `apps/web/src`.

**Files created:** none (all modifications).

**Interfaces:** no new public models; only signature extension of
`_run_autopilot_task`.

**Tests:**
- `backend/tests/test_api.py` — extend: batch render forwards `punch_in`,
  `tighten_silence`, `platform` into the background task (assert via a stub task
  capture).
- `backend/tests/test_config.py` — extend: new settings round-trip.
- New `backend/tests/test_no_hardcoded_secrets.py` — scans `apps/web/src` for
  `sk-or-v1-` and fails if found.

**Exit criteria:** no secret literals, deps declared, batch options functional,
docs consistent.

---

### Phase 1 — FX Contracts in the EditPlan

**Goal:** Define the engine-independent FX data model as pure Pydantic, with an
explicit three-clock time model and a word-id (never timestamp) LLM-facing schema.
This is the conceptual core we re-implement.

**Re-implemented concepts (fresh, no copied schema):**

#### 3-clock time model (`viralcut/fx/clocks.py`)

| Clock | Meaning | Rule |
|-------|---------|------|
| **S** | Source seconds | position in the *original* source media |
| **E** | Edit seconds | position after cut assembly but *before* any time-warp |
| **F** | Final seconds | position in the finished output after speed ramps/freezes |

Helper signatures (sketch):

```python
def s_to_e(s_seconds: float, clip_start: float) -> float: ...
def e_to_f(e_seconds: float, warp: "WarpPlan | None") -> float: ...
def f_to_e(f_seconds: float, warp: "WarpPlan | None") -> float: ...
def instant_is_safe(kind: "FxCueKind") -> bool: ...  # True for sfx/freeze/transition
```

#### Cue kinds (`viralcut/fx/kinds.py`)

```python
class FxCueKind(StrEnum):
    CAPTION_STYLE = "caption_style"
    HOOK_TITLE = "hook_title"
    GRADE = "grade"
    PUNCH = "punch"
    SHAKE = "shake"
    FLASH = "flash"
    GLITCH = "glitch"
    DESATURATE = "desaturate"
    TRANSITION = "transition"
    CENSOR = "censor"
    SFX = "sfx"
    FREEZE = "freeze"
    SPEED = "speed"

INSTANT_KINDS: frozenset[FxCueKind] = frozenset(
    {FxCueKind.SFX, FxCueKind.FREEZE, FxCueKind.TRANSITION}
)
```

#### Contracts (`viralcut/fx/contracts.py`)

```python
class EditStyle(StrEnum):
    CLEAN = "clean"
    PUNCHY = "punchy"
    CINEMATIC = "cinematic"
    CHAOTIC = "chaotic"

class Beat(BaseModel):            # a speech/beat anchor from the transcript
    model_config = _STRICT
    beat_id: str
    word_ids: list[str]           # references TranscriptWord.id, never timestamps
    e_start: float
    e_end: float

class FxCue(BaseModel):           # discriminated by `kind`
    model_config = _STRICT
    cue_id: str                   # f"{beat_id}.{purpose}"
    kind: FxCueKind
    clock: Literal["S", "E", "F"]
    start: float
    end: float | None = None
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    params: dict[str, Any] = Field(default_factory=dict)

class FxScene(BaseModel):
    model_config = _STRICT
    schema_version: str = "1.0"
    style: EditStyle
    seed: int
    duration_e: float
    duration_f: float
    warp: WarpPlan | None = None
    cues: list[FxCue] = Field(default_factory=list)

class WarpPlan(BaseModel):
    model_config = _STRICT
    rate_segments: list[RateSegment] = Field(default_factory=list)
    freezes: list[FreezeSpan] = Field(default_factory=list)

class RateSegment(BaseModel):
    model_config = _STRICT
    e_start: float
    e_end: float
    rate: float = Field(gt=0.0)

class FreezeSpan(BaseModel):
    model_config = _STRICT
    at_e: float
    hold_f: float = Field(gt=0.0)

class FxPlan(BaseModel):
    model_config = _STRICT
    schema_version: str = "1.0"
    default_style: EditStyle = EditStyle.CLEAN
    scenes: list[FxScene] = Field(default_factory=list)
```

#### LLM-facing schema (`viralcut/fx/llm_schema.py`)

```python
class EditPlanLLM(BaseModel):
    """Word-id addressing only; timestamps are resolved by us, never trusted from the LLM."""
    model_config = _STRICT
    style: EditStyle
    hooks: list[HookHintLLM] = Field(default_factory=list)       # beat_id + text
    emphasis: list[EmphasisHintLLM] = Field(default_factory=list)  # word_ids[]
    censors: list[CensorHintLLM] = Field(default_factory=list)     # word_ids[]
    callouts: list[CalloutHintLLM] = Field(default_factory=list)   # beat_id + emoji/kind
```

**Tasks (ordered):**

1. Create `backend/src/viralcut/fx/__init__.py`, `kinds.py`, `clocks.py`, `contracts.py`.
2. Add `fx: FxPlan | None = None` to [`EditPlan`](backend/src/viralcut/core/schemas.py:203) and `fx_scene_id` to [`ClipEditInstruction`](backend/src/viralcut/core/schemas.py:178).
3. Add `validator` on `FxScene`: cue ids unique; `S` cues must carry clip-local context; `F` cues only allowed when a `WarpPlan` exists; `INSTANT_KINDS` must have `end is None`.
4. Add `EditPlanLLM` in `llm_schema.py` and a converter `EditPlanLLM → style hints` (word-id → `Beat` resolution) using the existing [`Transcript`](backend/src/viralcut/core/schemas.py:104).
5. Extend [`Settings`](backend/src/viralcut/core/config.py:27) with `fx_enabled: bool = True`, `fx_seed: int = 0`, `hook_enabled: bool = True`.

**Files created:** `backend/src/viralcut/fx/__init__.py`, `fx/kinds.py`, `fx/clocks.py`, `fx/contracts.py`, `fx/llm_schema.py`.

**Files modified:** `core/schemas.py`, `core/config.py`.

**Tests:**
- `backend/tests/test_fx_contracts.py` — round-trip (JSON) of `FxPlan`/`FxScene`;
  strictness (unknown field rejected); cue-id uniqueness; `INSTANT_KINDS` end-None rule;
  `F`-clock-requires-warp rule.
- `backend/tests/test_fx_clocks.py` — S↔E↔F conversions invert correctly; identity when no warp.
- `backend/tests/test_fx_llm_schema.py` — reject any timestamp-looking field; accept word-id hints; resolve to `Beat`s using a synthetic `Transcript`.

**Exit criteria:** `EditPlan` can carry a validated `FxPlan`; no timestamps cross the LLM boundary.

---

### Phase 2 — Deterministic Seeded Resolver + Golden Harness

**Goal:** Turn an `EditPlan` + style + seed into a fully-resolved `FxScene` with
deterministic, reproducible randomness, bounded by per-tier budgets — and lock the
behavior with a **self-authored** golden regression harness.

**Re-implemented concepts:**

#### Deterministic RNG (`viralcut/fx/rng.py`)

```python
def hash01(seed: int, *parts: object) -> float:
    """Stable float in [0,1) derived from a seed and arbitrary parts. No global state."""

def cue_seed(seed: int, beat_id: str, purpose: str) -> int:
    """Stable integer seed for one cue. Same inputs → same output across runs/platforms."""
```

Implementation uses a stable hash (e.g. SHA-256 of a canonicalized string) — **not**
Python's `hash()` (which is salted), guaranteeing cross-run/cross-platform determinism.

#### Budgets (`viralcut/fx/kinds.py`)

```python
@dataclass(frozen=True)
class Budget:
    max_punches: int
    max_shakes: int
    max_transitions: int
    max_callouts: int
    allow_glitch: bool
    allow_flash: bool

BUDGETS: dict[EditStyle, Budget] = {
    EditStyle.CLEAN:     Budget(1, 1, 0, 2, False, False),
    EditStyle.PUNCHY:    Budget(3, 3, 2, 4, True,  True),
    EditStyle.CINEMATIC: Budget(1, 0, 3, 1, False, False),
    EditStyle.CHAOTIC:   Budget(5, 5, 4, 6, True,  True),
}
```

#### Resolver (`viralcut/fx/resolver.py`)

```python
def resolve_fx_scene(
    plan: EditPlan,
    instruction: ClipEditInstruction,
    transcript: Transcript,
    *,
    style: EditStyle,
    seed: int,
) -> FxScene:
    """Pure function. Same inputs always produce the same FxScene."""
```

Rules the resolver encodes:
- Cues placed on `Beat` anchors (word-id derived), never on raw timestamps.
- Randomness (which beat gets a punch / which shake direction) drawn from
  `hash01(cue_seed(...))`, so re-running with the same seed is byte-identical.
- Budgets clamp counts per `EditStyle`.
- Emits a `WarpPlan` only when `SPEED`/`FREEZE` cues are present.

#### Golden harness (`viralcut/fx/` + tests)

Our own fixture format (JSON `FxScene` snapshots) under
`backend/tests/fixtures/fx_golden/`, generated once from the resolver, then compared
on every run. We also add an **image-level** check that is Windows-safe: render two
frames (one from the `S`-clock frame and one from the `F`-clock frame) with FFmpeg
and compare a downscaled perceptual hash with a tolerance.

**Tasks (ordered):**

1. Implement `fx/rng.py` (stable hash + `hash01` + `cue_seed`).
2. Implement `fx/resolver.py` (`resolve_fx_scene`) with budget clamping.
3. Add `fx_cache.py` providing the `cache_params` for the FX stage (style, seed, plan hash, transcript hash).
4. Add a small fixture generator script (test-only) that writes `FxScene` JSON snapshots to `tests/fixtures/fx_golden/`.
5. Implement a tolerance-based image comparator util in `tests/` (perceptual hash, ±threshold).

**Files created:** `backend/src/viralcut/fx/rng.py`, `fx/resolver.py`,
`backend/src/viralcut/workers/fx_cache.py`, `backend/tests/fixtures/fx_golden/*.json`
(our own), `backend/tests/_fx_hash.py` (helper).

**Tests:**
- `backend/tests/test_fx_rng.py` — `hash01`/`cue_seed` are stable across repeated
  calls and independent of dict ordering / `PYTHONHASHSEED`.
- `backend/tests/test_fx_resolver.py` — determinism (same seed → identical JSON);
  different seed → *some* difference; budget caps respected per style; instant
  kinds have no end.
- `backend/tests/test_fx_golden.py` — resolve every fixture plan and assert the
  produced `FxScene` matches the stored JSON exactly.
- `backend/tests/test_fx_render_golden.py` (integration marker) — render the two
  clock sample frames and compare perceptual hashes within tolerance.

**Exit criteria:** deterministic, budget-respecting resolver with passing golden regression.

---

### Phase 3 — Render Integration (FFmpeg / ASS first)

**Goal:** Translate a resolved `FxScene` into real FFmpeg/ASS filter arguments —
all Windows-escaped — and wire it into the existing render pipeline. This is where
visual/audio value lands.

**Re-implemented concepts → FFmpeg mapping:**

| Cue kind | FFmpeg / ASS realization |
|----------|--------------------------|
| `CAPTION_STYLE` | Extend [`render_ass()`](backend/src/viralcut/editing/captions.py:336) with animated + intensity looks (scale-in, per-word color punch). |
| `HOOK_TITLE` | ASS `HookTitle` style + a bounded *hook window* at clip start (reuse the existing hook path in `render_ass`). |
| `GRADE` | `eq`/`curves`/`colorbalance` chain per grade preset (reuse the spirit of [`VISUAL_EFFECTS`](backend/src/viralcut/editing/render.py:58), extended). |
| `PUNCH` | Extend [`build_punch_in_crop_filter()`](backend/src/viralcut/editing/punch_in.py:33) to be cue-driven (multiple punches per clip). |
| `SHAKE` | `crop` + time-varying `x/y` offsets via `sin(t)` expressions. |
| `FLASH` | `eq=brightness=...:enable='between(t,...)'`. |
| `GLITCH` | `rgbashift`/`chromashift` with `enable` windows. |
| `DESATURATE` | `hue=s=0:enable='between(t,...)'` (or partial `s`). |
| `TRANSITION` | 6 types (cut, fade, slide, wipe, zoom, whip) between adjacent clips via `xfade` (fallback to hard cut). |
| `CENSOR` | Audio bleep (sine burst) + visual mask; text censor via `fx/censor.py`. |
| `SFX` | `amix`/`adelay` an injected SFX sample (CC0 asset) at the `F`/`E` instant. |
| `FREEZE` | `setpts`/`tpad` freeze via explicit `F`-clock span from `WarpPlan.freezes`. |
| `SPEED` | `setpts=PTS/rate` segments + `atempo` audio matching, driven by `WarpPlan`. |

**Audio bus (`fx/audio_bus.py`):** music bed + sidechain-style ducking (implemented
with `sidechaincompress` or `volume` automation keyed to speech spans) + loudness
normalization to **−14 LUFS / −1 dBTP** using `loudnorm`.

**Tasks (ordered):**

1. Implement `editing/fx_render.py` with:
   - `build_video_fx_filters(scene, width, height) -> list[str]`
   - `build_audio_fx_filters(scene, ...) -> list[str]`
   - `build_transition_chain(...) -> str`
   Every path-bearing arg routed through [`escape_ffmpeg_filter_path()`](backend/src/viralcut/editing/captions.py:485).
2. Extend [`build_video_filter()`](backend/src/viralcut/editing/render.py:258) to append FX filters after the base scale/crop.
3. Extend [`_build_command()`](backend/src/viralcut/editing/render.py:329) for multi-input (music/SFX) + `loudnorm` + warp `setpts`/`atempo`.
4. Extend [`RenderConfig`](backend/src/viralcut/editing/render.py:76) with `music_path`, `sfx_dir`, `loudness_target`, `fx_scene`.
5. Wire [`RenderStage.run()`](backend/src/viralcut/editing/stage.py:278) to resolve + cache the `FxScene` and pass it down.
6. Implement `fx/warp.py` (rate segments → `setpts`/`atempo`, freezes → `tpad`) and `fx/censor.py` (span detection + text masking).
7. Fully wire the **tightener**: invoke [`plan_tightened_cuts()`](backend/src/viralcut/editing/tightener.py:64) + [`build_ffmpeg_select_expression()`](backend/src/viralcut/editing/tightener.py:204) in the render path when `tighten_silence=True`, remapping captions with [`remap_words_to_tightened()`](backend/src/viralcut/editing/tightener.py:150).

**Files created:** `editing/fx_render.py`, `fx/audio_bus.py`, `fx/warp.py`, `fx/censor.py`, `fx/captions_style.py`.

**Files modified:** `editing/render.py`, `editing/stage.py`, `editing/captions.py`, `editing/punch_in.py`.

**Tests:**
- `backend/tests/test_fx_filters.py` — given a synthetic `FxScene`, assert the
  emitted filter strings contain expected primitives and that all path args are escaped (no raw `C:\`).
- `backend/tests/test_fx_warp.py` — rate/freeze math: total `F` duration matches; `rate=1` is a no-op; overlapping segments resolved deterministically.
- `backend/tests/test_fx_censor.py` — text masking on our own fixtures (accented, CJK, emoji-prefixed, overlapping spans).
- `backend/tests/test_render.py` — extend: end-to-end render of a clip with a small `FxScene` produces a playable file with correct duration.
- `backend/tests/test_punch_in_and_proxy.py` — extend: multi-punch cue rendering.

**Exit criteria:** a clip renders with captions animation, grades, punches, transitions,
censor, warp, and loudness-normalized audio — all Windows-escaped.

---

### Phase 4 — Framing Policies & Reframe Validation

**Goal:** Improve automatic reframing beyond single-box face crop, and add a
validation pass that catches bad crops before QA. (Informed by the *idea* behind
supoclip's `scripts/validate_reframing.py`, re-implemented independently.)

**Tasks (ordered):**

1. Implement `fx/framing.py` with policies:
   - `FramingPolicy(StrEnum)`: `SINGLE_SPEAKER`, `BLURRED_FIT`, `INTERVIEW_SPLIT`, `GAMING_TOP_BOTTOM`.
   - `choose_framing(scenes, faces, aspect) -> FramingPolicy`.
   - `blurred_fit_filter(...)` — background blur + centered fit for wide source.
   - `split_layout_filter(...)` — stacked/ side-by-side speaker layouts.
2. Extend [`track_face_crop_keyframes()`](backend/src/viralcut/vision/face_tracker.py:176) usage so framing policy can override a fixed crop.
3. Implement `quality/reframe_check.py`:
   - `check_reframe(clip, faces, crop_path) -> list[QACheck]` — flags empty-frame spans, cut-off faces, excessive motion.
4. Call the new checks from [`validate_clip()`](backend/src/viralcut/quality/validator.py:137).

**Files created:** `fx/framing.py`, `quality/reframe_check.py`.

**Files modified:** `quality/validator.py`, `vision/face_tracker.py` (usage), `editing/plan.py`.

**Tests:**
- `backend/tests/test_framing.py` — policy selection given synthetic face layouts; blurred-fit/split filter strings well-formed.
- `backend/tests/test_reframe_check.py` — detects a deliberately empty-frame span; passes a good crop.
- `backend/tests/test_quality.py` — extend: reframe checks appear in `QAReport`.

**Exit criteria:** framing policies selectable; reframe regressions surface as QA failures.

---

### Phase 5 — Local Job Infrastructure

**Goal:** Replace ad-hoc background execution with a robust, **Windows-11-native,
zero-cost** local job layer: queue, admission control, dead-letter, and
scheduled/delayed runs (the *idea* behind supoclip's unique-scheduled cron,
re-implemented without cron/Docker).

**Tasks (ordered):**

1. Implement a SQLite-backed queue extending [`projects/db.py`](backend/src/viralcut/projects/db.py:1) ORM:
   - New tables via new models: `JobQueue` (state, attempts, next_run_at, dedupe_key), `DeadLetter`.
2. Implement `workers/scheduler.py`:
   - `enqueue_job(...)`, `claim_next_due(...)`, `reschedule(...)`, `dead_letter(...)`.
   - A **unique scheduled** concept: `next_run_at` + `dedupe_key` guarantees at most one pending job per `(project, stage, params)`.
3. Admission control: max concurrent renders (from [`Settings`](backend/src/viralcut/core/config.py:27), e.g. `max_concurrent_renders`), reject/queue beyond limit.
4. Integrate with [`_run_autopilot_task()`](backend/src/viralcut/api/routes/renders.py:55) so it runs via the queue rather than raw `BackgroundTasks`.
5. A lightweight in-process worker loop (asyncio task started by the API on boot) — no external broker, no paid infra.

**Files created:** `backend/src/viralcut/workers/scheduler.py`, plus ORM models added in `projects/db.py`.

**Tests:**
- `backend/tests/test_job_queue.py` — enqueue/claim/dedupe/admission-limit/dead-letter after N failures.
- `backend/tests/test_scheduler_due.py` — `next_run_at` respected; only one due job claimed per dedupe_key.
- `backend/tests/test_workers.py` — extend for queue integration.

**Exit criteria:** resumable, deduped, admission-controlled local job execution with dead-lettering.

---

### Phase 6 — Frontend Studio

**Goal:** Surface the new FX capabilities in the Next.js app (`apps/web/`) and
finish removing any hardcoded secrets.

**Tasks (ordered):**

1. Extend [`apps/web/src/lib/api.ts`](apps/web/src/lib/api.ts:111) `batchRender` payload to include `tighten_silence` (missing from the TS type) and `style` (EditStyle).
2. Add an `EditStyle` selector and per-clip FX preview toggle to
   [`apps/web/src/app/projects/[id]/page.tsx`](apps/web/src/app/projects/[id]/page.tsx:1).
3. Add `EditStyle` + `FxScene` summary types to [`apps/web/src/types/index.ts`](apps/web/src/types/index.ts:1).
4. Add a preview panel that reads the resolved `FxScene`/cue list (from the render job payload) and lists applied effects (textual preview first; visual preview optional later).
5. Re-confirm no secret literals remain (ties back to Phase 0 test).

**Files modified:** `apps/web/src/lib/api.ts`, `apps/web/src/types/index.ts`,
`apps/web/src/app/projects/[id]/page.tsx` (+ any new small components).

**Tests:**
- No JS test harness exists today; rely on `tsc`/`next lint` in the verification phase.
- Keep the Phase-0 secret-scan test covering `apps/web/src`.

**Exit criteria:** users can choose a style, toggle silence tightening, and see which FX will apply.

---

### Phase 7 — Verification & Acceptance

**Goal:** Prove the whole thing works on Windows 11, zero-cost, end to end.

**Tasks (ordered):**

1. Run the backend suite: `cd backend && python -m pytest -q` (markers: default excludes `integration`; run `-m integration` separately when FFmpeg present).
2. Run lint/type gates: `ruff check src`, `mypy src` (per [`backend/pyproject.toml`](backend/pyproject.toml:60)).
3. Run the env doctor: `viralcut doctor` (see [`_cmd_doctor()`](backend/src/viralcut/cli.py:92)) and confirm FFmpeg + model resolution on Windows.
4. Real CLI smoke render: `viralcut run <sample> --clips 1 --outdir out` with a fixture `FxScene` injected via config/env; verify output duration, loudness (−14 LUFS ±1), and that QA passes ([`_cmd_run()`](backend/src/viralcut/cli.py:146)).
5. Frontend gate: `cd apps/web && pnpm install && pnpm build` (Next build) + confirm no secret literals.
6. Record results in a short `docs/verification/integration-supoclip.md` (checklist + observed values).

**Tests:** the whole suite; the CLI smoke; the golden fixtures.

**Exit criteria / acceptance criteria:**
- All unit tests pass; integration tests pass where FFmpeg is available.
- `viralcut doctor` healthy.
- CLI smoke render produces a valid, loudness-normalized clip that passes QA.
- Frontend builds; no hardcoded keys anywhere.
- Golden FX regression is green and deterministic across two runs.

---

## 4. Dependency Graph / Sequencing

```mermaid
flowchart LR
    P0[Phase 0 Hygiene] --> P1[Phase 1 FX Contracts]
    P0 --> P5[Phase 5 Job Infra]
    P1 --> P2[Phase 2 Resolver and Golden]
    P2 --> P3[Phase 3 Render Integration]
    P1 --> P4[Phase 4 Framing and Reframe]
    P3 --> P4
    P3 --> P6[Phase 6 Frontend Studio]
    P5 --> P6
    P2 --> P7[Phase 7 Verification]
    P3 --> P7
    P4 --> P7
    P5 --> P7
    P6 --> P7
```

**Hard orderings:**
- Phase 0 first (unblocks correct base; removes secret).
- Phase 1 before Phase 2 (no resolver without contracts).
- Phase 2 before Phase 3 (render consumes resolved `FxScene`).
- Phase 3 before Phase 4 (framing reuses the FX filter path).
- Phase 5 only depends on Phase 0 — **parallelizable** with Phases 1–4.
- Phase 6 depends on Phases 3 + 5 for the payloads it surfaces.
- Phase 7 last.

**Parallelizable:** {Phase 1→2→3} ∥ {Phase 4 after 1} ∥ {Phase 5 after 0}.

---

## 5. Risk Register (additions)

Appending to [`docs/risk-register.md`](docs/risk-register.md) (existing R-01..R-05):

| ID | Risk | Likelihood | Impact | Mitigation |
|----|------|-----------|--------|------------|
| R-06 | **License contamination** — accidentally copying supoclip code/fixtures | Medium | High | Clean-room rule in §1.2; review checklist on every FX PR; no `reference_repos` imports; own fixtures only. |
| R-07 | **Determinism drift** — resolver output changes between runs/machines | Medium | Medium | Stable SHA-256-based RNG (no `hash()`); seed in `cache_params`; golden JSON regression; run twice in CI. |
| R-08 | **FFmpeg filter complexity** — filter graph errors on long/multi-cue clips | High | Medium | Build filters incrementally; unit-test emitted strings; cap cue counts via budgets; fall back to hard cut if a transition fails. |
| R-09 | **Windows path escaping** — spaces/colons in ASS/LUT/SFX paths break filters | Medium | High | Route every path through [`escape_ffmpeg_filter_path()`](backend/src/viralcut/editing/captions.py:485); add a no-raw-drive-letter assertion to FX filter tests. |
| R-10 | **Performance** — many cues make renders slow on CPU | Medium | Medium | Budgets per style; single-encode chain; cache `FxScene`; keep music/ducking optional. |
| R-11 | **Audio loudness mismatch** — `loudnorm` two-pass vs one-pass inconsistency | Low | Medium | Pin a one-pass `loudnorm` profile with fixed target; assert −14 LUFS ±1 in verification. |
| R-12 | **Dep drift** — new `yt-dlp`/`opencv-python` versions | Low | Low | Declare with sensible lower bounds; keep vision optional extra so core install stays light. |
| R-13 | **Warp/caption desync** — captions not remapped after speed changes | Medium | High | Always remap captions through the same `E→F` clock helpers; add a desync test. |

---

## 6. Definition of Done / Acceptance Criteria

The overall effort is **Done** when **all** of the following hold on Windows 11, zero-cost:

1. **Hygiene:** no hardcoded secrets anywhere (`apps/web/src` scanned); `yt-dlp` +
   `opencv-python` declared; batch `punch_in`/`tighten_silence`/`platform` actually
   affect renders; docs (README, scoring-signals, PLAN, stage docstring) consistent.
2. **Contracts:** [`EditPlan`](backend/src/viralcut/core/schemas.py:203) can carry a
   validated `FxPlan`; the LLM-facing schema uses word ids only; instant kinds and
   warp-dependent `F` cues are enforced by validators.
3. **Determinism:** `resolve_fx_scene()` is byte-identical across two runs with the
   same seed; golden JSON fixtures pass; no reliance on Python's salted `hash()`.
4. **Render:** a real clip renders with animated captions, at least one grade,
   punches, a transition, a censor, a warp segment, and loudness-normalized audio
   (−14 LUFS / −1 dBTP), with every path Windows-escaped.
5. **Framing:** framing policies selectable; reframe checks produce `QACheck`s and
   surface regressions in `QAReport`.
6. **Job infra:** renders run through the local SQLite queue with dedupe, admission
   control, and dead-lettering; no paid services or external brokers.
7. **Frontend:** style selector + silence-tightening toggle work; the app builds;
   no keys committed.
8. **Verification:** full pytest (unit + integration), `ruff`, `mypy`, `viralcut
   doctor`, and a CLI smoke render all pass; results recorded under
   `docs/verification/`.
9. **License:** zero supoclip code/assets vendored; all assets CC0/public-domain or
   generated; the clean-room checklist is satisfied.

---

## Appendix A — Recommended Execution Order (one-line summary)

`Phase 0` → `Phase 1` → `Phase 2` → `Phase 3` → (`Phase 4` ∥ `Phase 5`) → `Phase 6` → `Phase 7`.

## Appendix B — Open Questions for the Owner

1. Should `opencv-python` be a core dependency or an optional `vision` extra? (Recommend: optional extra, since `face_tracker` already degrades gracefully.)
2. Do we ship any music/SFX assets, and if so which specific CC0 library? (Affects the audio bus.)
3. Should the in-process worker loop ship enabled by default, or be opt-in via config?
4. Is a **visual** FX preview in the frontend required for v1, or is a textual cue list acceptable?
5. Any preference on the loudness profile (broadcast −23 LUFS vs streaming −14 LUFS)? (Recommend: −14 LUFS for short-form.)
