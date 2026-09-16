"""Application-level note management.

This module contains all the business logic for what a "note", "new
note", and "previous note" mean to Quick Notes. It knows nothing about
Qt widgets; the UI layer calls into it and reacts to the Note objects it
returns (spec sections 10/11: application logic must not touch UI
widgets directly, and must be usable/testable independently of the UI).
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import List, Optional

from models.note import Note
from storage.notes_repository import NotesRepository
from utils.html_text import html_to_plain_text

logger = logging.getLogger(__name__)


def _parse_optional_timestamp(value: object) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class NoteManager:
    """Owns "which note is currently open" and note CRUD/navigation.

    Previous-note navigation
    ------------------------
    Quick Notes has a single global shortcut for "go to the previous
    note" (spec section 3). Its behavior is defined here as follows:

    * There is an "anchor" note: the note the user was last
      deliberately looking at (via creating a note, opening one from
      the list, or an implicit save) *before* they started using the
      previous-note shortcut. Using the shortcut itself does not move
      the anchor.
    * The "previous note" for a given anchor is the next-older note in
      the notes list (ordered by most-recently-modified first) - i.e.
      the note that comes right after the anchor in that list. If the
      anchor is the oldest note (or no longer exists), the most
      recently modified note is used instead - which, when the anchor
      is the only note that exists, is simply the anchor itself.
    * Pressing the shortcut when the window is hidden, or when the
      currently displayed note is not already the previous note,
      navigates to the previous note and shows the window.
    * Pressing the shortcut again once the previous note is already
      being displayed and the window is already visible hides the
      window instead of navigating further. This satisfies the spec's
      "press again to hide" requirement without the shortcut endlessly
      cycling through every note in the database.

    Any other way of changing the current note (new note, opening one
    from the list) resets the anchor to that note, so the shortcut
    always means "go back one note from wherever I currently am".
    """

    def __init__(self, repository: NotesRepository):
        self._repository = repository
        self._current_note: Optional[Note] = None
        self._anchor_note_id: Optional[int] = None

    # -- current note -------------------------------------------------

    @property
    def current_note(self) -> Optional[Note]:
        return self._current_note

    def _set_current(self, note: Optional[Note], *, reset_anchor: bool) -> None:
        self._current_note = note
        if reset_anchor and note is not None:
            self._anchor_note_id = note.id

    # -- CRUD -----------------------------------------------------------

    def create_note(self) -> Note:
        """Create a brand-new, empty note and make it current."""
        note = self._repository.create(content_html="", plain_text="")
        self._set_current(note, reset_anchor=True)
        logger.info("Created new note id=%s", note.id)
        return note

    def open_note(self, note_id: int) -> Optional[Note]:
        """Open an existing note by id (e.g. from the note list)."""
        note = self._repository.get(note_id)
        if note is not None:
            self._set_current(note, reset_anchor=True)
        return note

    def save_current_note(self, content_html: str) -> Optional[Note]:
        """Persist an edit to the currently open note.

        If there is no current note (e.g. this is called before any
        note has been created), a new note is created to hold the
        content rather than silently discarding it.
        """
        plain_text = html_to_plain_text(content_html)

        if self._current_note is None:
            note = self._repository.create(content_html=content_html, plain_text=plain_text)
            self._set_current(note, reset_anchor=True)
            return note

        updated = self._repository.update(
            self._current_note.id, content_html=content_html, plain_text=plain_text
        )
        # Keep the anchor pointing at this note; editing does not move it.
        self._current_note = updated
        return updated

    def delete_note(self, note_id: int) -> None:
        self._repository.delete(note_id)
        if self._current_note is not None and self._current_note.id == note_id:
            self._current_note = None
            self._anchor_note_id = None
        logger.info("Deleted note id=%s", note_id)

    def delete_notes(self, note_ids: List[int]) -> None:
        """Delete several notes at once - used by the note list's
        multi-select delete."""
        self._repository.delete_many(note_ids)
        if self._current_note is not None and self._current_note.id in note_ids:
            self._current_note = None
            self._anchor_note_id = None
        logger.info("Deleted %d note(s): %s", len(note_ids), note_ids)

    def get_notes_by_ids(self, note_ids: List[int]) -> List[Note]:
        return self._repository.get_many(note_ids)

    def import_notes(self, entries: List[dict]) -> int:
        """Import notes from parsed export data (see
        app.application.export_notes for the schema). Malformed entries
        are skipped rather than aborting the whole batch, so one bad
        record doesn't block the rest of a real export from importing.
        Returns the number of notes actually imported."""
        imported = 0
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            content_html = entry.get("content_html")
            if not isinstance(content_html, str) or not content_html.strip():
                continue
            plain_text = html_to_plain_text(content_html)
            created_at = _parse_optional_timestamp(entry.get("created_at"))
            modified_at = _parse_optional_timestamp(entry.get("modified_at"))
            self._repository.import_note(
                content_html=content_html,
                plain_text=plain_text,
                created_at=created_at,
                modified_at=modified_at,
            )
            imported += 1
        logger.info("Imported %d note(s)", imported)
        return imported

    def get_all_notes(self) -> List[Note]:
        return self._repository.get_all()

    def search_notes(self, query: str) -> List[Note]:
        return self._repository.search(query)

    def is_current_note_empty(self) -> bool:
        """True if there is no current note or its content is completely empty."""
        if self._current_note is None:
            return True
        plain = (self._current_note.plain_text or "").strip()
        html = self._current_note.content_html or ""
        return not plain and "<img" not in html

    def clean_empty_notes(self) -> int:
        """Purge any saved empty notes from the repository."""
        return self._repository.delete_empty_notes()

    # -- previous-note navigation ----------------------------------------
    #
    # NOTE: not currently used by the UI. The Ctrl+Alt+P shortcut used to
    # call this (via application.handle_previous_note_shortcut), but that
    # meant showing the window again after hiding it could bring back a
    # *different*, older note instead of the one just being worked on -
    # confusing in practice. The shortcut is now a plain show/hide toggle
    # (application.handle_toggle_window_shortcut) that never changes which
    # note is open. This logic is left in place, fully tested, in case
    # note-cycling is wanted again later as an explicit, separate feature.

    def compute_previous_note(self) -> Optional[Note]:
        """Return the note that the previous-note shortcut should show.

        Pure/query-only: does not change any state. Exposed separately
        from navigate_to_previous_note() so it can be unit tested and so
        callers can check "what would happen" before deciding whether to
        navigate or hide.
        """
        notes = self._repository.get_all()
        if not notes:
            return None

        anchor_id = self._anchor_note_id
        if anchor_id is None:
            # Nothing has been opened yet this session; "previous" is
            # simply the most recently modified note.
            return notes[0]

        for index, note in enumerate(notes):
            if note.id == anchor_id:
                if index + 1 < len(notes):
                    return notes[index + 1]
                # Anchor is the oldest note (possibly the only note);
                # there is nothing older to go back to, so fall back to
                # the most recently modified note - which, if the anchor
                # is the only note in existence, is the anchor itself.
                # Showing "the one note there is" is more useful than
                # showing nothing.
                return notes[0]

        # Anchor no longer exists (e.g. it was deleted); fall back to
        # the most recently modified note.
        return notes[0]

    def navigate_to_previous_note(self) -> Optional[Note]:
        """Move to the previous note, without touching the anchor."""
        target = self.compute_previous_note()
        if target is not None:
            self._current_note = target
        return target

    def is_showing_previous_note(self) -> bool:
        """True if the currently open note already *is* what the
        previous-note shortcut would navigate to."""
        if self._current_note is None:
            return False
        target = self.compute_previous_note()
        return target is not None and target.id == self._current_note.id
