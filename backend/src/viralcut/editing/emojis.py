"""Contextual emoji annotation and power-word emphasis for short-form captions.

Inspired by SupoClip and OpusClip, this module deterministically matches spoken
keywords to contextual emojis and highlights power words to elevate viewer retention.
All operations are local, deterministic, and rate-limited to avoid visual clutter.
"""

from __future__ import annotations

import re
from typing import Sequence

from viralcut.editing.captions import CaptionLineWord

__all__ = [
    "EMOJI_KEYWORD_MAP",
    "POWER_WORDS",
    "annotate_words_with_emojis",
    "is_power_word",
    "normalize_word_token",
]

# Curated keyword -> emoji mapping. Tasteful, high-retention cues.
EMOJI_KEYWORD_MAP: dict[str, str] = {
    # Wealth, money, business
    "money": "💰",
    "cash": "💵",
    "dollar": "💵",
    "dollars": "💵",
    "rich": "🤑",
    "wealth": "💰",
    "wealthy": "💰",
    "millionaire": "🤑",
    "billionaire": "🤑",
    "million": "💰",
    "billion": "💰",
    "profit": "📈",
    "revenue": "📈",
    "income": "💵",
    "salary": "💸",
    "price": "🏷️",
    "cost": "💲",
    "free": "🆓",
    "invest": "📊",
    "investment": "📊",
    "investing": "📊",
    "stock": "📈",
    "stocks": "📈",
    "crypto": "🪙",
    "bitcoin": "₿",
    "business": "💼",
    "company": "🏢",
    "startup": "🚀",
    "deal": "🤝",
    "sale": "🛒",
    "buy": "🛒",
    "sell": "💸",
    "bank": "🏦",
    "debt": "💳",
    # Success, achievement, winning
    "growth": "📈",
    "grow": "📈",
    "growing": "📈",
    "scale": "📊",
    "success": "🏆",
    "successful": "🏆",
    "win": "🏆",
    "winning": "🏆",
    "winner": "🥇",
    "won": "🏆",
    "goal": "🎯",
    "goals": "🎯",
    "target": "🎯",
    "achieve": "✅",
    "result": "✅",
    "results": "✅",
    "best": "🥇",
    "first": "🥇",
    "top": "⬆️",
    "champion": "🏆",
    "boost": "🚀",
    "rocket": "🚀",
    # Knowledge, insight, mindset
    "idea": "💡",
    "ideas": "💡",
    "think": "🤔",
    "thinking": "🤔",
    "thought": "💭",
    "smart": "🧠",
    "genius": "🧠",
    "brain": "🧠",
    "mind": "🧠",
    "learn": "📚",
    "learning": "📚",
    "study": "📚",
    "school": "🎓",
    "knowledge": "🧠",
    "secret": "🤫",
    "truth": "💯",
    "fact": "📌",
    "facts": "💯",
    "focus": "🎯",
    "question": "❓",
    "answer": "💡",
    # Emotion, excitement, shock
    "love": "❤️",
    "loved": "❤️",
    "heart": "❤️",
    "amazing": "🤩",
    "incredible": "🤯",
    "insane": "🤯",
    "crazy": "🤯",
    "wow": "😮",
    "shocking": "😱",
    "scary": "😱",
    "fear": "😱",
    "happy": "😄",
    "fire": "🔥",
    "hot": "🔥",
    "lit": "🔥",
    "cool": "😎",
    "perfect": "👌",
    "power": "⚡",
    "strong": "💪",
    "energy": "⚡",
    "stop": "✋",
    "warning": "⚠️",
    "danger": "⚠️",
    "boom": "💥",
    # Time, urgency
    "time": "⏰",
    "today": "📅",
    "tomorrow": "📅",
    "now": "⏰",
    "fast": "⚡",
    "quick": "⚡",
    "quickly": "⚡",
    "instantly": "⚡",
    "future": "🔮",
    "deadline": "⏳",
    # Tech, AI, media
    "ai": "🤖",
    "robot": "🤖",
    "tech": "💻",
    "technology": "💻",
    "computer": "💻",
    "phone": "📱",
    "internet": "🌐",
    "code": "👨‍💻",
    "video": "🎬",
    "movie": "🎬",
    "game": "🎮",
    "games": "🎮",
    "key": "🔑",
    "world": "🌍",
}

# Words that should receive visual emphasis in styling
POWER_WORDS: set[str] = {
    "never",
    "always",
    "everything",
    "nothing",
    "everyone",
    "nobody",
    "anyone",
    "best",
    "worst",
    "most",
    "biggest",
    "huge",
    "massive",
    "tiny",
    "every",
    "only",
    "first",
    "last",
    "free",
    "now",
    "today",
    "instantly",
    "secret",
    "truth",
    "fact",
    "literally",
    "actually",
    "exactly",
    "must",
    "need",
    "stop",
    "warning",
    "danger",
    "key",
    "important",
    "remember",
    "mistake",
    "wrong",
    "right",
    "perfect",
    "ultimate",
    "powerful",
    "insane",
    "crazy",
    "incredible",
    "amazing",
    "shocking",
    "viral",
    "million",
    "billion",
    "zero",
}

_NORMALIZE_RE = re.compile(r"[^a-z0-9]+")


def normalize_word_token(text: str) -> str:
    """Lowercase and strip punctuation from a spoken word."""
    return _NORMALIZE_RE.sub("", (text or "").lower())


def is_power_word(text: str) -> bool:
    """Return True if word is in the curated power/emphasis vocabulary."""
    norm = normalize_word_token(text)
    return norm in POWER_WORDS


def annotate_words_with_emojis(
    words: Sequence[CaptionLineWord],
    *,
    rate_limit_words: int = 3,
) -> list[CaptionLineWord]:
    """Annotate words with contextual emojis, respecting a minimum word gap between emojis.

    Args:
        words: List of CaptionLineWord instances.
        rate_limit_words: Minimum number of words that must elapse before another emoji is added.

    Returns:
        New list of CaptionLineWord instances with contextual emojis attached.
    """
    annotated: list[CaptionLineWord] = []
    words_since_emoji = rate_limit_words

    for word in words:
        raw_text = word.text.strip()
        norm = normalize_word_token(raw_text)

        # Check direct match or singular form (e.g. dollars -> dollar)
        emoji = EMOJI_KEYWORD_MAP.get(norm)
        if not emoji and norm.endswith("s") and len(norm) > 3:
            emoji = EMOJI_KEYWORD_MAP.get(norm[:-1])

        if emoji and words_since_emoji >= rate_limit_words:
            new_text = f"{raw_text} {emoji}"
            words_since_emoji = 0
        else:
            new_text = raw_text
            words_since_emoji += 1

        annotated.append(
            CaptionLineWord(
                text=new_text,
                start=word.start,
                end=word.end,
            )
        )

    return annotated
