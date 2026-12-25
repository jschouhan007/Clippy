"""Manual Panel Picker + Synced Narration Reel Engine (Phases 2, 4, 5, 6).

Implements:
1. Background all-panel OCR with SHA-256 disk caching + watermark/credit/SFX cleaning.
2. Persistent Selection management (autosave, out-of-order picks, per-panel fit/effect).
3. Full-context, selected-only narration generation with strict JSON validation + repair.
4. Per-panel TTS synthesis + zero-drift audio-driven timeline assembly.
5. 9:16 1080x1920 (and 540x960 fast preview) renderer supporting ``contain_blur``,
   ``fit_width``, ``cover``, and tall-panel ``pan_down`` + effects, captions, BGM & AMF GPU.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from viralcut.core.config import Settings, get_settings
from viralcut.core.languages import contains_devanagari
from viralcut.core.ffmpeg import (
    active_render_job,
    detect_hw_encoder,
    get_clean_mp4_metadata_args,
    get_hw_decoder_args,
    get_hw_encoder_args,
    run_ffmpeg,
)
from viralcut.core.hashing import hash_bytes
from viralcut.core.logging import get_logger
from viralcut.core.resources import (
    apply_opencv_thread_cap,
    get_cpu_thread_budget,
    get_ffmpeg_thread_cap,
    low_priority_worker_context,
)
from viralcut.editing.captions import escape_ffmpeg_filter_path
from viralcut.fx.color_grading import build_color_grade_filters
from viralcut.fx.transitions import build_xfade_concat_chains
from viralcut.studio3.analyzer import run_rapidocr_on_image, run_vision_ocr_on_image_path
from viralcut.studio3.audio_fx import ensure_studio3_sfx_library, get_sfx_path, resolve_music_track
from viralcut.studio3.captions_ass import build_caption_config_for_style, build_studio3_subtitles
from viralcut.studio3.panels import _compute_panel_metrics, _crop_bgr_to_aspect_focal
from viralcut.studio3.renderer import (
    _STUDIO3_TX_TO_XFADE,
    _build_master_voice_wav,
    _ensure_speedlines_overlay_png,
)
from viralcut.studio3.schemas import (
    NarrationScript,
    FreeSliceSpec,
    OcrBlockRecord,
    PanelRecord,
    PanelSelectionDocument,
    PanelSelectionItem,
    PickerEffectMode,
    PickerFitMode,
    ScriptBeat,
    ScriptWordTiming,
    StripManifest,
    StripRawSlice,
    StripTileInfo,
    Studio3Job,
    Studio3Language,
    Studio3PresetId,
    Studio3RenderOutputs,
    TimelinePanelClip,
    utcnow_iso,
)
from viralcut.studio3.scriptwriter import _PRESET_PROMPTS, _call_script_llm, _lang_directive
from viralcut.studio3.storage import (
    clear_studio3_cancellation,
    get_studio3_job_dirs,
    is_studio3_cancelled,
    load_selection,
    load_studio3_job,
    save_selection,
    save_studio3_job,
    update_studio3_job_status,
)
from viralcut.studio3.voice import synthesize

__all__ = [
    "PickerCancelledError",
    "PickerError",
    "auto_cast_selection_voices",
    "auto_pick_best_strip_panels",
    "auto_prune_job_temp_and_unused_slices",
    "build_continuous_strip",
    "preview_strip_crop_jpeg",
    "swap_strip_panel",
    "capture_free_slices",
    "capture_strip_viewport",
    "clean_ocr_text_lines",
    "compute_selection_timeline_math",
    "generate_selection_narration",
    "get_or_init_selection",
    "load_or_build_continuous_strip",
    "render_selection_reel",
    "run_background_ocr_all_panels",
    "snap_strip_window",
    "synthesize_selection_tts",
]

_logger = get_logger("studio3.picker")

# Scanlation credit / watermark patterns stripped from panel OCR output
_WATERMARK_RE = re.compile(
    r"(join\s+our\s+discord|discord\.gg|https?://|www\.|\.com\b|\.io\b|\.net\b|"
    r"\.xyz\b|read\s+(more|at|on|first)|translated\s+by|typeset\s+by|cleaned\s+by|"
    r"proofread\s+by|patreon|ko-fi|mangak|asurascans|reaperscans|flamecomics|"
    r"to\s+be\s+continued|end\s+of\s+chapter|credits?\s+page)",
    re.IGNORECASE,
)

_PURE_SFX_RE = re.compile(
    r"^[\W_]*(?:bam|boom|crack|crash|thud|whoosh|slash|swipe|swoosh|bang|"
    r"slam|drip|clack|snap|roar|gasp|sigh|hiss|buzz|ding|ring|pop|"
    r"ba-?dum|du-?dum|wham|pow|kaboom|shing|tsk|hm+|uh+|ah+|oh+)[\W_!?.~]*$",
    re.IGNORECASE,
)


class PickerError(RuntimeError):
    """Raised when Manual Panel Picker OCR, narration, TTS, or render fails."""


class PickerCancelledError(PickerError):
    """Raised when a Manual Panel Picker synthesis or render is cancelled."""


class _RawPickerNarrationItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    panel_id: str
    narration: str = ""
    speaker_name: str = "Narrator"
    speaker_role: str = "narrator"
    emotion: str = "neutral"
    voice_direction: str = ""


class _RawPickerNarrationList(BaseModel):
    model_config = ConfigDict(extra="ignore")
    items: list[_RawPickerNarrationItem] = Field(default_factory=list)


class _RawAutoCastItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    panel_id: str
    speaker_name: str = "Narrator"
    speaker_role: str = "narrator"
    emotion: str = "neutral"
    voice_direction: str = ""


class _RawAutoCastList(BaseModel):
    model_config = ConfigDict(extra="ignore")
    items: list[_RawAutoCastItem] = Field(default_factory=list)


def _voice_palette_for_engine(base_voice: str, voice_engine: str) -> dict[str, str]:
    """Return distinct real voice IDs per character role matched to the user's selected engine."""
    eng = (voice_engine or "").lower()
    if base_voice.startswith("heygen:") or eng == "heygen_openrouter":
        pal = {
            "narrator": base_voice if base_voice.startswith("heygen:") else "heygen:bram",
            "hero": "heygen:weston",
            "villain": "heygen:lucian",
            "female": "heygen:nadine",
            "female_lead": "heygen:tabitha",
            "elder": "heygen:gareth",
            "comic": "heygen:vincent",
            "sidekick": "heygen:noelle",
        }
        alt_narr = "heygen:meredith"
    elif base_voice.startswith("fish:") or eng == "fish_audio":
        pal = {
            "narrator": base_voice if base_voice.startswith("fish:") else "fish:deep_narrator",
            "hero": "fish:anime_mc",
            "villain": "fish:villain_dark",
            "female": "fish:female_story",
            "female_lead": "fish:female_sharp",
            "elder": "fish:calm_doc",
            "comic": "fish:hype_action",
            "sidekick": "fish:female_warm",
        }
        alt_narr = "fish:default"
    else:
        pal = {
            "narrator": base_voice or "male_deep",
            "hero": "male_hype",
            "villain": "male_deep",
            "female": "female_story",
            "female_lead": "female_warm",
            "elder": "male_british",
            "comic": "male_natural",
            "sidekick": "female_warm",
        }
        alt_narr = "male_british"

    # Avoid hero/villain sounding identical to narrator when base_voice matches a role slot
    base_id = pal["narrator"]
    if pal["villain"] == base_id:
        pal["villain"] = alt_narr if alt_narr != base_id else pal["elder"]
    if pal["hero"] == base_id:
        pal["hero"] = pal["comic"] if pal["comic"] != base_id else pal["elder"]
    return pal


def _norm_speaker_role(raw_role: str | None) -> str:
    r = re.sub(r"[^a-z_]+", "", (raw_role or "narrator").strip().lower())
    if r in {"narrator", "hero", "villain", "female", "female_lead", "elder", "comic", "sidekick"}:
        return r
    if any(k in r for k in ("vill", "antag", "demon", "boss", "evil", "monster")):
        return "villain"
    if any(k in r for k in ("girl", "woman", "female", "princess", "queen", "sister", "heroine", "lady")):
        return "female"
    if any(k in r for k in ("mc", "hero", "protag", "lead", "boy", "fighter")):
        return "hero"
    if any(k in r for k in ("old", "elder", "master", "mentor", "king", "father", "sage")):
        return "elder"
    if any(k in r for k in ("comic", "funny", "friend", "side")):
        return "comic"
    return "narrator"


def _assign_role_voices_consistently(
    entries: list[tuple[str, str, str]],
    *,
    base_voice: str,
    voice_engine: str,
) -> dict[str, str]:
    """Map (panel_id, speaker_name, speaker_role) -> locked voice ID so each character keeps 1 voice."""
    pal = _voice_palette_for_engine(base_voice, voice_engine)
    by_name: dict[str, str] = {}
    out: dict[str, str] = {}
    for pid, spk_name, spk_role in entries:
        role = _norm_speaker_role(spk_role)
        key = re.sub(r"\s+", " ", (spk_name or "").strip().lower())
        if not key or key == "narrator" or role == "narrator":
            out[pid] = ""  # Use global narrator voice
            continue
        if key not in by_name:
            chosen = pal.get(role, "")
            # If two distinct female characters appear, alternate nadine/tabitha or female_story/female_sharp
            if role == "female" and chosen in by_name.values():
                chosen = pal.get("female_lead", chosen)
            by_name[key] = chosen if chosen != base_voice else pal.get("hero", chosen)
        out[pid] = by_name[key]
    return out


