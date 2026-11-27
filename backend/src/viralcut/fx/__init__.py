"""ViralCut FX layer - engine-independent, clean-room contracts.

The :mod:`viralcut.fx` package defines the **what** and **when** of editing
effects as pure Pydantic data, plus the deterministic clock math that maps it onto
the finished timeline. Nothing here imports FFmpeg, OpenCV or FFmpeg-bound code at
import time, so it stays trivially testable and resumable. The two translation
sub-modules (:mod:`~viralcut.fx.warp`, :mod:`~viralcut.fx.audio_bus`) and
:mod:`~viralcut.fx.censor` are also pure string/Pydantic work with no I/O.

Public surface
--------------
* Kinds & instant set: :class:`FxCueKind`, :data:`INSTANT_KINDS`.
* Contracts: :class:`EditStyle`, :class:`Beat`, :class:`EditBeats`,
  :class:`FxCue` (+ 13 concrete subclasses), the :data:`FxCueUnion`,
  :class:`FxScene`, :class:`FxPlan`, :class:`WarpPlan`, :class:`WarpPiece`,
  :class:`FaceTrack`, :class:`MatteWindow`, :class:`FxCaptionStyle`,
  :class:`FxHookTitle`.
* Clocks: :func:`s_to_e`, :func:`e_to_s`, :func:`e_to_f`, :func:`f_to_e`,
  :func:`instant_is_safe`.
* LLM boundary: :class:`EditPlanLLM` (word-id only), :func:`resolve_llm_hints`,
  :func:`to_llm`.
* Budgets: :class:`Budget` (+ :data:`BUDGETS` per style).
* Resolver: :func:`resolve_fx_scene`, :func:`resolve_fx_plan`,
  :data:`RESOLVER_VERSION`.
* Caption look: :class:`CaptionLook`, :data:`LOOKS`, :func:`look_for`,
  :func:`animation_tags`, :data:`ANIMATIONS`, :data:`HOOK_STYLES`.
* Censor: :class:`CensorSpan`, :func:`mask_text`, :func:`mask_word`,
  :func:`fold_token`, :func:`detect_censor_word_indices`, :func:`merge_spans`,
  :func:`bleep_spans_from_cues`, :data:`MASK_CHAR`.
* Time-warp: :class:`WarpSegment`, :func:`warp_segments`,
  :func:`rate_filter_expression`, :func:`build_setpts_expression`,
  :func:`total_f_duration`, :func:`build_video_warp_complex`,
  :func:`build_audio_warp_complex`.
* Audio bus: :data:`LOUDNESS_TARGET`, :data:`MUSIC_GAIN_DB`, :data:`BEEP_FREQ`,
  :func:`loudnorm_filter`, :func:`silence_source`, :func:`build_music_chain`,
  :func:`build_sfx_chain`, :func:`build_bleep_source`, :func:`build_bleep_chain`,
  :func:`music_available`.

This is a fresh re-implementation of *ideas* from the SupoClip analysis
(:file:`docs/analysis-supoclip.md`); no SupoClip source, schema or fixture was
copied.
"""

from __future__ import annotations

