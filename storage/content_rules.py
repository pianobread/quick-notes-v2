"""Rules about what a note's content means, defined once.

A note is *blank* when it has no text and no embedded object. Blank notes are
erased rather than trashed and get no history, so a wrong answer here deletes
user data. That is why this rule lives in exactly one place: the repository,
the SQL clean-up, the note manager and the legacy importer all use it.

Qt's HTML round-trip keeps only ``<img src alt title width height>`` and
links (the storage plan, section 3.2), so today every embedded object
(pictures, equations, and the planned ``component://`` and ``asset://``
placeholders) is an ``<img>``. A table is the other kind: it has no text of
its own when its cells are empty, but it is something the user made, so
``<table`` counts too. The remaining markers are belt and braces: when
unsure, a note counts as *not* blank, which fails in the safe direction.
"""
from __future__ import annotations

from typing import Optional

#: Lower-case substrings that mean "this HTML embeds an object". To teach the
#: app about a new kind of embedded object, add its marker here and nowhere else.
EMBEDDED_OBJECT_MARKERS = ("<img", "<object", "<embed", "<svg", "<table")


def has_embedded_object(content_html: Optional[str]) -> bool:
    html = (content_html or "").lower()
    return any(marker in html for marker in EMBEDDED_OBJECT_MARKERS)


def is_blank(content_html: Optional[str], plain_text: Optional[str]) -> bool:
    """True only if there is no visible text and no embedded object."""
    return not (plain_text or "").strip() and not has_embedded_object(content_html)


def sql_has_embedded_object(column: str = "content_html") -> str:
    """SQL condition that is true when ``column`` embeds an object.

    Built from the same markers as :func:`has_embedded_object`. SQLite's LIKE
    is case-insensitive for ASCII, matching the lower-casing above. The
    markers are constants, never user input, so formatting them in is safe.
    """
    return "(" + " OR ".join(f"{column} LIKE '%{m}%'" for m in EMBEDDED_OBJECT_MARKERS) + ")"