def _get_ocr_cache_dir(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    d = cfg.resolved_cache_dir() / "studio3_ocr_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get_picker_prep_cache_dir(settings: Settings | None = None) -> Path:
    cfg = settings or get_settings()
    d = cfg.resolved_cache_dir() / "studio3_picker_prep"
    d.mkdir(parents=True, exist_ok=True)
    return d


def clean_ocr_text_lines(
    raw_lines: list[str],
    *,
    keep_sfx: bool = False,
) -> tuple[str, list[str]]:
    """Strip scanlation credits/watermarks, dedupe, and separate pure SFX noise."""
    seen: set[str] = set()
    speech_lines: list[str] = []
    sfx_lines: list[str] = []

    for raw in raw_lines:
        txt = re.sub(r"\s+", " ", str(raw or "")).strip()
        if len(txt) < 2:
            continue
        if _WATERMARK_RE.search(txt):
            continue
        # Skip pure punctuation/numbers clutter
        if not re.search(r"[a-zA-Z0-9\u0900-\u097f]", txt):
            continue
        key = txt.lower()
        if key in seen:
            continue
        seen.add(key)

        if _PURE_SFX_RE.match(txt) or (len(txt) <= 8 and txt.isupper() and txt.endswith("!")):
            sfx_lines.append(txt)
            if keep_sfx:
                speech_lines.append(f"[{txt}]")
            continue

        speech_lines.append(txt)

    merged = re.sub(r"\s+", " ", " ".join(speech_lines)).strip()
    return merged, sfx_lines


def _bbox_from_polygon(poly: list[list[float]]) -> list[int]:
    if not poly:
        return [0, 0, 0, 0]
    xs = [float(pt[0]) for pt in poly if len(pt) >= 2]
    ys = [float(pt[1]) for pt in poly if len(pt) >= 2]
    if not xs or not ys:
        return [0, 0, 0, 0]
    x0, x1 = int(round(min(xs))), int(round(max(xs)))
    y0, y1 = int(round(min(ys))), int(round(max(ys)))
    return [x0, y0, max(1, x1 - x0), max(1, y1 - y0)]


def run_background_ocr_all_panels(
    job_id: str,
    *,
    force: bool = False,
    include_sfx: bool = False,
    settings: Settings | None = None,
) -> Studio3Job:
    """Run hash-cached RapidOCR across all panels in reading order without blocking UI."""
    cfg = settings or get_settings()
    apply_opencv_thread_cap()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    if not job.panels:
        return job

    cache_dir = _get_ocr_cache_dir(cfg)
    rtl = False  # Manhwa webtoons are top-to-bottom, left-to-right

    # Mark pending downloaded panels running (skip strip captures — OCR always runs on raw scraped splits)
    targets: list[tuple[int, PanelRecord]] = []
    for i, p in enumerate(job.panels):
        if p.is_strip_capture:
            continue
        if force or p.ocr_status in {"pending", "failed"}:
            p.ocr_status = "running"
            targets.append((i, p))
    if targets:
        save_studio3_job(job, cfg)

    def _ocr_worker(args: tuple[int, PanelRecord]) -> tuple[int, str, str, list[OcrBlockRecord], list[str], str]:
        idx, pan = args
        if is_studio3_cancelled(job_id):
            return idx, "failed", pan.ocr_text, pan.ocr_blocks, pan.ocr_sfx_lines, pan.ocr_raw_text
        pan_p = Path(pan.panel_path) if pan.panel_path else None
        raw_p = Path(pan.raw_path) if pan.raw_path else None
        p_path = pan_p if (pan_p is not None and pan_p.is_file()) else (raw_p or Path(""))
        if not p_path.is_file():
            return idx, "failed", "", [], [], ""

        sha = hash_bytes(p_path.read_bytes())
        cache_file = cache_dir / f"{sha}.json"
        if not force and cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                raw_lines = [str(b.get("text", "")) for b in cached.get("blocks", [])]
                cleaned, sfx_l = clean_ocr_text_lines(raw_lines, keep_sfx=include_sfx)
                blocks = [OcrBlockRecord.model_validate(b) for b in cached.get("blocks", [])]
                return idx, "cached", cleaned, blocks, sfx_l, cached.get("raw_text", "")
            except Exception:
                pass

        raw_lines: list[str] = []
        blocks_list: list[OcrBlockRecord] = []
        ocr_engine_used = "rapidocr"

        # 1st/2nd priority: Cloud Vision OCR (google/gemma-4-31b-it:free -> nvidia/nemotron-3.5-super-vl:free)
        # Falls back seamlessly to local RapidOCR when offline, rate-limited, or local_only=true.
        cloud_ocr = run_vision_ocr_on_image_path(p_path, settings=cfg)
        if cloud_ocr is not None:
            cloud_lines, ocr_engine_used = cloud_ocr
            raw_lines = [line.strip() for line in cloud_lines if line.strip()]
            blocks_list = [
                OcrBlockRecord(text=t, bbox=[0, 0, 0, 0], conf=0.96)
                for t in raw_lines
            ]
        else:
            img = cv2.imread(str(p_path), cv2.IMREAD_COLOR)
            if img is None:
                return idx, "failed", "", [], [], ""

            txt, polys, conf = run_rapidocr_on_image(img, slot=idx)
            raw_lines = [line.strip() for line in (txt or "").split("|") if line.strip()]
            if raw_lines and polys and len(raw_lines) == len(polys):
                paired = [
                    {"poly": polys[k], "text": raw_lines[k], "conf": conf}
                    for k in range(len(raw_lines))
                ]
                if rtl:
                    paired.sort(key=lambda d: (round(_bbox_from_polygon(d["poly"])[1] / 40.0), -_bbox_from_polygon(d["poly"])[0]))
                blocks_list = [
                    OcrBlockRecord(
                        text=d["text"],
                        bbox=_bbox_from_polygon(d["poly"]),
                        conf=round(max(0.0, min(1.0, float(d["conf"]))), 3),
                    )
                    for d in paired
                ]
            elif raw_lines:
                blocks_list = [OcrBlockRecord(text=t, bbox=[0, 0, 0, 0], conf=round(conf, 3)) for t in raw_lines]

        cleaned, sfx_l = clean_ocr_text_lines([b.text for b in blocks_list], keep_sfx=include_sfx)
        raw_joined = " | ".join(b.text for b in blocks_list)
        try:
            cache_file.write_text(
                json.dumps(
                    {
                        "sha256": sha,
                        "engine": ocr_engine_used,
                        "raw_text": raw_joined,
                        "blocks": [b.model_dump(mode="json") for b in blocks_list],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass
        return idx, "done", cleaned, blocks_list, sfx_l, raw_joined

    if targets:
        workers = max(1, min(2, get_cpu_thread_budget()))
        with low_priority_worker_context(low_priority=True):
            with ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_ocr_worker, targets))

        fresh = load_studio3_job(job_id, cfg) or job
        for idx, st, cleaned, blocks_list, sfx_l, raw_joined in results:
            if idx < len(fresh.panels):
                p = fresh.panels[idx]
                p.ocr_status = st  # type: ignore[assignment]
                p.ocr_raw_text = raw_joined
                # Preserve manual edits unless forced or blank
                if force or not p.ocr_text.strip():
                    p.ocr_text = cleaned
                p.ocr_blocks = blocks_list
                p.ocr_sfx_lines = sfx_l
        try:
            from viralcut.studio3.panels import flag_duplicate_and_promo_panels

            flag_duplicate_and_promo_panels(fresh.panels)
        except Exception:
            pass
        save_studio3_job(fresh, cfg)
        return fresh
    return job


def get_or_init_selection(
    job_id: str,
    settings: Settings | None = None,
) -> PanelSelectionDocument:
    """Return persistent selection.json or initialize defaults from job.settings."""
    cfg = settings or get_settings()
    existing = load_selection(job_id, cfg)
    if existing is not None:
        return existing
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    doc = PanelSelectionDocument(
        job_id=job_id,
        tone=job.settings.preset,
        language=job.settings.language,
        voice_id=job.settings.voice_id,
        voice_engine=job.settings.voice_engine,
        voice_speed=job.settings.voice_speed,
        voice_pitch_semitones=job.settings.voice_pitch_semitones,
    )
    return save_selection(job_id, doc, cfg)


_FALLBACK_BRIDGES_EN: tuple[str, ...] = (
    "Watch closely — this single moment flips everything.",
    "Then the tension spikes and nobody dares to move.",
    "Right after that, the mood shifts in an instant.",
    "Look at the expression — they finally realize the truth.",
    "Before anyone can react, the situation spirals higher.",
    "That pause says more than a hundred shouted threats.",
    "The balance of power just tilted right before their eyes.",
    "One glance reveals what they were trying so hard to hide.",
    "Now there is no turning back from what comes next.",
    "Silence hangs heavy... until the next move strikes.",
)
_FALLBACK_BRIDGES_HI: tuple[str, ...] = (
    "एक पल में पूरा माहौल पूरी तरह बदल जाता है।",
    "अब तनाव चरम पर है, और कोई भी हिलने की हिम्मत नहीं करता।",
    "ठीक इसके बाद कहानी एक अचानक और खतरनाक मोड़ लेती है।",
    "ज़रा चेहरे का भाव देखिए — अब सच सामने आने वाला है।",
    "इससे पहले कि कोई कुछ समझे, हालात हाथ से निकल जाते हैं।",
    "ये खामोशी किसी बड़े तूफ़ान के आने का इशारा है।",
    "अब पूरी बाज़ी पलटने ही वाली है।",
    "सिर्फ़ एक नज़र ने सारा छुपा हुआ राज़ खोल दिया।",
    "अब यहाँ से पीछे लौटने का कोई रास्ता नहीं बचा।",
    "हर सांस थम जाती है... क्योंकि असली वार अब होने वाला है।",
)
_FALLBACK_BRIDGES_HINGLISH: tuple[str, ...] = (
    "Ek second mein poora scene palat jaata hai.",
    "Ab tension peak par hai, koi hil bhi nahi pa raha.",
    "Iske turant baad kahani achanak naya mod leti hai.",
    "Chehra dekho — ab asli sach saamne aane wala hai.",
    "Koi react kare usse pehle hi game aur serious ho jaata hai.",
    "Yeh khamoshi kisi bade toofan ka signal hai.",
    "Power balance ab seedha ulta hone wala hai.",
    "Bas ek nazar ne poora chhupa raaz khol diya.",
    "Ab yahan se peeche hatne ka koi option nahi bacha.",
    "Saans rok lo... kyunki agla move sab badalne wala hai.",
)


def _sanitize_script_spacing(
    text: str,
    *,
    protected_names: list[str] | None = None,
) -> str:
    """Fix glued punctuation/case joins and OCR spacing artifacts while preserving exact character names."""
    out = re.sub(r"\s+", " ", (text or "").strip())
    if not out:
        return out

    # Temporarily shield exact protected names so camelCase / special spellings stay untouched
    shields: dict[str, str] = {}
    for i, name in enumerate(sorted({n.strip() for n in (protected_names or []) if len(n.strip()) >= 2}, key=len, reverse=True)):
        if name in out:
            tok = f"__CCNAME_{i}__"
            shields[tok] = name
            out = out.replace(name, tok)

    # Space after sentence/clause punctuation when glued directly to the next word (skip decimals & keep ellipses intact)
    out = re.sub(r"([,;!?।])([^\s\"'”’)\]}.,;!?।])", r"\1 \2", out)
    out = re.sub(r"(\.{3,})(?=[A-Za-z\u0900-\u097f])", r"\1 ", out)
    out = re.sub(r"([A-Za-z\u0900-\u097f])\.(?=[A-Za-z\u0900-\u097f])", r"\1. ", out)
    # Fix missing space around em-dash joins like word—word -> word — word (when tight)
    out = re.sub(r"(\S)—(\S)", r"\1 — \2", out)
    # Split obvious lowercase+Uppercase glued English words (e.g. 'waitWhat' -> 'wait What')
    out = re.sub(r"([a-z]{2,})([A-Z][a-z])", r"\1 \2", out)
    # Collapse duplicate commas/semicolons & extra spaces before punctuation
    out = re.sub(r",\s*,+", ",", out)
    out = re.sub(r"\s+([,.;!?।])", r"\1", out)
    out = re.sub(r"\s+", " ", out).strip()

    for tok, orig in shields.items():
        out = out.replace(tok, orig)
    return out


def _extract_protected_names(user_names_raw: str, entries: dict[str, _RawPickerNarrationItem]) -> list[str]:
    names: list[str] = []
    if user_names_raw:
        for chunk in re.split(r"[,;\n/|]+", user_names_raw):
            clean = chunk.strip()
            # Handle 'Name (alias)' or 'Name: desc' gracefully by keeping the name token too
            clean_head = re.split(r"[:(\[]", clean, maxsplit=1)[0].strip()
            if len(clean_head) >= 2 and clean_head.lower() not in {"narrator", "hero", "villain"}:
                names.append(clean_head)
            if len(clean) >= 2 and clean != clean_head:
                names.append(clean)
    for ent in entries.values():
        sn = (ent.speaker_name or "").strip()
        if len(sn) >= 2 and sn.lower() not in {"narrator", "hero", "villain", "character"}:
            names.append(sn)
    # Preserve order while deduping
    return list(dict.fromkeys(names))


def _norm_narration_sig(text: str) -> str:
    # Keep full Devanagari (including combining vowel matras \u0900-\u097f) so Hindi dedup stays accurate
    return re.sub(r"[^\w\u0900-\u097f]+", " ", (text or "").strip().lower()).strip()


def _is_duplicate_narration(candidate: str, seen_lines: list[str]) -> bool:
    sig = _norm_narration_sig(candidate)
    if not sig:
        return False
    c_words = set(sig.split())
    for prev in seen_lines:
        p_sig = _norm_narration_sig(prev)
        if not p_sig:
            continue
        if sig == p_sig:
            return True
        if len(c_words) >= 4:
            p_words = set(p_sig.split())
            inter = len(c_words & p_words)
            union = len(c_words | p_words)
            if union > 0 and (inter / float(union)) >= 0.72:
                return True
    return False


def _fallback_panel_narration(
    panel: PanelRecord,
    *,
    is_first: bool,
    language: Studio3Language,
    panel_index: int = 0,
    used_lines: list[str] | None = None,
) -> str:
    seen = used_lines or []
    txt = (panel.ocr_text or "").strip()
    if txt:
        clean = re.sub(r"\s+", " ", txt).strip()
        if len(clean) > 150:
            clean = clean[:147].rsplit(" ", 1)[0] + "..."
        if not _is_duplicate_narration(clean, seen):
            return clean
    pool = (
        _FALLBACK_BRIDGES_HI
        if language == "hi"
        else (_FALLBACK_BRIDGES_HINGLISH if language == "hinglish" else _FALLBACK_BRIDGES_EN)
    )
    start = 0 if is_first else (max(1, panel_index) % len(pool))
    for off in range(len(pool)):
        cand = pool[(start + off) % len(pool)]
        if not _is_duplicate_narration(cand, seen):
            return cand
    return pool[start]


def generate_selection_narration(
    job_id: str,
    *,
    tone: Studio3PresetId | None = None,
    language: Studio3Language | None = None,
    words_per_panel: int | None = None,
    allow_spoilers: bool | None = None,
    include_sfx_ocr: bool | None = None,
    character_names: str | None = None,
    custom_instruction: str | None = None,
    target_panel_id: str | None = None,
    line_instruction: str | None = None,
    settings: Settings | None = None,
) -> PanelSelectionDocument:
    """Generate synced per-panel narration: full chapter OCR context -> selected panels ONLY in selected order."""
    cfg = settings or get_settings()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    sel = get_or_init_selection(job_id, cfg)
    if not sel.items:
        raise PickerError("Select at least one panel in the Panel Picker before generating narration.")

    eff_tone: Studio3PresetId = tone or sel.tone or "recap_narrator"
    eff_lang: Studio3Language = language or sel.language or "en"
    eff_wpp = max(6, min(40, int(words_per_panel or sel.words_per_panel or 16)))
    eff_spoilers = bool(allow_spoilers if allow_spoilers is not None else sel.allow_spoilers)
    eff_sfx = bool(include_sfx_ocr if include_sfx_ocr is not None else sel.include_sfx_ocr)
    eff_names = (character_names if character_names is not None else getattr(sel, "character_names", "")).strip()
    eff_instr = (custom_instruction if custom_instruction is not None else getattr(sel, "custom_instruction", "")).strip()
    eff_line_instr = (line_instruction or "").strip()

    sel.tone = eff_tone
    sel.language = eff_lang
    sel.words_per_panel = eff_wpp
    sel.allow_spoilers = eff_spoilers
    sel.include_sfx_ocr = eff_sfx
    sel.character_names = eff_names
    sel.custom_instruction = eff_instr

    panel_by_id = {p.id: p for p in job.panels}
    # Full ordered chapter text (original scraped splits only, excluding user-ignored ad/credit panels)
    ctx_lines: list[str] = []
    for idx, p in enumerate(job.panels, start=1):
        if p.ignored or p.is_strip_capture:
            continue
        ocr_s = (p.ocr_text or "").strip()
        if eff_sfx and p.ocr_sfx_lines:
            ocr_s = (ocr_s + " " + " ".join(f"[{s}]" for s in p.ocr_sfx_lines)).strip()
        ctx_lines.append(f"[P{idx} | id={p.id}] {ocr_s or '(silent visual panel)'}")
    chapter_ctx = "\n".join(ctx_lines[:120])

    # Selected panels strictly in user's selection order (supports out-of-order picks & strip crops!)
    raw_order_idx = {
        p.id: r_i for r_i, p in enumerate(job.panels) if not p.ignored and not p.is_strip_capture
    }
    raw_panels_list = [p for p in job.panels if not p.ignored and not p.is_strip_capture]
    target_items = [it for it in sel.items if (target_panel_id is None or it.panel_id == target_panel_id)]
    selected_spec = []
    for ord_i, it in enumerate(sel.items):
        pan = panel_by_id.get(it.panel_id)
        p_ocr = (pan.ocr_text if pan else "")[:260]
        entry_spec: dict[str, Any] = {
            "selection_order": ord_i + 1,
            "panel_id": it.panel_id,
            "panel_ocr": p_ocr,
            "visual_type": (pan.panel_category if pan else "dialogue"),
            "is_silent": it.is_silent,
            "edit_this_one": (target_panel_id is None or it.panel_id == target_panel_id),
        }
        if pan is not None and pan.is_strip_capture:
            entry_spec["strip_crop_range_px"] = f"{pan.strip_y_start or 0}-{pan.strip_y_end or 0}"
            if pan.source_panel_ids:
                entry_spec["source_panel_ids"] = pan.source_panel_ids[:3]
                if not p_ocr.strip():
                    # Pull nearby source panel context so strip crops never look blank/identical to the LLM
                    src_bits = [
                        (panel_by_id[sp].ocr_text or "").strip()[:140]
                        for sp in pan.source_panel_ids[:2]
                        if sp in panel_by_id and (panel_by_id[sp].ocr_text or "").strip()
                    ]
                    if src_bits:
                        entry_spec["nearby_ocr_context"] = " | ".join(src_bits)[:220]
        elif pan is not None and not p_ocr.strip() and pan.id in raw_order_idx:
            ri = raw_order_idx[pan.id]
            nbrs = []
            if ri > 0 and (raw_panels_list[ri - 1].ocr_text or "").strip():
                nbrs.append(f"prev: {raw_panels_list[ri - 1].ocr_text.strip()[:90]}")
            if ri + 1 < len(raw_panels_list) and (raw_panels_list[ri + 1].ocr_text or "").strip():
                nbrs.append(f"next: {raw_panels_list[ri + 1].ocr_text.strip()[:90]}")
            if nbrs:
                entry_spec["nearby_ocr_context"] = " / ".join(nbrs)
        if target_panel_id is not None and (it.narration_text or "").strip():
            entry_spec["existing_narration"] = it.narration_text.strip()[:240]
        selected_spec.append(entry_spec)

    spoiler_rule = (
        "You may foreshadow or reference later chapter twists."
        if eff_spoilers
        else "NO SPOILERS beyond the panel currently shown — only narrate what has happened up to that panel."
    )
    names_rule = (
        f"OFFICIAL CHARACTER NAMES PROVIDED BY USER (use these EXACT spellings, never invent others): {eff_names}"
        if eff_names
        else (
            "CRITICAL NAME RULE: NEVER invent or guess character names (never assume 'Sung Jinwoo', 'Arthur', etc.) "
            "unless that EXACT name explicitly appears in chapter_context/panel_ocr! "
            "If a character's name does not appear in OCR, use natural descriptions or pronouns ('he', 'she', 'the hero', 'the knight', 'they')."
        )
    )
    extra_rules = []
    if eff_instr:
        extra_rules.append(f"GLOBAL STORY DIRECTION: {eff_instr}")
    if target_panel_id is not None:
        extra_rules.append(
            f"SINGLE-LINE REGENERATION MODE: Only rewrite panel_id={target_panel_id} so it flows naturally with adjacent existing_narration lines."
        )
        if eff_line_instr:
            extra_rules.append(f"USER EDIT INSTRUCTION FOR {target_panel_id}: {eff_line_instr}")
    extra_block = ("\n" + "\n".join(extra_rules)) if extra_rules else ""

    sys_prompt = (
        "You are an award-winning viral Manhwa Shorts scriptwriter AND voice acting director.\n"
        f"Tone: {_PRESET_PROMPTS[eff_tone]}\n"
        f"{_lang_directive(eff_lang)}\n"
        "RULES:\n"
        "1. Read ALL panels in chapter_context for full story understanding, but write narration ONLY for the selected_panels, in their EXACT selected order.\n"
        "2. First selected panel must open with a gripping hook (question, twist, or punchy tension).\n"
        f"3. Keep each panel's spoken line around {eff_wpp} words (range {max(5, eff_wpp - 5)}-{eff_wpp + 7} words). VARY rhythm naturally — never make every sentence the same length or monotone!\n"
        "4. SOUND ALIVE & HUMAN: Use natural pauses (...), sharp dashes (—), exclamations (!), rhetorical questions (?), and authentic character dialogue whenever a panel shows a character speaking or reacting.\n"
        "5. MULTI-CHARACTER ACTING: Tag EACH panel with who speaks (`speaker_name`, e.g. 'Narrator', 'Hero', 'Villain', 'Princess', or an exact OCR name), `speaker_role` (one of: narrator, hero, villain, female, female_lead, elder, comic, sidekick), `emotion` (one of: neutral, hype, angry, shock, dramatic, mystery, villain, whisper, sad, emotional, comedy), and a crisp 3-7 word `voice_direction` acting note (e.g. 'cold mocking smirk, slow drawl', 'breathless panic, rising pitch', 'soft trembling heartbreak').\n"
        "6. Build an emotional arc across the reel (do NOT repeat the same emotion on every panel!). Keep each character's speaker_name consistent across panels so they keep the same voice.\n"
        f"7. {spoiler_rule}\n"
        f"8. {names_rule}\n"
        "9. If a panel has is_silent=true, set narration to empty string \"\". If a non-silent panel has no text, write a unique atmospheric beat connecting the previous and next panels.\n"
        "10. STRICT ANTI-DUPLICATE RULE: Every single selected panel MUST have a UNIQUE, completely distinct narration line tailored to THAT panel's exact moment/OCR/crop position! NEVER repeat, copy, or slightly paraphrase the same sentence across two panels — even if two panels share similar OCR or are consecutive visual cuts, move the story forward (setup -> reaction -> escalation -> reveal).\n"
        "11. CLEAN SPACING & PRONUNCIATION: Always put proper single spaces between EVERY word (NEVER merge/glue words together like 'thehero' or 'rightnow' or 'whatisthis'). Keep exact character names untouched.\n"
        '12. Return strictly valid JSON: {"items":[{"panel_id":"p001","speaker_name":"Narrator","speaker_role":"narrator","emotion":"dramatic","voice_direction":"low gripping hook with pause","narration":"..."}]}. Every target panel_id MUST appear once in order.'
        f"{extra_block}\n"
    )
    user_prompt = (
        f"Series/Title: {job.source_attribution.title or job.name}\n"
        f"Selected Panels (in playback order): {json.dumps(selected_spec, ensure_ascii=False)}\n\n"
        f"Full Chapter Context (all panels in reading order):\n{chapter_ctx}"
    )

    mapped_entries: dict[str, _RawPickerNarrationItem] = {}
    llm_res = _call_script_llm(
        sys_prompt=sys_prompt,
        user_prompt=user_prompt,
        settings=cfg,
        schema_cls=_RawPickerNarrationList,
    )

    # Validate returned panel coverage (retry once with repair prompt if needed)
    expected_ids = [it.panel_id for it in target_items]
    if llm_res is not None:
        raw_list, _model = llm_res
        for entry in raw_list.items:
            if entry.panel_id in panel_by_id:
                mapped_entries[entry.panel_id] = entry

        missing = [pid for pid in expected_ids if pid not in mapped_entries]
        if missing and len(expected_ids) > 1:
            repair_prompt = (
                f"Your JSON missed panel_ids {missing}. Return strictly JSON "
                '{"items":[{"panel_id":"...","speaker_name":"...","speaker_role":"...","emotion":"...","voice_direction":"...","narration":"..."}]} '
                f"covering ALL selected panel_ids: {json.dumps(expected_ids)}"
            )
            rep_res = _call_script_llm(
                sys_prompt=sys_prompt,
                user_prompt=repair_prompt + "\n\n" + user_prompt,
                settings=cfg,
                schema_cls=_RawPickerNarrationList,
            )
            if rep_res is not None:
                for entry in rep_res[0].items:
                    if entry.panel_id in panel_by_id and entry.panel_id not in mapped_entries:
                        mapped_entries[entry.panel_id] = entry

        # Enforce Devanagari Hindi output: free LLMs occasionally drift into English when OCR is English
        if eff_lang == "hi":
            non_hi_items = [
                {
                    "panel_id": pid,
                    "narration": ent.narration.strip(),
                    "speaker_name": ent.speaker_name,
                    "speaker_role": ent.speaker_role,
                    "emotion": ent.emotion,
                    "voice_direction": ent.voice_direction,
                }
                for pid, ent in mapped_entries.items()
                if pid in expected_ids and ent.narration.strip() and not contains_devanagari(ent.narration)
            ]
            if non_hi_items:
                hi_rewrite_prompt = (
                    "CRITICAL FIX: The narration lines below MUST be in natural, dramatic spoken Hindi "
                    "using Unicode Devanagari script (हिन्दी), NOT English or Roman letters. "
                    "Translate and polish every line below into expressive spoken Hindi while keeping the exact panel_id, speaker_name, speaker_role, emotion, and voice_direction values. "
                    'Return strictly JSON: {"items":[{"panel_id":"...","speaker_name":"...","speaker_role":"...","emotion":"...","voice_direction":"...","narration":"..."}]}.\n'
                    f"Lines to convert: {json.dumps(non_hi_items, ensure_ascii=False)}"
                )
                hi_res = _call_script_llm(
                    sys_prompt=_lang_directive("hi"),
                    user_prompt=hi_rewrite_prompt,
                    settings=cfg,
                    schema_cls=_RawPickerNarrationList,
                )
                if hi_res is not None:
                    for entry in hi_res[0].items:
                        clean_hi = entry.narration.strip()[:360]
                        if entry.panel_id in panel_by_id and contains_devanagari(clean_hi):
                            orig = mapped_entries.get(entry.panel_id)
                            if orig is not None:
                                orig.narration = clean_hi
                            else:
                                mapped_entries[entry.panel_id] = entry

        # Hard anti-duplicate guard: rewrite any exact or near-duplicate lines so EVERY panel is unique!
        if len(expected_ids) > 1:
            seen_ok: list[str] = []
            dup_ids: list[str] = []
            for pid in expected_ids:
                it_obj = next((x for x in sel.items if x.panel_id == pid), None)
                if it_obj is not None and it_obj.is_silent:
                    continue
                ent = mapped_entries.get(pid)
                txt = (ent.narration if ent is not None else "").strip()
                if not txt:
                    continue
                if _is_duplicate_narration(txt, seen_ok):
                    dup_ids.append(pid)
                else:
                    seen_ok.append(txt)
            if dup_ids:
                dedup_spec = [sp for sp in selected_spec if sp["panel_id"] in dup_ids]
                dedup_prompt = (
                    f"CRITICAL FIX: The panel_ids {dup_ids} received DUPLICATE or near-duplicate narration lines!\n"
                    f"Already-used lines (DO NOT repeat, copy, or paraphrase ANY of these): {json.dumps(seen_ok, ensure_ascii=False)}\n"
                    "Write a BRAND-NEW, completely unique, story-progressing spoken line specifically for each panel below "
                    "matching its selection_order, panel_ocr, strip_crop_range_px, and nearby_ocr_context.\n"
                    'Return strictly JSON: {"items":[{"panel_id":"...","speaker_name":"...","speaker_role":"...","emotion":"...","voice_direction":"...","narration":"..."}]}.\n'
                    f"Panels needing unique rewrites: {json.dumps(dedup_spec, ensure_ascii=False)}"
                )
                dd_res = _call_script_llm(
                    sys_prompt=sys_prompt,
                    user_prompt=dedup_prompt + "\n\nFull Chapter Context:\n" + chapter_ctx,
                    settings=cfg,
                    schema_cls=_RawPickerNarrationList,
                )
                if dd_res is not None:
                    for entry in dd_res[0].items:
                        clean_n = entry.narration.strip()[:360]
                        if (
                            entry.panel_id in dup_ids
                            and clean_n
                            and not _is_duplicate_narration(clean_n, seen_ok)
                            and (eff_lang != "hi" or contains_devanagari(clean_n))
                        ):
                            mapped_entries[entry.panel_id] = entry
                            seen_ok.append(clean_n)

        # AI Proofread & Word-Spacing Refinement Pass (fixes glued/connected words & stiff phrasing, keeps names verbatim!)
        protected_names = _extract_protected_names(eff_names, mapped_entries)
        refine_payload = [
            {
                "panel_id": pid,
                "speaker_name": mapped_entries[pid].speaker_name,
                "speaker_role": mapped_entries[pid].speaker_role,
                "emotion": mapped_entries[pid].emotion,
                "voice_direction": mapped_entries[pid].voice_direction,
                "narration": _sanitize_script_spacing(mapped_entries[pid].narration, protected_names=protected_names),
            }
            for pid in expected_ids
            if pid in mapped_entries and mapped_entries[pid].narration.strip()
        ]
        if refine_payload and not cfg.local_only:
            names_shield = (
                f"PROTECTED CHARACTER NAMES (DO NOT rename, translate, split, merge, or alter spelling!): {json.dumps(protected_names, ensure_ascii=False)}\n"
                if protected_names
                else "Keep EVERY proper character name exactly as spelled in the input — NEVER rename, split, or alter names!\n"
            )
            refine_sys = (
                "You are a perfectionist voiceover script editor and proofreader for viral Manhwa Shorts.\n"
                f"{_lang_directive(eff_lang)}\n"
                "YOUR JOB:\n"
                "1. Separate ANY merged, glued, or connected words into clean properly spaced words (e.g. 'theherodraws' -> 'the hero draws', 'rightnow' -> 'right now', 'cantbelieve' -> 'can't believe', 'whatisthis' -> 'what is this', glued Hindi words -> properly spaced Hindi words).\n"
                "2. Fix awkward phrasing, typos, broken grammar, and leftover OCR glitches so every line sounds 100% natural, punchy, and smooth when spoken aloud by TTS.\n"
                f"3. {names_shield}"
                "4. Keep EVERY panel_id, speaker_name, speaker_role, emotion, and voice_direction EXACTLY as given.\n"
                "5. Keep every line UNIQUE (never merge two panels or repeat a sentence). Preserve natural punctuation pauses (..., —, !, ?).\n"
                '6. Return strictly valid JSON: {"items":[{"panel_id":"...","speaker_name":"...","speaker_role":"...","emotion":"...","voice_direction":"...","narration":"..."}]}.'
            )
            ref_res = _call_script_llm(
                sys_prompt=refine_sys,
                user_prompt=f"Refine and fix word spacing on these lines:\n{json.dumps(refine_payload, ensure_ascii=False)}",
                settings=cfg,
                schema_cls=_RawPickerNarrationList,
            )
            if ref_res is not None:
                ref_seen: list[str] = []
                for entry in ref_res[0].items:
                    pid = entry.panel_id
                    if pid not in mapped_entries or pid not in expected_ids:
                        continue
                    polished = _sanitize_script_spacing(entry.narration, protected_names=protected_names)[:360]
                    if not polished:
                        continue
                    if eff_lang == "hi" and not contains_devanagari(polished):
                        continue
                    # Never let the editor introduce a duplicate or wipe a character name that was present before
                    orig_line = mapped_entries[pid].narration
                    if any(nm in orig_line and nm not in polished for nm in protected_names):
                        continue
                    if _is_duplicate_narration(polished, ref_seen):
                        continue
                    mapped_entries[pid].narration = polished
                    ref_seen.append(polished)

    from viralcut.narration.providers.base import resolve_emotion_key

    protected_names_final = _extract_protected_names(eff_names, mapped_entries)

    # Assign locked distinct voices per character across the entire selection
    cast_tuples: list[tuple[str, str, str]] = []
    for it in sel.items:
        ent = mapped_entries.get(it.panel_id)
        if ent is not None:
            cast_tuples.append((it.panel_id, ent.speaker_name, ent.speaker_role))
        else:
            cast_tuples.append((it.panel_id, it.speaker_name or "Narrator", it.speaker_role or "narrator"))
    voice_map = _assign_role_voices_consistently(
        cast_tuples,
        base_voice=sel.voice_id or "male_deep",
        voice_engine=sel.voice_engine or "auto",
    )

    used_final_lines: list[str] = [
        (x.narration_text or "").strip()
        for x in sel.items
        if target_panel_id is not None and x.panel_id != target_panel_id and (x.narration_text or "").strip()
    ]
    for idx, it in enumerate(sel.items):
        if target_panel_id is not None and it.panel_id != target_panel_id:
            continue
        if it.is_silent:
            it.narration_text = ""
            it.audio_path = None
            it.audio_duration_s = 0.0
            it.word_timings = []
            continue
        pan = panel_by_id.get(it.panel_id)
        ent = mapped_entries.get(it.panel_id)
        nar = _sanitize_script_spacing(
            ent.narration.strip()[:360] if ent is not None else "",
            protected_names=protected_names_final,
        )
        if (not nar or _is_duplicate_narration(nar, used_final_lines)) and pan is not None:
            nar = _fallback_panel_narration(
                pan,
                is_first=(idx == 0),
                language=eff_lang,
                panel_index=idx,
                used_lines=used_final_lines,
            )
        if nar:
            used_final_lines.append(nar)
        it.narration_text = nar
        if ent is not None:
            it.speaker_name = (ent.speaker_name or "Narrator").strip() or "Narrator"
            it.speaker_role = _norm_speaker_role(ent.speaker_role)
            it.emotion = resolve_emotion_key(ent.emotion)
            it.voice_direction = (ent.voice_direction or "").strip()[:140]
            # Auto-assign distinct voice during full generation (preserve manual override on single-line regen)
            if target_panel_id is None:
                auto_vo = voice_map.get(it.panel_id, "")
                it.voice_override = auto_vo or None
        it.audio_path = None
        it.audio_duration_s = 0.0
        it.word_timings = []

    job.settings.language = eff_lang
    save_studio3_job(job, cfg)
    return save_selection(job_id, sel, cfg)


def synthesize_selection_tts(
    job_id: str,
    *,
    voice_id: str | None = None,
    voice_engine: str | None = None,
    voice_speed: float | None = None,
    voice_pitch_semitones: float | None = None,
    force: bool = False,
    skip_word_align: bool | None = None,
    settings: Settings | None = None,
) -> PanelSelectionDocument:
    """Synthesize per-panel TTS WAV + word timings for selected items (reusing unchanged WAVs)."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    sel = get_or_init_selection(job_id, cfg)
    if not sel.items:
        raise PickerError("No panels selected in timeline strip.")

    eff_voice = (voice_id or sel.voice_id or "male_deep").strip()
    eff_eng = (voice_engine or sel.voice_engine or "auto").strip()
    eff_speed = float(voice_speed if voice_speed is not None else sel.voice_speed or 1.04)
    eff_pitch = float(
        voice_pitch_semitones
        if voice_pitch_semitones is not None
        else sel.voice_pitch_semitones or 0.0
    )

    voice_changed = (
        eff_voice != (sel.voice_id or "male_deep")
        or eff_eng != (sel.voice_engine or "auto")
        or abs(eff_speed - float(sel.voice_speed or 1.04)) > 1e-4
        or abs(eff_pitch - float(sel.voice_pitch_semitones or 0.0)) > 1e-4
    )

    sel.voice_id = eff_voice
    sel.voice_engine = eff_eng
    sel.voice_speed = eff_speed
    sel.voice_pitch_semitones = eff_pitch

    clear_studio3_cancellation(job_id)
    update_studio3_job_status(
        job_id,
        status="voicing",
        progress=0.1,
        stage_message=f"Synthesizing synced audio for {len(sel.items)} selected panels...",
        clear_errors=True,
        settings=cfg,
    )

    with low_priority_worker_context(low_priority=True):
        for idx, item in enumerate(sel.items):
            if is_studio3_cancelled(job_id):
                raise PickerCancelledError("Voice synthesis cancelled by user.")
            txt = (item.narration_text or "").strip()
            if item.is_silent or not txt:
                item.audio_path = None
                item.audio_duration_s = 0.0
                item.word_timings = []
                continue
            existing_wav = Path(item.audio_path) if item.audio_path else None
            if (
                not force
                and not voice_changed
                and existing_wav is not None
                and existing_wav.is_file()
                and float(item.audio_duration_s or 0.0) > 0.0
            ):
                continue
            wav_p = dirs.audio_dir / f"sel_{idx + 1:03d}_{item.panel_id}.wav"
            should_skip_align = (
                bool(skip_word_align)
                if skip_word_align is not None
                else (not sel.burn_captions or sel.caption_style == "none")
            )
            item_voice = (getattr(item, "voice_override", None) or "").strip() or eff_voice
            item_emotion = (getattr(item, "emotion", None) or "").strip() or ("dramatic" if idx == 0 else "neutral")
            item_direction = (getattr(item, "voice_direction", None) or "").strip()
            v_res = synthesize(
                txt,
                voice=item_voice,
                speed=eff_speed,
                emotion=item_emotion,
                voice_direction=item_direction,
                pitch_semitones=max(-6.0, min(6.0, eff_pitch)),
                language=sel.language,
                preferred_provider=eff_eng,
                pronunciation_dict=getattr(sel, "pronunciation_dict", None) or None,
                out_wav=wav_p,
                settings=cfg,
                skip_word_align=should_skip_align,
            )
            item.audio_path = str(v_res.wav_path)
            item.audio_duration_s = float(v_res.duration)
            item.word_timings = list(v_res.words)
            item.timing_kind = v_res.timing_kind
            item.tts_provider = v_res.provider_id

            if item_voice.startswith("fish:") and v_res.provider_id != "fish_audio":
                prov_label = f"{v_res.provider_id} fallback (Fish Audio 429/unavailable)"
            elif item_voice.startswith("heygen:") and v_res.provider_id != "heygen_openrouter":
                prov_label = f"{v_res.provider_id} fallback (HeyGen 429/unavailable)"
            else:
                prov_label = v_res.provider_id

            update_studio3_job_status(
                job_id,
                status="voicing",
                progress=round(0.15 + 0.8 * ((idx + 1) / float(len(sel.items))), 3),
                stage_message=f"Voiced panel {idx + 1}/{len(sel.items)} ({prov_label})...",
                settings=cfg,
            )

    save_selection(job_id, sel, cfg)
    job.has_audio = True
    job.status = "done"
    job.progress = 1.0
    job.stage_message = f"Synced audio ready for {len(sel.items)} selected panels."
    save_studio3_job(job, cfg)
    return sel


def compute_selection_timeline_math(
    items: list[PanelSelectionItem],
    *,
    padding_s: float = 0.25,
    enable_voice: bool = True,
) -> tuple[list[tuple[float, float]], float]:
    """Compute exact (start_s, duration_s) per panel so panel_duration = max(min_duration_s, audio + pad)."""
    slots: list[tuple[float, float]] = []
    cursor = 0.0
    for it in items:
        aud_d = float(it.audio_duration_s or 0.0) if enable_voice else 0.0
        pad = padding_s if aud_d > 0.0 else 0.0
        dur = round(max(float(it.min_duration_s or 1.4), aud_d + pad), 4)
        slots.append((round(cursor, 4), dur))
        cursor += dur
    return slots, round(cursor, 4)


def _prepare_picker_panel_image(
    panel: PanelRecord,
    item: PanelSelectionItem,
    *,
    out_w: int,
    out_h: int,
    dest_path: Path,
    cache_dir: Path | None = None,
) -> tuple[Path, str]:
    """Compose static base image per fit_mode (`contain_blur`, `fit_width`, `cover`, `pan_down`)."""
    src_path = (
        Path(panel.cleaned_path)
        if (panel.cleaned_path and Path(panel.cleaned_path).is_file())
        else Path(panel.panel_path)
    )
    mode: PickerFitMode = item.fit_mode or "contain_blur"
    effect: PickerEffectMode = item.effect or "none"
    eff_mode = mode
    is_tall = bool(panel.is_tall) or (panel.height > max(1, panel.width) * 1.95)
    if eff_mode in {"contain_blur", "fit_width"} and is_tall:
        eff_mode = "pan_down"
    pad_scale = 1.14 if effect in {"zoom_in", "zoom_out", "pop", "shake"} else 1.0
    tw = int(round(out_w * pad_scale)) // 2 * 2
    th = int(round(out_h * pad_scale)) // 2 * 2

    cache_file: Path | None = None
    if cache_dir is not None and panel.sha256:
        fx_i = int(round(float(panel.focal_x) * 100))
        fy_i = int(round(float(panel.focal_y) * 100))
        key = f"{panel.sha256[:16]}_{eff_mode}_{tw}x{th}_f{fx_i}_{fy_i}.jpg"
        cache_file = cache_dir / key
        if cache_file.is_file() and cache_file.stat().st_size > 512:
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cache_file, dest_path)
            return dest_path, eff_mode

    img = cv2.imread(str(src_path), cv2.IMREAD_COLOR)
    if img is None:
        img = np.zeros((out_h, out_w, 3), dtype=np.uint8)

    ih, iw = img.shape[:2]
    if eff_mode in {"contain_blur", "fit_width"} and ih > iw * 1.95:
        eff_mode = "pan_down"

    if eff_mode == "cover":
        canvas = _crop_bgr_to_aspect_focal(
            img,
            target_w_over_h=tw / float(th),
            focal_x=float(panel.focal_x),
            focal_y=float(panel.focal_y),
            out_width=tw,
            out_height=th,
        )
        mode_used = "cover"
    elif eff_mode == "pan_down":
        # Preserve aspect ratio cleanly while ensuring tall scroll headroom >= th + 48
        scale_w = tw
        scale_h = max(2, round(ih * (tw / float(max(1, iw))))) // 2 * 2
        if scale_h < th + 48:
            scale_h = (th + 48) // 2 * 2
            scale_w = max(tw, round(iw * (scale_h / float(max(1, ih))))) // 2 * 2
        interp = cv2.INTER_LANCZOS4 if scale_w > iw else cv2.INTER_AREA
        canvas = cv2.resize(img, (scale_w, scale_h), interpolation=interp)
        mode_used = "pan_down"
    else:
        # fit_width or contain_blur (full panel scaled cleanly to width, centered vertically)
        scale_h = min(th, max(2, round(ih * (tw / float(max(1, iw))))) // 2 * 2)
        fg_w = tw
        fg_h = scale_h
        if ih * (tw / float(max(1, iw))) > th:
            fg_h = th
            fg_w = max(2, round(iw * (th / float(max(1, ih))))) // 2 * 2
        interp = cv2.INTER_LANCZOS4 if fg_w > iw else cv2.INTER_AREA
        fg = cv2.resize(img, (fg_w, fg_h), interpolation=interp)

        if eff_mode == "contain_blur":
            bg = _crop_bgr_to_aspect_focal(
                img,
                target_w_over_h=tw / float(th),
                focal_x=0.5,
                focal_y=0.5,
                out_width=tw,
                out_height=th,
            )
            bg = cv2.GaussianBlur(bg, (0, 0), sigmaX=24)
            bg = (bg.astype(np.float32) * 0.42).clip(0, 255).astype(np.uint8)
        else:
            bg = np.full((th, tw, 3), (10, 12, 16), dtype=np.uint8)

        x0 = (tw - fg_w) // 2
        y0 = (th - fg_h) // 2
        bg[y0 : y0 + fg_h, x0 : x0 + fg_w] = fg
        canvas = bg
        mode_used = eff_mode

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dest_path), canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    if cache_file is not None:
        try:
            shutil.copyfile(dest_path, cache_file)
        except Exception:
            pass
    return dest_path, mode_used


def _build_picker_vf(
    item: PanelSelectionItem,
    *,
    mode_used: str,
    target_w: int,
    target_h: int,
    fps: int,
    dur: float,
) -> str:
    """Per-panel FFmpeg filter composing BOTH fit mode (`pan_down` etc.) AND selected `effect` together."""
    parts = [f"fps={fps}"]
    d_str = f"{max(0.4, dur):.4f}"
    eff: PickerEffectMode = item.effect or "none"

    # Step 1: Base framing (`pan_down` scrolls tall panels top->bottom; others crop to padded frame)
    if mode_used == "pan_down":
        # When an effect is ALSO active, keep 1.14x headroom so zoom/pop/shake never clip edges
        scroll_w = int(round(target_w * 1.14)) // 2 * 2 if eff in {"zoom_in", "zoom_out", "pop", "shake"} else target_w
        scroll_h = int(round(target_h * 1.14)) // 2 * 2 if eff in {"zoom_in", "zoom_out", "pop", "shake"} else target_h
        parts.append(
            f"crop={scroll_w}:{scroll_h}:max(0\\,(iw-{scroll_w})/2):'max(0\\,(ih-{scroll_h})*clip(t/{d_str}\\,0\\,1))'"
        )
    # Step 2: ALWAYS apply the chosen panel effect on top (even when pan_down is active!)
    if eff == "zoom_in":
        parts.append(
            f"scale=w='max({target_w}\\,trunc({target_w}*(1.0+0.14*clip(t/{d_str}\\,0\\,1))/2)*2)':"
            f"h='max({target_h}\\,trunc({target_h}*(1.0+0.14*clip(t/{d_str}\\,0\\,1))/2)*2)':eval=frame:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"
        )
    elif eff == "zoom_out":
        parts.append(
            f"scale=w='max({target_w}\\,trunc({target_w}*(1.14-0.14*clip(t/{d_str}\\,0\\,1))/2)*2)':"
            f"h='max({target_h}\\,trunc({target_h}*(1.14-0.14*clip(t/{d_str}\\,0\\,1))/2)*2)':eval=frame:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"
        )
    elif eff == "pop":
        parts.append(
            f"scale=w='max({target_w}\\,trunc({target_w}*(1.0+0.12*clip(t/0.24\\,0\\,1))/2)*2)':"
            f"h='max({target_h}\\,trunc({target_h}*(1.0+0.12*clip(t/0.24\\,0\\,1))/2)*2)':eval=frame:flags=fast_bilinear,"
            f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2"
        )
    elif eff == "shake":
        parts.append(
            f"crop={target_w}:{target_h}:'max(0\\,min(iw-{target_w}\\,(iw-{target_w})/2+8*sin(t*34)))':'max(0\\,min(ih-{target_h}\\,(ih-{target_h})/2+9*cos(t*40)))'"
        )
    elif eff == "fade":
        if mode_used != "pan_down":
            parts.append(f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2")
        parts.append("fade=t=in:st=0:d=0.30")
    else:
        if mode_used != "pan_down":
            parts.append(f"crop={target_w}:{target_h}:(iw-{target_w})/2:(ih-{target_h})/2")

    parts.append("settb=AVTB,setsar=1,format=yuv420p")
    return ",".join(parts)


def render_selection_reel(
    job_id: str,
    *,
    preview_mode: bool = False,
    enable_voice: bool | None = None,
    burn_captions: bool | None = None,
    caption_style: str | None = None,
    caption_font_name: str | None = None,
    caption_font_size: int | None = None,
    caption_position: str | None = None,
    music_track: str | None = None,
    color_look: str | None = None,
    enable_sfx: bool | None = None,
    speed_lines: bool | None = None,
    hook_text: str | None = None,
    watermark_text: str | None = None,
    progress_bar: bool | None = None,
    settings: Settings | None = None,
) -> Studio3RenderOutputs:
    """Render synced 9:16 MP4 (single-pass for <=8 panels, AMF GPU + SFX/Color/ASS)."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    clear_studio3_cancellation(job_id)

    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    sel = load_selection(job_id, cfg)
    if sel is None or not sel.items:
        raise PickerError("Select panels before rendering.")

    voice_on = bool(
        getattr(sel, "enable_voice", True) if enable_voice is None else enable_voice
    ) and (str(sel.voice_id or "").strip().lower() != "none")

    # Auto-synthesize any missing voiced lines before rendering (skipped completely in No Voice mode)
    if voice_on:
        missing_audio = [
            it
            for it in sel.items
            if (
                not it.is_silent
                and (it.narration_text or "").strip()
                and (not it.audio_path or not Path(it.audio_path).is_file())
            )
        ]
        if missing_audio:
            sel = synthesize_selection_tts(job_id, settings=cfg)

    eff_cap_style = caption_style or sel.caption_style or "karaoke"
    eff_cap_font = caption_font_name or getattr(sel, "caption_font_name", None)
    eff_cap_size = caption_font_size if caption_font_size is not None else getattr(sel, "caption_font_size", None)
    eff_cap_pos = caption_position or getattr(sel, "caption_position", "bottom_safe")
    captions_on = (sel.burn_captions if burn_captions is None else bool(burn_captions)) and (
        str(eff_cap_style).strip().lower() != "none"
    )
    eff_music = music_track if music_track is not None else (sel.music_track or "hype_beat")
    eff_look = color_look if color_look is not None else (sel.color_look or "none")
    eff_sfx = bool(sel.enable_sfx if enable_sfx is None else enable_sfx)
    eff_speed_lines = bool(sel.speed_lines if speed_lines is None else speed_lines)
    eff_hook = (hook_text if hook_text is not None else (sel.hook_text or "")).strip()
    eff_watermark = (
        watermark_text if watermark_text is not None else (getattr(sel, "watermark_text", "") or "")
    ).strip()
    eff_progress_bar = bool(
        getattr(sel, "progress_bar", True) if progress_bar is None else progress_bar
    )

    slots, total_dur = compute_selection_timeline_math(sel.items, enable_voice=voice_on)
    out_w, out_h = (540, 960) if preview_mode else (1080, 1920)
    eff_fps = 24 if preview_mode else 30
    ff_threads = get_ffmpeg_thread_cap(getattr(cfg, "ffmpeg_threads", 0) or None)

    try:
        hw_enc = detect_hw_encoder("h264")
    except Exception:
        hw_enc = "libx264"
    enc_args = get_hw_encoder_args(
        hw_enc,
        24 if preview_mode else 18,
        "ultrafast" if preview_mode else "veryfast",
        video_codec="h264",
        prefer_cpu_quality=False,
    )
    interm_enc_args = get_hw_encoder_args(
        hw_enc,
        22 if preview_mode else 15,
        "ultrafast",
        video_codec="h264",
        prefer_cpu_quality=False,
    )
    cpu_enc_args = get_hw_encoder_args(
        "libx264",
        24 if preview_mode else 18,
        "veryfast",
        video_codec="h264",
        prefer_cpu_quality=False,
    )
    used_encoder = hw_enc

    def _run_enc_with_cpu_fallback(cmd_prefix: list[str], cmd_suffix: list[str], use_interm: bool = False) -> None:
        nonlocal used_encoder
        cur_enc = interm_enc_args if (use_interm and used_encoder == hw_enc) else (enc_args if used_encoder == hw_enc else cpu_enc_args)
        try:
            run_ffmpeg([*cmd_prefix, *cur_enc, *cmd_suffix])
        except Exception as enc_exc:
            if used_encoder == "libx264" or is_studio3_cancelled(job_id):
                raise
            _logger.warning(
                "GPU encoder %s failed for Studio 3 picker render %s (%s); auto-falling back to libx264 CPU.",
                used_encoder,
                job_id,
                enc_exc,
            )
            used_encoder = "libx264"
            run_ffmpeg([*cmd_prefix, *cpu_enc_args, *cmd_suffix])

    t_render_start = time.monotonic()
    update_studio3_job_status(
        job_id,
        status="rendering",
        progress=0.10,
        stage_message=(
            f"Preparing {len(sel.items)} panels for "
            f"{'540x960 preview' if preview_mode else '1080x1920 export'} via {hw_enc}..."
        ),
        clear_errors=True,
        settings=cfg,
    )

    panel_by_id = {p.id: p for p in job.panels}
    fallback_panel = job.panels[0]

    # Build temporary ScriptBeat / TimelinePanelClip objects cleanly so ASS subtitles reuse engine
    beats: list[ScriptBeat] = []
    tl_clips: list[TimelinePanelClip] = []
    sfx_cues: list[tuple[Path, float, float]] = []
    if eff_sfx:
        ensure_studio3_sfx_library(cfg)

    for idx, (item, (st_s, dur_s)) in enumerate(zip(sel.items, slots, strict=True)):
        bid = f"sel_b_{idx + 1}"
        # Dual-script support: optional caption_text overrides on-screen text (e.g. Roman Hinglish)
        # while TTS audio was synthesized from pure Devanagari narration_text.
        display_cap_text = (getattr(item, "caption_text", "") or "").strip() or (item.narration_text or "")
        item_timings = list(item.word_timings)
        if (getattr(item, "caption_text", "") or "").strip() and item_timings:
            # Map display tokens proportionally across the existing TTS timing span
            cap_tokens = [t for t in display_cap_text.split() if t]
            if cap_tokens:
                n_src = len(item_timings)
                n_dst = len(cap_tokens)
                item_timings = [
                    ScriptWordTiming(
                        text=tok,
                        start=item_timings[min(n_src - 1, int(round(ti * (n_src - 1) / float(max(1, n_dst - 1))))) if n_dst > 1 else 0].start,
                        end=item_timings[min(n_src - 1, int(round(ti * (n_src - 1) / float(max(1, n_dst - 1))))) if n_dst > 1 else 0].end,
                    )
                    for ti, tok in enumerate(cap_tokens)
                ]
        item_speaker = (getattr(item, "voice_override", None) or "").strip() or "Narrator"
        item_emo = (getattr(item, "emotion", None) or "").strip() or ("hype" if idx == 0 else "neutral")
        beats.append(
            ScriptBeat(
                id=bid,
                order=idx,
                role="hook" if idx == 0 else "escalation",
                text=display_cap_text,
                panel_ids=[item.panel_id],
                speaker=item_speaker,
                emotion=item_emo,
                pause_after_sec=(0.25 if (voice_on and item.audio_duration_s > 0) else 0.0),
                audio_path=(item.audio_path if voice_on else None),
                audio_duration=(float(item.audio_duration_s or 0.0) if voice_on else 0.0),
                word_timings=item_timings,
                timing_kind=item.timing_kind,
                tts_provider=item.tts_provider,
            )
        )
        pan = panel_by_id.get(item.panel_id, fallback_panel)
        tl_clips.append(
            TimelinePanelClip(
                id=f"sel_c_{idx + 1}",
                panel_id=item.panel_id,
                beat_id=bid,
                speaker="Narrator",
                start=st_s,
                duration=dur_s,
                motion="pan_vertical" if item.fit_mode == "pan_down" else "ken_burns",
                transition_in=item.transition_in,
                vfx="none",
                focal_x=float(pan.focal_x),
                focal_y=float(pan.focal_y),
                is_tall=bool(pan.is_tall),
            )
        )
        if eff_sfx and len(sfx_cues) < 12:
            sfx_name: str | None = None
            if item.effect == "shake" or item.transition_in in {"shake_cut", "zoom_punch"}:
                sfx_name = "boom"
            elif item.effect == "pop":
                sfx_name = "pop"
            elif item.transition_in in {"slash_wipe", "sword_slash"}:
                sfx_name = "slash"
            elif item.transition_in in {
                "whip_pan",
                "flash",
                "zoom_through",
                "wind_left",
                "ink_wipe",
                "film_burn",
                "rgb_split",
                "glitch",
            }:
                sfx_name = "whoosh"
            if sfx_name:
                sp = get_sfx_path(sfx_name, cfg)
                if sp and sp.is_file():
                    sfx_cues.append((sp, st_s, 0.34 if sfx_name == "boom" else 0.28))

    pseudo_script = NarrationScript(
        job_id=job_id,
        preset=sel.tone,
        language=sel.language,
        lines=beats,
    )
    ass_path: Path | None = (
        dirs.output_dir / ("picker_preview.ass" if preview_mode else "picker_captions.ass")
        if captions_on
        else None
    )
    srt_path: Path | None = (
        dirs.output_dir / ("picker_preview.srt" if preview_mode else "picker_captions.srt")
        if captions_on
        else None
    )
    if captions_on and ass_path is not None and srt_path is not None:
        cap_cfg = build_caption_config_for_style(
            eff_cap_style,
            font_name=eff_cap_font,
            font_size=eff_cap_size,
            position=eff_cap_pos,
        )
        build_studio3_subtitles(
            pseudo_script,
            tl_clips,
            cfg=cap_cfg,
            width=out_w,
            height=out_h,
            ass_path=ass_path,
            srt_path=srt_path,
        )

    temp_root = cfg.resolved_temp_dir()
    temp_root.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix=f"s3_pick_{job_id}_", dir=str(temp_root)))
    prep_cache_dir = _get_picker_prep_cache_dir(cfg)

    try:
        # 1. Exact sample-accurate master WAV placing each item audio at start_s (zero drift)
        master_wav = work_dir / "picker_voice.wav"
        _build_master_voice_wav(pseudo_script, tl_clips, total_dur, master_wav)

        # 2. Prepare fit-mode images in parallel (with SHA-256 disk canvas cache)
        max_prep = max(1, min(3, get_cpu_thread_budget()))

        def _prep_idx(idx: int) -> tuple[int, Path, str]:
            it = sel.items[idx]
            pan = panel_by_id.get(it.panel_id, fallback_panel)
            p_path, mode_used = _prepare_picker_panel_image(
                pan,
                it,
                out_w=out_w,
                out_h=out_h,
                dest_path=work_dir / f"pick_{idx:03d}.jpg",
                cache_dir=prep_cache_dir,
            )
            return idx, p_path, mode_used

        with low_priority_worker_context(low_priority=True):
            with ThreadPoolExecutor(max_workers=max_prep) as pool:
                prepped_raw = list(pool.map(_prep_idx, range(len(sel.items))))
        prepped = [(p, m) for _, p, m in sorted(prepped_raw, key=lambda x: x[0])]

        chunk_size = 8
        tx_dur = 0.38
        music_path, _, _ = resolve_music_track(eff_music, None, settings=cfg)
        has_music = bool(music_path and music_path.is_file() and eff_music != "none")
        speed_png = (
            _ensure_speedlines_overlay_png(work_dir / "picker_speedlines.png", out_w, out_h)
            if eff_speed_lines
            else None
        )
        grade_filters = build_color_grade_filters(look=eff_look, intensity=0.85)
        out_name = "picker_preview.mp4" if preview_mode else "picker_final.mp4"
        target_mp4 = dirs.output_dir / out_name

        def _build_tail_and_audio_filters(
            v_in_label: str,
            voice_inp_idx: int,
            music_inp_idx: int | None,
            speed_inp_idx: int | None,
            sfx_inp_list: list[tuple[int, float, float]],
        ) -> list[str]:
            comp_f: list[str] = []
            cur_v = f"[{v_in_label}]"
            if speed_inp_idx is not None:
                comp_f.append(f"{cur_v}[{speed_inp_idx}:v]overlay=0:0:shortest=1[v_sl]")
                cur_v = "[v_sl]"
            v_tail: list[str] = []
            if grade_filters:
                v_tail.extend(grade_filters)
            if ass_path is not None:
                v_tail.append(f"ass={escape_ffmpeg_filter_path(ass_path)}")
            if eff_hook:
                safe_hook = eff_hook.replace("'", "").replace(":", " ").replace("\\", " ")[:70]
                f_sz = max(22, round(out_w * 0.044))
                v_tail.append(
                    f"drawtext=text='{safe_hook}':fontcolor=white:fontsize={f_sz}:"
                    f"box=1:boxcolor=black@0.65:boxborderw=12:"
                    f"x=(w-text_w)/2:y={round(out_h * 0.09)}:enable='lt(t,2.6)'"
                )
            eff_outro = (getattr(sel, "outro_text", "") or "").strip()
            if eff_outro and total_dur > 2.5:
                safe_outro = eff_outro.replace("'", "").replace(":", " ").replace("\\", " ")[:70]
                o_sz = max(24, round(out_w * 0.046))
                o_start = max(0.0, total_dur - 1.8)
                v_tail.append(
                    f"drawtext=text='{safe_outro}':fontcolor=#C1FB79:fontsize={o_sz}:"
                    f"box=1:boxcolor=black@0.72:boxborderw=16:"
                    f"x=(w-text_w)/2:y=(h-text_h)/2:enable='gte(t,{o_start:.2f})'"
                )
            if eff_watermark:
                safe_wm = eff_watermark.replace("'", "").replace(":", " ").replace("\\", " ")[:40]
                wm_sz = max(18, round(out_w * 0.026))
                v_tail.append(
                    f"drawtext=text='{safe_wm}':fontcolor=white@0.68:fontsize={wm_sz}:"
                    f"shadowcolor=black@0.75:shadowx=2:shadowy=2:"
                    f"x=w-text_w-{round(out_w * 0.04)}:y={round(out_h * 0.045)}"
                )
            if eff_progress_bar and total_dur > 0.5:
                bar_h = max(4, round(out_h * 0.0048))
                v_tail.append(
                    f"drawbox=x=0:y=ih-{bar_h}:w='iw*min(1,t/{total_dur:.3f})':h={bar_h}:"
                    "color=#C1FB79@0.90:t=fill"
                )
            v_tail.append("format=yuv420p")
            comp_f.append(f"{cur_v}" + ",".join(v_tail) + "[vout]")

            comp_f.append(f"[{voice_inp_idx}:a]aresample=48000,aformat=channel_layouts=stereo[avoice]")
            a_parts = ["[avoice]"]
            if music_inp_idx is not None:
                if voice_on:
                    comp_f.append("[avoice]asplit=2[vmain][vsc]")
                    a_parts[0] = "[vmain]"
                    comp_f.append(
                        f"[{music_inp_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
                        f"volume=0.14[bgm];"
                        "[bgm][vsc]sidechaincompress=threshold=0.03:ratio=5:"
                        "attack=15:release=260[bgm_duck]"
                    )
                    a_parts.append("[bgm_duck]")
                else:
                    # No Voice mode: keep music clean and upfront (no sidechain ducking)
                    comp_f.append(
                        f"[{music_inp_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
                        "volume=0.38[bgm_full]"
                    )
                    a_parts.append("[bgm_full]")
            for si, (inp_i, ct_s, cv_vol) in enumerate(sfx_inp_list):
                ms = max(0, round(ct_s * 1000))
                comp_f.append(
                    f"[{inp_i}:a]aresample=48000,aformat=channel_layouts=stereo,"
                    f"volume={cv_vol:.2f},adelay={ms}|{ms}[asfx_{si}]"
                )
                a_parts.append(f"[asfx_{si}]")
            if len(a_parts) == 1:
                if voice_on:
                    comp_f.append(f"{a_parts[0]}loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
                else:
                    comp_f.append(f"{a_parts[0]}anull[aout]")
            else:
                comp_f.append(
                    f"{''.join(a_parts)}amix=inputs={len(a_parts)}:duration=first:"
                    "normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
                )
            return comp_f

        def _build_chunk_graph(sub_indices: list[int]) -> tuple[list[str], list[str], str]:
            inputs_c: list[str] = []
            filters_c: list[str] = []
            v_labels: list[str] = []
            v_durs: list[float] = []
            tx_seq: list[str] = []
            for local_i, global_i in enumerate(sub_indices):
                img_p, mode_used = prepped[global_i]
                item = sel.items[global_i]
                dur_s = slots[global_i][1]
                extra = 0.0
                if local_i < len(sub_indices) - 1:
                    nxt_item = sel.items[sub_indices[local_i + 1]]
                    nxt_dur = slots[sub_indices[local_i + 1]][1]
                    nxt_tx = _STUDIO3_TX_TO_XFADE.get(nxt_item.transition_in, "cut")
                    if nxt_tx != "cut" and min(dur_s, nxt_dur) >= 0.7:
                        extra = tx_dur
                trim_d = dur_s + extra
                inputs_c.extend(["-loop", "1", "-t", f"{trim_d:.4f}", "-i", str(img_p)])
                vf = _build_picker_vf(
                    item,
                    mode_used=mode_used,
                    target_w=out_w,
                    target_h=out_h,
                    fps=eff_fps,
                    dur=trim_d,
                )
                filters_c.append(f"[{local_i}:v]{vf}[vc_{local_i}]")
                v_labels.append(f"vc_{local_i}")
                v_durs.append(trim_d)
                if local_i < len(sub_indices) - 1:
                    nxt_item = sel.items[sub_indices[local_i + 1]]
                    tx_seq.append(_STUDIO3_TX_TO_XFADE.get(nxt_item.transition_in, "cut"))
            xf_chains, v_joined, _, _ = build_xfade_concat_chains(
                v_labels,
                v_durs,
                tx_seq,
                audio_labels=None,
                transition_duration=tx_dur,
                v_out="vchunk",
            )
            filters_c.extend(xf_chains)
            return inputs_c, filters_c, v_joined

        with low_priority_worker_context(low_priority=True), active_render_job(job_id):
            if len(prepped) <= chunk_size:
                # Single-pass fast GPU/FFmpeg render (no double encode!)
                if is_studio3_cancelled(job_id):
                    raise PickerCancelledError("Render cancelled by user.")
                update_studio3_job_status(
                    job_id,
                    status="rendering",
                    progress=0.32,
                    stage_message=f"Single-pass GPU rendering via {hw_enc}...",
                    settings=cfg,
                )
                inputs_c, filters_c, v_joined = _build_chunk_graph(list(range(len(prepped))))
                next_inp = len(prepped)
                inputs_c.extend(["-i", str(master_wav)])
                voice_idx = next_inp
                next_inp += 1
                music_idx: int | None = None
                if has_music and music_path is not None:
                    inputs_c.extend(["-stream_loop", "-1", "-i", str(music_path)])
                    music_idx = next_inp
                    next_inp += 1
                speed_idx: int | None = None
                if speed_png is not None and speed_png.is_file():
                    inputs_c.extend(["-loop", "1", "-t", f"{total_dur:.3f}", "-i", str(speed_png)])
                    speed_idx = next_inp
                    next_inp += 1
                sfx_inp_list: list[tuple[int, float, float]] = []
                for sp, ct_s, cv_vol in sfx_cues:
                    inputs_c.extend(["-i", str(sp)])
                    sfx_inp_list.append((next_inp, ct_s, cv_vol))
                    next_inp += 1

                filters_c.extend(
                    _build_tail_and_audio_filters(
                        v_joined, voice_idx, music_idx, speed_idx, sfx_inp_list
                    )
                )
                fd, tmp_out = tempfile.mkstemp(
                    prefix=".s3_pick_", suffix=".mp4", dir=str(dirs.output_dir)
                )
                os.close(fd)
                tmp_mp4 = Path(tmp_out)
                try:
                    _run_enc_with_cpu_fallback(
                        [
                            "-hide_banner", "-loglevel", "error", "-y",
                            "-threads", str(ff_threads),
                            *inputs_c,
                            "-filter_complex", ";".join(filters_c),
                            "-map", "[vout]",
                            "-map", "[aout]",
                        ],
                        [
                            "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
                            "-t", f"{total_dur:.3f}",
                            *get_clean_mp4_metadata_args(with_audio=True, bitexact=True),
                            "-movflags", "+faststart",
                            str(tmp_mp4),
                        ],
                    )
                    os.replace(tmp_mp4, target_mp4)
                except Exception:
                    tmp_mp4.unlink(missing_ok=True)
                    raise
            else:
                # Multi-chunk render with chunk progress/ETA + near-lossless intermediate encode
                total_chunks = (len(prepped) + chunk_size - 1) // chunk_size
                chunk_mp4s: list[Path] = []
                for c_idx, c_start in enumerate(range(0, len(prepped), chunk_size)):
                    if is_studio3_cancelled(job_id):
                        raise PickerCancelledError("Render cancelled by user.")
                    sub_indices = list(range(c_start, min(len(prepped), c_start + chunk_size)))
                    inputs_c, filters_c, v_joined = _build_chunk_graph(sub_indices)
                    chunk_out = work_dir / f"pchunk_{len(chunk_mp4s):02d}.mp4"
                    _run_enc_with_cpu_fallback(
                        [
                            "-hide_banner", "-loglevel", "error", "-y",
                            "-threads", str(ff_threads),
                            *inputs_c,
                            "-filter_complex", ";".join(filters_c),
                            "-map", f"[{v_joined}]",
                        ],
                        [
                            "-an",
                            str(chunk_out),
                        ],
                        use_interm=True,
                    )
                    chunk_mp4s.append(chunk_out)
                    done_frac = (c_idx + 1) / float(max(1, total_chunks))
                    elapsed = max(0.5, time.monotonic() - t_render_start)
                    eta_s = max(1, round((elapsed / max(0.05, done_frac)) * (1.0 - done_frac) + 3))
                    update_studio3_job_status(
                        job_id,
                        status="rendering",
                        progress=round(0.18 + 0.54 * done_frac, 3),
                        stage_message=(
                            f"Rendered chunk {c_idx + 1}/{total_chunks} "
                            f"({hw_enc} · ~{eta_s}s left)..."
                        ),
                        settings=cfg,
                    )

                clist = work_dir / "pchunks.txt"
                clist.write_text(
                    "\n".join(f"file '{p.as_posix()}'" for p in chunk_mp4s),
                    encoding="utf-8",
                )
                raw_video = work_dir / "pmerged.mp4"
                run_ffmpeg(
                    [
                        "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "concat", "-safe", "0", "-i", str(clist),
                        "-c", "copy",
                        str(raw_video),
                    ]
                )

                update_studio3_job_status(
                    job_id,
                    status="rendering",
                    progress=0.78,
                    stage_message=f"Compositing captions, audio & {eff_look} grade...",
                    settings=cfg,
                )

                hw_dec_args = get_hw_decoder_args(enabled=getattr(cfg, "ffmpeg_hwaccel", True))
                final_inputs: list[str] = [*hw_dec_args, "-i", str(raw_video), "-i", str(master_wav)]
                next_inp = 2
                music_idx = None
                if has_music and music_path is not None:
                    final_inputs.extend(["-stream_loop", "-1", "-i", str(music_path)])
                    music_idx = next_inp
                    next_inp += 1
                speed_idx = None
                if speed_png is not None and speed_png.is_file():
                    final_inputs.extend(["-loop", "1", "-t", f"{total_dur:.3f}", "-i", str(speed_png)])
                    speed_idx = next_inp
                    next_inp += 1
                sfx_inp_list = []
                for sp, ct_s, cv_vol in sfx_cues:
                    final_inputs.extend(["-i", str(sp)])
                    sfx_inp_list.append((next_inp, ct_s, cv_vol))
                    next_inp += 1

                comp = _build_tail_and_audio_filters(
                    "0:v", 1, music_idx, speed_idx, sfx_inp_list
                )
                fd, tmp_out = tempfile.mkstemp(
                    prefix=".s3_pick_", suffix=".mp4", dir=str(dirs.output_dir)
                )
                os.close(fd)
                tmp_mp4 = Path(tmp_out)
                try:
                    _run_enc_with_cpu_fallback(
                        [
                            "-hide_banner", "-loglevel", "error", "-y",
                            "-threads", str(ff_threads),
                            *final_inputs,
                            "-filter_complex", ";".join(comp),
                            "-map", "[vout]",
                            "-map", "[aout]",
                        ],
                        [
                            "-c:a", "aac", "-ar", "48000", "-b:a", "192k",
                            "-t", f"{total_dur:.3f}",
                            *get_clean_mp4_metadata_args(with_audio=True, bitexact=True),
                            "-movflags", "+faststart",
                            str(tmp_mp4),
                        ],
                    )
                    os.replace(tmp_mp4, target_mp4)
                except Exception:
                    tmp_mp4.unlink(missing_ok=True)
                    raise

        prev_out = (
            Studio3RenderOutputs.model_validate(job.render_outputs)
            if job.render_outputs
            else Studio3RenderOutputs()
        )
        if preview_mode:
            prev_out.preview_mp4 = str(target_mp4)
        else:
            prev_out.final_mp4 = str(target_mp4)
        prev_out.ass_path = str(ass_path) if ass_path else None
        prev_out.srt_path = str(srt_path) if srt_path else None
        prev_out.duration = round(total_dur, 2)
        prev_out.width = out_w
        prev_out.height = out_h
        prev_out.fps = eff_fps
        prev_out.encoder = used_encoder
        prev_out.rendered_at = utcnow_iso()

        refreshed = load_studio3_job(job_id, cfg) or job
        refreshed.has_render = True
        refreshed.render_outputs = prev_out.model_dump(mode="json")
        refreshed.status = "done"
        refreshed.progress = 1.0
        refreshed.stage_message = (
            f"Picker preview ready ({out_w}x{out_h}, {hw_enc})"
            if preview_mode
            else f"Picker reel exported {out_w}x{out_h} MP4 ({prev_out.duration}s)"
        )
        refreshed.error = None
        save_studio3_job(refreshed, cfg)
        if not preview_mode:
            auto_prune_job_temp_and_unused_slices(job_id, settings=cfg)
        return prev_out
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Continuous Lossless Vertical Strip + Exact Seamless Viewport Capture
# ---------------------------------------------------------------------------

_STRIP_TILE_MAX_H = 3600


def _read_raw_panel_bgr(pan: PanelRecord) -> np.ndarray | None:
    pan_p = Path(pan.panel_path) if pan.panel_path else None
    if pan_p is not None and pan_p.is_file():
        return cv2.imread(str(pan_p), cv2.IMREAD_COLOR)
    raw_p = Path(pan.raw_path) if pan.raw_path else None
    if raw_p is not None and raw_p.is_file():
        return cv2.imread(str(raw_p), cv2.IMREAD_COLOR)
    return None


def build_continuous_strip(
    job_id: str,
    *,
    force: bool = False,
    settings: Settings | None = None,
) -> StripManifest:
    """Stitch all original scraped panels seamlessly into lossless vertical tiles without degrading OCR panels."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")

    raw_panels = [
        p for p in job.panels
        if not p.is_strip_capture and not p.ignored and not p.is_blank_or_cut
    ]
    if not raw_panels:
        raise PickerError("No scraped panels available to stitch.")

    tiles_dir = dirs.panels_dir / ".strip_tiles"
    if not force and dirs.strip_json.is_file():
        try:
            strip_mtime = dirs.strip_json.stat().st_mtime
            existing = StripManifest.model_validate_json(
                dirs.strip_json.read_text(encoding="utf-8")
            )
            src_paths = [
                Path(p.panel_path) if (p.panel_path and Path(p.panel_path).is_file()) else Path(p.raw_path or "")
                for p in raw_panels
            ]
            if (
                existing.strip_version >= 3
                and len(existing.raw_slices) == len(raw_panels)
                and all(
                    s.panel_id == p.id
                    for s, p in zip(existing.raw_slices, raw_panels, strict=True)
                )
                and all(sp.is_file() and sp.stat().st_mtime <= strip_mtime for sp in src_paths)
                and existing.tiles
                and all((tiles_dir / t.filename).is_file() for t in existing.tiles)
            ):
                # Sync live OCR text onto slices cleanly
                by_pid = {p.id: p for p in raw_panels}
                for sl in existing.raw_slices:
                    src_p = by_pid.get(sl.panel_id)
                    if src_p:
                        sl.ocr_text = src_p.ocr_text
                        sl.ocr_status = src_p.ocr_status
                return existing
        except Exception:
            pass

    tiles_dir.mkdir(parents=True, exist_ok=True)
    for old in tiles_dir.iterdir():
        if old.is_file():
            old.unlink(missing_ok=True)

    # Full native canonical width = max width of scraped panels (never downscales!)
    canonical_w = max(max(1, int(p.width or 0)) for p in raw_panels)
    if canonical_w <= 1:
        canonical_w = 800

    raw_slices: list[StripRawSlice] = []
    tiles: list[StripTileInfo] = []
    cur_y = 0
    tile_buf: list[np.ndarray] = []
    tile_buf_h = 0
    tile_y_start = 0

    def _flush_tile() -> None:
        nonlocal tile_buf, tile_buf_h, tile_y_start
        if not tile_buf:
            return
        stitched = np.vstack(tile_buf) if len(tile_buf) > 1 else tile_buf[0]
        fname = f"tile_{len(tiles):03d}.jpg"
        cv2.imwrite(str(tiles_dir / fname), stitched, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
        tiles.append(
            StripTileInfo(
                filename=fname,
                y_start=tile_y_start,
                y_end=tile_y_start + stitched.shape[0],
                width=stitched.shape[1],
                height=stitched.shape[0],
            )
        )
        tile_y_start += stitched.shape[0]
        tile_buf = []
        tile_buf_h = 0

    for idx, pan in enumerate(raw_panels):
        im = _read_raw_panel_bgr(pan)
        if im is None or im.size == 0:
            continue
        ih, iw = im.shape[:2]
        if iw != canonical_w:
            new_h = max(1, int(round(ih * (canonical_w / float(max(1, iw))))))
            interp = cv2.INTER_LANCZOS4 if canonical_w > iw else cv2.INTER_AREA
            im = cv2.resize(im, (canonical_w, new_h), interpolation=interp)
            ih = new_h

        raw_slices.append(
            StripRawSlice(
                panel_id=pan.id,
                order=idx,
                y_start=cur_y,
                y_end=cur_y + ih,
                width=canonical_w,
                height=ih,
                ocr_text=pan.ocr_text,
                ocr_status=pan.ocr_status,
            )
        )
        cur_y += ih
        tile_buf.append(im)
        tile_buf_h += ih
        if tile_buf_h >= _STRIP_TILE_MAX_H:
            _flush_tile()

    _flush_tile()

    manifest = StripManifest(
        job_id=job_id,
        strip_version=3,
        canonical_width=canonical_w,
        total_height=cur_y,
        raw_slices=raw_slices,
        tiles=tiles,
    )
    dirs.strip_json.write_text(
        json.dumps(manifest.model_dump(mode="json"), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


def load_or_build_continuous_strip(
    job_id: str,
    *,
    settings: Settings | None = None,
) -> StripManifest:
    """Return up-to-date continuous strip manifest (building lossless tiles if missing)."""
    return build_continuous_strip(job_id, force=False, settings=settings)


def capture_strip_viewport(
    job_id: str,
    *,
    y_start: int,
    y_end: int,
    settings: Settings | None = None,
) -> tuple[PanelRecord, PanelSelectionDocument, list[tuple[float, float]], float]:
    """Losslessly slice exact `[y_start, y_end]` from overlapping raw panels and append to selection."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")

    manifest = load_or_build_continuous_strip(job_id, settings=cfg)
    if manifest.total_height <= 0 or not manifest.raw_slices:
        raise PickerError("Continuous strip is empty.")

    y0 = max(0, min(manifest.total_height - 40, int(y_start)))
    y1 = max(y0 + 40, min(manifest.total_height, int(y_end)))

    by_pid = {p.id: p for p in job.panels}
    chunks: list[np.ndarray] = []
    source_ids: list[str] = []
    ocr_parts: list[str] = []
    used_subregion_bbox = False

    for sl in manifest.raw_slices:
        if sl.y_end <= y0 or sl.y_start >= y1:
            continue
        pan = by_pid.get(sl.panel_id)
        if pan is None:
            continue
        im = _read_raw_panel_bgr(pan)
        if im is None or im.size == 0:
            continue
        ih, iw = im.shape[:2]
        scale_y = 1.0
        if iw != manifest.canonical_width:
            scale_y = manifest.canonical_width / float(max(1, iw))
            new_h = max(1, round(ih * scale_y))
            interp = cv2.INTER_LANCZOS4 if manifest.canonical_width > iw else cv2.INTER_AREA
            im = cv2.resize(im, (manifest.canonical_width, new_h), interpolation=interp)
        loc0 = max(0, y0 - sl.y_start)
        loc1 = min(im.shape[0], y1 - sl.y_start)
        if loc1 > loc0:
            chunks.append(im[loc0:loc1, :])
            source_ids.append(pan.id)
            blocks_with_box = [b for b in pan.ocr_blocks if len(b.bbox) >= 4 and b.bbox[3] > 0]
            if blocks_with_box:
                used_subregion_bbox = True
                for blk in blocks_with_box:
                    by0 = blk.bbox[1] * scale_y
                    by1 = (blk.bbox[1] + blk.bbox[3]) * scale_y
                    if by1 > loc0 + 6 and by0 < loc1 - 6:
                        txt_clean, _ = clean_ocr_text_lines([blk.text], keep_sfx=False)
                        if txt_clean:
                            ocr_parts.append(txt_clean)
            elif (pan.ocr_text or "").strip():
                ocr_parts.append(pan.ocr_text.strip())

    if not chunks:
        raise PickerError("Requested strip range did not match any panel pixels.")

    cropped = np.vstack(chunks) if len(chunks) > 1 else chunks[0]
    cap_id = f"cap_{uuid.uuid4().hex[:6]}"
    cap_fname = f"{cap_id}.png"
    cap_path = dirs.panels_dir / cap_fname
    cv2.imwrite(str(cap_path), cropped)

    metrics = _compute_panel_metrics(cropped)
    merged_ocr = " ".join(dict.fromkeys(ocr_parts)).strip()
    # Run exact sub-region OCR when overlapping raw blocks had no bbox coords
    if not used_subregion_bbox and not merged_ocr:
        try:
            raw_ocr, _, _ = run_rapidocr_on_image(cropped, slot=0)
            lines = [ln.strip() for ln in (raw_ocr or "").split("|") if ln.strip()]
            merged_ocr, _ = clean_ocr_text_lines(lines, keep_sfx=False)
        except Exception:
            pass
    ch, cw = cropped.shape[:2]

    rec = PanelRecord(
        id=cap_id,
        order=len(job.panels),
        filename=cap_fname,
        raw_path=str(cap_path),
        panel_path=str(cap_path),
        width=int(cw),
        height=int(ch),
        file_size_bytes=cap_path.stat().st_size if cap_path.is_file() else 0,
        sha256=hash_bytes(cap_path.read_bytes()),
        kept=True,
        is_hero=False,
        is_tall=(ch > cw * 1.95),
        focal_x=float(metrics["focal_x"]),
        focal_y=float(metrics["focal_y"]),
        face_boxes=list(metrics["face_boxes"]),
        ocr_text=merged_ocr,
        ocr_status="done",
        visual_score=round(min(10.0, max(0.0, float(metrics["visual_score"]))), 3),
        panel_category=(
            "face_closeup"
            if metrics.get("has_faces")
            else ("high_graphic" if float(metrics.get("visual_score", 0.0)) >= 6.8 else "dialogue")
        ),
        has_clear_faces=bool(metrics.get("has_faces")),
        is_blank_or_cut=False,
        is_strip_capture=True,
        strip_y_start=y0,
        strip_y_end=y1,
        source_panel_ids=source_ids,
    )
    job.panels.append(rec)
    save_studio3_job(job, cfg)

    sel = get_or_init_selection(job_id, cfg)
    crop_ratio = float(ch) / float(max(1, cw))
    if rec.is_tall:
        fit_mode: PickerFitMode = "pan_down"
    elif crop_ratio < 1.45:
        fit_mode = "fit_width"
    else:
        fit_mode = "cover"
    sel.items.append(
        PanelSelectionItem(
            panel_id=cap_id,
            order=len(sel.items),
            fit_mode=fit_mode,
            effect="none",
            transition_in="cut" if len(sel.items) == 0 else "fade",
            min_duration_s=1.6,
            is_silent=False,
            narration_text="",
            audio_path=None,
            audio_duration_s=0.0,
            word_timings=[],
        )
    )
    saved_sel = save_selection(job_id, sel, cfg)
    slots, total_s = compute_selection_timeline_math(saved_sel.items)
    return rec, saved_sel, slots, total_s


