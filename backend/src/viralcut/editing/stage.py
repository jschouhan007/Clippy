"""Render pipeline stage: edit plan → ffmpeg clips → persist job/progress.

:class:`RenderStage` (``name="render"``) turns the ranked candidates into an
engine-independent :class:`~viralcut.core.schemas.EditPlan` and renders each clip
to a vertical ``1080x1920`` MP4 with burned-in captions, writing ``.ass``/``.srt``
sidecars next to the clip. It is resumable at two levels:

* a completed run is skipped wholesale (stage queue + cache artifact);
* an individual clip whose output already exists is skipped, so a re-run after a
  partial failure only renders what is missing.

A :class:`~viralcut.projects.db.RenderJob` row records status, progress and the
produced output paths. Rendering is atomic (see
:func:`viralcut.editing.render.render_clip`), so a failed clip never leaves a
truncated file in the final location.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.cache import CacheKey, StageCache
from viralcut.core.config import Settings
from viralcut.core.exceptions import ViralCutError
from viralcut.core.ffmpeg import FFmpegCancelledError, active_render_job, is_render_job_cancelled
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_ffmpeg_thread_cap, low_priority_worker_context
from viralcut.core.schemas import EditPlan, MediaInfo
from viralcut.editing.captions import (
    CAPTION_PRESETS,
    CaptionConfig,
    CaptionTrack,
    build_caption_track,
    caption_config_for_platform,
    write_ass,
    write_srt,
)
from viralcut.editing.fx_render import build_caption_ass, remap_track_to_f
from viralcut.editing.plan import PlanConfig, build_edit_plan
from viralcut.editing.render import (
    ClipRenderRequest,
    ClipRenderResult,
    HookOverlayConfig,
    RenderConfig,
    compute_output_paths,
    render_clip,
)
from viralcut.editing.tightener import (
    build_ffmpeg_select_expression,
    plan_tightened_cuts,
    quantize_keep_ranges,
    remap_words_to_tightened,
)
from viralcut.fx.contracts import EditStyle, FxScene
from viralcut.fx.resolver import resolve_fx_scene
from viralcut.ingest.stage import IngestResult, IngestStage
from viralcut.intelligence.segmenter import flatten_words
from viralcut.intelligence.stage import RankResult, RankStage
from viralcut.projects.db import (
    create_render_job,
    init_db,
    session_scope,
    update_render_job,
)
from viralcut.transcription.stage import TranscriptionStage, TranscriptResult
from viralcut.workers.fx_cache import fx_scene_cache_key
from viralcut.workers.queue import StageQueue
from viralcut.workers.stage import PipelineContext, PipelineStage

__all__ = ["RenderResult", "RenderStage", "RenderedClip"]

_logger = get_logger("editing.stage")


class RenderedClip(BaseModel):
    """A single rendered clip and its produced artifacts."""

    model_config = ConfigDict(extra="forbid")

    clip_id: str
    index: int
    in_point: float
    out_point: float
    duration: float
    output_path: str
    thumbnail_path: str | None = None
    caption_ass: str | None = None
    caption_srt: str | None = None
    has_audio: bool = True
    skipped: bool = False
    #: Id of the resolved FX scene burned into the clip (``None`` when FX is off).
    fx_scene_id: str | None = None
    #: Whether the FX render path (filter_complex) was used for this clip.
    fx_applied: bool = False
    #: Framing tracker mode used (active_speaker, face, person, motion, center, etc.).
    tracking_mode: str = "center"
    #: Human-readable reason if centered/motion fallback occurred.
    fallback_reason: str | None = None


class RenderResult(BaseModel):
    """Outcome of the render stage."""

    model_config = ConfigDict(extra="forbid")

    clips: list[RenderedClip] = Field(default_factory=list)
    exports_dir: str = ""
    job_id: str | None = None
    skipped: bool = False

    @property
    def count(self) -> int:
        return len(self.clips)

    @property
    def output_paths(self) -> list[str]:
        return [clip.output_path for clip in self.clips]


class RenderStage(PipelineStage):
    """Render the edit plan into vertical clips with burned-in captions."""

    name = "render"
    version = "1.0.0"

    def __init__(
        self,
        *,
        cache: StageCache | None = None,
        settings: Settings | None = None,
        database_url: str | None = None,
        render_config: RenderConfig | None = None,
        plan_config: PlanConfig | None = None,
        caption_config: CaptionConfig | None = None,
        captions: bool = True,
        thumbnails: bool = True,
        visual_effect: str = "none",
        exports_dir: Path | None = None,
        force: bool = False,
        fx_enabled: bool | None = None,
        fx_style: str | None = None,
        fx_seed: int | None = None,
        tighten_silence: bool = False,
        music_path: Path | None = None,
        sfx_dir: Path | None = None,
        loudness_target: tuple[float, float] | None = None,
        burn_hook: bool = False,
        hook_texts: dict[str, str] | None = None,
        crop_overrides: dict[str, dict[str, Any]] | None = None,
        target_language: str | None = None,
        bilingual: bool = False,
        watch_job_id: str | None = None,
        caption_font_size: int | None = None,
        strict_under_1min: bool = False,
        profile_id: str | None = None,
        timeline_plans: dict[str, Any] | None = None,
        character_focus: dict[str, Any] | None = None,
    ) -> None:
        self._cache = cache
        self._settings = settings
        self._database_url = database_url
        self._render_config_override = render_config
        self._plan_config_override = plan_config
        self._caption_config = caption_config
        self._captions = captions
        self._thumbnails = thumbnails
        self._visual_effect = visual_effect
        self._exports_dir = exports_dir
        self._force = force
        self._fx_enabled_override = fx_enabled
        self._fx_style_override = fx_style
        self._fx_seed_override = fx_seed
        self._tighten_silence = tighten_silence
        self._music_path = music_path
        self._sfx_dir = sfx_dir
        self._loudness_target = loudness_target
        self._burn_hook = burn_hook
        self._hook_texts = hook_texts
        self._crop_overrides = crop_overrides
        self._target_language = target_language
        self._bilingual = bilingual
        self._watch_job_id = watch_job_id
        self._caption_font_size = caption_font_size
        self._strict_under_1min = strict_under_1min
        self._profile_id = profile_id
        self._timeline_plans = dict(timeline_plans or {})
        self._character_focus = character_focus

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
        if self._render_config_override is not None:
            cfg = self._render_config_override
        else:
            cfg = RenderConfig(
                thumbnail=self._thumbnails,
                burn_captions=self._captions,
                visual_effect=self._visual_effect,
                music_path=self._music_path,
                sfx_dir=self._sfx_dir,
                loudness_target=self._loudness_target,
            )
        if self._strict_under_1min:
            cap = 59.2 if cfg.max_duration is None else min(float(cfg.max_duration), 59.2)
            return replace(cfg, max_duration=cap)
        return cfg

    def _fx_enabled(self, ctx: PipelineContext) -> bool:
        """Return whether the FX layer should be resolved/rendered for this run."""
        if self._fx_enabled_override is not None:
            return self._fx_enabled_override
        return bool(self._resolve_settings(ctx).fx_enabled)

    def _edit_style(self, ctx: PipelineContext) -> EditStyle:
        """Return the configured FX edit style (defaults to ``clean``)."""
        raw = self._fx_style_override
        if raw is None:
            raw = getattr(self._resolve_settings(ctx), "fx_style", None)
        try:
            return EditStyle(raw if raw is not None else EditStyle.CLEAN)
        except ValueError:
            return EditStyle.CLEAN

    def _fx_seed(self, ctx: PipelineContext) -> int:
        """Return the base FX seed (same seed -> byte-identical FX)."""
        if self._fx_seed_override is not None:
            return int(self._fx_seed_override)
        return int(self._resolve_settings(ctx).fx_seed)

    def _plan_config(self, plan: EditPlan) -> PlanConfig:
        if self._plan_config_override is not None:
            return self._plan_config_override
        return PlanConfig(
            width=plan.width, height=plan.height, aspect_ratio=plan.aspect_ratio
        )

    # -- edit plan resolution ---------------------------------------------
    def _resolve_audio_wav(self, ctx: PipelineContext, cache: StageCache) -> Path | None:
        existing = ctx.artifacts.get("ingest")
        if isinstance(existing, IngestResult) and existing.audio_path.is_file():
            return existing.audio_path
        ingest_stage = IngestStage(cache=cache, database_url=self._database_url_for(ctx))
        cached = cache.get(ingest_stage.cache_key(ctx))
        if isinstance(cached, dict) and cached.get("audio_path"):
            p = Path(str(cached["audio_path"]))
            if p.is_file():
                return p
        return None

    def _resolve_media(self, ctx: PipelineContext, cache: StageCache) -> MediaInfo | None:
        existing = ctx.artifacts.get("ingest")
        if isinstance(existing, IngestResult):
            return existing.media
        ingest_stage = IngestStage(cache=cache, database_url=self._database_url_for(ctx))
        cached = cache.get(ingest_stage.cache_key(ctx))
        if isinstance(cached, dict) and cached.get("media"):
            return IngestResult.from_dict(cached).media
        return None

    def _resolve_ranked(self, ctx: PipelineContext, cache: StageCache) -> RankResult:
        existing = ctx.artifacts.get("rank")
        if isinstance(existing, RankResult):
            return existing
        rank_stage = RankStage(cache=cache, database_url=self._database_url_for(ctx))
        cached = cache.get(rank_stage.cache_key(ctx))
        if isinstance(cached, dict) and cached.get("candidates") is not None:
            return RankResult.model_validate(cached)
        raise ViralCutError(
            "No ranked candidates available; run the rank stage before rendering."
        )

    def _resolve_plan(self, ctx: PipelineContext, cache: StageCache) -> EditPlan:
        existing = ctx.artifacts.get("edit_plan")
        if isinstance(existing, EditPlan):
            return existing

        ranked = self._resolve_ranked(ctx, cache)
        candidates = ranked.candidates
        if self._strict_under_1min:
            candidates = [
                c.model_copy(update={"end": round(c.start + 59.0, 3)})
                if (c.end - c.start) > 59.0
                else c
                for c in candidates
            ]
        media = self._resolve_media(ctx, cache)
        audio_wav_path = self._resolve_audio_wav(ctx, cache)
        plan_config = self._plan_config_override or PlanConfig()
        if self._character_focus is not None and plan_config.character_focus is None:
            plan_config = replace(plan_config, character_focus=self._character_focus)
        effective_hook_texts = dict(self._hook_texts or {})
        if self._burn_hook:
            from viralcut.intelligence.clickbait import distill_clickbait_caption

            for c in candidates:
                if not (effective_hook_texts.get(c.id) or "").strip():
                    derived = (getattr(c, "hook_caption", None) or "").strip()
                    if not derived and (c.text or "").strip():
                        derived, _ = distill_clickbait_caption(c.text or "", clip_start=c.start, clip_end=c.end)
                    if derived:
                        effective_hook_texts[c.id] = derived

        plan_cache_key = CacheKey.from_params(
            source_hash=ctx.source_hash,
            stage_name="edit_plan",
            stage_version="1.0.0",
            params={
                "candidates": [(c.id, round(c.start, 3), round(c.end, 3)) for c in candidates],
                "w": plan_config.width,
                "h": plan_config.height,
                "aspect": plan_config.aspect_ratio,
                "strategy": plan_config.crop_strategy.value,
                "framing_mode": plan_config.default_framing_mode,
                "split": plan_config.split_two_speakers,
                "overrides": self._crop_overrides or {},
                "hooks": effective_hook_texts or {},
                "char_focus": plan_config.character_focus or {},
            },
        )
        if not self._force and cache.exists(plan_cache_key):
            cached_plan = cache.get(plan_cache_key)
            if isinstance(cached_plan, dict):
                try:
                    plan = EditPlan.model_validate(cached_plan)
                    ctx.artifacts["edit_plan"] = plan
                    return plan
                except Exception:
                    pass

        plan = build_edit_plan(
            candidates,
            source_hash=ctx.source_hash,
            source_path=Path(ctx.source_path) if ctx.source_path else None,
            media=media,
            config=plan_config,
            clip_order=[candidate.id for candidate in candidates],
            cache=cache,
            crop_overrides=self._crop_overrides,
            hook_texts=effective_hook_texts or None,
            audio_wav_path=audio_wav_path,
        )
        cache.set(plan_cache_key, plan.model_dump(mode="json"))
        ctx.artifacts["edit_plan"] = plan
        return plan

    def _resolve_transcript(
        self, ctx: PipelineContext, cache: StageCache
    ) -> TranscriptResult | None:
        existing = ctx.artifacts.get("transcribe")
        if isinstance(existing, TranscriptResult):
            return existing
        transcribe_stage = TranscriptionStage(
            cache=cache, database_url=self._database_url_for(ctx)
        )
        cached = cache.get(transcribe_stage.cache_key(ctx))
        if isinstance(cached, dict) and cached.get("transcript"):
            return TranscriptResult.from_dict(cached)
        return None

    def _tighten_enabled(self, ctx: PipelineContext) -> bool:
        """Return whether the tightener should run (explicit flag or settings)."""
        if self._tighten_silence:
            return True
        return bool(getattr(self._resolve_settings(ctx), "fx_tighten_silence", False))

    def _with_media_defaults(
        self, config: RenderConfig, ctx: PipelineContext
    ) -> RenderConfig:
        """Fill optional music/SFX inputs from settings or built-in library."""
        settings = self._resolve_settings(ctx)
        music = config.music_path or getattr(settings, "fx_music_path", None)
        sfx = config.sfx_dir or getattr(settings, "fx_sfx_dir", None)
        if sfx is None and self._fx_enabled(ctx):
            try:
                from viralcut.fx.music_gen import get_sfx_dir

                sfx = get_sfx_dir(self._cache_for(ctx).cache_dir)
            except Exception:
                pass
        if music is None and sfx is None:
            return config
        return replace(config, music_path=music, sfx_dir=sfx)

    # -- FX + tightener resolution ----------------------------------------
    def _resolve_tighten_keep_ranges(
        self,
        ctx: PipelineContext,
        cache: StageCache,
        instruction: Any,
    ) -> list[tuple[float, float]] | None:
        """Return tightener keep ranges (clip-local E seconds) or ``None``.

        ``None`` means the tightener is disabled (or no transcript is available),
        which keeps the legacy un-tightened path byte-for-byte unchanged.
        """
        if not self._tighten_enabled(ctx):
            return None
        transcript_result = self._resolve_transcript(ctx, cache)
        if transcript_result is None:
            return None
        words = flatten_words(transcript_result.transcript)
        raw_ranges = plan_tightened_cuts(
            cast(Any, words),
            float(instruction.in_point),
            float(instruction.out_point),
            cut_fillers=bool(getattr(instruction, "tighten_cut_fillers", True)),
        )
        return quantize_keep_ranges(raw_ranges, fps=self._render_config().fps)

    def _resolve_fx_scene(
        self,
        ctx: PipelineContext,
        cache: StageCache,
        plan: EditPlan,
        instruction: Any,
        keep_ranges: list[tuple[float, float]] | None,
    ) -> FxScene | None:
        """Resolve (and cache) the deterministic FX scene for one clip.

        Returns ``None`` only when FX is disabled *and* the tightener is off, so the
        renderer keeps its legacy ``-vf`` path. When the tightener is on we always
        return a scene (even with FX disabled) so captions are re-timed correctly
        onto the compressed E timeline.
        """
        fx_enabled = self._fx_enabled(ctx)
        if not fx_enabled and keep_ranges is None:
            return None

        style = self._edit_style(ctx)
        seed = self._fx_seed(ctx)
        transcript_result = self._resolve_transcript(ctx, cache)
        transcript = transcript_result.transcript if transcript_result is not None else None

        fx_scene: FxScene
        if fx_enabled and transcript is not None:
            key = fx_scene_cache_key(
                plan, transcript, style=style, seed=seed, clip_id=instruction.clip_id
            )
            cached = cache.get(key)
            if isinstance(cached, dict) and cached.get("scene_id"):
                fx_scene = FxScene.model_validate(cached)
            else:
                fx_scene = resolve_fx_scene(
                    plan, instruction, transcript, style=style, seed=seed
                )
                cache.set(key, fx_scene.model_dump(mode="json"))
        else:
            clip_duration = max(0.0, float(instruction.out_point) - float(instruction.in_point))
            fx_scene = FxScene(
                scene_id=f"{instruction.clip_id}.fx",
                style=style,
                seed=seed,
                duration_e=clip_duration,
                duration_f=clip_duration,
            )

        if keep_ranges is None:
            return fx_scene

        # Re-assemble the tightened timeline: drop cut cues and re-time the
        # survivors; the warp is folded into the timeline so F == tightened E.
        from viralcut.editing.fx_render import remap_cues_to_kept

        tightened_duration = (
            round(sum(max(0.0, e - s) for s, e in keep_ranges), 6)
            if keep_ranges
            else fx_scene.duration_e
        )
        tidied = remap_cues_to_kept(fx_scene.cues, keep_ranges)
        return fx_scene.model_copy(
            update={
                "cues": tidied,
                "duration_e": tightened_duration,
                "duration_f": tightened_duration,
                "warp": None,
            }
        )

    # -- captions ----------------------------------------------------------
    @staticmethod
    def _brand_color_to_ass(hex_color: str | None) -> str | None:
        """Convert #RRGGBB hex to ASS &H00BBGGRR colour string."""
        if not hex_color:
            return None
        cleaned = hex_color.strip().lstrip("#")
        if len(cleaned) != 6:
            return None
        try:
            rr, gg, bb = cleaned[0:2], cleaned[2:4], cleaned[4:6]
            int(cleaned, 16)
            return f"&H00{bb}{gg}{rr}".upper()
        except ValueError:
            return None

    def _write_caption_sidecars(
        self,
        ctx: PipelineContext,
        cache: StageCache,
        instruction: Any,
        index: int,
        video_path: Path,
        *,
        render_config: RenderConfig | None = None,
        keep_ranges: list[tuple[float, float]] | None = None,
        fx_scene: FxScene | None = None,
    ) -> tuple[Path | None, Path | None, CaptionTrack | None]:
        """Write ``.ass`` and ``.srt`` sidecars for a clip; return their paths + track."""
        if not self._captions:
            return None, None, None

        captions_dir = video_path.parent / "captions"
        captions_dir.mkdir(parents=True, exist_ok=True)
        stem = f"clip_{index + 1:02d}"
        ass_path = captions_dir / f"{stem}.ass"
        srt_path = captions_dir / f"{stem}.srt"

        caption_config = self._caption_config
        if caption_config is None and getattr(instruction, "caption_style_ref", None):
            caption_config = CAPTION_PRESETS.get(instruction.caption_style_ref)
        if caption_config is None and fx_scene is not None:
            from viralcut.editing.fx_render import caption_config_for

            caption_config = caption_config_for(fx_scene.caption)

        r_cfg = render_config or self._render_config()
        words: list[Any] = []
        transcript_result = self._resolve_transcript(ctx, cache)
        source_lang = "en"
        if transcript_result is not None:
            words = flatten_words(transcript_result.transcript)
            source_lang = getattr(transcript_result.transcript, "language", "en") or "en"

        from viralcut.editing.translator import SUPPORTED_LANGUAGES, normalize_language_code

        norm_target = (
            normalize_language_code(self._target_language, allow_auto=False, default="")
            if self._target_language
            else ""
        )
        norm_source = normalize_language_code(source_lang, allow_auto=False, default="en")
        effective_cap_lang = norm_target or norm_source
        lang_info = SUPPORTED_LANGUAGES.get(effective_cap_lang)
        font_override = lang_info.get("font_hint") if effective_cap_lang == "hi" and lang_info else None

        brand_ass = self._brand_color_to_ass(getattr(r_cfg, "brand_color", None))
        safe_margin = getattr(instruction, "caption_safe_margin_v", None)
        caption_config = caption_config_for_platform(
            caption_config,
            r_cfg.width,
            r_cfg.height,
            raise_for_low_face=bool(safe_margin and safe_margin > int(r_cfg.height * 0.20)),
            font_name_override=font_override,
            brand_highlight_ass=brand_ass,
            font_size_override=self._caption_font_size,
        )
        if effective_cap_lang == "hi" and getattr(caption_config, "spacing", 0.0) != 0.0:
            from dataclasses import replace as _cap_replace

            caption_config = _cap_replace(caption_config, spacing=0.0)

        if keep_ranges is not None:
            # Re-time words onto the tightened timeline (already clip-local).
            words = remap_words_to_tightened(
                words, float(instruction.in_point), keep_ranges
            )
            tightened_duration = (
                round(sum(max(0.0, e - s) for s, e in keep_ranges), 6)
                if keep_ranges
                else 0.0
            )
            track = build_caption_track(
                words, 0.0, tightened_duration, config=caption_config
            )
        else:
            track = build_caption_track(
                words,
                float(instruction.in_point),
                float(instruction.out_point),
                config=caption_config,
            )

        # Optional local translation / bilingual subtitles (strictly EN <-> HI)
        if norm_target and norm_target != norm_source:
            from viralcut.editing.translator import translate_caption_track

            track, _eng = translate_caption_track(
                track,
                norm_target,
                source_lang=norm_source,
                bilingual=self._bilingual,
                settings=self._resolve_settings(ctx),
            )
            if norm_target == "hi":
                from dataclasses import replace as _cap_replace

                caption_config = _cap_replace(caption_config, font_name="Nirmala UI", spacing=0.0)

        # Only burn an opening hook banner when explicit custom hook_text was provided;
        # never auto-copy the first caption/transcript line across the top of the frame.
        explicit_hook = (getattr(instruction, "hook_text", None) or "").strip() or None
        hook_title = explicit_hook
        will_drawtext_hook = bool(
            explicit_hook and (fx_scene is None or fx_scene.hook is None)
        )
        if fx_scene is not None:
            # F-clock ASS (hook + animation look) burned after the time-warp/trim.
            from viralcut.editing.captions import render_srt

            ass_text = build_caption_ass(
                fx_scene,
                track,
                hook_title=hook_title,
                config_override=caption_config,
                allow_hook=bool(explicit_hook) and not will_drawtext_hook,
            )
            ass_text = self._append_brand_bumpers_ass(
                ass_text,
                r_cfg,
                clip_duration=float(fx_scene.duration_f or (instruction.out_point - instruction.in_point)),
            )
            ass_path.write_text(ass_text, encoding="utf-8")
            srt_path.write_text(
                render_srt(remap_track_to_f(track, fx_scene.warp)), encoding="utf-8"
            )
        else:
            # Avoid double-burning hook via both ASS and drawtext filter
            ass_hook = None if will_drawtext_hook else hook_title
            write_ass(ass_path, track, config=caption_config, hook_title=ass_hook)
            clip_dur = (
                sum(max(0.0, e - s) for s, e in keep_ranges)
                if keep_ranges is not None
                else max(0.0, float(instruction.out_point) - float(instruction.in_point))
            )
            ass_raw = ass_path.read_text(encoding="utf-8")
            ass_bumped = self._append_brand_bumpers_ass(ass_raw, r_cfg, clip_duration=clip_dur)
            if ass_bumped != ass_raw:
                ass_path.write_text(ass_bumped, encoding="utf-8")
            write_srt(srt_path, track)
        return ass_path, srt_path, track

    @staticmethod
    def _append_brand_bumpers_ass(ass_text: str, render_config: RenderConfig, *, clip_duration: float) -> str:
        """Append subtle intro/outro branding bumper overlays into ASS if configured."""
        from viralcut.editing.captions import format_ass_timestamp

        intro = (getattr(render_config, "intro_text", None) or "").strip()
        outro = (getattr(render_config, "outro_text", None) or "").strip()
        if not intro and not outro:
            return ass_text
        extras: list[str] = []
        if intro:
            clean = intro.replace("\n", " ").replace("{", "\\{").replace("}", "\\}")
            end_t = min(max(0.8, clip_duration), 3.0)
            extras.append(f"Dialogue: 2,0:00:00.00,{format_ass_timestamp(end_t)},Default,,0,0,0,,{{\\an8\\fs34\\b1\\alpha&H33&}}{clean}")
        if outro and clip_duration > 1.5:
            clean = outro.replace("\n", " ").replace("{", "\\{").replace("}", "\\}")
            start_t = max(0.0, clip_duration - 3.0)
            extras.append(f"Dialogue: 2,{format_ass_timestamp(start_t)},{format_ass_timestamp(clip_duration)},Default,,0,0,0,,{{\\an8\\fs34\\b1\\alpha&H33&}}{clean}")
        return ass_text.rstrip() + "\n" + "\n".join(extras) + "\n"

    # -- cache params ------------------------------------------------------
    def cache_params(self, ctx: PipelineContext) -> dict[str, Any]:
        render = self._render_config()
        plan = self._plan_config_override or PlanConfig()
        return {
            "width": render.width,
            "height": render.height,
            "fps": render.fps,
            "crf": render.crf,
            "preset": render.preset,
            "audio_bitrate": render.audio_bitrate,
            "video_codec": render.video_codec,
            "quality_level": render.quality_level,
            "burn_captions": render.burn_captions,
            "thumbnail": render.thumbnail,
            "captions": self._captions,
            "crop_strategy": plan.crop_strategy.value,
            "aspect_ratio": plan.aspect_ratio,
            "default_framing_mode": plan.default_framing_mode,
            "caption_style_ref": plan.caption_style_ref,
            "visual_effect": self._visual_effect,
            "fx_enabled": self._fx_enabled(ctx),
            "fx_style": self._edit_style(ctx).value,
            "fx_seed": self._fx_seed(ctx),
            "tighten_silence": self._tighten_silence,
            "target_language": self._target_language or "",
            "bilingual": self._bilingual,
            "brand_color": render.brand_color or "",
            "intro_text": render.intro_text or "",
            "outro_text": render.outro_text or "",
            "caption_font_size": self._caption_font_size or 0,
            "strict_under_1min": self._strict_under_1min,
            "character_focus": self._character_focus or {},
        }

    def _is_watch_cancelled(self, database_url: str | None) -> bool:
        if not self._watch_job_id:
            return False
        from viralcut.projects.db import get_render_job

        with session_scope(database_url) as session:
            j = get_render_job(session, self._watch_job_id)
            return bool(j and j.status == "cancelled")

    # -- main --------------------------------------------------------------
    def run(self, ctx: PipelineContext) -> RenderResult:
        """Render every planned clip; resumable via cache, queue and per-clip skip.

        Uses a ThreadPoolExecutor for parallel rendering when multiple clips are
        available, respecting ``max_concurrent_renders`` from settings.
        """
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
                _logger.info("Render: skipping (already done) for %s", ctx.project_id)
                result = RenderResult.model_validate(cached)
                result.skipped = True
                ctx.artifacts["render"] = result
                return result

        plan = self._resolve_plan(ctx, cache)
        exports_dir = self._exports_dir_for(ctx)
        render_config = self._with_media_defaults(self._render_config(), ctx)

        queue.mark_running(self.name, self.version)
        with session_scope(database_url) as session:
            job = create_render_job(session, ctx.project_id)
            job_id = job.id

        rendered: list[RenderedClip] = []
        total = len(plan.clips)

        # Determine parallelism: default 1 to keep CPU/iGPU headroom and prevent freezes
        settings = self._resolve_settings(ctx)
        max_workers = min(
            max(1, int(getattr(settings, "max_concurrent_renders", 1) or 1)),
            max(1, total),
        )

        try:
            if total <= 1:
                # Single-clip direct path
                for index, instruction in enumerate(plan.clips):
                    if self._is_watch_cancelled(database_url):
                        raise ViralCutError("Render job cancelled by user.")
                    clip = self._prepare_and_render_clip(
                        ctx, cache, plan, instruction, index,
                        exports_dir, render_config, database_url,
                    )
                    rendered.append(clip)

                    progress = (index + 1) / total if total else 1.0
                    with session_scope(database_url) as session:
                        update_render_job(
                            session, job_id, status="running", progress=progress,
                            output_paths=[c.output_path for c in rendered],
                        )
            elif max_workers <= 1:
                # Heterogeneous 2-stage pipeline: overlap clip[i+1] CPU prep (STFT + AI director + ASS)
                # with clip[i] VCN hardware video encode so neither CPU nor iGPU sits idle while keeping max 1 encode.
                with ThreadPoolExecutor(max_workers=1) as prep_exec:
                    next_prep = prep_exec.submit(
                        self._prepare_clip_job,
                        ctx, cache, plan, plan.clips[0], 0,
                        exports_dir, render_config,
                    )
                    for index in range(total):
                        if self._is_watch_cancelled(database_url):
                            next_prep.cancel()
                            raise ViralCutError("Render job cancelled by user.")
                        prepared = next_prep.result()
                        if index + 1 < total:
                            next_prep = prep_exec.submit(
                                self._prepare_clip_job,
                                ctx, cache, plan, plan.clips[index + 1], index + 1,
                                exports_dir, render_config,
                            )
                        clip = self._execute_prepared_clip(
                            prepared, render_config=render_config,
                        )
                        rendered.append(clip)

                        progress = (index + 1) / total
                        with session_scope(database_url) as session:
                            update_render_job(
                                session, job_id, status="running", progress=progress,
                                output_paths=[c.output_path for c in rendered],
                            )
            else:
                # Parallel rendering via ThreadPoolExecutor
                _logger.info(
                    "Render: parallel mode with %d workers for %d clips",
                    max_workers, total,
                )
                futures = {}
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    for index, instruction in enumerate(plan.clips):
                        future = executor.submit(
                            self._prepare_and_render_clip,
                            ctx, cache, plan, instruction, index,
                            exports_dir, render_config, database_url,
                        )
                        futures[future] = index

                    # Collect results as they complete
                    results_map: dict[int, RenderedClip] = {}
                    done_count = 0
                    for future in as_completed(futures):
                        if self._is_watch_cancelled(database_url):
                            for pending_fut in futures:
                                pending_fut.cancel()
                            raise ViralCutError("Render job cancelled by user.")
                        idx = futures[future]
                        results_map[idx] = future.result()
                        done_count += 1
                        progress = done_count / total
                        with session_scope(database_url) as session:
                            update_render_job(
                                session, job_id, status="running", progress=progress,
                                output_paths=[
                                    results_map[i].output_path
                                    for i in sorted(results_map)
                                ],
                            )

                # Reorder by original index
                rendered = [results_map[i] for i in range(total)]

            result = RenderResult(
                clips=rendered,
                exports_dir=str(exports_dir),
                job_id=job_id,
            )
            cache.set(key, result.model_dump(mode="json"))
            with session_scope(database_url) as session:
                update_render_job(
                    session,
                    job_id,
                    status="done",
                    progress=1.0,
                    output_paths=result.output_paths,
                )
        except (FFmpegCancelledError, ViralCutError) as exc:
            if is_render_job_cancelled(self._watch_job_id) or "cancel" in str(exc).lower():
                with session_scope(database_url) as session:
                    update_render_job(session, job_id, status="cancelled", error=str(exc))
                raise
            with session_scope(database_url) as session:
                update_render_job(session, job_id, status="failed", error=str(exc))
            queue.mark_failed(self.name, self.version, str(exc))
            raise
        except Exception as exc:
            with session_scope(database_url) as session:
                update_render_job(session, job_id, status="failed", error=str(exc))
            queue.mark_failed(self.name, self.version, str(exc))
            raise

        queue.mark_done(self.name, self.version)
        ctx.artifacts["render"] = result
        _logger.info(
            "Render: %d clip(s) -> %s", result.count, exports_dir
        )
        return result

    def _prepare_clip_job(
        self,
        ctx: PipelineContext,
        cache: StageCache,
        plan: Any,
        instruction: Any,
        index: int,
        exports_dir: Path,
        render_config: RenderConfig,
    ) -> dict[str, Any]:
        """Run CPU-side clip preparation (tightener, STFT beats, FX scene, ASS/SRT sidecars)."""
        with low_priority_worker_context(low_priority=True):
            video_path, thumbnail_path = compute_output_paths(
                exports_dir, ctx.project_id, index, instruction.clip_id
            )
            keep_ranges = self._resolve_tighten_keep_ranges(ctx, cache, instruction)
            fx_scene = self._resolve_fx_scene(
                ctx, cache, plan, instruction, keep_ranges
            )
            select_expression = (
                build_ffmpeg_select_expression(keep_ranges)
                if keep_ranges is not None
                else None
            )
            ass_path, srt_path, _track = self._write_caption_sidecars(
                ctx, cache, instruction, index, video_path,
                render_config=render_config,
                keep_ranges=keep_ranges, fx_scene=fx_scene,
            )

            track_mode = getattr(instruction, "tracking_mode", "center")
            fb_reason = getattr(instruction, "fallback_reason", None)
            burn_ass = ass_path if render_config.burn_captions else None
            already = video_path.is_file() and video_path.stat().st_size > 0
            if already and not self._force:
                _logger.info(
                    "Render: clip %s already rendered, skipping",
                    instruction.clip_id,
                )
                skipped_dur = (
                    float(fx_scene.duration_f)
                    if (fx_scene is not None and (keep_ranges is not None or (fx_scene.warp is not None and not fx_scene.warp.is_identity())))
                    else float(instruction.out_point - instruction.in_point)
                )
                return {
                    "skipped_clip": RenderedClip(
                        clip_id=instruction.clip_id,
                        index=index,
                        in_point=float(instruction.in_point),
                        out_point=float(instruction.out_point),
                        duration=skipped_dur,
                        output_path=str(video_path),
                        thumbnail_path=str(thumbnail_path) if thumbnail_path.is_file() else None,
                        caption_ass=str(ass_path) if ass_path else None,
                        caption_srt=str(srt_path) if srt_path else None,
                        skipped=True,
                        fx_scene_id=fx_scene.scene_id if fx_scene else None,
                        fx_applied=fx_scene is not None,
                        tracking_mode=track_mode,
                        fallback_reason=fb_reason,
                    )
                }

            hook_overlay: HookOverlayConfig | None = None
            explicit_hook = (getattr(instruction, "hook_text", None) or "").strip() or None
            if explicit_hook and (fx_scene is None or fx_scene.hook is None):
                hook_overlay = HookOverlayConfig(text=explicit_hook)

            resolved_media = self._resolve_media(ctx, cache)
            has_audio = resolved_media.has_audio if resolved_media is not None else True
            resolved_ve = getattr(instruction, "visual_effect", "none") or render_config.visual_effect
            tl_plan = self._resolve_timeline_plan(
                ctx, cache, instruction, keep_ranges=keep_ranges, visual_effect=resolved_ve
            )
            request = ClipRenderRequest(
                clip_id=instruction.clip_id,
                index=index,
                source_path=Path(ctx.source_path),
                in_point=float(instruction.in_point),
                out_point=float(instruction.out_point),
                crop_strategy=instruction.crop_strategy,
                crop_box=instruction.crop_box,
                crop_keyframes=getattr(instruction, "crop_keyframes", None),
                caption_ass_path=burn_ass,
                output_path=video_path,
                thumbnail_path=thumbnail_path,
                has_audio=has_audio,
                visual_effect=resolved_ve,
                fx_scene=fx_scene,
                select_expression=select_expression,
                keep_ranges=keep_ranges,
                hook_overlay=hook_overlay,
                framing_mode=getattr(instruction, "framing_mode", "single_speaker"),
                shot_plans=getattr(instruction, "shot_plans", None),
                timeline_plan=tl_plan,
                cache_dir=self._resolve_settings(ctx).resolved_cache_dir(),
            )
            return {
                "skipped_clip": None,
                "request": request,
                "index": index,
                "instruction": instruction,
                "burn_ass": burn_ass,
                "fx_scene": fx_scene,
                "track_mode": track_mode,
                "fb_reason": fb_reason,
            }

    def _execute_prepared_clip(
        self,
        prepared: dict[str, Any],
        *,
        render_config: RenderConfig,
    ) -> RenderedClip:
        """Execute hardware-accelerated encode for a prepared clip request."""
        if prepared.get("skipped_clip") is not None:
            return prepared["skipped_clip"]
        instruction = prepared["instruction"]
        burn_ass = prepared["burn_ass"]
        fx_scene = prepared["fx_scene"]
        result: ClipRenderResult
        with active_render_job(self._watch_job_id):
            if is_render_job_cancelled(self._watch_job_id):
                raise ViralCutError("Render job cancelled by user.")
            result = render_clip(prepared["request"], config=render_config)
        return RenderedClip(
            clip_id=result.clip_id,
            index=prepared["index"],
            in_point=float(instruction.in_point),
            out_point=float(instruction.out_point),
            duration=result.duration,
            output_path=str(result.output_path),
            thumbnail_path=str(result.thumbnail_path)
            if result.thumbnail_path and result.thumbnail_path.is_file()
            else None,
            caption_ass=str(burn_ass) if burn_ass else None,
            caption_srt=str(burn_ass.with_suffix(".srt")) if burn_ass else None,
            has_audio=result.has_audio,
            skipped=result.skipped,
            fx_scene_id=fx_scene.scene_id if fx_scene else None,
            fx_applied=fx_scene is not None,
            tracking_mode=prepared["track_mode"],
            fallback_reason=prepared["fb_reason"],
        )

    def _prepare_and_render_clip(
        self,
        ctx: PipelineContext,
        cache: StageCache,
        plan: Any,
        instruction: Any,
        index: int,
        exports_dir: Path,
        render_config: RenderConfig,
        database_url: str | None,
    ) -> RenderedClip:
        """Prepare captions/FX and render a single clip (thread-safe)."""
        prepared = self._prepare_clip_job(
            ctx, cache, plan, instruction, index, exports_dir, render_config
        )
        return self._execute_prepared_clip(prepared, render_config=render_config)

    def _resolve_timeline_plan(
        self,
        ctx: PipelineContext,
        cache: StageCache,
        instruction: Any,
        *,
        keep_ranges: list[tuple[float, float]] | None = None,
        visual_effect: str = "none",
    ) -> Any | None:
        """Resolve an explicit saved :class:`ClipTimelinePlan` or run the AI Director."""
        from viralcut.fx.ai_director import ClipTimelinePlan, ai_direct_clip
        from viralcut.fx.audio_analysis import analyze_wav_beats

        explicit = self._timeline_plans.get(instruction.clip_id)
        if explicit is not None:
            return (
                explicit
                if isinstance(explicit, ClipTimelinePlan)
                else ClipTimelinePlan.model_validate(explicit)
            )
        if not self._fx_enabled(ctx):
            return None

        transcript_res = self._resolve_transcript(ctx, cache)
        if transcript_res is None:
            return None
        words = flatten_words(transcript_res.transcript)
        in_pt = float(instruction.in_point)
        out_pt = float(instruction.out_point)
        clip_words = [
            w for w in words if float(w.end) > in_pt and float(w.start) < out_pt
        ]
        clip_text = " ".join(str(w.text) for w in clip_words)

        audio_analysis = None
        ingest_art = ctx.artifacts.get("ingest")
        audio_path = getattr(ingest_art, "audio_path", None) if ingest_art else None
        if audio_path:
            try:
                audio_analysis = analyze_wav_beats(audio_path, start=in_pt, end=out_pt)
            except Exception:
                audio_analysis = None

        plan = ai_direct_clip(
            clip_id=instruction.clip_id,
            clip_start=in_pt,
            clip_end=out_pt,
            words=clip_words,
            transcript_text=clip_text,
            audio_analysis=audio_analysis,
            profile_override=self._profile_id,
        )
        eff_ve = (visual_effect or "none").strip().lower()
        explicit_profile = bool(self._profile_id and self._profile_id.strip().lower() != "auto")
        if eff_ve != "none" or (self._edit_style(ctx) == EditStyle.CLEAN and not explicit_profile):
            plan = plan.model_copy(update={"color_look": "none"})
        return plan

    def _render_one(
        self,
        ctx: PipelineContext,
        instruction: Any,
        index: int,
        video_path: Path,
        thumbnail_path: Path,
        burn_ass: Path | None,
        render_config: RenderConfig,
        *,
        fx_scene: FxScene | None = None,
        select_expression: str | None = None,
        keep_ranges: list[tuple[float, float]] | None = None,
        hook_overlay: HookOverlayConfig | None = None,
    ) -> RenderedClip:
        """Render a single planned clip and return its record."""
        resolved_media = self._resolve_media(ctx, self._cache_for(ctx))
        has_audio = resolved_media.has_audio if resolved_media is not None else True

        track_mode = getattr(instruction, "tracking_mode", "center")
        fb_reason = getattr(instruction, "fallback_reason", None)
        framing_mode = getattr(instruction, "framing_mode", "single_speaker")
        shot_plans = getattr(instruction, "shot_plans", None)
        cache = self._cache_for(ctx)
        resolved_ve = getattr(instruction, "visual_effect", "none") or render_config.visual_effect
        tl_plan = self._resolve_timeline_plan(
            ctx, cache, instruction, keep_ranges=keep_ranges, visual_effect=resolved_ve
        )

        request = ClipRenderRequest(
            clip_id=instruction.clip_id,
            index=index,
            source_path=Path(ctx.source_path),
            in_point=float(instruction.in_point),
            out_point=float(instruction.out_point),
            crop_strategy=instruction.crop_strategy,
            crop_box=instruction.crop_box,
            crop_keyframes=getattr(instruction, "crop_keyframes", None),
            caption_ass_path=burn_ass,
            output_path=video_path,
            thumbnail_path=thumbnail_path,
            has_audio=has_audio,
            visual_effect=resolved_ve,
            fx_scene=fx_scene,
            select_expression=select_expression,
            keep_ranges=keep_ranges,
            hook_overlay=hook_overlay,
            framing_mode=framing_mode,
            shot_plans=shot_plans,
            timeline_plan=tl_plan,
            cache_dir=self._resolve_settings(ctx).resolved_cache_dir(),
        )
        result: ClipRenderResult = render_clip(request, config=render_config)
        return RenderedClip(
            clip_id=result.clip_id,
            index=index,
            in_point=float(instruction.in_point),
            out_point=float(instruction.out_point),
            duration=result.duration,
            output_path=str(result.output_path),
            thumbnail_path=str(result.thumbnail_path)
            if result.thumbnail_path and result.thumbnail_path.is_file()
            else None,
            caption_ass=str(burn_ass) if burn_ass else None,
            caption_srt=str(burn_ass.with_suffix(".srt")) if burn_ass else None,
            has_audio=result.has_audio,
            skipped=result.skipped,
            fx_scene_id=fx_scene.scene_id if fx_scene else None,
            fx_applied=fx_scene is not None,
            tracking_mode=track_mode,
            fallback_reason=fb_reason,
        )
