"""Whole-video AI Narration Scriptwriter grounded in all spoken dialogues.

Understands the entire video's transcribed dialogues chronologically from start
to finish, classifies narrative beats (warning, confession, discovery, proof,
conflict, turning point), normalizes first-person speech cleanly into crisp
storyteller prose or attributed quotes, threads core video themes across beats,
and scales spoken word budget precisely to the user's chosen clip duration and
voice pace.

Works 100% offline deterministically and optionally enhances copy via a local
Ollama or configured LLM when enabled.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from viralcut.core.config import Settings
from viralcut.core.languages import contains_devanagari, normalize_language_code
from viralcut.core.logging import get_logger
from viralcut.core.schemas import Transcript
from viralcut.editing.translator import translate_texts
from viralcut.intelligence.clickbait import DialogueHook, extract_dialogue_hooks
from viralcut.intelligence.segmenter import SegmentationConfig, SegmentationResult, segment_transcript
from viralcut.narration.schemas import (
    NarrationBeat,
    NarrationPlan,
    NarrationStyle,
    NarratorVoiceId,
    SupportedLanguage,
)

__all__ = ["generate_narration_plan"]

_logger = get_logger("narration.scriptwriter")

_FILLER_LEAD_RE = re.compile(
    r"^(?:um|uh|erm|ah|yeah|yes|okay|ok|well|so|and|but|like|basically|actually|honestly|literally)\b[\s,]*",
    re.IGNORECASE,
)
_INLINE_FILLER_RE = re.compile(
    r"\b(?:you know|i mean|sort of|kind of|uh|um|erm)\b[\s,]*",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…。।])\s+")
_WORD_RE = re.compile(r"(?:[A-Za-z][A-Za-z'-]{2,}|[\u0900-\u097F]{2,})")

_STOPWORDS = frozenset(
    {
        "this", "that", "with", "from", "they", "them", "their", "there", "these",
        "those", "what", "when", "where", "which", "while", "about", "after",
        "before", "could", "would", "should", "have", "having", "been", "being",
        "were", "will", "just", "very", "more", "most", "some", "many", "much",
        "into", "over", "under", "again", "then", "than", "here", "make", "made",
        "know", "think", "really", "actually", "literally", "basically", "right",
        "around", "going", "want", "said", "says", "look", "something", "anything",
        "everything", "nothing", "people", "person", "thing", "things", "everyone",
        "nobody", "everybody", "someone", "today", "because", "through", "every",
        "lost", "found", "gave", "give", "took", "take", "came", "come", "went",
        "kept", "keep", "told", "left", "tried", "trying", "wanted", "needed",
        "turned", "turn", "started", "start", "opened", "open", "closed", "close",
        "called", "call", "asked", "refused", "until", "last", "next", "first",
        "second", "third", "real", "huge", "hidden", "inside", "outside", "midnight",
    }
)

_TRANSITIONS_CYCLE: tuple[tuple[str, str], ...] = (
    ("cut", "punch_in"),
    ("whip_pan", "zoom_in"),
    ("zoom_punch", "slow_zoom"),
    ("flash_tx", "punch_in"),
    ("slide_left", "zoom_in"),
    ("glitch_tx", "zoom_in"),
    ("slide_right", "flash_pop"),
    ("whip_pan", "slow_zoom"),
)


@dataclass(frozen=True)
class _ChapterAnchor:
    source_start: float
    source_end: float
    clauses: tuple[str, ...]
    raw_dialogue: str
    hook_score: float
    beat_theme: str


def _normalize_reported_clause(text: str, *, max_words: int = 22) -> str:
    """Distill messy ASR speech into crisp, natural storyteller prose."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if contains_devanagari(clean):
        words = clean.split()
        if len(words) > max_words:
            clean = " ".join(words[:max_words]).rstrip(",.;:!?।-")
        return clean.rstrip(".!?।")
    clean = _INLINE_FILLER_RE.sub("", clean)
    clean = re.sub(r"\b(\w+)\s+\1\b", r"\1", clean, flags=re.IGNORECASE)
    for _ in range(4):
        stripped = _FILLER_LEAD_RE.sub("", clean).strip()
        if stripped == clean or len(stripped.split()) < 3:
            break
        clean = stripped

    # Smooth grammatical POV shift for natural third-person commentary while preserving clarity
    pov_rules: tuple[tuple[str, str], ...] = (
        (r"\bI'm\b", "they're"),
        (r"\bI've\b", "they've"),
        (r"\bI'd\b", "they'd"),
        (r"\bI'll\b", "they'll"),
        (r"\bI\s+was\b", "they were"),
        (r"\bI\s+am\b", "they are"),
        (r"\bI\s+have\b", "they have"),
        (r"\bI\b(?=\s+[A-Za-z]{2,})", "they"),
        (r"\bwe're\b", "they're"),
        (r"\bwe've\b", "they've"),
        (r"\bwe\b", "they"),
        (r"\bour\b", "their"),
        (r"\bmy\b", "their"),
        (r"\bus\b", "them"),
        (r"\bme\b", "them"),
    )
    for pat, repl in pov_rules:
        clean = re.sub(pat, repl, clean, flags=re.IGNORECASE)

    words = re.sub(r"\s+", " ", clean).strip().split()
    if len(words) > max_words:
        words = words[:max_words]
        clean = " ".join(words).rstrip(",.;:!?-")
    else:
        clean = " ".join(words).strip()

    if clean:
        clean = clean[0].lower() + clean[1:] if len(clean) > 1 and not clean.startswith(("They", "AI", "TV")) else clean
        if clean.startswith(("they ", "their ", "they're ", "they've ")):
            pass
    return clean.rstrip(".!?")