def capture_free_slices(
    job_id: str,
    slices: list[FreeSliceSpec],
    *,
    settings: Settings | None = None,
) -> tuple[PanelRecord, PanelSelectionDocument, list[tuple[float, float]], float]:
    """Fast on-demand stitch: reads & merges ONLY the 1–N visible panel slices (zero full-chapter stitching)."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    if not slices:
        raise PickerError("No panel slices provided to capture.")

    by_pid = {p.id: p for p in job.panels}
    loaded_slices: list[tuple[PanelRecord, np.ndarray, float, float]] = []
    max_w = 0

    for spec in slices:
        pan = by_pid.get(spec.panel_id)
        if pan is None:
            continue
        im = _read_raw_panel_bgr(pan)
        if im is None or im.size == 0:
            continue
        ih, iw = im.shape[:2]
        y0r = max(0.0, min(0.99, float(spec.y0_ratio)))
        y1r = max(y0r + 0.01, min(1.0, float(spec.y1_ratio)))
        px0 = max(0, min(ih - 1, int(round(ih * y0r))))
        px1 = max(px0 + 1, min(ih, int(round(ih * y1r))))
        crop = im[px0:px1, :]
        if crop.shape[0] < 8 or crop.shape[1] < 8:
            continue
        max_w = max(max_w, crop.shape[1])
        loaded_slices.append((pan, crop, float(px0), float(px1)))

    if not loaded_slices or max_w <= 0:
        raise PickerError("Requested free-crop slices did not match any readable panel pixels.")

    chunks: list[np.ndarray] = []
    source_ids: list[str] = []
    ocr_parts: list[str] = []
    used_subregion_bbox = False

    for pan, crop, px0, px1 in loaded_slices:
        ch_s, cw_s = crop.shape[:2]
        scale_y = 1.0
        if cw_s != max_w:
            scale_y = max_w / float(max(1, cw_s))
            new_h = max(1, int(round(ch_s * scale_y)))
            interp = cv2.INTER_LANCZOS4 if max_w > cw_s else cv2.INTER_AREA
            crop = cv2.resize(crop, (max_w, new_h), interpolation=interp)
        chunks.append(crop)
        source_ids.append(pan.id)

        blocks_with_box = [b for b in pan.ocr_blocks if len(b.bbox) >= 4 and b.bbox[3] > 0]
        if blocks_with_box:
            used_subregion_bbox = True
            for blk in blocks_with_box:
                by0 = float(blk.bbox[1])
                by1 = float(blk.bbox[1] + blk.bbox[3])
                if by1 > px0 + 6 and by0 < px1 - 6:
                    txt_clean, _ = clean_ocr_text_lines([blk.text], keep_sfx=False)
                    if txt_clean:
                        ocr_parts.append(txt_clean)
        elif (pan.ocr_text or "").strip():
            ocr_parts.append(pan.ocr_text.strip())

    cropped = np.vstack(chunks) if len(chunks) > 1 else chunks[0]
    cap_id = f"cap_{uuid.uuid4().hex[:6]}"
    cap_fname = f"{cap_id}.jpg"
    cap_path = dirs.panels_dir / cap_fname
    cv2.imwrite(str(cap_path), cropped, [int(cv2.IMWRITE_JPEG_QUALITY), 94])

    metrics = _compute_panel_metrics(cropped)
    merged_ocr = " ".join(dict.fromkeys(ocr_parts)).strip()
    if not used_subregion_bbox and not merged_ocr:
        try:
            raw_ocr, _, _ = run_rapidocr_on_image(cropped, slot=0)
            lines = [ln.strip() for ln in (raw_ocr or "").split("|") if ln.strip()]
            merged_ocr, _ = clean_ocr_text_lines(lines, keep_sfx=False)
        except Exception:
            pass
    ch, cw = cropped.shape[:2]

    rec = PanelRecord(
        id=cap_id,
        order=len(job.panels),
        filename=cap_fname,
        raw_path=str(cap_path),
        panel_path=str(cap_path),
        width=int(cw),
        height=int(ch),
        file_size_bytes=cap_path.stat().st_size if cap_path.is_file() else 0,
        sha256=hash_bytes(cap_path.read_bytes()),
        kept=True,
        is_hero=False,
        is_tall=(ch > cw * 1.95),
        focal_x=float(metrics["focal_x"]),
        focal_y=float(metrics["focal_y"]),
        face_boxes=list(metrics["face_boxes"]),
        ocr_text=merged_ocr,
        ocr_status="done",
        visual_score=round(min(10.0, max(0.0, float(metrics["visual_score"]))), 3),
        panel_category=(
            "face_closeup"
            if metrics.get("has_faces")
            else ("high_graphic" if float(metrics.get("visual_score", 0.0)) >= 6.8 else "dialogue")
        ),
        has_clear_faces=bool(metrics.get("has_faces")),
        is_blank_or_cut=False,
        is_strip_capture=True,
        source_panel_ids=source_ids,
    )
    job.panels.append(rec)
    save_studio3_job(job, cfg)

    sel = get_or_init_selection(job_id, cfg)
    crop_ratio = float(ch) / float(max(1, cw))
    if rec.is_tall:
        fit_mode: PickerFitMode = "pan_down"
    elif crop_ratio < 1.45:
        fit_mode = "fit_width"
    else:
        fit_mode = "cover"
    sel.items.append(
        PanelSelectionItem(
            panel_id=cap_id,
            order=len(sel.items),
            fit_mode=fit_mode,
            effect="none",
            transition_in="cut" if len(sel.items) == 0 else "fade",
            min_duration_s=1.6,
            is_silent=False,
            narration_text="",
            audio_path=None,
            audio_duration_s=0.0,
            word_timings=[],
        )
    )
    saved_sel = save_selection(job_id, sel, cfg)
    slots, total_s = compute_selection_timeline_math(saved_sel.items)
    return rec, saved_sel, slots, total_s


def snap_strip_window(
    job_id: str,
    *,
    y_start: int,
    y_end: int,
    search_radius: int = 140,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Detect uniform white/black horizontal gutter bands near y_start & y_end to snap clean boundaries."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg)
    manifest = load_or_build_continuous_strip(job_id, settings=cfg)
    tiles_dir = dirs.panels_dir / ".strip_tiles"
    if manifest.total_height <= 100 or not manifest.tiles:
        return {"y_start": y_start, "y_end": y_end, "snapped_top": False, "snapped_bottom": False}

    def _find_gutter_y(target_y: int) -> int | None:
        lo = max(0, target_y - search_radius)
        hi = min(manifest.total_height - 1, target_y + search_radius)
        best_y: int | None = None
        best_dist = 10**9
        for t in manifest.tiles:
            if t.y_end <= lo or t.y_start >= hi:
                continue
            tp = tiles_dir / t.filename
            if not tp.is_file():
                continue
            img = cv2.imread(str(tp), cv2.IMREAD_GRAYSCALE)
            if img is None:
                continue
            l0 = max(0, lo - t.y_start)
            l1 = min(img.shape[0], hi - t.y_start)
            if l1 - l0 < 6:
                continue
            band = img[l0:l1, :]
            row_std = np.std(band, axis=1)
            row_mean = np.mean(band, axis=1)
            is_gutter = (row_std < 9.5) & ((row_mean >= 232.0) | (row_mean <= 28.0))
            run = 0
            for offset in range(len(is_gutter)):
                if is_gutter[offset]:
                    run += 1
                    if run >= 4:
                        center_y = t.y_start + l0 + offset - 2
                        d = abs(center_y - target_y)
                        if d < best_dist:
                            best_dist = d
                            best_y = center_y
                else:
                    run = 0
        return best_y

    new_y0 = _find_gutter_y(int(y_start))
    new_y1 = _find_gutter_y(int(y_end))
    out_y0 = new_y0 if new_y0 is not None else int(y_start)
    out_y1 = new_y1 if new_y1 is not None else int(y_end)
    if out_y1 - out_y0 < 160:
        return {
            "y_start": int(y_start),
            "y_end": int(y_end),
            "snapped_top": False,
            "snapped_bottom": False,
        }
    return {
        "y_start": out_y0,
        "y_end": out_y1,
        "snapped_top": new_y0 is not None,
        "snapped_bottom": new_y1 is not None,
    }


# ---------------------------------------------------------------------------
# Intelligent AI Auto-Pick Best 9:16 Views from Continuous Strip (Zero-Repeat)
# ---------------------------------------------------------------------------

_AUTO_FX_POOL: list[PickerEffectMode] = ["zoom_in", "zoom_out", "pop", "fade", "shake"]
_AUTO_TX_POOL: list[str] = [
    "fade",
    "flash",
    "whip_pan",
    "zoom_through",
    "slideleft",
    "slideright",
    "wipeleft",
    "dissolve",
    "circleopen",
    "rgb_split",
    "ink_wipe",
]


def _compute_dhash64(bgr: np.ndarray) -> int:
    """64-bit perceptual difference hash for strict zero-repeat panel deduplication."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(bool(val))
    return bits


