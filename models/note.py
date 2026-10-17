"""Data model for a single note.

A Note is intentionally a thin, dependency-free data holder. All Qt / UI
concerns live in the ui/ package; all persistence concerns live in the
storage/ package. Keeping this module free of PySide6 imports means the
note-naming logic can be unit tested without a GUI toolkit or a display.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

# Maximum number of characters shown in a note's derived display name.
MAX_DISPLAY_NAME_LENGTH = 60

# Name used when a note has no usable first line yet.
FALLBACK_DISPLAY_NAME = "Untitled"


def derive_display_name(plain_text: str) -> str:
    """Derive the note's display name from the first line of its content.

    Rules (see project spec, section 4):
      * The name is the note's literal first line, not the first
        *non-empty* line.
      * If the first line is empty (or only whitespace), fall back to
        "Untitled".
      * Long first lines are truncated for display only; the underlying
        note content is never modified by this function.
    """
    if not plain_text:
        return FALLBACK_DISPLAY_NAME

    first_line = plain_text.splitlines()[0] if plain_text else ""
    first_line = first_line.strip()

    if not first_line:
        return FALLBACK_DISPLAY_NAME

    if len(first_line) > MAX_DISPLAY_NAME_LENGTH:
        return first_line[: MAX_DISPLAY_NAME_LENGTH - 1].rstrip() + "\u2026"

    return first_line


@dataclass
class Note:
    """A single note.

    content_html holds the rich-text representation (as produced by the
    editor widget) that is persisted and re-loaded verbatim.

    plain_text is a plain-text extraction of the same content, kept in
    sync by the application layer, and used for cheap searching and for
    deriving the display name without needing to parse HTML at read
    time.
    """

    id: Optional[int]
    content_html: str
    plain_text: str
    created_at: datetime
    modified_at: datetime
    #: Set while the note is in the Trash; ``None`` for a live note.
    deleted_at: Optional[datetime] = None

    @property
    def display_name(self) -> str:
        return derive_display_name(self.plain_text)


#: How much of a note's plain text a list row needs: its display name only
#: ever uses the first line, truncated to MAX_DISPLAY_NAME_LENGTH characters.
SUMMARY_TEXT_CHARS = 300


@dataclass
class NoteSummary:
    """The few fields the note list needs, without the (possibly huge) HTML.

    Loading full notes just to draw a list of titles pulls every picture in
    every note through memory; a summary carries only a short text prefix.
    """

    id: int
    plain_text: str  # only the first SUMMARY_TEXT_CHARS characters
    modified_at: datetime

    @property
    def display_name(self) -> str:
        return derive_display_name(self.plain_text)

    @classmethod
    def from_note(cls, note: "Note") -> "NoteSummary":
        return cls(note.id, (note.plain_text or "")[:SUMMARY_TEXT_CHARS], note.modified_at)


@dataclass
class Revision:
    """An earlier saved state of a note (see storage/notes_repository.py)."""

    id: int
    note_id: int
    content_html: str
    plain_text: str
    saved_at: datetime
    reason: str  # "auto" | "deleted" | "before-restore"

    @property
    def display_name(self) -> str:
        return derive_display_name(self.plain_text)
