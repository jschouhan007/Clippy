"""Censor / compliance layer (clean-room).

Turns "must not be seen or heard" intent into concrete, testable pieces:

* :func:`mask_text` / :func:`mask_word` - mask profanity/PII in caption text. The
  matching is **accent-insensitive** (``é`` matches ``e``), **CJK-safe** (a run of
  CJK characters is one token and is masked whole) and **emoji-safe** (a leading
  emoji cluster is never split because it is not a ``\\w`` character). Overlapping
  matches are unioned, so masking is deterministic and idempotent.
* :func:`detect_censor_word_indices` - find which caption words within a line are
  banned.
* :func:`bleep_spans_from_cues` / :func:`merge_spans` - reduce the scene's
  :class:`~viralcut.fx.contracts.BleepCue`\\ s into merged ``(start, end)`` spans
  that both the audio bleep and the visual mask consume.

Pure and dependency-free (stdlib only); no FFmpeg, no file I/O.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from viralcut.fx.contracts import FxCue
from viralcut.fx.kinds import FxCueKind

__all__ = [
    "CENSOR_VERSION",
    "MASK_CHAR",
    "CensorSpan",
    "bleep_spans_from_cues",
    "detect_censor_word_indices",
    "fold_token",
    "mask_text",
    "mask_word",
    "merge_spans",
]

#: Version of the censoring policy (bumped when output changes).
CENSOR_VERSION = "1.0"

#: Character used to hide a banned character.
MASK_CHAR = "*"

#: Minimum folded length before substring containment is trusted (avoids masking
#: one-letter stop words such as "a" inside "bad").
_MIN_MATCH_LEN = 2

_WORD_RE = re.compile(r"\w+", re.UNICODE)


def fold_token(text: str) -> str:
    """Return a match key for ``text``: casefolded with combining marks removed.

    ``"Café"`` -> ``"cafe"``; CJK is unchanged (no combining marks); emoji are
    left untouched (callers match only on ``\\w`` runs).
    """
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.casefold()


@dataclass(frozen=True)
class CensorSpan:
    """A time span (clip-local seconds) that must be masked."""

    start: float
    end: float
    reason: str = "bleep"


def _display_width(text: str) -> int:
    """Return the terminal display width of ``text``.

    East-Asian wide/fullwidth characters count as two columns and everything else
    as one, so masking a CJK run hides its full visual footprint (``"禁止"`` -> 4).
    """
    return sum(
        2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text
    )


def mask_word(word: str, *, keep_first: bool = False, mask: str = MASK_CHAR) -> str:
    """Mask the ``\\w`` body of ``word`` while preserving any emoji/punct affixes.

    ``"😀hello"`` -> ``"😀*****"``; ``"café"`` -> ``"****"`` (or ``"c***"`` when
    ``keep_first`` is set). The number of mask characters follows the *display*
    width of the token, so a wide CJK run is hidden with two asterisks per
    character (``"禁止"`` -> ``"****"``). Single-character tokens are returned
    unchanged when ``keep_first`` is on, so a lone ``"a"`` never loses its only
    letter.
    """
    match = _WORD_RE.search(word)
    if match is None:
        return word
    prefix = word[: match.start()]
    token = match.group()
    suffix = word[match.end() :]
    if keep_first:
        if len(token) <= 1:
            return word
        masked = token[0] + mask * (_display_width(token) - _display_width(token[0]))
    else:
        masked = mask * _display_width(token)
    return f"{prefix}{masked}{suffix}"


def mask_text(
    text: str,
    banned: Iterable[str],
    *,
    keep_first: bool = False,
    mask: str = MASK_CHAR,
) -> str:
    """Return ``text`` with every banned word masked.

    Matching is done on folded tokens with substring containment so CJK phrases
    and partially-matching words are caught; over-masking a whole token is
    deliberate (a censoring layer must fail safe). Non-``\\w`` content - emoji,
    punctuation, whitespace - is always preserved verbatim.
    """
    banned_folded = [key for key in (fold_token(item) for item in banned) if key]
    if not banned_folded or not text:
        return text

    pieces: list[str] = []
    last = 0
    changed = False
    for match in _WORD_RE.finditer(text):
        token = match.group()
        folded = fold_token(token)
        if len(folded) < _MIN_MATCH_LEN:
            continue
        hit = any(
            (key in folded or folded in key)
            and len(folded) >= _MIN_MATCH_LEN
            and len(key) >= _MIN_MATCH_LEN
            for key in banned_folded
        )
        if not hit:
            continue
        pieces.append(text[last : match.start()])
        pieces.append(mask_word(token, keep_first=keep_first, mask=mask))
        last = match.end()
        changed = True

    if not changed:
        return text
    pieces.append(text[last:])
    return "".join(pieces)


def detect_censor_word_indices(words: Sequence[str], banned: Iterable[str]) -> list[int]:
    """Return the indices of ``words`` that match any banned entry."""
    banned_folded = [
        key
        for key in (fold_token(item) for item in banned)
        if key and len(key) >= _MIN_MATCH_LEN
    ]
    if not banned_folded:
        return []
    hits: list[int] = []
    for index, word in enumerate(words):
        folded = fold_token(word)
        if len(folded) < _MIN_MATCH_LEN:
            continue
        if any(key in folded or folded in key for key in banned_folded):
            hits.append(index)
    return hits


def merge_spans(spans: Iterable[CensorSpan]) -> list[CensorSpan]:
    """Return ``spans`` sorted and merged where they touch or overlap."""
    ordered = sorted(spans, key=lambda span: (span.start, span.end))
    merged: list[CensorSpan] = []
    for span in ordered:
        if merged and span.start <= merged[-1].end:
            previous = merged[-1]
            merged[-1] = CensorSpan(
                previous.start, max(previous.end, span.end), previous.reason
            )
        else:
            merged.append(CensorSpan(span.start, span.end, span.reason))
    return merged


def bleep_spans_from_cues(cues: Sequence[FxCue], *, min_duration: float = 0.05) -> list[CensorSpan]:
    """Derive merged bleep spans from every :class:`BleepCue` in ``cues``.

    A span-kind bleep uses its ``end``; an instant bleep (``end is None``) gets a
    minimum duration so a very short tone is still audible/visible.
    """
    spans: list[CensorSpan] = []
    for cue in cues:
        if cue.kind != FxCueKind.BLEEP:
            continue
        end = cue.end if cue.end is not None else cue.start + min_duration
        if end - cue.start < min_duration:
            end = cue.start + min_duration
        spans.append(CensorSpan(cue.start, end, "bleep"))
    return merge_spans(spans)
