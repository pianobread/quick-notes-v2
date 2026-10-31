"""Application-level note management.

This module contains all the business logic for what a "note", "new
note", and "previous note" mean to Quick Notes. It knows nothing about
Qt widgets; the UI layer calls into it and reacts to the Note objects it
returns (spec sections 10/11: application logic must not touch UI
widgets directly, and must be usable/testable independently of the UI).
"""
from __future__ import annotations

import logging
import uuid
from typing import List, Optional
from datetime import datetime

from models.note import Note, NoteSummary
from storage.bundle import import_note_dedup
from storage.content_rules import is_blank
from storage.notes_repository import NoteNotFoundError, NotesRepository
from utils.html_text import html_to_plain_text

logger = logging.getLogger(__name__)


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

        try:
            updated = self._repository.update(
                self._current_note.id, content_html=content_html, plain_text=plain_text
            )
        except NoteNotFoundError:
            # The open note vanished underneath us. Never drop what the user
            # typed: store it as a new note instead.
            logger.warning(
                "Note id=%s no longer exists; saving its content as a new note",
                self._current_note.id,
            )
            note = self._repository.create(content_html=content_html, plain_text=plain_text)
            self._set_current(note, reset_anchor=True)
            return note
        # Keep the anchor pointing at this note; editing does not move it.
        self._current_note = updated
        return updated

    def modify_note_html(self, note_id: int, transform) -> Optional[Note]:
        """Rewrite one stored note with ``transform(content_html) -> new html`` (or None for "no change").

        For work that finishes after the person has moved on to another note (a diagram editor that
        was left open). It is an ordinary edit: it gets a modified time and may make a history entry.
        Returns the updated note, or None if the note is gone or ``transform`` declined.
        """
        note = self._repository.get(note_id)
        if note is None:
            return None
        new_html = transform(note.content_html)
        if new_html is None or new_html == note.content_html:
            return None
        try:
            updated = self._repository.update(note_id, content_html=new_html, plain_text=html_to_plain_text(new_html))
        except NoteNotFoundError:
            return None
        if self._current_note is not None and self._current_note.id == note_id:
            self._current_note = updated
        return updated

    def delete_note(self, note_id: int) -> None:
        self._repository.delete(note_id)
        if self._current_note is not None and self._current_note.id == note_id:
            self._current_note = None
            self._anchor_note_id = None
        logger.info("Deleted note id=%s", note_id)

    def delete_notes(self, note_ids: List[int]) -> None:
        """Delete several notes at once - used by the note list's multi-select delete."""
        self._repository.delete_many(note_ids)
        if self._current_note is not None and self._current_note.id in note_ids:
            self._current_note = None
            self._anchor_note_id = None
        logger.info("Deleted %d note(s): %s", len(note_ids), note_ids)

    def get_notes_by_ids(self, note_ids: List[int]) -> List[Note]:
        return self._repository.get_many(note_ids)

    def import_notes(self, entries: List[dict]) -> int:
        """Import notes from parsed export data. Returns number of notes imported."""
        imported = 0
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            content_html = entry.get("content_html")
            if not isinstance(content_html, str) or not content_html.strip():
                continue
            created_at = None
            modified_at = None
            if isinstance(entry.get("created_at"), str):
                try:
                    created_at = datetime.fromisoformat(entry["created_at"])
                except ValueError:
                    pass
            if isinstance(entry.get("modified_at"), str):
                try:
                    modified_at = datetime.fromisoformat(entry["modified_at"])
                except ValueError:
                    pass
            raw_uuid = entry.get("uuid")
            try:
                note_uuid = str(uuid.UUID(raw_uuid)) if isinstance(raw_uuid, str) else None
            except ValueError:
                note_uuid = None
            outcome = import_note_dedup(self._repository, content_html, created_at, modified_at, note_uuid)
            if outcome == "skipped":
                continue  # already here, unchanged
            imported += 1
        logger.info("Imported %d note(s)", imported)
        return imported

    def get_all_notes(self) -> List[Note]:
        return self._repository.get_all()

    def get_note_summaries(self) -> List[NoteSummary]:
        """Light list rows (no HTML) for the note list."""
        return self._repository.get_summaries()

    def search_note_summaries(self, query: str) -> List[NoteSummary]:
        return self._repository.search_summaries(query)

    def search_notes(self, query: str) -> List[Note]:
        return self._repository.search(query)

    def is_current_note_empty(self) -> bool:
        """True if there is no current note or its content is completely empty."""
        if self._current_note is None:
            return True
        return is_blank(self._current_note.content_html, self._current_note.plain_text)

    def clean_empty_notes(self) -> int:
        """Purge saved empty notes, never touching the note that is open."""
        keep = [self._current_note.id] if self._current_note is not None else []
        return self._repository.delete_empty_notes(exclude_ids=keep)

    # -- previous-note navigation ----------------------------------------

    def compute_previous_note(self) -> Optional[Note]:
        """Return the note that the previous-note shortcut should show.

        Pure/query-only: does not change any state. Exposed separately
        from navigate_to_previous_note() so it can be unit tested and so
        callers can check "what would happen" before deciding whether to
        navigate or hide.
        """
        notes = self._repository.get_summaries()  # ids only matter here
        if not notes:
            return None

        anchor_id = self._anchor_note_id
        target_id = notes[0].id
        if anchor_id is not None:
            for index, note in enumerate(notes):
                if note.id == anchor_id:
                    # The next-older note; if the anchor is the oldest (or the
                    # only) note, fall back to the most recently modified one -
                    # which for a single note is the anchor itself. If the
                    # anchor no longer exists the loop finds nothing and the
                    # most recently modified note is used.
                    if index + 1 < len(notes):
                        target_id = notes[index + 1].id
                    break
        # Nothing opened yet this session: "previous" is the most recent note.
        return self._repository.get(target_id)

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
