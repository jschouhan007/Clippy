"""Local multi-language subtitle translation (zero-cost first).

Translates caption lines or full transcript tracks into target languages using:
1. **Argos Translate** (``argostranslate``) — 100% free & offline local neural MT
   when installed with language packages;
2. **Configured LLM Router** (Ollama local model or configured free OpenRouter/Groq)
   when Argos is unavailable and ``local_only`` / LLM settings permit;
3. Clean bilingual ASS/SRT line stacking so creators can burn original +
   translated subtitles simultaneously.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from viralcut.core.config import Settings
from viralcut.core.logging import get_logger
from viralcut.editing.captions import CaptionLine, CaptionLineWord, CaptionTrack

__all__ = [
    "SUPPORTED_LANGUAGES",
    "TranslationStatus",
    "get_translation_capabilities",
    "translate_caption_track",
    "translate_texts",
]

_logger = get_logger("editing.translator")

SUPPORTED_LANGUAGES: dict[str, dict[str, str]] = {
    "en": {"name": "English", "font_hint": "Arial"},
    "es": {"name": "Spanish", "font_hint": "Arial"},
    "fr": {"name": "French", "font_hint": "Arial"},
    "de": {"name": "German", "font_hint": "Arial"},
    "pt": {"name": "Portuguese", "font_hint": "Arial"},
    "it": {"name": "Italian", "font_hint": "Arial"},
    "hi": {"name": "Hindi", "font_hint": "Nirmala UI"},
    "ar": {"name": "Arabic", "font_hint": "Arial"},
    "ja": {"name": "Japanese", "font_hint": "Meiryo"},
    "ko": {"name": "Korean", "font_hint": "Malgun Gothic"},
    "zh": {"name": "Chinese", "font_hint": "Microsoft YaHei"},
}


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
                pairs.append((lang.code, trans.to_lang.code))
    except Exception:
        pass

    llm_ok = False
    if settings is not None:
        if settings.llm_provider == "ollama":
            llm_ok = True
        elif not settings.local_only and (settings.llm_api_key or settings.openrouter_api_key):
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


def _translate_via_llm(
    texts: list[str],
    source_lang: str,
    target_lang: str,
    settings: Settings,
) -> list[str] | None:
    """Translate caption lines via configured free/local LLM preserving line count."""
    if not texts:
        return []
    target_name = SUPPORTED_LANGUAGES.get(target_lang, {}).get("name", target_lang)
    src_name = SUPPORTED_LANGUAGES.get(source_lang, {}).get("name", source_lang)

    use_openrouter = (
        not settings.local_only
        and bool(settings.openrouter_api_key)
        and (settings.llm_provider == "openrouter" or not settings.llm_api_key)
    )
    is_ollama = settings.llm_provider == "ollama"

    if not is_ollama and settings.local_only:
        return None

    try:
        import httpx

        if is_ollama:
            raw_ollama = (settings.llm_base_url or "http://127.0.0.1:11434").rstrip("/")
            base_url = raw_ollama if raw_ollama.endswith("/v1") else f"{raw_ollama}/v1"
            api_key = settings.llm_api_key or "ollama"
            model = settings.llm_model or "llama3.1:8b"
        elif use_openrouter:
            base_url = (settings.openrouter_base_url or "https://openrouter.ai/api/v1").rstrip("/")
            api_key = settings.resolved_openrouter_api_key() or ""
            model = settings.openrouter_model
        elif settings.resolved_groq_api_key() or settings.llm_api_key:
            base_url = (settings.llm_base_url or settings.groq_base_url or "https://api.groq.com/openai/v1").rstrip("/")
            api_key = settings.resolved_groq_api_key() or settings.llm_api_key or ""
            model = settings.llm_model or settings.groq_model or "llama-3.3-70b-versatile"
        else:
            return None

        prompt = (
            f"Translate the following {len(texts)} video subtitle lines from {src_name} "
            f"to concise natural {target_name}. Keep the exact array length ({len(texts)}). "
            "Return ONLY a JSON object: {\"translations\": [\"line1\", ...]}.\n\n"
            f"Lines: {json.dumps(texts, ensure_ascii=False)}"
        )
        headers = {"Authorization": f"Bearer {api_key}"}
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": "You are an accurate subtitle translator. Return strict JSON."},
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
        if isinstance(translated, list) and len(translated) == len(texts):
            return [str(x).strip() for x in translated]
    except Exception as exc:
        _logger.warning("LLM translation fallback failed: %s", exc)
    return None


_LANG_NAME_TO_CODE: dict[str, str] = {
    info["name"].lower(): code for code, info in SUPPORTED_LANGUAGES.items()
}


def _normalize_lang_code(raw: str | None) -> str:
    cleaned = (raw or "en").strip().lower()
    if cleaned in _LANG_NAME_TO_CODE:
        return _LANG_NAME_TO_CODE[cleaned]
    return cleaned.split("-")[0].split("_")[0]


def translate_texts(
    texts: list[str],
    target_lang: str,
    *,
    source_lang: str = "en",
    settings: Settings | None = None,
) -> tuple[list[str], str]:
    """Translate ``texts`` from ``source_lang`` to ``target_lang``.

    Returns ``(translated_texts, engine_used)`` where ``engine_used`` is one of
    ``"identity"``, ``"argostranslate"``, ``"llm"``, or ``"untranslated"``.
    """
    src = _normalize_lang_code(source_lang)
    tgt = _normalize_lang_code(target_lang)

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
        src, tgt,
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
        else:
            combined = trans_text or orig_line.text

        # Map translated line cleanly with line-level timing so captions stay synced.
        # Note: for non-bilingual or translated lines we turn off per-word karaoke
        # by emitting one CaptionLineWord across the line span when text changed.
        if trans_text != orig_line.text:
            words = [CaptionLineWord(text=combined, start=orig_line.start, end=orig_line.end)]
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