def _extract_clauses(
    text: str,
    *,
    used_keys: set[str],
    limit: int = 3,
    allow_reuse: bool = False,
) -> list[str]:
    """Pull up to ``limit`` non-duplicate speakable narrative clauses from ``text``."""
    raw_parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(re.sub(r"\s+", " ", text or "").strip()) if p.strip()]
    if not raw_parts and (text or "").strip():
        raw_parts = [text.strip()]
    out: list[str] = []
    for part in raw_parts:
        gist = _normalize_reported_clause(part, max_words=22)
        if len(gist.split()) < 3:
            continue
        norm_key = " ".join(gist.lower().split()[:5])
        if norm_key in used_keys:
            continue
        used_keys.add(norm_key)
        out.append(gist)
        if len(out) >= limit:
            break
    if not out and allow_reuse and (text or "").strip():
        fallback = _normalize_reported_clause(text, max_words=20)
        if fallback:
            out.append(fallback)
    return out


def _classify_chapter_theme(text: str) -> str:
    lowered = (text or "").lower()
    if any(k in lowered for k in ("stop ", "never ", "don't ", "mistake", "problem", "wrong", "overheat", "risk")):
        return "conflict"
    if any(k in lowered for k in ("lost", "fired", "quit", "secret", "admit", "truth", "confess", "revealed")):
        return "revelation"
    if re.search(r"[$₹€£]\s*\d+|\b\d+(?:\.\d+)?\s*(?:%|million|billion|thousand|hours?|days?|minutes?|cities|x\b)", lowered):
        return "proof"
    if any(k in lowered for k in ("fixed", "built", "tested", "opened", "flipped", "doubled", "turned around", "discovered")):
        return "turning_point"
    if "?" in text or any(k in lowered for k in ("crazy", "shocking", "nobody expected", "mysterious")):
        return "intrigue"
    return "progression"


def _extract_video_topic(transcript: Transcript) -> str:
    """Identify the dominant recurring topic noun across the entire transcript."""
    counts: Counter[str] = Counter()
    for seg in transcript.segments:
        for word in _WORD_RE.findall(seg.text or ""):
            low = word.lower()
            if low in _STOPWORDS or len(low) < 4:
                continue
            counts[low] += 1
    if not counts:
        return "this story"
    top_word, _ = counts.most_common(1)[0]
    return top_word


