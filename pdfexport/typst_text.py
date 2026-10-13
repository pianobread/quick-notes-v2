"""Tiny helpers for writing Typst source safely.

Every piece of user text goes into the document as a *string literal*
(``#"..."``) rather than as raw markup. A string is never interpreted, so
note text such as ``* # $ _ @ <label> = - +`` or ``//`` can't be mistaken for
Typst syntax, and quotes/dashes are not "smartened" behind the user's back.
"""
from __future__ import annotations

import re
from typing import Iterable

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def string_literal(text: str) -> str:
    """``text`` as a quoted Typst string (including the quotes)."""
    text = _CONTROL_RE.sub("", text)
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch in "  ﻿​":
            out.append(f"\\u{{{ord(ch):x}}}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def text_run(text: str) -> str:
    """Inline markup that shows ``text`` literally."""
    return f"#{string_literal(text)};"


def pt(value: float) -> str:
    """A Typst length in points, with no float noise (``12.5pt``)."""
    rounded = round(float(value), 3)
    if rounded == int(rounded):
        return f"{int(rounded)}pt"
    return f"{rounded:g}pt"


def em(value: float) -> str:
    rounded = round(float(value), 3)
    if rounded == int(rounded):
        return f"{int(rounded)}em"
    return f"{rounded:g}em"


def font_list(families: Iterable[str]) -> str:
    """A Typst ``font:`` argument value for an ordered fallback list."""
    seen = []
    for family in families:
        family = (family or "").strip()
        if family and family.lower() not in (s.lower() for s in seen):
            seen.append(family)
    return "(" + ", ".join(string_literal(f) for f in seen) + ",)"


def rgb(hex_color: str) -> str:
    return f'rgb("{hex_color}")'