from viralcut.fx.audio_bus import (
    AUDIO_BUS_VERSION,
    BEEP_FREQ,
    LOUDNESS_TARGET,
    MUSIC_GAIN_DB,
    build_bleep_chain,
    build_bleep_source,
    build_music_chain,
    build_sfx_chain,
    loudnorm_filter,
    music_available,
    silence_source,
)
from viralcut.fx.budgets import BUDGETS, DEFAULT_BUDGET, budget_for
from viralcut.fx.captions_style import (
    ANIMATIONS,
    HOOK_STYLES,
    LOOKS,
    CaptionLook,
    animation_tags,
    hook_style_index,
    look_for,
)
from viralcut.fx.censor import (
    CENSOR_VERSION,
    MASK_CHAR,
    CensorSpan,
    bleep_spans_from_cues,
    detect_censor_word_indices,
    fold_token,
    mask_text,
    mask_word,
    merge_spans,
)
from viralcut.fx.clocks import (
    e_to_f,
    e_to_s,
    f_to_e,
    instant_is_safe,
    s_to_e,
)
from viralcut.fx.contracts import (
    FX_SCHEMA_VERSION,
    AccentCue,
    Beat,
    BleepCue,
    Clock,
    DesaturateCue,
    EditBeats,
    EditStyle,
    FaceBox,
    FaceSample,
    FaceTrack,
    FlashCue,
    FreezeCue,
    FreezeSpan,
    FxCaptionStyle,
    FxCue,
    FxCueUnion,
    FxHookTitle,
    FxPlan,
    FxScene,
    GlitchCue,
    MatteWindow,
    RateSegment,
    ReactionCue,
    SfxCue,
    ShakeCue,
    SpeedCue,
    StickerCue,
    TransitionCue,
    WarpPiece,
    WarpPlan,
    ZoomCue,
)
from viralcut.fx.framing import (
    FRAMING_VERSION,
    FramingPolicy,
    SplitLayout,
    blurred_fit_filter,
    choose_framing,
    escape_filter_path,
    split_layout_filter,
)
from viralcut.fx.kinds import BUDGET_FIELDS, INSTANT_KINDS, Budget, FxCueKind
from viralcut.fx.llm_schema import (
    BeatHintLLM,
    CalloutHintLLM,
    CensorHintLLM,
    EditPlanLLM,
    EmphasisHintLLM,
    FxHints,
    HookHintLLM,
    index_transcript_words,
    iter_word_ids,
    resolve_llm_hints,
    to_llm,
)
from viralcut.fx.resolver import (
    RESOLVER_VERSION,
    resolve_fx_plan,
    resolve_fx_scene,
)
from viralcut.fx.warp import (
    WARP_VERSION,
    WarpSegment,
    build_audio_warp_complex,
    build_setpts_expression,
    build_video_warp_complex,
    rate_filter_expression,
    total_f_duration,
    warp_segments,
)

__all__ = [
    "ANIMATIONS",
    "AUDIO_BUS_VERSION",
    "BEEP_FREQ",
    "BUDGETS",
    "BUDGET_FIELDS",
    "CENSOR_VERSION",
    "DEFAULT_BUDGET",
    "FRAMING_VERSION",
    "FX_SCHEMA_VERSION",
    "HOOK_STYLES",
    "INSTANT_KINDS",
    "LOOKS",
    "LOUDNESS_TARGET",
    "MASK_CHAR",
    "MUSIC_GAIN_DB",
    "RESOLVER_VERSION",
    "WARP_VERSION",
    "AccentCue",
    "Beat",
    "BeatHintLLM",
    "BleepCue",
    "Budget",
    "CalloutHintLLM",
    "CaptionLook",
    "CensorHintLLM",
    "CensorSpan",
    "Clock",
    "DesaturateCue",
    "EditBeats",
    "EditPlanLLM",
    "EditStyle",
    "EmphasisHintLLM",
    "FaceBox",
    "FaceSample",
    "FaceTrack",
    "FlashCue",
    "FramingPolicy",
    "FreezeCue",
    "FreezeSpan",
    "FxCaptionStyle",
    "FxCue",
    "FxCueKind",
    "FxCueUnion",
    "FxHints",
    "FxHookTitle",
    "FxPlan",
    "FxScene",
    "GlitchCue",
    "HookHintLLM",
    "MatteWindow",
    "RateSegment",
    "ReactionCue",
    "SfxCue",
    "ShakeCue",
    "SpeedCue",
    "SplitLayout",
    "StickerCue",
    "TransitionCue",
    "WarpPiece",
    "WarpPlan",
    "WarpSegment",
    "ZoomCue",
    "animation_tags",
    "bleep_spans_from_cues",
    "blurred_fit_filter",
    "budget_for",
    "build_audio_warp_complex",
    "build_bleep_chain",
    "build_bleep_source",
    "build_music_chain",
    "build_setpts_expression",
    "build_sfx_chain",
    "build_video_warp_complex",
    "choose_framing",
    "detect_censor_word_indices",
    "e_to_f",
    "e_to_s",
    "escape_filter_path",
    "f_to_e",
    "fold_token",
    "hook_style_index",
    "index_transcript_words",
    "instant_is_safe",
    "iter_word_ids",
    "look_for",
    "loudnorm_filter",
    "mask_text",
    "mask_word",
    "merge_spans",
    "music_available",
    "rate_filter_expression",
    "resolve_fx_plan",
    "resolve_fx_scene",
    "resolve_llm_hints",
    "s_to_e",
    "silence_source",
    "split_layout_filter",
    "to_llm",
    "total_f_duration",
    "warp_segments",
]