def _cap_sentence(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    if not s:
        return ""
    return s[0].upper() + s[1:]


def _beat_target_count(target_duration_sec: float) -> int:
    """Select optimal beat count so each beat delivers ~7-10s of engaging storytelling."""
    dur = max(15.0, min(180.0, float(target_duration_sec)))
    if dur <= 28:
        return 4
    if dur <= 42:
        return 5
    if dur <= 56:
        return 6
    if dur <= 75:
        return 8
    if dur <= 105:
        return 10
    if dur <= 140:
        return 12
    return 14


def _compose_cinematic_beat_hi(
    *,
    role: str,
    theme: str,
    clauses: tuple[str, ...],
    video_topic: str,
    style: NarrationStyle,
    beat_idx: int,
    target_words: int,
) -> str:
    """Compose gripping Hindi (Devanagari) storytelling prose tailored to role & budget."""
    c1 = (clauses[0] if clauses else f"{video_topic} की कहानी यहाँ अचानक बदल जाती है").strip()
    c2 = clauses[1].strip() if len(clauses) > 1 else ""
    c3 = clauses[2].strip() if len(clauses) > 2 else ""

    if style == "dramatic_doc":
        lead_bank = {
            "hook": [
                f"सब कुछ बिल्कुल सामान्य लग रहा था, लेकिन तभी {c1}।",
                f"एक ही पल में {video_topic} की पूरी कहानी बदल गई — {c1}।",
            ],
            "setup": [
                f"शुरुआत से देखें तो दबाव धीरे-धीरे बन रहा था: {c1}।",
                f"इस घटना के पहले हिस्से में ही सामने आया कि {c1}।",
            ],
            "twist": [
                f"और यहीं पर असली सच्चाई सबके सामने आ गई: {c1}!",
                f"इसके बाद जो हुआ, उसने हर किसी को चौंका दिया — {c1}।",
            ],
            "payoff": [
                f"आखिर तक पहुँचते-पहुँचते हर सुराग इसी नतीजे पर आ रुका: {c1}।",
                f"जब सब साफ़ हुआ, तो सबसे बड़ा सबक बिल्कुल साफ़ था — {c1}।",
            ],
        }
        mid_bank = {
            "conflict": f"असली मुश्किल उम्मीद से ज़्यादा तेज़ी से सामने आई क्योंकि {c1}।",
            "revelation": f"पर्दे के पीछे छिपी सच्चाई आखिर बाहर आ गई: {c1}।",
            "proof": f"आँकड़े खुद पूरी तस्वीर बयाँ कर रहे थे — {c1}।",
            "turning_point": f"फिर आया वो निर्णायक मोड़: {c1}।",
            "intrigue": f"यहाँ से एक बड़ा सवाल खड़ा हुआ जिसे कोई अनदेखा नहीं कर सकता: {c1}।",
            "progression": f"जैसे-जैसे कहानी आगे बढ़ी, {c1}।",
        }
        bridge_bank = (
            f"इसके ठीक बाद स्थिति और गहरी हो गई जब {c2}।",
            f"और उसी पल एक और अहम बात सामने आई — {c2}।",
        )
        punch_bank = (
            f"आखिरकार एक छोटे से फैसले ने सब तय कर दिया: {c3}।",
            "अगले ही सीन में पूरी रफ़्तार बदलती नज़र आती है।",
        )
    elif style == "fast_recap":
        lead_bank = {
            "hook": [
                f"रुकिए — आगे बढ़ने से पहले सुनिए क्योंकि {c1}!",
                f"बस तीन सेकंड ध्यान दीजिए, कहानी कमाल होने वाली है: {c1}!",
            ],
            "setup": [
                f"फटाफट शुरुआत से समझिए — {c1}।",
                f"सारा मामला ठीक यहीं से शुरू होता है जब {c1}।",
            ],
            "twist": [
                f"और ठीक यहीं आया वो ट्विस्ट जिसकी किसी ने उम्मीद नहीं की थी: {c1}!",
                f"जैसे ही लगा सब आसान है, अचानक {c1}!",
            ],
            "payoff": [
                f"आख़िरी मोड़ पूरी कहानी को जोड़ देता है — {c1}!",
                f"देखिए अंत में बाज़ी कैसे पलटती है: {c1}!",
            ],
        }
        mid_bank = {
            "conflict": f"तुरंत तनाव बढ़ जाता है क्योंकि {c1}!",
            "revelation": f"तभी सामने आती है हैरान करने वाली बात: {c1}!",
            "proof": f"ज़रा इन आँकड़ों पर नज़र डालिए: {c1}!",
            "turning_point": f"अगले ही पल सब कुछ उलट जाता है जब {c1}!",
            "intrigue": f"आगे जो होने वाला है उसे ज़रूर सुनिए: {c1}!",
            "progression": f"कुछ ही सेकंड बाद {c1}।",
        }
        bridge_bank = (
            f"इतना ही नहीं, ठीक आगे {c2}!",
            f"और इसके साथ ही {c2}।",
        )
        punch_bank = (
            f"और यह ज़रूरी बात भी नोट कीजिए — {c3}!",
            "अंत तक बने रहिए क्योंकि आख़िरी सीन सबसे दमदार है!",
        )
    else:
        lead_bank = {
            "hook": [
                f"ज़रा ध्यान से देखिए कि {video_topic} में अचानक क्या मोड़ आया — {c1}!",
                f"ज़्यादातर लोग इस पल को नज़रअंदाज़ कर देते हैं, लेकिन {c1}।",
            ],
            "setup": [
                f"पूरी बात की शुरुआत बिल्कुल यहीं से हुई जब {c1}।",
                f"मामला बढ़ने से पहले कहानी सीधी लग रही थी: {c1}।",
            ],
            "twist": [
                f"और फिर अचानक पूरी तस्वीर बदल गई: {c1}!",
                f"यहीं वो पल आया जिसकी किसी को उम्मीद नहीं थी — {c1}।",
            ],
            "payoff": [
                f"आख़िरी सेकंड तक पूरी कहानी साफ हो जाती है: {c1}।",
                f"शुरू से अंत तक देखने पर असली वजह साफ़ दिखती है — {c1}।",
            ],
        }
        mid_bank = {
            "conflict": f"कुछ ही देर बाद असली टकराव शुरू हुआ जब {c1}।",
            "revelation": f"यहीं से एक बड़ा राज़ खुलकर सामने आया: {c1}।",
            "proof": f"मामले की गंभीरता यहीं साफ दिखती है — {c1}।",
            "turning_point": f"फिर आया वो कदम जिसने सब बदल दिया: {c1}।",
            "intrigue": f"सबसे दिलचस्प बात यह रही कि {c1}।",
            "progression": f"वीडियो में कुछ ही पलों बाद {c1}।",
        }
        bridge_bank = (
            f"इसके ठीक साथ-साथ {c2}।",
            f"गौर से सुनें तो आगे पता चलता है कि {c2}।",
        )
        punch_bank = (
            f"अगले सीन से पहले एक और खास बात — {c3}।",
            "हर एक सीन सीधे इस बड़े नतीजे की तरफ़ इशारा करता है!",
        )

    if role in lead_bank:
        options = lead_bank[role]
        sent1 = options[beat_idx % len(options)]
    else:
        sent1 = mid_bank.get(theme, mid_bank["progression"])

    sentences = [sent1.strip()]
    cur_words = len(sentences[0].split())
    if c2 and cur_words < target_words - 4:
        sentences.append(bridge_bank[beat_idx % len(bridge_bank)].strip())
        cur_words = sum(len(s.split()) for s in sentences)
    if cur_words < target_words - 5:
        p_txt = punch_bank[0] if c3 else punch_bank[1]
        sentences.append(p_txt.strip())

    composed = " ".join(s for s in sentences if s).strip()
    if len(composed) > 580:
        composed = composed[:577].rsplit(" ", 1)[0].rstrip(",;:।") + "।"
    return composed


def _compose_cinematic_beat(
    *,
    role: str,
    theme: str,
    clauses: tuple[str, ...],
    video_topic: str,
    style: NarrationStyle,
    beat_idx: int,
    target_words: int,
    language: SupportedLanguage = "en",
) -> str:
    """Craft rhythmic, multi-sentence storytelling prose tailored to role, language, and budget."""
    if language == "hi":
        return _compose_cinematic_beat_hi(
            role=role,
            theme=theme,
            clauses=clauses,
            video_topic=video_topic,
            style=style,
            beat_idx=beat_idx,
            target_words=target_words,
        )
    c1 = clauses[0] if clauses else f"the situation around {video_topic} suddenly takes a sharp turn"
    c2 = clauses[1] if len(clauses) > 1 else ""
    c3 = clauses[2] if len(clauses) > 2 else ""

    if style == "dramatic_doc":
        lead_bank = {
            "hook": [
                f"Everything seemed routine on the surface — right up until {c1}.",
                f"One split-second moment changed the whole trajectory of {video_topic}: {c1}.",
            ],
            "setup": [
                f"Rewind to the start, and you can see how the pressure started building: {c1}.",
                f"In the opening chapter of this breakdown, {c1}.",
            ],
            "twist": [
                f"That is when the unspoken reality finally surfaced: {c1}!",
                f"What happened right here caught everyone completely off guard — {c1}.",
            ],
            "payoff": [
                f"By the final moment, every clue pointed back to this outcome: {c1}.",
                f"When the dust settled, the biggest lesson was crystal clear — {c1}.",
            ],
        }
        mid_bank = {
            "conflict": f"Trouble hit faster than anyone anticipated because {c1}.",
            "revelation": f"Behind closed doors, the truth finally came out: {c1}.",
            "proof": f"The raw numbers alone told the story — {c1}.",
            "turning_point": f"Then came the decisive shift: {c1}.",
            "intrigue": f"It raised an immediate question nobody could ignore: {c1}.",
            "progression": f"As events kept moving forward, {c1}.",
        }
        bridge_bank = (
            f"Almost immediately afterwards, {c2}.",
            f"And beneath that moment sat an even deeper detail — {c2}.",
            f"Listen closely to how that connected next: {c2}.",
        )
        punch_bank = (
            f"Still, one critical detail sealed it: {c3}.",
            "Watch the pacing shift right as the scene cuts.",
            "That single turning point sets up everything that comes next.",
        )
    elif style == "fast_recap":
        lead_bank = {
            "hook": [
                f"Hold on — don't scroll past this because {c1}!",
                f"Wait three seconds and listen to how wild this gets: {c1}!",
            ],
            "setup": [
                f"Here is the fast breakdown from the top: {c1}.",
                f"So it kicks off right here, the second {c1}.",
            ],
            "twist": [
                f"Boom — right there is the twist nobody expected: {c1}!",
                f"And just when it felt predictable, {c1}!",
            ],
            "payoff": [
                f"That final twist ties everything together — {c1}!",
                f"Watch that ending land right now: {c1}!",
            ],
        }
        mid_bank = {
            "conflict": f"Instant chaos hits next as {c1}!",
            "revelation": f"Then they drop a wild admission: {c1}!",
            "proof": f"Check out those insane numbers: {c1}!",
            "turning_point": f"Next second, everything flips when {c1}!",
            "intrigue": f"Wait for what comes right after: {c1}!",
            "progression": f"Fast forward a moment and {c1}.",
        }
        bridge_bank = (
            f"Not only that, right next {c2}!",
            f"And on top of it all, {c2}.",
            f"Before the room even reacts, {c2}!",
        )
        punch_bank = (
            f"Plus, catch this detail too — {c3}!",
            "Stay locked in because the ending hits even harder!",
            "Rewind that in your head once the clip wraps!",
        )
    elif style == "hot_take":
        lead_bank = {
            "hook": [
                f"Almost everybody misreads what happened with {video_topic} — {c1}!",
                f"Hear this out before jumping to conclusions: {c1}!",
            ],
            "setup": [
                f"First, look closely at how they framed the whole issue: {c1}.",
                f"To see why this sparked debate, notice where it started: {c1}.",
            ],
            "twist": [
                f"Here is the sharp reality check nobody expected: {c1}!",
                f"And right here is where common wisdom falls apart — {c1}!",
            ],
            "payoff": [
                f"Like it or not, the final takeaway speaks for itself: {c1}.",
                f"At the end of the day, one point stays undefeated: {c1}.",
            ],
        }
        mid_bank = {
            "conflict": f"The real friction shows up immediately because {c1}.",
            "revelation": f"And that exposes the real truth: {c1}.",
            "proof": f"You can't argue with the scale of it — {c1}.",
            "turning_point": f"Notice the bold call they made next: {c1}.",
            "intrigue": f"Ask yourself honestly why {c1}.",
            "progression": f"Look at how the argument unfolds from there: {c1}.",
        }
        bridge_bank = (
            f"Look at the follow-up right after: {c2}.",
            f"Even more revealing, {c2}.",
            f"That directly explains why {c2}.",
        )
        punch_bank = (
            f"And add this piece on top: {c3}.",
            "Would you have backed that decision, or walked away?",
            "Most viewers skip past that exact warning sign.",
        )
    else:  # viral_storyteller
        lead_bank = {
            "hook": [
                f"Wait until you see how {video_topic} took a turn — {c1}!",
                f"Most people would overlook this moment, yet {c1}.",
            ],
            "setup": [
                f"It all starts right at the beginning when {c1}.",
                f"Before things escalated, the conversation opened simply: {c1}.",
            ],
            "twist": [
                f"Then out of nowhere, everything shifted: {c1}!",
                f"Right here came the moment nobody in the room saw coming — {c1}.",
            ],
            "payoff": [
                f"By the closing seconds, the whole story locks in: {c1}.",
                f"Looking back from start to finish, that final moment explains it all — {c1}.",
            ],
        }
        mid_bank = {
            "conflict": f"Soon after, real tension kicked in when {c1}.",
            "revelation": f"And that led straight to a candid reveal: {c1}.",
            "proof": f"The stakes got massive right here — {c1}.",
            "turning_point": f"Then came the move that changed everything: {c1}.",
            "intrigue": f"What makes this exchange gripping is how {c1}.",
            "progression": f"Moments later in the video, {c1}.",
        }
        bridge_bank = (
            f"Right alongside that, {c2}.",
            f"Almost immediately, things went further as {c2}.",
            f"Listening closely, you also catch how {c2}.",
        )
        punch_bank = (
            f"And right before shifting scenes, {c3}.",
            "Keep watching how the tension builds over the next cut.",
            "Every single beat from here feeds straight into that final payoff!",
        )

    if role in lead_bank:
        options = lead_bank[role]
        sent1 = options[beat_idx % len(options)]
    else:
        sent1 = mid_bank.get(theme, mid_bank["progression"])

    sentences = [_cap_sentence(sent1)]
    cur_words = len(sentences[0].split())

    if c2 and cur_words < target_words - 4:
        sentences.append(_cap_sentence(bridge_bank[beat_idx % len(bridge_bank)]))
        cur_words = sum(len(s.split()) for s in sentences)

    if cur_words < target_words - 5:
        p_txt = punch_bank[0] if c3 else punch_bank[1 + (beat_idx % (len(punch_bank) - 1))]
        sentences.append(_cap_sentence(p_txt))

    composed = " ".join(s for s in sentences if s).strip()
    if len(composed) > 580:
        composed = composed[:577].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return composed


def _interval_overlap_ratio(a_s: float, a_e: float, b_s: float, b_e: float) -> float:
    inter = max(0.0, min(a_e, b_e) - max(a_s, b_s))
    if inter <= 0.0:
        return 0.0
    shortest = max(0.25, min(a_e - a_s, b_e - b_s))
    return inter / shortest


def _collides_with_used(
    s: float,
    e: float,
    used: list[tuple[float, float]],
    *,
    min_start_gap: float = 1.2,
    max_overlap: float = 0.25,
) -> bool:
    for us, ue in used:
        if abs(s - us) < min_start_gap:
            return True
        if _interval_overlap_ratio(s, e, us, ue) > max_overlap:
            return True
    return False


def _ensure_distinct_scene_windows(
    chapters: list[_ChapterAnchor],
    media_duration: float,
) -> list[_ChapterAnchor]:
    """Guarantee every beat uses a distinct visual timeline window without scene repeats."""
    n = len(chapters)
    if n <= 1 or media_duration <= 0.5:
        return chapters

    slice_w = max(1.0, media_duration / float(n))
    max_s = max(0.0, media_duration - min(2.0, slice_w))
    min_gap = min(1.2, max(0.35, slice_w * 0.45))

    # Build evenly partitioned candidate fallback slots across [0..media_duration]
    candidate_slots: list[tuple[float, float]] = []
    for k in range(n):
        cs = round(min(max_s, k * slice_w), 3)
        ce = round(min(media_duration, max(cs + 1.5, (k + 1) * slice_w)), 3)
        candidate_slots.append((cs, ce))

    assigned: list[tuple[float, float]] = []
    fixed: list[_ChapterAnchor] = []
    for idx, ch in enumerate(chapters):
        s, e = float(ch.source_start), float(ch.source_end)
        if not _collides_with_used(s, e, assigned, min_start_gap=min_gap, max_overlap=0.28):
            assigned.append((s, e))
            fixed.append(ch)
            continue

        # Pick the candidate partition slice farthest / least overlapping with assigned beats
        best_slot: tuple[float, float] | None = None
        best_penalty = float("inf")
        preferred_order = sorted(
            range(len(candidate_slots)),
            key=lambda k: (abs(k - idx), k),
        )
        for k in preferred_order:
            cs, ce = candidate_slots[k]
            overlap_pen = sum(_interval_overlap_ratio(cs, ce, us, ue) for us, ue in assigned)
            gap_pen = sum(1.0 for us, _ in assigned if abs(cs - us) < min_gap) * 2.0
            pen = overlap_pen + gap_pen
            if pen < best_penalty:
                best_penalty = pen
                best_slot = (cs, ce)
                if pen == 0.0:
                    break

        ns, ne = best_slot if best_slot is not None else (s, e)
        assigned.append((ns, ne))
        fixed.append(
            _ChapterAnchor(
                source_start=round(ns, 3),
                source_end=round(ne, 3),
                clauses=ch.clauses,
                raw_dialogue=ch.raw_dialogue,
                hook_score=ch.hook_score,
                beat_theme=ch.beat_theme,
            )
        )
    return fixed


def _extract_whole_video_chapters(
    transcript: Transcript,
    media_duration: float,
    beat_count: int,
) -> list[_ChapterAnchor]:
    """Divide the entire video [0..media_duration] into distinct story chapters + cold-open hook."""
    seg: SegmentationResult = segment_transcript(transcript, SegmentationConfig())
    hooks: list[DialogueHook] = extract_dialogue_hooks(seg, min_score=0.10)
    used_keys: set[str] = set()
    used_intervals: list[tuple[float, float]] = []

    all_entries: list[tuple[float, float, str, float]] = []
    for tseg in transcript.segments:
        txt = (tseg.text or "").strip()
        if txt:
            all_entries.append((float(tseg.start), float(tseg.end), txt, 0.1))
    if not all_entries:
        for unit in seg.units:
            if unit.text.strip():
                all_entries.append((unit.start, unit.end, unit.text, 0.1))

    for h in hooks:
        all_entries.append((h.start, h.end, h.text, h.score))

    chapters: list[_ChapterAnchor] = []
    ideal_clip_w = max(2.2, media_duration / float(max(1, beat_count)))
    min_gap = min(1.4, max(0.45, ideal_clip_w * 0.45))

    # 1. Cold-open Hook (Beat 0) anchored to #1 strongest spoken dialogue across the WHOLE video
    if hooks:
        top_hook = hooks[0]
        h_s = max(0.0, top_hook.start - 0.3)
        h_e = min(media_duration, max(h_s + min(3.5, ideal_clip_w), min(top_hook.end + 1.5, h_s + ideal_clip_w * 1.4)))
        used_intervals.append((round(h_s, 3), round(h_e, 3)))
        clauses = tuple(_extract_clauses(top_hook.text, used_keys=used_keys, limit=2, allow_reuse=True))
        chapters.append(
            _ChapterAnchor(
                source_start=round(h_s, 3),
                source_end=round(h_e, 3),
                clauses=clauses or (_normalize_reported_clause(top_hook.text),),
                raw_dialogue=top_hook.text[:360],
                hook_score=top_hook.score,
                beat_theme=_classify_chapter_theme(top_hook.text),
            )
        )

    # 2. Remaining beats cover 0% -> 100% of the video chronologically with unique dialogue & visual cuts
    story_slots = max(1, beat_count - len(chapters))
    span_per_slot = media_duration / float(story_slots)

    for slot in range(story_slots):
        win_s = slot * span_per_slot
        win_e = min(media_duration, (slot + 1) * span_per_slot)

        slot_segs = [
            tseg
            for tseg in transcript.segments
            if float(tseg.end) > win_s and float(tseg.start) < win_e
        ]
        slot_hooks = [h for h in hooks if h.end > win_s and h.start < win_e]

        fresh_hooks = [
            h
            for h in slot_hooks
            if not _collides_with_used(
                max(win_s, h.start - 0.3),
                min(media_duration, max(win_s + 2.5, h.end + 1.5)),
                used_intervals,
                min_start_gap=min_gap,
                max_overlap=0.25,
            )
        ]
        fresh_segs = [
            s
            for s in slot_segs
            if not _collides_with_used(
                max(win_s, float(s.start)),
                min(media_duration, max(float(s.start) + 2.5, float(s.end) + 1.5)),
                used_intervals,
                min_start_gap=min_gap,
                max_overlap=0.25,
            )
        ]

        if fresh_hooks:
            best_h = max(fresh_hooks, key=lambda h: h.score)
            v_s = max(win_s, best_h.start - 0.3)
            v_e = min(media_duration, max(v_s + 3.0, min(win_e + 1.0, best_h.end + 1.8)))
            best_sc = best_h.score
        elif fresh_segs:
            pick_seg = fresh_segs[len(fresh_segs) // 2]
            v_s = max(win_s, float(pick_seg.start))
            v_e = min(media_duration, max(v_s + 3.0, min(win_e + 1.0, float(pick_seg.end) + 1.8)))
            best_sc = 0.25
        else:
            # Stay anchored to this chronological slot rather than copying a previous beat's scene
            v_s = win_s
            v_e = min(media_duration, max(v_s + min(3.0, span_per_slot), win_e))
            best_sc = 0.15

        chapter_text = " ".join(s.text.strip() for s in slot_segs if s.text.strip())
        clauses = tuple(_extract_clauses(chapter_text, used_keys=used_keys, limit=3, allow_reuse=False))

        # Pull unused spoken dialogue copy when this window had already been summarized,
        # while keeping (v_s, v_e) pinned to THIS distinct visual scene slice unless the segment is unused & clean.
        if not clauses and transcript.segments:
            mid_win = (win_s + win_e) * 0.5
            ordered_segs = sorted(
                transcript.segments,
                key=lambda s: abs(((float(s.start) + float(s.end)) * 0.5) - mid_win),
            )
            for cand_seg in ordered_segs:
                cand_clauses = _extract_clauses(cand_seg.text, used_keys=used_keys, limit=2, allow_reuse=False)
                if cand_clauses:
                    clauses = tuple(cand_clauses)
                    chapter_text = cand_seg.text.strip()
                    cs = max(0.0, float(cand_seg.start))
                    ce = min(media_duration, max(cs + 3.0, float(cand_seg.end) + 1.5))
                    if not _collides_with_used(cs, ce, used_intervals, min_start_gap=min_gap, max_overlap=0.25):
                        v_s, v_e = cs, ce
                    break

        if not clauses:
            sparse_angles = (
                "the pressure around every single decision climbs rapidly",
                "a subtle shift changes the entire energy in the room",
                "the consequence of that earlier move becomes impossible to ignore",
                "what started small turns into the defining moment of the clip",
            )
            clauses = (sparse_angles[slot % len(sparse_angles)],)
            if not chapter_text and all_entries:
                nearest = min(all_entries, key=lambda item: abs(item[0] - (win_s + win_e) * 0.5))
                chapter_text = nearest[2]

        final_s = round(max(0.0, v_s), 3)
        final_e = round(min(media_duration, max(final_s + 2.0, v_e)), 3)
        used_intervals.append((final_s, final_e))
        chapters.append(
            _ChapterAnchor(
                source_start=final_s,
                source_end=final_e,
                clauses=clauses,
                raw_dialogue=chapter_text[:360] or clauses[0],
                hook_score=best_sc,
                beat_theme=_classify_chapter_theme(chapter_text),
            )
        )

    return _ensure_distinct_scene_windows(chapters[:beat_count], media_duration)


def _maybe_llm_polish_plan(
    *,
    transcript: Transcript,
    draft_plan: NarrationPlan,
    words_per_beat: int,
    video_topic: str,
    settings: Settings | None,
    language: SupportedLanguage = "en",
) -> NarrationPlan | None:
    """Optionally polish whole-video narration copy using configured local Ollama / LLM."""
    if settings is None:
        return None
    if settings.local_only and settings.llm_provider != "ollama":
        return None
    if settings.llm_provider in ("none", "", "disabled") and not (
        not settings.local_only and (settings.resolved_groq_api_key() or settings.resolved_openrouter_api_key())
    ):
        return None

    try:
        from viralcut.intelligence.llm import LLMRouter, _extract_json

        router = LLMRouter.from_settings(settings)
        if not router.is_available():
            return None

        segs = [s.text.strip() for s in transcript.segments if s.text.strip()]
        full_joined = " ".join(segs)
        if len(full_joined) > 5500 and len(segs) > 6:
            step = max(1, len(segs) // 36)
            dialogue_preview = " ... ".join(segs[::step])[:5500]
        else:
            dialogue_preview = full_joined[:5500]

        beat_specs = [
            {
                "id": b.id,
                "role": b.role,
                "dialogue_context": b.dialogue_context[:320],
                "target_words": words_per_beat,
                "draft_narration": b.narration_text,
            }
            for b in draft_plan.beats
        ]
        lang_instruction = (
            "Write EVERY beat's narration_text AND hook_headline strictly in natural, conversational "
            "Hindi written in Unicode Devanagari script (हिन्दी देवनागरी). Never use Romanized Hinglish "
            "or Urdu script; keep only essential English tech/brand acronyms if needed. "
            if language == "hi"
            else "Write EVERY beat's narration_text AND hook_headline strictly in crisp, natural conversational English. "
        )
        sys_prompt = (
            "You are a top YouTube Shorts / documentary storytelling narrator. "
            "Write gripping, spoken, conversational narration beats that sound 100% human when "
            "read aloud: vary short punchy sentences with rich narrative lines, avoid clichés or "
            "robotic filler, cover the entire video arc accurately, and hit ~target_words per beat. "
            + lang_instruction
            + "Return strict JSON only."
        )
        usr_prompt = (
            f"Target narration language: {'Hindi (Devanagari)' if language == 'hi' else 'English'}\n"
            f"Style: {draft_plan.style} | Core subject: {video_topic}\n"
            f"Target total speech duration: {draft_plan.target_duration_sec:.0f}s "
            f"(~{words_per_beat} words per beat)\n"
            f"Full-video spoken dialogues:\n{dialogue_preview}\n\n"
            f"Beats JSON:\n{json.dumps(beat_specs, ensure_ascii=False)}\n\n"
            'Return JSON: {"hook_headline":"...", "beats":[{"id":"beat_1","narration_text":"..."}]}'
        )
        raw = router._resolve_client().complete(system_prompt=sys_prompt, user_prompt=usr_prompt)
        parsed = json.loads(_extract_json(raw))
        if not isinstance(parsed, dict) or not isinstance(parsed.get("beats"), list):
            return None
        by_id = {
            str(item.get("id")): str(item.get("narration_text") or "").strip()
            for item in parsed["beats"]
            if isinstance(item, dict) and item.get("id") and item.get("narration_text")
        }
        updated_beats = [
            b.model_copy(update={"narration_text": by_id[b.id][:580]})
            if b.id in by_id and len(by_id[b.id]) >= 5
            else b
            for b in draft_plan.beats
        ]
        headline = str(parsed.get("hook_headline") or draft_plan.hook_headline).strip()[:80]
        return draft_plan.model_copy(
            update={
                "hook_headline": headline,
                "beats": updated_beats,
                "language": language,
                "generator": f"llm:{router.provider}:{router.model or 'local'}",
            }
        )
    except Exception as exc:
        _logger.debug("Optional LLM narration polish skipped: %s", exc)
        return None


def generate_narration_plan(
    *,
    project_id: str,
    source_hash: str,
    project_name: str,
    transcript: Transcript,
    media_duration: float,
    style: NarrationStyle = "viral_storyteller",
    language: SupportedLanguage = "en",
    voice_id: NarratorVoiceId = "male_deep",
    target_duration_sec: float = 45.0,
    voice_speed: float = 1.06,
    settings: Settings | None = None,
) -> NarrationPlan:
    """Understand the whole video's dialogues and generate a length-matched NarrationPlan (EN/HI)."""
    safe_dur = max(4.0, float(media_duration or 30.0))
    clamped_target = max(15.0, min(180.0, float(target_duration_sec)))
    clamped_speed = max(0.75, min(1.50, float(voice_speed)))
    target_lang: SupportedLanguage = "hi" if normalize_language_code(language, default="en") == "hi" else "en"

    beat_count = _beat_target_count(clamped_target)
    effective_wps = 2.45 * clamped_speed
    target_total_words = max(32, int(round(clamped_target * effective_wps)))
    words_per_beat = max(16, int(round(target_total_words / float(beat_count))))

    video_topic = _extract_video_topic(transcript)
    chapters = _extract_whole_video_chapters(transcript, safe_dur, beat_count)

    # Cross-language chapter adaptation when spoken transcript differs from narration target language
    src_lang_guess = normalize_language_code(getattr(transcript, "language", None), default="en")
    if settings is not None and chapters:
        sample_clause = " ".join(c for ch in chapters[:3] for c in ch.clauses)
        needs_hi = target_lang == "hi" and not contains_devanagari(sample_clause)
        needs_en = target_lang == "en" and contains_devanagari(sample_clause)
        if needs_hi or needs_en:
            flat_clauses = [c for ch in chapters for c in ch.clauses]
            if flat_clauses:
                trans_clauses, _eng = translate_texts(
                    flat_clauses,
                    target_lang,
                    source_lang="en" if needs_hi else "hi",
                    settings=settings,
                )
                if len(trans_clauses) == len(flat_clauses):
                    pos = 0
                    updated_chapters: list[_ChapterAnchor] = []
                    for ch in chapters:
                        n_c = len(ch.clauses)
                        new_c = tuple(trans_clauses[pos : pos + n_c])
                        pos += n_c
                        updated_chapters.append(
                            _ChapterAnchor(
                                source_start=ch.source_start,
                                source_end=ch.source_end,
                                clauses=new_c,
                                raw_dialogue=ch.raw_dialogue,
                                hook_score=ch.hook_score,
                                beat_theme=ch.beat_theme,
                            )
                        )
                    chapters = updated_chapters

    roles: list[Any] = ["hook"]
    if beat_count >= 5:
        roles.append("setup")
    while len(roles) < max(2, beat_count - 2):
        roles.append("escalation")
    if beat_count >= 3:
        roles.append("twist")
    if len(roles) < beat_count:
        roles.append("payoff")
    roles = roles[:beat_count]

    beats: list[NarrationBeat] = []
    for idx, (chap, role) in enumerate(zip(chapters, roles, strict=True)):
        narration_text = _compose_cinematic_beat(
            role=role,
            theme=chap.beat_theme,
            clauses=chap.clauses,
            video_topic=video_topic,
            style=style,
            beat_idx=idx,
            target_words=words_per_beat,
            language=target_lang,
        )
        tx_in, vfx = _TRANSITIONS_CYCLE[idx % len(_TRANSITIONS_CYCLE)]
        if idx == 0:
            tx_in = "cut"
            vfx = "punch_in"
        beats.append(
            NarrationBeat(
                id=f"beat_{idx + 1}",
                order=idx,
                role=role,
                narration_text=narration_text,
                source_start=chap.source_start,
                source_end=chap.source_end,
                dialogue_context=chap.raw_dialogue[:260],
                visual_effect=vfx,  # type: ignore[arg-type]
                transition_in=tx_in,  # type: ignore[arg-type]
            )
        )

    hook_src = chapters[0].raw_dialogue if chapters else project_name
    from viralcut.intelligence.clickbait import distill_clickbait_caption

    hook_headline, _ = distill_clickbait_caption(hook_src, max_words=7)
    if target_lang == "hi" and hook_headline and not contains_devanagari(hook_headline):
        if settings is not None:
            tr_hook, tr_eng = translate_texts(
                [hook_headline], "hi", source_lang=src_lang_guess, settings=settings
            )
            if tr_eng in {"llm", "argostranslate"} and tr_hook and tr_hook[0]:
                hook_headline = tr_hook[0][:72]
        if not contains_devanagari(hook_headline):
            hook_headline = (chapters[0].clauses[0][:60] if chapters and chapters[0].clauses else "आगे क्या हुआ ज़रूर देखें!")
    elif not hook_headline:
        hook_headline = (
            "आगे क्या हुआ ज़रूर देखें!"
            if target_lang == "hi"
            else (project_name or "WATCH THIS")[:42].upper()
        )

    draft = NarrationPlan(
        project_id=project_id,
        source_hash=source_hash,
        title=f"{project_name} · Narrated Cut",
        hook_headline=hook_headline,
        style=style,
        language=target_lang,
        voice_id=voice_id,
        target_duration_sec=clamped_target,
        beats=beats,
        generator="offline-retention-ai",
    )

    polished = _maybe_llm_polish_plan(
        transcript=transcript,
        draft_plan=draft,
        words_per_beat=words_per_beat,
        video_topic=video_topic,
        settings=settings,
        language=target_lang,
    )
    return polished or draft
