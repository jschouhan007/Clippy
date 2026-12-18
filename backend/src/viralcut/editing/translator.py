"""Local English <-> Hindi subtitle translation (zero-cost first).

Translates caption lines or full transcript tracks strictly between English
(``en``) and Hindi (``hi``) using:
1. **Argos Translate** (``argostranslate``) — 100% free & offline local neural MT
   when installed with language packages;
2. **Configured LLM Router** (Ollama local model or configured free Groq/OpenRouter)
   when Argos is unavailable and ``local_only`` / LLM settings permit;
3. Clean bilingual ASS/SRT line stacking so creators can burn original +
   translated subtitles simultaneously.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from viralcut.core.config import Settings
from viralcut.core.languages import (
    ALLOWED_SOURCE_LANGUAGES,
    SUPPORTED_LANGUAGES,
    contains_devanagari,
    normalize_language_code,
)
from viralcut.core.logging import get_logger
from viralcut.editing.captions import CaptionLine, CaptionLineWord, CaptionTrack

__all__ = [
    "ALLOWED_SOURCE_LANGUAGES",
    "SUPPORTED_LANGUAGES",
    "TranslationStatus",
    "contains_devanagari",
    "get_translation_capabilities",
    "normalize_language_code",
    "translate_caption_track",
    "translate_texts",
]

_logger = get_logger("editing.translator")


@dataclass(frozen=True)
class TranslationStatus:
    """Describes available local/LLM translation capabilities."""

    argos_installed: bool
    installed_pairs: list[tuple[str, str]]
    llm_available: bool
    supported_languages: dict[str, dict[str, str]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "argos_installed": self.argos_installed,
            "installed_pairs": [f"{a}->{b}" for a, b in self.installed_pairs],
            "llm_available": self.llm_available,
            "supported_languages": self.supported_languages,
        }


def get_translation_capabilities(settings: Settings | None = None) -> TranslationStatus:
    """Report installed Argos Translate packs and fallback LLM availability."""
    argos_ok = False
    pairs: list[tuple[str, str]] = []
    try:
        import argostranslate.translate as argos_t  # type: ignore

        argos_ok = True
        for lang in argos_t.get_installed_languages():
            for trans in getattr(lang, "translations_from", []):
                if lang.code in SUPPORTED_LANGUAGES and trans.to_lang.code in SUPPORTED_LANGUAGES:
                    pairs.append((lang.code, trans.to_lang.code))
    except Exception:
        pass

    llm_ok = False
    if settings is not None:
        if settings.llm_provider == "ollama":
            llm_ok = True
        elif not settings.local_only and (
            settings.llm_api_key
            or settings.resolved_openrouter_api_key()
            or settings.resolved_groq_api_key()
        ):
            llm_ok = True

    return TranslationStatus(
        argos_installed=argos_ok,
        installed_pairs=pairs,
        llm_available=llm_ok,
        supported_languages=SUPPORTED_LANGUAGES,
    )


def _translate_via_argos(texts: list[str], source_lang: str, target_lang: str) -> list[str] | None:
    """Attempt local translation with Argos Translate; returns None if pack missing."""
    try:
        import argostranslate.translate as argos_t  # type: ignore

        installed = {lang.code: lang for lang in argos_t.get_installed_languages()}
        if source_lang not in installed or target_lang not in installed:
            return None
        translation = installed[source_lang].get_translation(installed[target_lang])
        if translation is None:
            return None
        return [translation.translate(t) for t in texts]
    except Exception as exc:
        _logger.debug("Argos translation unavailable (%s->%s): %s", source_lang, target_lang, exc)
        return None


def _build_llm_endpoints(settings: Settings) -> list[tuple[str, str, str, dict[str, str]]]:
    """Build ordered ``(base_url, api_key, model, extra_headers)`` candidates."""
    endpoints: list[tuple[str, str, str, dict[str, str]]] = []
    seen: set[tuple[str, str]] = set()

    def _add(base_url: str, api_key: str, model: str, headers: dict[str, str] | None = None) -> None:
        cleaned_url = base_url.rstrip("/")
        if not cleaned_url or not api_key or not model:
            return
        sig = (cleaned_url, model)
        if sig in seen:
            return
        seen.add(sig)
        endpoints.append((cleaned_url, api_key, model, headers or {}))

    if settings.llm_provider == "ollama":
        raw_ollama = (settings.llm_base_url or "http://127.0.0.1:11434").rstrip("/")
        _add(
            raw_ollama if raw_ollama.endswith("/v1") else f"{raw_ollama}/v1",
            settings.llm_api_key or "ollama",
            settings.llm_model or "llama3.1:8b",
        )
        return endpoints

    if settings.local_only:
        return endpoints

    or_key = settings.resolved_openrouter_api_key() or ""
    groq_key = settings.resolved_groq_api_key() or ""
    or_url = settings.openrouter_base_url or "https://openrouter.ai/api/v1"
    groq_url = settings.groq_base_url or "https://api.groq.com/openai/v1"
    or_headers = {"HTTP-Referer": "https://clippy.local", "X-Title": "Clippy AI Studio"}

    if settings.llm_provider == "groq":
        if groq_key:
            _add(groq_url, groq_key, settings.groq_model or settings.llm_model or "llama-3.3-70b-versatile")
        if or_key:
            _add(or_url, or_key, settings.openrouter_model, or_headers)
    elif settings.llm_provider == "openrouter":
        if or_key:
            _add(or_url, or_key, settings.openrouter_model, or_headers)
        if groq_key:
            _add(groq_url, groq_key, settings.groq_model or "llama-3.3-70b-versatile")
    else:
        if settings.llm_api_key and settings.llm_base_url and settings.llm_model:
            _add(settings.llm_base_url, settings.llm_api_key, settings.llm_model)
        # Prefer low-latency Groq text LLM before free-tier OpenRouter fallback
        if groq_key:
            _add(groq_url, groq_key, settings.groq_model or "llama-3.3-70b-versatile")
        if or_key:
            _add(or_url, or_key, settings.openrouter_model, or_headers)

    return endpoints


def _translate_via_llm(
    texts: list[str],
    source_lang: str,
    target_lang: str,
    settings: Settings,
) -> list[str] | None:
    """Translate caption lines via configured free/local LLM preserving line count."""
    if not texts:
        return []

    endpoints = _build_llm_endpoints(settings)
    if not endpoints:
        return None

    import httpx

    target_name = SUPPORTED_LANGUAGES.get(target_lang, {}).get("name", target_lang)
    src_name = SUPPORTED_LANGUAGES.get(source_lang, {}).get("name", source_lang)
    script_rule = (
        "Output ONLY natural, conversational Hindi written cleanly in Unicode Devanagari script "
        "(हिन्दी देवनागरी). Do NOT use Urdu/Arabic script or Romanized Hinglish unless a brief "
        "unavoidable tech acronym (e.g. AI, GPU) is needed. Keep lines concise for vertical Reels."
        if target_lang == "hi"
        else "Output crisp, natural, conversational English captions suited for short-form Reels/Shorts."
    )

    batch_size = 24
    for base_url, api_key, model, extra_headers in endpoints:
        try:
            all_translated: list[str] = []
            headers = {"Authorization": f"Bearer {api_key}", **extra_headers}
            for start_idx in range(0, len(texts), batch_size):
                chunk = texts[start_idx : start_idx + batch_size]
                prompt = (
                    f"Translate these {len(chunk)} video subtitle lines from {src_name} to {target_name}.\n"
                    f"{script_rule}\n"
                    f"Preserve exact order and exact array length ({len(chunk)}).\n"
                    'Return ONLY a valid JSON object: {"translations": ["line1", ...]}.\n\n'
                    f"Lines: {json.dumps(chunk, ensure_ascii=False)}"
                )
                payload: dict[str, Any] = {
                    "model": model,
                    "temperature": 0.15,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are an expert English<->Hindi subtitle translator. Return strict JSON only.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                }
                with httpx.Client(timeout=30.0) as client:
                    resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                    resp.raise_for_status()
                    content = resp.json()["choices"][0]["message"]["content"]

                stripped = content.strip()
                if "{" in stripped and "}" in stripped:
                    stripped = stripped[stripped.find("{") : stripped.rfind("}") + 1]
                data = json.loads(stripped)
                translated = data.get("translations")
                if not isinstance(translated, list) or len(translated) != len(chunk):
                    raise ValueError(f"Mismatched translation array length from {model}")
                all_translated.extend(str(x).strip() for x in translated)
            if len(all_translated) == len(texts):
                return all_translated
        except Exception as exc:
            _logger.warning("LLM translation endpoint (%s / %s) failed: %s", base_url, model, exc)
            continue
    return None


def _normalize_lang_code(raw: str | None) -> str:
    return normalize_language_code(raw, allow_auto=False, default="en")


def translate_texts(
    texts: list[str],
    target_lang: str,
    *,
    source_lang: str = "en",
    settings: Settings | None = None,
) -> tuple[list[str], str]:
    """Translate ``texts`` between English (``en``) and Hindi (``hi``).

    Returns ``(translated_texts, engine_used)`` where ``engine_used`` is one of
    ``"identity"``, ``"argostranslate"``, ``"llm"``, ``"unsupported_language"``, or ``"untranslated"``.
    """
    src = _normalize_lang_code(source_lang)
    tgt = _normalize_lang_code(target_lang)

    if tgt not in SUPPORTED_LANGUAGES:
        _logger.warning(
            "Unsupported caption/translation target '%s'; only English ('en') and Hindi ('hi') are supported.",
            target_lang,
        )
        return list(texts), "unsupported_language"

    joined_sample = " ".join(texts[:6])
    if tgt == "hi" and contains_devanagari(joined_sample) and not any("a" <= c.lower() <= "z" for c in joined_sample):
        return list(texts), "identity"
    if src not in SUPPORTED_LANGUAGES:
        src = "hi" if contains_devanagari(joined_sample) else "en"
    elif src == "en" and contains_devanagari(joined_sample) and tgt == "en":
        src = "hi"
    elif src == "hi" and not contains_devanagari(joined_sample) and tgt == "hi":
        src = "en"

    if not texts or tgt == src:
        return list(texts), "identity"

    # 1. Free, local offline Argos Translate
    argos_out = _translate_via_argos(texts, src, tgt)
    if argos_out is not None:
        return argos_out, "argostranslate"

    # 2. Local/configured free LLM fallback
    if settings is not None:
        llm_out = _translate_via_llm(texts, src, tgt, settings)
        if llm_out is not None:
            return llm_out, "llm"

    _logger.warning(
        "Translation %s->%s unavailable: install argostranslate language pack or configure Ollama/LLM",
        src,
        tgt,
    )
    return list(texts), "untranslated"


def translate_caption_track(
    track: CaptionTrack,
    target_lang: str,
    *,
    source_lang: str = "en",
    bilingual: bool = False,
    settings: Settings | None = None,
) -> tuple[CaptionTrack, str]:
    """Return a translated (or bilingual stacked) :class:`CaptionTrack`."""
    if not track.lines:
        return track, "identity"

    source_lines = [line.text for line in track.lines]
    translated_lines, engine = translate_texts(
        source_lines,
        target_lang,
        source_lang=source_lang,
        settings=settings,
    )

    new_lines: list[CaptionLine] = []
    for orig_line, trans_text in zip(track.lines, translated_lines):
        if bilingual and trans_text and trans_text != orig_line.text:
            combined = f"{orig_line.text}\n{trans_text}"
            words = [CaptionLineWord(text=combined, start=orig_line.start, end=orig_line.end)]
        elif trans_text and trans_text != orig_line.text:
            tokens = [tok for tok in trans_text.split() if tok.strip()]
            if len(tokens) > 1:
                weights = [max(2.0, float(len(tok))) for tok in tokens]
                total_w = sum(weights) or float(len(tokens))
                span = max(0.08, float(orig_line.end) - float(orig_line.start))
                cursor = float(orig_line.start)
                words = []
                for tok, w in zip(tokens, weights):
                    w_dur = span * (w / total_w)
                    w_end = min(float(orig_line.end), cursor + w_dur)
                    words.append(
                        CaptionLineWord(
                            text=tok,
                            start=round(cursor, 3),
                            end=round(max(cursor + 0.02, w_end), 3),
                        )
                    )
                    cursor = w_end
            else:
                words = [CaptionLineWord(text=trans_text, start=orig_line.start, end=orig_line.end)]
        else:
            words = list(orig_line.words)

        new_lines.append(
            CaptionLine(
                start=orig_line.start,
                end=orig_line.end,
                words=words,
            )
        )

    return (
        CaptionTrack(
            clip_start=track.clip_start,
            clip_end=track.clip_end,
            lines=new_lines,
        ),
        engine,
    )
