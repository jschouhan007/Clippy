"""Creator Studio No. 2 Renderer — High-Retention Narrated Viral Reels.

Combines:
1. Per-beat offline TTS narration + calibrated word-level timestamps,
2. Rapid pattern-interrupt visual cuts sourced from key video moments,
3. Smart 9:16 portrait crop / face-centering + continuous motion VFX,
4. Real FFmpeg ``xfade`` transitions + optional transition SFX & music bed,
5. Lots of jumpy, animated karaoke/pop captions locked to TTS speech audio.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import wave
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from viralcut.core.config import Settings
from viralcut.core.ffmpeg import (
    FFmpegCancelledError,
    detect_hw_encoder,
    get_clean_mp4_metadata_args,
    get_hw_decoder_args,
    get_hw_encoder_args,
    is_render_job_cancelled,
    run_ffmpeg,
)
from viralcut.core.logging import get_logger
from viralcut.core.resources import get_ffmpeg_thread_cap, low_priority_worker_context
from viralcut.core.schemas import MediaInfo, TranscriptWord
from viralcut.editing.captions import (
    CAPTION_PRESETS,
    build_caption_track,
    caption_config_for_platform,
    escape_ffmpeg_filter_path,
    render_ass,
    render_srt,
)
from viralcut.editing.quality_profiles import (
    resolve_export_dimensions,
    resolve_quality_tier,
    resolve_target_fps,
)
from viralcut.fx.music_gen import get_music_track_path, get_sfx_dir
from viralcut.fx.overlays import build_progress_bar_filter
from viralcut.fx.transitions import build_xfade_concat_chains, resolve_xfade_name
from viralcut.narration.schemas import (
    NarratedRenderConfig,
    NarratedRenderResult,
    NarrationBeat,
    NarrationPlan,
)
from viralcut.narration.tts import synthesize_speech_with_timings

__all__ = ["render_narrated_clip"]

_logger = get_logger("narration.renderer")

_PACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "viral_max": ("whip_pan", "zoom_punch", "flash_tx", "slide_left", "glitch_tx", "sword_slash", "rgb_split_tx", "zoom_through"),
    "story_cinematic": ("cross_dissolve", "zoom_in", "dip_black", "push_left", "blur_dissolve", "page_turn", "film_burn"),
    "chaotic_memes": ("glitch_tx", "zoom_punch", "flash_tx", "spin", "whip_pan", "pixel_dissolve", "shake_cut", "blinds"),
    "clean_recap": ("cut", "cross_dissolve", "slide_left", "cover_reveal", "morph_cross"),
}

_PACK_VFX: dict[str, tuple[str, ...]] = {
    "viral_max": ("punch_in", "zoom_in", "flash_pop", "slow_zoom"),
    "story_cinematic": ("slow_zoom", "zoom_in"),
    "chaotic_memes": ("punch_in", "zoom_in", "flash_pop", "slow_zoom"),
    "clean_recap": ("slow_zoom", "none"),
}


@dataclass(frozen=True)
class _VisualShot:
    src_in: float
    trim_dur: float
    need_dur: float
    tx_after: str
    vfx: str
    crop_center_ratio: float | None = None
    use_blurred_fit: bool = False


def _build_silence_pcm(duration_sec: float, sample_rate: int = 48000) -> np.ndarray:
    samples = max(0, int(round(duration_sec * sample_rate)))
    return np.zeros((samples * 2,), dtype=np.int16)


def _concat_wav_tracks(
    segments: list[tuple[Path, list[TranscriptWord], NarrationBeat]],
    master_wav: Path,
    *,
    pause_between_beats: float = 0.14,
) -> tuple[float, list[TranscriptWord], list[tuple[float, float, NarrationBeat]]]:
    """Concatenate per-beat TTS WAVs cleanly and emit global word timestamps + beat spans."""
    sample_rate = 48000
    pcm_chunks: list[np.ndarray] = []
    global_words: list[TranscriptWord] = []
    beat_spans: list[tuple[float, float, NarrationBeat]] = []
    cursor = 0.0

    for idx, (wav_path, words, beat) in enumerate(segments):
        if idx > 0 and pause_between_beats > 0.01:
            sil = _build_silence_pcm(pause_between_beats, sample_rate=sample_rate)
            pcm_chunks.append(sil)
            cursor += sil.size / (2.0 * sample_rate)

        with wave.open(str(wav_path), "rb") as wf:
            ch = wf.getnchannels()
            sr = wf.getframerate()
            raw = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
        if ch == 1:
            stereo = np.repeat(raw, 2)
        elif ch > 2:
            stereo = raw.reshape(-1, ch)[:, :2].reshape(-1)
        else:
            stereo = raw
        if sr != sample_rate and stereo.size > 0:
            # Resample smoothly if needed
            tmp_res = wav_path.with_suffix(".48k.wav")
            run_ffmpeg(
                [
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(wav_path),
                    "-ac", "2", "-ar", str(sample_rate), "-c:a", "pcm_s16le",
                    str(tmp_res),
                ]
            )
            with wave.open(str(tmp_res), "rb") as wf2:
                stereo = np.frombuffer(wf2.readframes(wf2.getnframes()), dtype=np.int16)
            tmp_res.unlink(missing_ok=True)

        beat_dur = stereo.size / (2.0 * sample_rate)
        beat_start = cursor
        for w in words:
            ws = round(beat_start + float(w.start), 3)
            we = round(beat_start + float(w.end), 3)
            global_words.append(TranscriptWord(text=w.text, start=ws, end=max(ws + 0.04, we)))
        pcm_chunks.append(stereo)
        cursor += beat_dur
        beat_end = cursor
        beat_spans.append((beat_start, beat_end, beat))

    # Small trailing breathing tail (0.20s) so final caption & xfade land cleanly
    tail = _build_silence_pcm(0.20, sample_rate=sample_rate)
    pcm_chunks.append(tail)
    total_dur = round((sum(c.size for c in pcm_chunks)) / (2.0 * sample_rate), 4)

    master_wav.parent.mkdir(parents=True, exist_ok=True)
    combined = np.concatenate(pcm_chunks) if pcm_chunks else _build_silence_pcm(1.0)
    with wave.open(str(master_wav), "wb") as out_wf:
        out_wf.setnchannels(2)
        out_wf.setsampwidth(2)
        out_wf.setframerate(sample_rate)
        out_wf.writeframes(combined.tobytes())

    return total_dur, global_words, beat_spans


def _sample_shot_framing(
    source_path: Path,
    timestamp: float,
    *,
    target_aspect: float = 9.0 / 16.0,
) -> tuple[float | None, bool]:
    """Sample smart horizontal framing ratio [0..1] and wide-group blurred-fit hint."""
    try:
        from viralcut.vision.character_scanner import analyze_frame_smart_framing

        res = analyze_frame_smart_framing(
            source_path,
            t_sec=float(timestamp),
            target_aspect=target_aspect,
        )
        xr = float(res.get("x_ratio", 0.5))
        blur = bool(res.get("use_blurred_fit", False))
        if 0.0 <= xr <= 1.0:
            return xr, blur
    except Exception:
        pass
    return None, False


def _sample_face_x_ratio(source_path: Path, timestamp: float) -> float | None:
    """Fast single-frame complete-face / group-center / best-visual ratio [0..1]."""
    xr, _ = _sample_shot_framing(source_path, timestamp)
    return xr


def _plan_visual_shots(
    beat_spans: list[tuple[float, float, NarrationBeat]],
    *,
    total_audio_dur: float,
    media_duration: float,
    source_path: Path,
    config: NarratedRenderConfig,
    target_aspect: float = 9.0 / 16.0,
) -> tuple[list[_VisualShot], list[float]]:
    """Decompose narration beats into high-retention visual cuts with transition timing."""
    tx_palette = _PACK_TRANSITIONS.get(config.transition_pack, _PACK_TRANSITIONS["viral_max"])
    vfx_palette = _PACK_VFX.get(config.transition_pack, _PACK_VFX["viral_max"])

    raw_shots: list[tuple[float, float, str, str]] = []  # (src_in, need_dur, vfx, tx_before)
    used_shot_starts: list[float] = []
    min_shot_sep = min(1.1, max(0.35, media_duration / float(max(4, len(beat_spans) * 3))))

    def _pick_non_repeating_src_in(preferred: float, sub_dur: float) -> float:
        max_start = max(0.0, media_duration - sub_dur - 0.35)
        cand = max(0.0, min(max_start, preferred))
        if max_start < 0.8 or all(abs(cand - s) >= min_shot_sep for s in used_shot_starts):
            return cand
        # Scan unused timeline positions spread evenly across [0..max_start]
        probe_steps = max(8, len(beat_spans) * 4)
        best_pos = cand
        best_clearance = -1.0
        for step_k in range(probe_steps):
            trial = (max_start * step_k) / float(max(1, probe_steps - 1))
            clearance = min((abs(trial - s) for s in used_shot_starts), default=max_start)
            if clearance > best_clearance:
                best_clearance = clearance
                best_pos = trial
        return max(0.0, min(max_start, best_pos))

    for b_idx, (bs, _be, beat) in enumerate(beat_spans):
        # Include inter-beat pause on beat boundary so total shot durations == total_audio_dur
        if b_idx < len(beat_spans) - 1:
            next_bs = beat_spans[b_idx + 1][0]
            slot_dur = max(0.8, next_bs - bs)
        else:
            slot_dur = max(0.8, total_audio_dur - bs)

        src_s = max(0.0, min(max(0.0, media_duration - 1.5), float(beat.source_start)))
        raw_span = max(1.5, float(beat.source_end) - src_s)
        src_e = min(media_duration, max(src_s + raw_span, src_s + (slot_dur if config.rapid_visual_cuts and raw_span < 2.5 else 1.5)))
        if src_e - src_s < 1.5:
            src_s = max(0.0, src_e - min(media_duration, 2.5))
        src_span = max(1.5, src_e - src_s)

        # Subdivide longer beats into 2-3 pattern-interrupt visual shots (2.0-3.2s each)
        sub_count = 1
        if config.rapid_visual_cuts and slot_dur >= 3.8:
            sub_count = min(3, max(2, int(round(slot_dur / 2.6))))

        sub_dur = slot_dur / sub_count
        usable_travel = max(0.2, src_span - min(sub_dur * 0.5, src_span * 0.35))
        for sub_i in range(sub_count):
            offset = (usable_travel * sub_i) / float(max(1, sub_count))
            preferred_in = src_s + offset
            shot_src_in = _pick_non_repeating_src_in(preferred_in, sub_dur)
            used_shot_starts.append(shot_src_in)
            tx_name = beat.transition_in if sub_i == 0 else tx_palette[(b_idx + sub_i) % len(tx_palette)]
            if b_idx == 0 and sub_i == 0:
                tx_name = "cut"
            vfx_name = beat.visual_effect if sub_i == 0 else vfx_palette[(b_idx + sub_i) % len(vfx_palette)]
            if not config.motion_vfx or beat.visual_effect == "none":
                vfx_name = "none"
            raw_shots.append((round(shot_src_in, 3), sub_dur, vfx_name, tx_name))

    # Cap max FFmpeg xfade nodes cleanly to 16 so Windows RAM stays low
    if len(raw_shots) > 16:
        merged: list[tuple[float, float, str, str]] = []
        step = len(raw_shots) / 16.0
        idx_acc = 0.0
        for i, item in enumerate(raw_shots):
            if int(idx_acc) == len(merged) and len(merged) < 16:
                merged.append(item)
            elif merged:
                ps, pd, pv, ptx = merged[-1]
                merged[-1] = (ps, pd + item[1], pv, ptx)
            idx_acc = (i + 1) / step
        raw_shots = merged

    shots: list[_VisualShot] = []
    cut_timestamps: list[float] = []
    acc_t = 0.0
    tx_dur = 0.24
    n_shots = len(raw_shots)

    for i, (src_in, need_dur, vfx_name, _tx_in_curr) in enumerate(raw_shots):
        tx_after = "cut"
        extra_overlap = 0.0
        if i < n_shots - 1:
            next_tx = raw_shots[i + 1][3]
            if resolve_xfade_name(next_tx) is not None:
                safe_d = min(tx_dur, need_dur * 0.35, raw_shots[i + 1][1] * 0.35)
                if safe_d >= 0.10:
                    tx_after = next_tx
                    extra_overlap = safe_d
            cut_timestamps.append(round(acc_t + need_dur, 3))

        trim_dur = need_dur + extra_overlap
        clamped_in = max(0.0, min(max(0.0, media_duration - trim_dur - 0.05), src_in))
        face_x, use_blur_fit = _sample_shot_framing(
            source_path,
            clamped_in + min(1.0, trim_dur * 0.4),
            target_aspect=target_aspect,
        )
        shots.append(
            _VisualShot(
                src_in=round(clamped_in, 3),
                trim_dur=round(trim_dur, 4),
                need_dur=round(need_dur, 4),
                tx_after=tx_after,
                vfx=vfx_name,
                crop_center_ratio=face_x,
                use_blurred_fit=use_blur_fit,
            )
        )
        acc_t += need_dur

    return shots, cut_timestamps


def _shot_crop_and_vfx_chain(
    *,
    idx: int,
    shot: _VisualShot,
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    fps: float,
    transition_pack: str,
) -> str:
    """Build single-shot FFmpeg crop + motion VFX + color polish filter chain."""
    pre_parts: list[str] = [
        f"fps={fps:.3f}",
        f"trim=duration={shot.trim_dur:.4f}",
        "setpts=PTS-STARTPTS",
    ]

    src_aspect = src_w / max(1, src_h)
    tgt_aspect = target_w / max(1, target_h)
    prefix_chain: str

    if src_aspect >= tgt_aspect and shot.use_blurred_fit and tgt_aspect < 0.9:
        # Wide group of faces or tight close-up face: preserve complete unclipped faces over blurred backdrop
        prefix_chain = (
            f"[{idx}:v]" + ",".join(pre_parts) + f",split[vs_bg_{idx}][vs_fg_{idx}];"
            f"[vs_bg_{idx}]scale={target_w}:{target_h}:force_original_aspect_ratio=increase:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2,boxblur=16:2[vs_bgo_{idx}];"
            f"[vs_fg_{idx}]scale={target_w}:-2:flags=fast_bilinear[vs_fgo_{idx}];"
            f"[vs_bgo_{idx}][vs_fgo_{idx}]overlay=(W-w)/2:(H-h)/2"
        )
        parts: list[str] = []
    else:
        parts = list(pre_parts)
        if src_aspect >= tgt_aspect:
            # Landscape or wider source -> smart portrait crop anchored on complete face / group center / best visual
            crop_h = src_h - (src_h % 2)
            crop_w = min(src_w, max(16, int(round(crop_h * tgt_aspect))))
            crop_w -= crop_w % 2
            center_r = shot.crop_center_ratio if shot.crop_center_ratio is not None else 0.5
            max_x = max(0, src_w - crop_w)
            crop_x = max(0, min(max_x, int(round(center_r * src_w - crop_w * 0.5))))
            parts.append(f"crop={crop_w}:{crop_h}:{crop_x}:0")
            parts.append(f"scale={target_w}:{target_h}:flags=fast_bilinear")
        else:
            # Narrow portrait or square -> scale to fill height or cover target cleanly
            parts.append(f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase:flags=fast_bilinear")
            parts.append(f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2:exact=1")
        prefix_chain = f"[{idx}:v]" + ",".join(parts)
        parts = []

    # Apply energetic motion VFX within target frame (time-varying scale eval=frame + static center crop)
    d = max(0.3, shot.trim_dur)
    if shot.vfx in ("zoom_in", "slow_zoom", "punch_in", "flash_pop"):
        peak = 1.10 if shot.vfx == "punch_in" else (1.07 if shot.vfx == "flash_pop" else 1.06)
        z_expr = f"(1+{peak - 1.0:.4f}*clip(t/{d:.4f}\\,0\\,1))"
        parts.append(
            f"scale=w='max({target_w}\\,trunc(iw*{z_expr}/2)*2)':"
            f"h='max({target_h}\\,trunc(ih*{z_expr}/2)*2)':eval=frame:flags=fast_bilinear"
        )
        parts.append(f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2:exact=1")
        if shot.vfx == "flash_pop":
            parts.append("eq=brightness='if(lt(t\\,0.14)\\,0.30*(1-t/0.14)\\,0)':eval=frame")
    elif shot.vfx == "shake":
        parts.append(
            "crop=w=iw-24:h=ih-24:"
            "x='12+10*sin(t*22)':y='12+8*cos(t*17)'"
        )
        parts.append(f"scale={target_w}:{target_h}:flags=fast_bilinear")

    # High-retention color polish on normalized yuv420p
    if transition_pack in ("viral_max", "chaotic_memes"):
        parts.append("format=yuv420p,eq=contrast=1.06:saturation=1.14")
    elif transition_pack == "story_cinematic":
        parts.append("format=yuv420p,eq=contrast=1.08:saturation=1.06:gamma=0.97")

    parts.append("setsar=1,format=yuv420p")
    return prefix_chain + "," + ",".join(parts) + f"[vs_{idx}]"


def render_narrated_clip(
    *,
    source_path: Path,
    media_info: MediaInfo,
    plan: NarrationPlan,
    config: NarratedRenderConfig,
    output_path: Path,
    cache_dir: Path,
    settings: Settings | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> NarratedRenderResult:
    """Synthesize TTS narration + render high-retention visual cuts, transitions & captions."""
    if not plan.beats:
        raise ValueError("NarrationPlan must contain at least 1 beat.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    captions_dir = output_path.parent / "captions"
    captions_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="studio2_render_", dir=str(output_path.parent)))

    try:
        if progress_callback:
            progress_callback(0.10, f"Synthesizing 48kHz narrator voice ({config.voice_id})...")

        # 1. Synthesize each beat in parallel (TTS API / local synthesis) with calibrated word timestamps
        narration_lang = getattr(plan, "language", None) or getattr(config, "language", "en") or "en"
        total_beats = len(plan.beats)
        tts_workers = min(3, max(1, total_beats))

        def _synth_beat(idx_beat: tuple[int, NarrationBeat]) -> tuple[int, Any, NarrationBeat]:
            b_idx, b_obj = idx_beat
            if is_render_job_cancelled():
                raise FFmpegCancelledError("Render cancelled by user during voice synthesis.")
            beat_wav = work_dir / f"beat_{b_idx:02d}.wav"
            syn = synthesize_speech_with_timings(
                b_obj.narration_text,
                beat_wav,
                voice_id=config.voice_id,
                language=narration_lang,  # type: ignore[arg-type]
                speed=config.voice_speed,
                cache_dir=cache_dir,
                settings=settings,
                preferred_provider=getattr(config, "tts_provider", "auto"),
                cancel_check=is_render_job_cancelled,
            )
            return b_idx, syn, b_obj

        if tts_workers <= 1:
            beat_results = [_synth_beat((idx, beat)) for idx, beat in enumerate(plan.beats)]
        else:
            with ThreadPoolExecutor(max_workers=tts_workers) as tts_pool:
                futs = [tts_pool.submit(_synth_beat, (idx, beat)) for idx, beat in enumerate(plan.beats)]
                raw_results = [fut.result() for fut in as_completed(futs)]
            beat_results = sorted(raw_results, key=lambda r: r[0])

        synthesized_segments: list[tuple[Path, list[TranscriptWord], NarrationBeat]] = []
        used_providers: list[str] = []
        used_models: list[str] = []
        used_timing_kinds: list[str] = []
        for _b_idx, syn, beat in beat_results:
            used_providers.append(syn.provider_id)
            used_models.append(syn.model_id)
            used_timing_kinds.append(syn.timing_kind)
            synthesized_segments.append((syn.wav_path, syn.words, beat))

        narration_master_wav = output_path.with_name(f"{output_path.stem}_narration.wav")
        total_dur, global_words, beat_spans = _concat_wav_tracks(
            synthesized_segments,
            narration_master_wav,
        )

        captions_enabled = bool(getattr(config, "burn_captions", True)) and (config.caption_style or "").strip().lower() != "none"
        if progress_callback:
            progress_callback(
                0.28,
                "Building jumpy TTS-synced animated captions..." if captions_enabled else "Captions OFF — assembling visual cuts...",
            )

        # 2. Target geometry & optional jumpy ASS caption configuration synced to TTS voice
        width, height, _aspect = resolve_export_dimensions(
            config.platform,
            source_width=media_info.width,
            source_height=media_info.height,
            resolution_profile=config.resolution_profile,
            rotation=int(getattr(media_info, "rotation", 0) or 0),
        )
        ass_path: Path | None = None
        srt_path: Path | None = None
        if captions_enabled:
            base_cap = CAPTION_PRESETS.get(config.caption_style, CAPTION_PRESETS["tiktok_pop"])
            from viralcut.editing.translator import contains_devanagari

            has_hindi = narration_lang == "hi" or any(
                contains_devanagari(w.text) for w in global_words
            )
            jumpy_cap = replace(
                base_cap,
                karaoke=True,
                uppercase=not has_hindi,
                emojis=True,
                max_chars_per_line=min(base_cap.max_chars_per_line, 18 if has_hindi else 15),
                max_lines=1,
                spacing=0.0 if has_hindi else base_cap.spacing,
                word_pop_scale=max(118, int(getattr(base_cap, "word_pop_scale", 100) or 100)),
            )
            cap_cfg = caption_config_for_platform(
                jumpy_cap,
                width,
                height,
                font_name_override="Nirmala UI" if has_hindi else None,
                font_size_override=config.caption_font_size,
            )
            track = build_caption_track(global_words, 0.0, total_dur, config=cap_cfg)

            ass_path = captions_dir / f"{output_path.stem}.ass"
            srt_path = captions_dir / f"{output_path.stem}.srt"
            hook_title = (plan.hook_headline or "").strip() if config.burn_hook_headline else None
            ass_text = render_ass(
                track,
                config=cap_cfg,
                hook_title=hook_title or None,
                hook_duration=min(3.8, total_dur * 0.45),
                hook_style="slam",
                animation=config.caption_animation,
                animation_intensity=0.85,
            )
            ass_path.write_text(ass_text, encoding="utf-8")
            srt_path.write_text(render_srt(track), encoding="utf-8")

        if progress_callback:
            progress_callback(0.42, "Planning rapid visual cuts & dynamic transitions...")

        # 3. Visual cuts + transitions
        media_dur = max(3.0, float(media_info.duration or total_dur))
        shots, cut_timestamps = _plan_visual_shots(
            beat_spans,
            total_audio_dur=total_dur,
            media_duration=media_dur,
            source_path=source_path,
            config=config,
            target_aspect=width / float(max(1, height)),
        )
        target_fps, _force_cfr = resolve_target_fps(
            media_info.fps,
            fps_mode=config.fps_mode,
            is_vfr=bool(getattr(media_info, "is_vfr", False)),
        )
        render_fps = float(target_fps or 30.0)
        src_w = int(media_info.width or 1280)
        src_h = int(media_info.height or 720)
        if int(getattr(media_info, "rotation", 0) or 0) in (90, 270, -90, -270):
            src_w, src_h = src_h, src_w

        # 4. Assemble multi-input FFmpeg command
        ff_threads = get_ffmpeg_thread_cap(getattr(settings, "ffmpeg_threads", 0) or None if settings else None)
        # Guard 496MB dedicated / 4.1GB shared iGPU VRAM: enable hardware decode up to 8 shots;
        # encoding always uses GPU (h264_amf / hevc_amf).
        hwaccel_args = (
            get_hw_decoder_args(
                enabled=bool(getattr(settings, "ffmpeg_hwaccel", True)) if settings else True
            )
            if len(shots) <= 6
            else []
        )
        has_orig_audio = bool(media_info.has_audio and config.original_audio_mode != "mute")

        inputs: list[str] = []
        for sh in shots:
            inputs.extend(hwaccel_args)
            inputs.extend(["-ss", f"{sh.src_in:.3f}", "-t", f"{sh.trim_dur + 0.18:.3f}", "-i", str(source_path)])

        narration_idx = len(shots)
        inputs.extend(["-i", str(narration_master_wav)])
        next_idx = narration_idx + 1

        # Optional SFX transition inputs
        sfx_inputs: list[tuple[int, float]] = []
        if config.transition_sfx and cut_timestamps:
            sfx_dir = get_sfx_dir(cache_dir, getattr(settings, "fx_sfx_dir", None) if settings else None)
            whoosh = sfx_dir / "whoosh.wav"
            pop = sfx_dir / "pop.wav"
            sfx_choices = [p for p in (whoosh, pop) if p.is_file()]
            if sfx_choices:
                for c_idx, ct in enumerate(cut_timestamps[:8]):
                    sfx_file = sfx_choices[c_idx % len(sfx_choices)]
                    inputs.extend(["-i", str(sfx_file)])
                    sfx_inputs.append((next_idx, ct))
                    next_idx += 1

        music_idx: int | None = None
        if config.music_track:
            m_path = get_music_track_path(cache_dir, config.music_track)
            if m_path and m_path.is_file():
                inputs.extend(["-stream_loop", "-1", "-i", str(m_path)])
                music_idx = next_idx
                next_idx += 1

        filter_parts: list[str] = []
        v_labels: list[str] = []
        v_durs: list[float] = []
        a_labels: list[str] = []
        tx_seq: list[str] = []

        for idx, sh in enumerate(shots):
            filter_parts.append(
                _shot_crop_and_vfx_chain(
                    idx=idx,
                    shot=sh,
                    src_w=src_w,
                    src_h=src_h,
                    target_w=width,
                    target_h=height,
                    fps=render_fps,
                    transition_pack=config.transition_pack,
                )
            )
            v_labels.append(f"vs_{idx}")
            v_durs.append(sh.trim_dur)
            if idx < len(shots) - 1:
                tx_seq.append(sh.tx_after)
            if has_orig_audio:
                filter_parts.append(
                    f"[{idx}:a]atrim=duration={sh.trim_dur:.4f},asetpts=PTS-STARTPTS,"
                    f"aresample=48000,aformat=channel_layouts=stereo[as_{idx}]"
                )
                a_labels.append(f"as_{idx}")

        xf_chains, v_joined, a_orig_joined, _xf_dur = build_xfade_concat_chains(
            v_labels,
            v_durs,
            tx_seq,
            audio_labels=a_labels if has_orig_audio else None,
            transition_duration=0.24,
            v_out="v_joined",
            a_out="a_orig",
        )
        filter_parts.extend(xf_chains)

        # Final video overlays: retention progress bar + optional jumpy TTS captions
        v_post: list[str] = []
        if config.progress_bar:
            v_post.append(build_progress_bar_filter(total_dur, color="0xC1FB79", height_px=10, position="bottom"))
        if ass_path is not None:
            esc_ass = escape_ffmpeg_filter_path(ass_path)
            v_post.append(f"ass={esc_ass}")
        if v_post:
            filter_parts.append(f"[{v_joined}]" + ",".join(v_post) + "[vout]")
        else:
            filter_parts.append(f"[{v_joined}]null[vout]")

        # Audio mix: Primary Narration + optional Ducked Original + optional Transition SFX + optional Music
        mix_labels: list[str] = []
        filter_parts.append(
            f"[{narration_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume=1.30[a_narr]"
        )
        mix_labels.append("[a_narr]")

        if a_orig_joined:
            orig_vol = 0.24 if config.original_audio_mode == "duck_medium" else 0.11
            filter_parts.append(f"[{a_orig_joined}]volume={orig_vol:.2f}[a_orig_mix]")
            mix_labels.append("[a_orig_mix]")

        for s_idx, (inp_i, cut_t) in enumerate(sfx_inputs):
            ms = max(0, int(round(cut_t * 1000)))
            filter_parts.append(
                f"[{inp_i}:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.32,"
                f"adelay={ms}|{ms}[a_sfx_{s_idx}]"
            )
            mix_labels.append(f"[a_sfx_{s_idx}]")

        if music_idx is not None:
            filter_parts.append(
                f"[{music_idx}:a]atrim=duration={total_dur:.4f},asetpts=PTS-STARTPTS,"
                "aresample=48000,aformat=channel_layouts=stereo,volume=0.14[a_music]"
            )
            mix_labels.append("[a_music]")

        if len(mix_labels) == 1:
            filter_parts.append("[a_narr]alimiter=limit=0.95[aout]")
        else:
            joined_mix = "".join(mix_labels)
            filter_parts.append(
                f"{joined_mix}amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
                "alimiter=limit=0.95[aout]"
            )

        tier = resolve_quality_tier(config.quality_level, video_codec=config.video_codec)
        resolved_codec = "h265" if (config.video_codec or "h264").lower() in ("h265", "hevc") else "h264"
        prefer_gpu = bool(getattr(settings, "prefer_gpu_encode", True)) if settings else True
        use_cpu_master = bool(tier.prefer_cpu_quality and not prefer_gpu)
        try:
            hw_enc = detect_hw_encoder(resolved_codec)
        except Exception:
            hw_enc = "libx265" if resolved_codec == "h265" else "libx264"

        crf = tier.crf_h265 if resolved_codec == "h265" else tier.crf_h264
        enc_args = get_hw_encoder_args(
            hw_enc,
            crf,
            tier.cpu_preset,
            video_codec=resolved_codec,
            prefer_cpu_quality=use_cpu_master,
        )

        fd, tmp_mp4_str = tempfile.mkstemp(prefix=f".{output_path.stem}_", suffix=".mp4", dir=str(output_path.parent))
        os.close(fd)
        tmp_mp4 = Path(tmp_mp4_str)

        cmd_args = [
            "-hide_banner", "-loglevel", "error", "-y",
            "-threads", str(ff_threads),
            *inputs,
            "-filter_complex", ";".join(filter_parts),
            "-map", "[vout]",
            "-map", "[aout]",
            *enc_args,
            "-c:a", "aac", "-b:a", tier.audio_bitrate,
            "-t", f"{total_dur:.4f}",
            *get_clean_mp4_metadata_args(with_audio=True, bitexact=True),
            "-movflags", "+faststart",
            str(tmp_mp4),
        ]

        if progress_callback:
            progress_callback(0.55, f"Rendering {len(shots)} cuts + jumpy TTS captions via {hw_enc}...")

        with low_priority_worker_context(low_priority=True):
            try:
                run_ffmpeg(cmd_args)
            except Exception:
                tmp_mp4.unlink(missing_ok=True)
                raise
            if is_render_job_cancelled():
                tmp_mp4.unlink(missing_ok=True)
                raise FFmpegCancelledError("Render cancelled by user.")
            if progress_callback:
                progress_callback(0.94, "Generating reel thumbnail & finalizing...")

        os.replace(tmp_mp4, output_path)

        # Thumbnail frame
        thumb_path = output_path.with_suffix(".jpg")
        try:
            run_ffmpeg(
                [
                    "-hide_banner", "-loglevel", "error", "-y",
                    "-threads", str(ff_threads),
                    "-ss", f"{min(1.5, total_dur * 0.25):.3f}",
                    "-i", str(output_path),
                    "-frames:v", "1",
                    "-q:v", "3",
                    str(thumb_path),
                ],
            )
        except Exception:
            thumb_path = None  # type: ignore[assignment]

        return NarratedRenderResult(
            output_path=str(output_path),
            narration_audio_path=str(narration_master_wav),
            caption_ass=str(ass_path) if ass_path else "",
            caption_srt=str(srt_path) if srt_path else "",
            thumbnail_path=str(thumb_path) if thumb_path and thumb_path.is_file() else None,
            duration=round(total_dur, 3),
            beat_count=len(plan.beats),
            visual_cut_count=len(shots),
            word_count=len(global_words),
            voice_id=config.voice_id,
            encoder=hw_enc,
            tts_provider=used_providers[0] if used_providers else "unknown",
            tts_model=used_models[0] if used_models else "",
            timing_kind=("provider_exact" if used_timing_kinds and all(k == "provider_exact" for k in used_timing_kinds) else "estimated"),
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