def _hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _read_strip_band_bgr(
    manifest: StripManifest,
    tiles_dir: Path,
    y0: int,
    y1: int,
) -> np.ndarray | None:
    """Read vertical span [y0, y1) quickly from cached JPEG strip tiles."""
    chunks: list[np.ndarray] = []
    for t in manifest.tiles:
        if t.y_end <= y0 or t.y_start >= y1:
            continue
        tp = tiles_dir / t.filename
        if not tp.is_file():
            continue
        tile_im = cv2.imread(str(tp), cv2.IMREAD_COLOR)
        if tile_im is None or tile_im.size == 0:
            continue
        l0 = max(0, y0 - t.y_start)
        l1 = min(tile_im.shape[0], y1 - t.y_start)
        if l1 > l0:
            chunks.append(tile_im[l0:l1, :])
    if not chunks:
        return None
    return np.vstack(chunks) if len(chunks) > 1 else chunks[0]


def _score_strip_window_art_and_faces(
    bgr: np.ndarray,
    *,
    focus: str = "balanced",
) -> tuple[float, str, dict[str, Any]]:
    """Score a candidate 9:16 strip crop for faces, artwork detail, color & anti-text-wall."""
    h, w = bgr.shape[:2]
    if h < 80 or w < 80:
        return -10.0, "Too Small", {"has_faces": False}

    # Analyze a crisp downscaled copy for fast scoring on CPU/T4
    aw = 320
    ah = max(80, round(h * (aw / float(w))))
    sample = cv2.resize(bgr, (aw, ah), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(sample, cv2.COLOR_BGR2HSV)

    # Reject mostly blank white/black gutters or pure empty space
    white_frac = float(np.mean(gray >= 240))
    black_frac = float(np.mean(gray <= 18))
    empty_frac = max(white_frac, black_frac)
    luma_std = float(np.std(gray))
    if empty_frac > 0.88 or luma_std < 14.0:
        return -5.0, "Blank/Gutter", {"has_faces": False, "empty_frac": empty_frac}

    # Detail, edge energy & visual artwork richness
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    edges = cv2.Canny(gray, 70, 165)
    edge_density = float(np.mean(edges > 0))
    sat_mean = float(np.mean(hsv[:, :, 1])) / 255.0
    sat_high = float(np.mean(hsv[:, :, 1] >= 110))
    val_std = float(np.std(hsv[:, :, 2])) / 128.0

    # Pure speech-bubble / white text-wall penalty (lots of white + low saturation + tiny edges)
    text_wall_penalty = 0.0
    if white_frac > 0.58 and sat_mean < 0.14:
        text_wall_penalty = 2.6 + (white_frac - 0.58) * 5.0

    # Face / Character presence & composition bonus
    metrics = _compute_panel_metrics(sample)
    face_boxes = list(metrics.get("face_boxes") or [])
    face_count = len(face_boxes)
    face_area_frac = 0.0
    portrait_bonus = 0.0
    for box in face_boxes:
        if len(box) >= 4:
            _fx, fy, fw, fh = box[0], box[1], box[2], box[3]
            face_area_frac += (fw * fh) / float(max(1, aw * ah))
            center_y = (fy + fh * 0.5) / float(max(1, ah))
            if 0.14 <= center_y <= 0.62:
                portrait_bonus += 1.0
    face_area_frac = min(0.45, face_area_frac)

    art_detail = min(3.8, (lap_var / 480.0)) + min(2.4, edge_density * 14.5)
    color_rich = min(2.8, sat_mean * 5.2 + sat_high * 2.4) + min(1.5, val_std * 1.4)
    face_score = min(4.2, face_count * 1.35 + face_area_frac * 9.0 + min(1.4, portrait_bonus * 0.8))
    content_fill_bonus = max(0.0, (1.0 - empty_frac) * 1.4)

    # Weight by user-selected creative priority
    if focus == "characters":
        total = face_score * 2.2 + art_detail * 0.85 + color_rich * 0.8 + content_fill_bonus - text_wall_penalty
    elif focus == "action":
        total = art_detail * 1.7 + color_rich * 1.25 + face_score * 0.85 + content_fill_bonus - text_wall_penalty
    elif focus == "artwork":
        total = color_rich * 1.85 + art_detail * 1.45 + face_score * 0.9 + content_fill_bonus - text_wall_penalty
    else:  # balanced
        total = face_score * 1.35 + art_detail * 1.2 + color_rich * 1.15 + content_fill_bonus - text_wall_penalty

    # Readable reason badge for user review
    if face_count >= 1 and color_rich >= 2.0 and art_detail >= 2.2:
        reason = "Character + High Art"
    elif face_count >= 2:
        reason = "Multi-Character Frame"
    elif face_count >= 1:
        reason = "Character Portrait"
    elif art_detail >= 3.2 and sat_high >= 0.22:
        reason = "Action / VFX Spread"
    elif color_rich >= 2.3:
        reason = "Vibrant Artwork"
    elif art_detail >= 2.5:
        reason = "Detailed Art"
    else:
        reason = "Story Beat"

    return round(float(total), 3), reason, {
        "has_faces": face_count > 0,
        "face_count": face_count,
        "edge_density": round(edge_density, 3),
        "sat_mean": round(sat_mean, 3),
        "empty_frac": round(empty_frac, 3),
    }


def _vision_rerank_strip_candidates(
    candidates: list[dict[str, Any]],
    *,
    target_count: int,
    focus: str,
    custom_prompt: str = "",
    settings: Settings,
) -> list[int] | None:
    """Optional free OpenRouter Vision AI re-rank of top CV candidates (safe fallback to None)."""
    import base64
    import urllib.request

    api_key = (
        os.environ.get("OPENROUTER_API_KEY", "").strip()
        or (getattr(settings, "openrouter_api_key", "") or "").strip()
    )
    if not api_key or len(candidates) < 2:
        return None

    shortlist = candidates[: min(12, len(candidates))]
    extra_hint = f" Extra user preference: {custom_prompt.strip()[:160]}." if custom_prompt.strip() else ""
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                f"You are a viral Manhwa Shorts editor. Pick the {min(target_count, len(shortlist))} "
                f"BEST, most visually striking, NON-REPEATING 9:16 panels for focus='{focus}' "
                "(prioritize gorgeous character art, dramatic faces, action VFX, and artwork; "
                f"avoid blank space, credits, or duplicate scenes).{extra_hint} "
                "Return ONLY a JSON object like {\"picked_indices\": [0, 2, 4]}."
            ),
        }
    ]
    for idx, cand in enumerate(shortlist):
        thumb = cand.get("thumb_bgr")
        if thumb is None:
            continue
        ok, buf = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        if not ok:
            continue
        b64 = base64.b64encode(buf.tobytes()).decode("ascii")
        content.append({"type": "text", "text": f"Candidate index {idx}:"})
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    vl_models = [
        os.environ.get("OPENROUTER_VISION_MODEL", "").strip() or "nvidia/nemotron-3.5-super-vl:free",
        "nvidia/nemotron-nano-12b-v2-vl:free",
    ]
    for model_name in vl_models:
        try:
            body = json.dumps(
                {
                    "model": model_name,
                    "messages": [{"role": "user", "content": content}],
                    "temperature": 0.1,
                    "max_tokens": 200,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=28) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
            )
            match = re.search(r"\{[\s\S]*\}", text)
            if not match:
                continue
            parsed = json.loads(match.group(0))
            picked = parsed.get("picked_indices")
            if isinstance(picked, list):
                valid = [
                    int(i)
                    for i in picked
                    if isinstance(i, (int, float)) and 0 <= int(i) < len(shortlist)
                ]
                if valid:
                    return list(dict.fromkeys(valid))
        except Exception as exc:
            _logger.debug("Vision AI rerank skipped (%s): %s", model_name, exc)
            continue
    return None


