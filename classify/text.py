"""Turning raw block text into the text the classifier sees (one place, used by every builder)."""
from __future__ import annotations

import re
from typing import List, Tuple

OBJECT_CHAR = "￼"           # inline equations and pictures in a Qt block
CHECKBOX_CHARS = "☐☑"  # the editor's ☐ and ☑

_WS = re.compile(r"\s+")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")


def clean_text(raw: str) -> str:
    """Remove inline-object characters and checkbox glyphs, collapse whitespace."""
    text = raw.replace(OBJECT_CHAR, " ")
    for ch in CHECKBOX_CHARS:
        text = text.replace(ch, " ")
    return _WS.sub(" ", text).strip()


def is_mostly_latin(text: str, minimum: float = 0.6) -> bool:
    """True if at least ``minimum`` of the letters are Latin (English-only prototype).
    Text without letters counts as not classifiable."""
    letters = _LETTER.findall(text)
    if not letters:
        return False
    latin = sum(1 for ch in letters if _LATIN.match(ch))
    return latin / len(letters) >= minimum


def clean_text_mapped(raw: str) -> Tuple[str, List[int]]:
    """Like :func:`clean_text`, plus ``offsets``: ``offsets[i]`` is the index in ``raw`` of
    the character that became ``clean[i]``. Needed to paint a span found in the cleaned text
    back onto the editor's document (object characters, checkbox glyphs and collapsed
    whitespace make the two coordinate systems differ). ``clean_text_mapped(raw)[0]``
    always equals ``clean_text(raw)``."""
    out: List[str] = []
    offsets: List[int] = []
    pending_space = -1
    for index, ch in enumerate(raw):
        if ch == OBJECT_CHAR or ch in CHECKBOX_CHARS or ch.isspace():
            if out and pending_space < 0:
                pending_space = index
            continue
        if pending_space >= 0:
            out.append(" ")
            offsets.append(pending_space)
            pending_space = -1
        out.append(ch)
        offsets.append(index)
    return "".join(out), offsets


def clean_range_to_raw(offsets: List[int], start: int, end: int) -> Tuple[int, int]:
    """Map a ``[start, end)`` range of the cleaned text to a range of the raw text."""
    if not offsets or start >= end:
        return 0, 0
    return offsets[start], offsets[end - 1] + 1
