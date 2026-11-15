"""Builds :class:`BlockInfo` from the markdown-ish label files (``# ``, ``- ``, ``- [ ]``,
``**bold**``). The Qt builder lives in ``ui/classifier_adapter.py``; a parity test keeps
the two in agreement."""
from __future__ import annotations

import re
from typing import List, Sequence

from classify.text import clean_text
from classify.types import BlockInfo

_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_CHECKBOX = re.compile(r"^[-*]\s+\[[ xX]\]\s+(.*)$")
_BULLET = re.compile(r"^(?:[-*+]|\d+[.)])\s+(.*)$")
_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _NON_SPACE(text: str) -> str:
    return "".join(text.split())


def from_markup(lines: Sequence[str]) -> List[BlockInfo]:
    """One BlockInfo per non-empty line. Blocks whose cleaned text is empty are skipped
    but still count for position, like blank paragraphs in the editor."""
    parsed = []
    for raw in lines:
        line = raw.rstrip("\n")
        if not line.strip():
            continue
        heading = 0
        checkbox = False
        list_item = False
        body = line.strip()
        m = _HEADING.match(body)
        if m:
            heading = len(m.group(1))
            body = m.group(2)
        else:
            m = _CHECKBOX.match(body)
            if m:
                checkbox = True
                list_item = True
                body = m.group(1)
            else:
                m = _BULLET.match(body)
                if m:
                    list_item = True
                    body = m.group(1)
        bold_chars = sum(len(_NON_SPACE(b)) for b in _BOLD.findall(body))
        plain = _BOLD.sub(lambda mo: mo.group(1), body)
        text = clean_text(plain)
        if not text:
            continue
        visible = len(_NON_SPACE(text))
        fraction = min(bold_chars / visible, 1.0) if visible else 0.0
        # A heading is bold in the editor (set_heading), so it counts as bold there.
        if heading:
            fraction = 1.0
        parsed.append((text, heading, fraction, list_item, checkbox))
    n = len(parsed)
    return [
        BlockInfo(text=t, heading=h, bold_fraction=f, bold_any=f > 0.0,
                  list_item=li, checkbox=cb, pos=i, n_in_note=n)
        for i, (t, h, f, li, cb) in enumerate(parsed)
    ]