def auto_pick_best_strip_panels(
    job_id: str,
    *,
    target_count: int = 8,
    replace_existing: bool = True,
    avoid_repeats: bool = True,
    use_vision_rerank: bool = False,
    auto_randomize_fx: bool = False,
    auto_generate_cover: bool = True,
    custom_prompt: str = "",
    focus: str = "balanced",
    settings: Settings | None = None,
) -> tuple[list[PanelRecord], PanelSelectionDocument, list[tuple[float, float]], float, dict[str, Any]]:
    """Scan the stitched continuous strip, score art/faces/detail, enforce zero-repeat & pick best 9:16 views."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")

    manifest = load_or_build_continuous_strip(job_id, settings=cfg)
    if manifest.total_height <= 120 or not manifest.raw_slices:
        raise PickerError("Continuous strip is empty — fetch or upload chapter panels first.")

    tiles_dir = dirs.panels_dir / ".strip_tiles"
    by_pid = {p.id: p for p in job.panels}

    # Exact 9:16 window height on the continuous strip
    win_h = max(180, min(manifest.total_height, round(manifest.canonical_width * (16.0 / 9.0))))
    # Build evenly spaced sliding windows across entire strip (capped cleanly for fast latency)
    base_stride = max(140, round(win_h * 0.45))
    max_windows = 84
    if manifest.total_height > win_h:
        needed_stride = round((manifest.total_height - win_h) / float(max(1, max_windows - 1)))
        stride = max(base_stride, needed_stride)
        starts = list(range(0, manifest.total_height - win_h + 1, stride))
        if starts[-1] < manifest.total_height - win_h - 40:
            starts.append(manifest.total_height - win_h)
    else:
        starts = [0]

    # Identify skipped vertical bands (ignored, promo/credit, blank, duplicate)
    excluded_spans: list[tuple[int, int]] = []
    for sl in manifest.raw_slices:
        pan = by_pid.get(sl.panel_id)
        if pan is None:
            continue
        if pan.ignored or pan.is_blank_or_cut or pan.is_promo_or_credit or pan.is_duplicate:
            excluded_spans.append((sl.y_start, sl.y_end))

    def _overlaps_excluded_heavily(y0: int, y1: int) -> bool:
        win_len = max(1, y1 - y0)
        bad = 0
        for e0, e1 in excluded_spans:
            ov = min(y1, e1) - max(y0, e0)
            if ov > 0:
                bad += ov
        return (bad / float(win_len)) >= 0.45

    candidates: list[dict[str, Any]] = []
    with low_priority_worker_context(low_priority=True):
        for y0_raw in starts:
            y0 = int(y0_raw)
            y1 = min(manifest.total_height, y0 + win_h)
            if y1 - y0 < max(120, round(win_h * 0.55)):
                continue
            if _overlaps_excluded_heavily(y0, y1):
                continue

            # Gentle gutter snap on top edge so crops sit cleanly between scenes
            try:
                snapped = snap_strip_window(
                    job_id,
                    y_start=y0,
                    y_end=y1,
                    search_radius=110,
                    settings=cfg,
                )
                if snapped.get("snapped_top"):
                    cand_y0 = max(0, min(manifest.total_height - win_h, int(snapped["y_start"])))
                    y0 = cand_y0
                    y1 = min(manifest.total_height, y0 + win_h)
            except Exception:
                pass

            band = _read_strip_band_bgr(manifest, tiles_dir, y0, y1)
            if band is None or band.size == 0:
                continue

            score, reason, meta = _score_strip_window_art_and_faces(band, focus=focus)
            if score <= 0.0:
                continue

            # Gentle keyword boost when user enters a custom AI focus prompt (e.g. "fight scenes", "skip flashback")
            clean_prompt = (custom_prompt or "").strip().lower()
            if clean_prompt:
                window_ocr_parts = []
                for sl_o in manifest.raw_slices:
                    if sl_o.y_end <= y0 or sl_o.y_start >= y1:
                        continue
                    if (sl_o.ocr_text or "").strip():
                        window_ocr_parts.append(sl_o.ocr_text.lower())
                win_txt = " ".join(window_ocr_parts)
                for kw in [w for w in re.split(r"[^a-z0-9]+", clean_prompt) if len(w) >= 3]:
                    if kw in win_txt:
                        score = round(score + 1.1, 3)
                        if "Prompt Match" not in reason:
                            reason = f"Prompt Match · {reason}"
                if "skip" in clean_prompt or "no " in clean_prompt:
                    if "flashback" in clean_prompt and "flashback" in win_txt:
                        score -= 3.0
                    if "text" in clean_prompt and meta.get("empty_frac", 0) > 0.55:
                        score -= 2.5

            dhash = _compute_dhash64(band)
            thumb = (
                cv2.resize(band, (240, max(120, round(band.shape[0] * (240.0 / band.shape[1])))), interpolation=cv2.INTER_AREA)
                if use_vision_rerank
                else None
            )
            candidates.append(
                {
                    "y_start": y0,
                    "y_end": y1,
                    "score": score,
                    "reason": reason,
                    "meta": meta,
                    "dhash": dhash,
                    "thumb_bgr": thumb,
                }
            )

    if not candidates:
        raise PickerError("No suitable artwork or character panels found on the continuous strip.")

    candidates.sort(key=lambda c: c["score"], reverse=True)

    # Optional free OpenRouter Vision AI boost over top candidates
    vision_used = False
    if use_vision_rerank:
        picked_rel = _vision_rerank_strip_candidates(
            candidates,
            target_count=target_count,
            focus=focus,
            custom_prompt=custom_prompt,
            settings=cfg,
        )
        if picked_rel:
            vision_used = True
            boost_set = set(picked_rel)
            for idx, c in enumerate(candidates[:12]):
                if idx in boost_set:
                    c["score"] = round(float(c["score"]) + 5.0, 3)
                    c["reason"] = f"AI VL Pick · {c['reason']}"
            candidates.sort(key=lambda c: c["score"], reverse=True)

    # Seed deduplication from already-selected items when appending
    sel = get_or_init_selection(job_id, cfg)
    used_spans: list[tuple[int, int]] = []
    used_hashes: list[int] = []
    if not replace_existing and avoid_repeats:
        for it in sel.items:
            existing_pan = by_pid.get(it.panel_id)
            if existing_pan is None:
                continue
            if existing_pan.strip_y_start is not None and existing_pan.strip_y_end is not None:
                used_spans.append((existing_pan.strip_y_start, existing_pan.strip_y_end))
            im_ex = _read_raw_panel_bgr(existing_pan)
            if im_ex is not None and im_ex.size > 0:
                used_hashes.append(_compute_dhash64(im_ex))

    def _is_unique(cand: dict[str, Any]) -> bool:
        y0, y1 = int(cand["y_start"]), int(cand["y_end"])
        span_len = max(1, y1 - y0)
        for u0, u1 in used_spans:
            ov = min(y1, u1) - max(y0, u0)
            if ov > 0 and (ov / float(span_len)) > 0.12:
                return False
        if avoid_repeats:
            h_val = int(cand["dhash"])
            for uh in used_hashes:
                if _hamming_distance(h_val, uh) < 12:
                    return False
        return True

    # Act-balanced selection: divide chapter into evenly spaced acts so the reel spans the whole story
    winners: list[dict[str, Any]] = []
    want = max(1, min(target_count, len(candidates)))
    num_acts = min(want, max(1, manifest.total_height // max(1, win_h)))
    act_h = manifest.total_height / float(max(1, num_acts))
    for act_i in range(num_acts):
        if len(winners) >= want:
            break
        a0 = act_i * act_h
        a1 = (act_i + 1) * act_h
        act_cands = [
            c
            for c in candidates
            if a0 <= ((c["y_start"] + c["y_end"]) * 0.5) < a1 and _is_unique(c)
        ]
        if act_cands:
            best = act_cands[0]
            winners.append(best)
            used_spans.append((int(best["y_start"]), int(best["y_end"])))
            used_hashes.append(int(best["dhash"]))

    # Fill any remaining slots with globally highest-scoring unique candidates
    for c in candidates:
        if len(winners) >= want:
            break
        if _is_unique(c):
            winners.append(c)
            used_spans.append((int(c["y_start"]), int(c["y_end"])))
            used_hashes.append(int(c["dhash"]))

    if not winners:
        raise PickerError("Could not find unique non-repeating panels matching your criteria.")

    # Chronological story flow (top -> bottom of chapter)
    winners.sort(key=lambda c: int(c["y_start"]))

    # Losslessly crop each winning window directly from original raw panels + map exact OCR text
    captured_records: list[PanelRecord] = []
    captured_raw_scores: list[float] = []
    new_items: list[PanelSelectionItem] = []
    import random as _rnd

    prev_fx: str | None = None
    prev_tx: str | None = None
    reasons_summary: list[dict[str, Any]] = []

    for idx, win in enumerate(winners):
        y0 = int(win["y_start"])
        y1 = int(win["y_end"])
        chunks: list[np.ndarray] = []
        source_ids: list[str] = []
        ocr_parts: list[str] = []
        used_subregion_bbox = False

        for sl in manifest.raw_slices:
            if sl.y_end <= y0 or sl.y_start >= y1:
                continue
            pan = by_pid.get(sl.panel_id)
            if pan is None:
                continue
            im = _read_raw_panel_bgr(pan)
            if im is None or im.size == 0:
                continue
            ih, iw = im.shape[:2]
            scale_y = 1.0
            if iw != manifest.canonical_width:
                scale_y = manifest.canonical_width / float(max(1, iw))
                new_h = max(1, round(ih * scale_y))
                interp = cv2.INTER_LANCZOS4 if manifest.canonical_width > iw else cv2.INTER_AREA
                im = cv2.resize(im, (manifest.canonical_width, new_h), interpolation=interp)
            loc0 = max(0, y0 - sl.y_start)
            loc1 = min(im.shape[0], y1 - sl.y_start)
            if loc1 > loc0:
                chunks.append(im[loc0:loc1, :])
                source_ids.append(pan.id)
                blocks_with_box = [b for b in pan.ocr_blocks if len(b.bbox) >= 4 and b.bbox[3] > 0]
                if blocks_with_box:
                    used_subregion_bbox = True
                    for blk in blocks_with_box:
                        by0 = blk.bbox[1] * scale_y
                        by1 = (blk.bbox[1] + blk.bbox[3]) * scale_y
                        if by1 > loc0 + 6 and by0 < loc1 - 6:
                            txt_clean, _ = clean_ocr_text_lines([blk.text], keep_sfx=False)
                            if txt_clean:
                                ocr_parts.append(txt_clean)
                elif (pan.ocr_text or "").strip():
                    ocr_parts.append(pan.ocr_text.strip())

        if not chunks:
            continue

        cropped = np.vstack(chunks) if len(chunks) > 1 else chunks[0]
        cap_id = f"auto_{uuid.uuid4().hex[:6]}"
        cap_fname = f"{cap_id}.png"
        cap_path = dirs.panels_dir / cap_fname
        cv2.imwrite(str(cap_path), cropped)

        metrics = _compute_panel_metrics(cropped)
        merged_ocr = " ".join(dict.fromkeys(ocr_parts)).strip()
        if not used_subregion_bbox and not merged_ocr:
            try:
                raw_ocr, _, _ = run_rapidocr_on_image(cropped, slot=0)
                lines = [ln.strip() for ln in (raw_ocr or "").split("|") if ln.strip()]
                merged_ocr, _ = clean_ocr_text_lines(lines, keep_sfx=False)
            except Exception:
                pass
        ch, cw = cropped.shape[:2]

        rec = PanelRecord(
            id=cap_id,
            order=len(job.panels),
            filename=cap_fname,
            raw_path=str(cap_path),
            panel_path=str(cap_path),
            width=int(cw),
            height=int(ch),
            file_size_bytes=cap_path.stat().st_size if cap_path.is_file() else 0,
            sha256=hash_bytes(cap_path.read_bytes()),
            kept=True,
            is_hero=bool(metrics.get("has_faces")),
            is_tall=(ch > cw * 1.95),
            focal_x=float(metrics["focal_x"]),
            focal_y=float(metrics["focal_y"]),
            face_boxes=list(metrics["face_boxes"]),
            ocr_text=merged_ocr,
            ocr_status="done",
            visual_score=round(min(10.0, max(0.0, float(win["score"]))), 3),
            panel_category=(
                "face_closeup"
                if metrics.get("has_faces")
                else ("high_graphic" if float(metrics.get("visual_score", 0.0)) >= 6.8 else "dialogue")
            ),
            has_clear_faces=bool(metrics.get("has_faces")),
            is_blank_or_cut=False,
            is_strip_capture=True,
            strip_y_start=y0,
            strip_y_end=y1,
            source_panel_ids=source_ids,
        )
        job.panels.append(rec)
        captured_records.append(rec)
        captured_raw_scores.append(float(win["score"]))

        crop_ratio = float(ch) / float(max(1, cw))
        fit_mode: PickerFitMode = "pan_down" if rec.is_tall else ("fit_width" if crop_ratio < 1.45 else "cover")

        if auto_randomize_fx:
            fx_pool = [f for f in _AUTO_FX_POOL if f != prev_fx] or _AUTO_FX_POOL
            tx_pool = [t for t in _AUTO_TX_POOL if t != prev_tx] or _AUTO_TX_POOL
            chosen_fx = _rnd.choice(fx_pool)
            chosen_tx = _rnd.choice(tx_pool)
            prev_fx = chosen_fx
            prev_tx = chosen_tx
        else:
            chosen_fx = "none"
            chosen_tx = "cut" if (replace_existing and idx == 0) else "fade"

        new_items.append(
            PanelSelectionItem(
                panel_id=cap_id,
                order=idx,
                fit_mode=fit_mode,
                effect=chosen_fx,
                transition_in=chosen_tx,  # type: ignore[arg-type]
                min_duration_s=1.8,
                is_silent=False,
                narration_text="",
                audio_path=None,
                audio_duration_s=0.0,
                word_timings=[],
            )
        )
        reasons_summary.append(
            {
                "panel_id": cap_id,
                "y_start": y0,
                "y_end": y1,
                "score": float(win["score"]),
                "reason": str(win["reason"]),
                "runner_ups": [
                    {
                        "y_start": int(ru["y_start"]),
                        "y_end": int(ru["y_end"]),
                        "score": float(ru["score"]),
                        "reason": str(ru["reason"]),
                    }
                    for ru in candidates
                    if abs(int(ru["y_start"]) - y0) > round(win_h * 0.25)
                    and not any(
                        min(int(ru["y_end"]), int(w2["y_end"])) - max(int(ru["y_start"]), int(w2["y_start"]))
                        > round(win_h * 0.20)
                        for w2 in winners
                    )
                ][:2],
            }
        )

    # Auto-set highest-scoring artwork/face crop as cover.jpg thumbnail if requested
    cover_saved_path: str | None = None
    if auto_generate_cover and captured_records:
        best_idx = max(range(len(captured_records)), key=lambda i: captured_raw_scores[i])
        best_rec = captured_records[best_idx]
        best_img = _read_raw_panel_bgr(best_rec)
        if best_img is not None and best_img.size > 0:
            cover_path = dirs.output_dir / "cover.jpg"
            cv2.imwrite(str(cover_path), best_img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
            cover_saved_path = str(cover_path)
            prev_out_dict = dict(job.render_outputs or {})
            prev_out_dict["cover_path"] = cover_saved_path
            job.render_outputs = prev_out_dict

    save_studio3_job(job, cfg)
    if replace_existing:
        sel.items = new_items
    else:
        base_len = len(sel.items)
        for offset, it in enumerate(new_items):
            it.order = base_len + offset
        sel.items.extend(new_items)

    saved_sel = save_selection(job_id, sel, cfg)
    slots, total_s = compute_selection_timeline_math(saved_sel.items)
    summary = {
        "picked_count": len(captured_records),
        "scanned_windows": len(starts),
        "qualified_windows": len(candidates),
        "vision_rerank_used": vision_used,
        "cover_path": cover_saved_path,
        "focus": focus,
        "avoid_repeats": avoid_repeats,
        "picks": reasons_summary,
    }
    return captured_records, saved_sel, slots, total_s, summary


def swap_strip_panel(
    job_id: str,
    *,
    panel_id: str,
    y_start: int,
    y_end: int,
    settings: Settings | None = None,
) -> tuple[PanelRecord, PanelSelectionDocument, list[tuple[float, float]], float]:
    """Replace an existing selected panel in-place with a runner-up [y_start, y_end] strip crop."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg).ensure()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    sel = get_or_init_selection(job_id, cfg)
    item = next((it for it in sel.items if it.panel_id == panel_id), None)
    if item is None:
        raise PickerError(f"Selected panel {panel_id!r} not found in selection.")

    manifest = load_or_build_continuous_strip(job_id, settings=cfg)
    y0 = max(0, min(manifest.total_height - 40, int(y_start)))
    y1 = max(y0 + 40, min(manifest.total_height, int(y_end)))
    by_pid = {p.id: p for p in job.panels}

    chunks: list[np.ndarray] = []
    source_ids: list[str] = []
    ocr_parts: list[str] = []
    used_subregion_bbox = False
    for sl in manifest.raw_slices:
        if sl.y_end <= y0 or sl.y_start >= y1:
            continue
        pan = by_pid.get(sl.panel_id)
        if pan is None:
            continue
        im = _read_raw_panel_bgr(pan)
        if im is None or im.size == 0:
            continue
        ih, iw = im.shape[:2]
        scale_y = 1.0
        if iw != manifest.canonical_width:
            scale_y = manifest.canonical_width / float(max(1, iw))
            im = cv2.resize(
                im,
                (manifest.canonical_width, max(1, round(ih * scale_y))),
                interpolation=cv2.INTER_LANCZOS4 if manifest.canonical_width > iw else cv2.INTER_AREA,
            )
        loc0 = max(0, y0 - sl.y_start)
        loc1 = min(im.shape[0], y1 - sl.y_start)
        if loc1 > loc0:
            chunks.append(im[loc0:loc1, :])
            source_ids.append(pan.id)
            blocks = [b for b in pan.ocr_blocks if len(b.bbox) >= 4 and b.bbox[3] > 0]
            if blocks:
                used_subregion_bbox = True
                for blk in blocks:
                    by0 = blk.bbox[1] * scale_y
                    by1 = (blk.bbox[1] + blk.bbox[3]) * scale_y
                    if by1 > loc0 + 6 and by0 < loc1 - 6:
                        txt_clean, _ = clean_ocr_text_lines([blk.text], keep_sfx=False)
                        if txt_clean:
                            ocr_parts.append(txt_clean)
            elif (pan.ocr_text or "").strip():
                ocr_parts.append(pan.ocr_text.strip())

    if not chunks:
        raise PickerError("Runner-up strip range contained no readable panel pixels.")

    cropped = np.vstack(chunks) if len(chunks) > 1 else chunks[0]
    new_id = f"auto_{uuid.uuid4().hex[:6]}"
    new_fname = f"{new_id}.png"
    new_path = dirs.panels_dir / new_fname
    cv2.imwrite(str(new_path), cropped)
    metrics = _compute_panel_metrics(cropped)
    merged_ocr = " ".join(dict.fromkeys(ocr_parts)).strip()
    if not used_subregion_bbox and not merged_ocr:
        try:
            raw_ocr, _, _ = run_rapidocr_on_image(cropped, slot=0)
            merged_ocr, _ = clean_ocr_text_lines(
                [ln.strip() for ln in (raw_ocr or "").split("|") if ln.strip()], keep_sfx=False
            )
        except Exception:
            pass
    ch, cw = cropped.shape[:2]
    rec = PanelRecord(
        id=new_id,
        order=len(job.panels),
        filename=new_fname,
        raw_path=str(new_path),
        panel_path=str(new_path),
        width=int(cw),
        height=int(ch),
        file_size_bytes=new_path.stat().st_size if new_path.is_file() else 0,
        sha256=hash_bytes(new_path.read_bytes()),
        kept=True,
        is_hero=bool(metrics.get("has_faces")),
        is_tall=(ch > cw * 1.95),
        focal_x=float(metrics["focal_x"]),
        focal_y=float(metrics["focal_y"]),
        face_boxes=list(metrics["face_boxes"]),
        ocr_text=merged_ocr,
        ocr_status="done",
        visual_score=round(min(10.0, max(0.0, float(metrics["visual_score"]))), 3),
        has_clear_faces=bool(metrics.get("has_faces")),
        is_blank_or_cut=False,
        is_strip_capture=True,
        strip_y_start=y0,
        strip_y_end=y1,
        source_panel_ids=source_ids,
    )
    job.panels.append(rec)
    save_studio3_job(job, cfg)

    item.panel_id = new_id
    item.audio_path = None
    item.audio_duration_s = 0.0
    item.word_timings = []
    saved_sel = save_selection(job_id, sel, cfg)
    slots, total_s = compute_selection_timeline_math(saved_sel.items)
    return rec, saved_sel, slots, total_s


