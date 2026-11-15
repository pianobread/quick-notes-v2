"""Turning raw block text into the text the classifier sees (one place, used by every builder)."""
from __future__ import annotations

import re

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
