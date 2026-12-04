"""AI Social Media Metadata Generator (Titles, Hooks, Captions, Hashtags).

Generates high-CTR titles, sticky on-screen hook overlays, descriptions, and
trending hashtags for short-form clips (TikTok, YouTube Shorts, Reels).

Uses the configured LLM (e.g. Groq openai/gpt-oss-120b) with guaranteed schema
validation and deterministic offline heuristic fallback.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from viralcut.core.config import Settings
from viralcut.core.logging import get_logger

__all__ = ["SocialMetadata", "generate_social_metadata"]

_logger = get_logger("intelligence.metadata")

_SYSTEM_PROMPT = (
    "You are an elite short-form video strategist and copywriter for YouTube Shorts, "
    "TikTok, and Instagram Reels. Your output must be compelling, high-converting, "
    "and strictly valid JSON matching the requested schema."
)

_USER_PROMPT_TEMPLATE = """
Analyze the following video clip transcript:
\"\"\"{transcript_text}\"\"\"

Generate high-performance viral metadata tailored for short-form video:
1. "titles": Exactly 3 catchy, high-CTR viral titles (under 60 characters each, using curiosity, authority, or contrarian hooks).
2. "hook_overlay": 1 punchy on-screen text hook to show during the first 2-3 seconds (under 8 words, bold/high impact).
3. "description": 1 engaging caption with a natural call to action (under 250 characters).
4. "hashtags": An array of 6-8 trending and topic-relevant hashtags (e.g., ["#shorts", "#viral", ...]).

Return ONLY valid JSON matching this schema:
{{
  "titles": ["title1", "title2", "title3"],
  "hook_overlay": "TEXT HERE",
  "description": "caption here",
  "hashtags": ["#tag1", "#tag2", ...]
}}
"""


class SocialMetadata(BaseModel):
    """Viral social metadata for a short-form clip."""

    titles: list[str] = Field(default_factory=list)
    hook_overlay: str = ""
    description: str = ""
    hashtags: list[str] = Field(default_factory=list)
    model: str = "heuristic-fallback"


def _heuristic_metadata(transcript_text: str) -> SocialMetadata:
    """Generate deterministic metadata without LLM (offline safe)."""
    clean = re.sub(r"\s+", " ", transcript_text).strip()
    words = clean.split()
    first_words = " ".join(words[:6]).upper() if words else "MUST WATCH!"
    snippet = " ".join(words[:18])

    return SocialMetadata(
        titles=[
            f"Why You Need to Know This: {snippet[:35]}..." if len(snippet) > 35 else f"Key Insight: {snippet}",
            f"The Secret to {words[0].capitalize() if words else 'Success'}",
            "Watch This Before It's Too Late",
        ],
        hook_overlay=first_words,
        description=f"{clean[:180]}... Follow for more daily insights! 👇",
        hashtags=["#shorts", "#viral", "#trending", "#fyp", "#mindset", "#learn"],
        model="heuristic-fallback",
    )


def generate_social_metadata(
    transcript_text: str,
    settings: Settings,
    *,
    provider: str | None = None,
    model: str | None = None,
    timeout: float = 30.0,
) -> SocialMetadata:
    """Generate viral social metadata using configured LLM or heuristic fallback."""
    text = (transcript_text or "").strip()
    if not text:
        return _heuristic_metadata("No speech detected.")

    if settings.local_only:
        _logger.info("Social metadata: using offline heuristic generator (local_only=True)")
        return _heuristic_metadata(text)

    # Resolve target provider and credentials
    target_provider = provider or settings.llm_provider
    if target_provider == "none" and not settings.openrouter_api_key:
        _logger.info("Social metadata: using offline heuristic generator")
        return _heuristic_metadata(text)

    # Determine whether to use OpenRouter (e.g. NVIDIA Nemotron) or OpenAI-compatible (Groq)
    use_openrouter = (
        target_provider == "openrouter"
        or (model and "nemotron" in model.lower())
        or (not settings.llm_api_key and bool(settings.openrouter_api_key))
    )

    if use_openrouter and settings.openrouter_api_key:
        base_url = (settings.openrouter_base_url or "https://openrouter.ai/api/v1").rstrip("/")
        api_key = settings.openrouter_api_key
        target_model = model or settings.openrouter_model
        extra_headers = {"HTTP-Referer": "https://viralcut.ai", "X-Title": "ViralCut AI"}
    elif target_provider == "ollama":
        raw_ollama = (settings.llm_base_url or "http://127.0.0.1:11434").rstrip("/")
        base_url = raw_ollama if raw_ollama.endswith("/v1") else f"{raw_ollama}/v1"
        api_key = settings.llm_api_key or "ollama"
        target_model = model or settings.llm_model or "llama3.1:8b"
        extra_headers = {}
    elif settings.llm_api_key:
        base_url = (settings.llm_base_url or "https://api.groq.com/openai/v1").rstrip("/")
        api_key = settings.llm_api_key
        target_model = model or settings.llm_model or "openai/gpt-oss-120b"
        extra_headers = {}
    else:
        return _heuristic_metadata(text)

    try:
        import httpx

        url = f"{base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": target_model,
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": _USER_PROMPT_TEMPLATE.format(transcript_text=text[:1500])},
            ],
        }
        # Only include response_format if not nemotron (some OpenRouter models don't need strict flag)
        if "nemotron" not in target_model.lower():
            payload["response_format"] = {"type": "json_object"}

        headers = {"Authorization": f"Bearer {api_key}", **extra_headers}

        _logger.info("Generating social metadata via %s (%s)", base_url, target_model)
        with httpx.Client(timeout=timeout) as client:
            response = client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()

        content = data["choices"][0]["message"]["content"]
        # Extract json block if surrounded by markdown code fences
        stripped = content.strip()
        if "```" in stripped:
            start_bracket = stripped.find("{")
            end_bracket = stripped.rfind("}")
            if start_bracket != -1 and end_bracket != -1:
                stripped = stripped[start_bracket : end_bracket + 1]
        parsed = json.loads(stripped)
        if not isinstance(parsed, dict):
            raise ValueError("LLM response JSON must be an object.")
        raw_titles = parsed.get("titles")
        if not isinstance(raw_titles, list) or not all(isinstance(t, str) and t.strip() for t in raw_titles):
            raise ValueError("LLM response missing non-empty string list 'titles'.")
        raw_desc = parsed.get("description")
        if not isinstance(raw_desc, str) or not raw_desc.strip():
            raise ValueError("LLM response missing non-empty 'description'.")
        raw_tags = parsed.get("hashtags", [])
        if not isinstance(raw_tags, list):
            raise ValueError("LLM response 'hashtags' must be a list.")

        return SocialMetadata.model_validate(
            {
                "titles": [t.strip() for t in raw_titles][:5],
                "hook_overlay": str(parsed.get("hook_overlay", "")).strip(),
                "description": raw_desc.strip(),
                "hashtags": [
                    tag.strip() if str(tag).strip().startswith("#") else f"#{str(tag).strip()}"
                    for tag in raw_tags
                    if str(tag).strip()
                ],
                "model": target_model,
            }
        )
    except Exception as exc:
        # If primary failed and openrouter was not tried, try openrouter before heuristic
        if not use_openrouter and settings.openrouter_api_key:
            _logger.warning("Primary LLM metadata failed (%s); trying OpenRouter (NVIDIA Nemotron)", exc)
            return generate_social_metadata(
                text, settings, provider="openrouter", model=settings.openrouter_model, timeout=timeout
            )
        _logger.warning("LLM metadata generation failed (%s); using heuristic fallback", exc)
        return _heuristic_metadata(text)