def auto_cast_selection_voices(
    job_id: str,
    *,
    settings: Settings | None = None,
) -> tuple[PanelSelectionDocument, list[tuple[float, float]], float, dict[str, str]]:
    """Assign consistent distinct character voices, emotions & acting notes across selected panels (LLM-first + smart fallback)."""
    from viralcut.narration.providers.base import resolve_emotion_key

    cfg = settings or get_settings()
    job = load_studio3_job(job_id, cfg)
    if job is None:
        raise PickerError(f"Job {job_id!r} not found.")
    sel = get_or_init_selection(job_id, cfg)
    if not sel.items:
        raise PickerError("Select panels before auto-casting voices.")

    by_pid = {p.id: p for p in job.panels}
    base_voice = sel.voice_id or "male_deep"
    eng = (getattr(sel, "voice_engine", "") or "").lower()
    pal = _voice_palette_for_engine(base_voice, eng)

    # 1. Primary: LLM Voice Director casting (understands real speaker vs narrator talking ABOUT someone)
    cast_by_pid: dict[str, tuple[str, str, str, str]] = {}  # pid -> (speaker_name, speaker_role, emotion, voice_direction)
    active_spec = []
    for i, it in enumerate(sel.items, start=1):
        if it.is_silent:
            continue
        pan = by_pid.get(it.panel_id)
        active_spec.append(
            {
                "order": i,
                "panel_id": it.panel_id,
                "narration": (it.narration_text or "")[:240],
                "ocr": (pan.ocr_text if pan else "")[:200],
            }
        )

    if active_spec and not cfg.local_only:
        cast_sys = (
            "You are a master anime/manhwa voice-casting director.\n"
            "Given each panel's narration line and OCR, decide WHO is actually speaking that line "
            "(do NOT switch away from Narrator just because the narrator mentions 'she' or 'he' — only switch "
            "to a character role when the line is direct dialogue, reaction, threat, or inner monologue!).\n"
            "Assign EACH panel:\n"
            "- speaker_name: consistent short name ('Narrator', 'Hero', 'Villain', or exact OCR name)\n"
            "- speaker_role: one of narrator, hero, villain, female, female_lead, elder, comic, sidekick\n"
            "- emotion: one of neutral, hype, angry, shock, dramatic, mystery, villain, whisper, sad, emotional, comedy\n"
            "- voice_direction: 3-7 word acting direction (e.g. 'cold smug chuckle', 'trembling hushed dread', 'fierce shouting rage')\n"
            "Vary emotions naturally for storytelling pacing (avoid making every panel identical!).\n"
            'Return strictly JSON: {"items":[{"panel_id":"...","speaker_name":"...","speaker_role":"...","emotion":"...","voice_direction":"..."}]}'
        )
        cast_res = _call_script_llm(
            sys_prompt=cast_sys,
            user_prompt=f"Panels:\n{json.dumps(active_spec, ensure_ascii=False)}",
            settings=cfg,
            schema_cls=_RawAutoCastList,
        )
        if cast_res is not None:
            for ent in cast_res[0].items:
                if ent.panel_id in by_pid:
                    cast_by_pid[ent.panel_id] = (
                        (ent.speaker_name or "Narrator").strip() or "Narrator",
                        _norm_speaker_role(ent.speaker_role),
                        resolve_emotion_key(ent.emotion),
                        (ent.voice_direction or "").strip()[:140],
                    )

    # 2. Fallback heuristic for any panel not returned by LLM (or offline mode)
    female_q_re = re.compile(
        r"(\"|“).*?(no|please|stop|why|wait|help|don't|sorry|love|miss).*?(\"|”)|रुकिए|प्लीज़|बचाओ|रोओ",
        re.IGNORECASE,
    )
    female_hint_re = re.compile(r"\b(princess|queen|sister|girl|maiden|lady)\b|राजकुमारी|रानी|दीदी|लड़की", re.IGNORECASE)
    villain_re = re.compile(
        r"\b(fool|die|kill|pathetic|weakling|kneel|ha+\s*ha+|destroy|dare you|insect|worthless)\b|मर जा|कमजोर|राक्षस|शैतान|खत्म कर|औकात",
        re.IGNORECASE,
    )
    shock_re = re.compile(r"(!\?|!\s*!|\b(impossible|what|no way|wait|really|actually)\b|क्या\?|असंभव|ये कैसे)", re.IGNORECASE)
    sad_re = re.compile(r"\b(cry|tears|sorry|alone|lost|died|goodbye|broken|pain|miss)\b|रो|आंसू|अकेला|दर्द|खो दिया|अलविदा", re.IGNORECASE)
    whisper_re = re.compile(r"\b(whisper|quiet|secret|shadow|behind you|hush|silent)\b|धीरे|राज|खामोश|पीछे देखो", re.IGNORECASE)
    hype_re = re.compile(r"(!|\b(i'll|i will|my turn|watch me|let's go|unstoppable|power|level up)\b|मेरी बारी|अब देख|ताकत)", re.IGNORECASE)

    cast_tuples: list[tuple[str, str, str]] = []
    for idx, it in enumerate(sel.items):
        if it.is_silent:
            continue
        if it.panel_id in cast_by_pid:
            sn, sr, _em, _vd = cast_by_pid[it.panel_id]
            cast_tuples.append((it.panel_id, sn, sr))
            continue
        pan = by_pid.get(it.panel_id)
        txt = f"{it.narration_text or ''} {(pan.ocr_text if pan else '') or ''}".strip()
        if villain_re.search(txt):
            sn, sr, em, vd = "Villain", "villain", "villain", "cold menacing authority, slow dark weight"
        elif female_q_re.search(txt) and female_hint_re.search(txt):
            sn, sr, em, vd = "Female Lead", "female", "emotional", "expressive fragile human delivery"
        elif whisper_re.search(txt):
            sn, sr, em, vd = "Narrator", "narrator", "whisper", "hushed breathless suspense"
        elif sad_re.search(txt):
            sn, sr, em, vd = "Narrator", "narrator", "sad", "soft sorrowful tone, gentle pauses"
        elif shock_re.search(txt):
            sn, sr, em, vd = "Narrator", "narrator", "shock", "stunned disbelief, sharp energy lift"
        elif hype_re.search(txt):
            sn, sr, em, vd = "Hero", "hero", "hype", "bold confident punch, excited momentum"
        elif idx == 0:
            sn, sr, em, vd = "Narrator", "narrator", "dramatic", "gripping viral hook, cinematic weight"
        else:
            sn, sr, em, vd = "Narrator", "narrator", "neutral", "natural engaging storyteller cadence"
        cast_by_pid[it.panel_id] = (sn, sr, em, vd)
        cast_tuples.append((it.panel_id, sn, sr))

    voice_map = _assign_role_voices_consistently(
        cast_tuples,
        base_voice=base_voice,
        voice_engine=eng,
    )

    assignments: dict[str, str] = {}
    for it in sel.items:
        if it.is_silent:
            continue
        sn, sr, em, vd = cast_by_pid.get(it.panel_id, ("Narrator", "narrator", "neutral", ""))
        vo = voice_map.get(it.panel_id, "")
        if (it.voice_override or "") != vo or (it.emotion or "") != em or (it.voice_direction or "") != vd:
            it.audio_path = None
            it.audio_duration_s = 0.0
            it.word_timings = []
        it.voice_override = vo or None
        it.speaker_name = sn
        it.speaker_role = sr
        it.emotion = em
        it.voice_direction = vd
        assignments[it.panel_id] = vo or pal["narrator"]

    saved_sel = save_selection(job_id, sel, cfg)
    slots, total_s = compute_selection_timeline_math(saved_sel.items)
    return saved_sel, slots, total_s, assignments


def preview_strip_crop_jpeg(
    job_id: str,
    *,
    y_start: int,
    y_end: int,
    width: int = 220,
    settings: Settings | None = None,
) -> bytes:
    """Fast JPEG thumbnail preview of a [y_start, y_end] band on the continuous strip (for Swap picker)."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg)
    manifest = load_or_build_continuous_strip(job_id, settings=cfg)
    tiles_dir = dirs.panels_dir / ".strip_tiles"
    y0 = max(0, min(manifest.total_height - 20, int(y_start)))
    y1 = max(y0 + 20, min(manifest.total_height, int(y_end)))
    band = _read_strip_band_bgr(manifest, tiles_dir, y0, y1)
    if band is None or band.size == 0:
        raise PickerError("Preview range contained no readable strip pixels.")
    tw = max(80, min(540, int(width)))
    th = max(80, round(band.shape[0] * (tw / float(max(1, band.shape[1])))))
    thumb = cv2.resize(band, (tw, th), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 78])
    if not ok:
        raise PickerError("Could not encode strip preview thumbnail.")
    return buf.tobytes()


def auto_prune_job_temp_and_unused_slices(
    job_id: str,
    *,
    settings: Settings | None = None,
    min_free_bytes: int = 2_500_000_000,
) -> dict[str, int]:
    """Colab/Kaggle disk-space guard: prune orphaned auto_*/cap_* slices & stale prep cache when disk gets tight."""
    cfg = settings or get_settings()
    dirs = get_studio3_job_dirs(job_id, cfg)
    job = load_studio3_job(job_id, cfg)
    sel = load_selection(job_id, cfg)
    removed_files = 0
    freed_bytes = 0

    active_ids = {it.panel_id for it in (sel.items if sel else [])}
    # Always remove orphaned auto_*/cap_* images no longer referenced in selection
    if job is not None and dirs.panels_dir.is_dir():
        kept_panels: list[PanelRecord] = []
        changed = False
        for pan in job.panels:
            if (
                pan.is_strip_capture
                and (pan.id.startswith("auto_") or pan.id.startswith("cap_"))
                and pan.id not in active_ids
            ):
                p = Path(pan.panel_path)
                if p.is_file():
                    try:
                        freed_bytes += p.stat().st_size
                        p.unlink(missing_ok=True)
                        removed_files += 1
                    except OSError:
                        pass
                changed = True
            else:
                kept_panels.append(pan)
        if changed:
            job.panels = kept_panels
            save_studio3_job(job, cfg)

    # Check free disk space; if low (<2.5 GB), also trim stale prep cache & strip tiles
    try:
        usage = shutil.disk_usage(str(dirs.panels_dir))
        if usage.free < min_free_bytes:
            prep_dir = _get_picker_prep_cache_dir(cfg)
            if prep_dir.is_dir():
                for fp in prep_dir.glob("*"):
                    if fp.is_file():
                        try:
                            freed_bytes += fp.stat().st_size
                            fp.unlink(missing_ok=True)
                            removed_files += 1
                        except OSError:
                            pass
            tiles_dir = dirs.panels_dir / ".strip_tiles"
            if tiles_dir.is_dir():
                for fp in tiles_dir.glob("*"):
                    if fp.is_file():
                        try:
                            freed_bytes += fp.stat().st_size
                            fp.unlink(missing_ok=True)
                            removed_files += 1
                        except OSError:
                            pass
    except Exception:
        pass

    if removed_files > 0:
        _logger.info(
            "Studio 3 disk guard pruned %d stale files (%.1f MB freed) for job %s.",
            removed_files,
            freed_bytes / (1024 * 1024),
            job_id,
        )
    return {"removed_files": removed_files, "freed_bytes": freed_bytes}
