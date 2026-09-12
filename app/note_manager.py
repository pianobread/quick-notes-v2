"""Application-level note management."""
from __future__ import annotations

import logging
from typing import List, Optional

from models.note import Note
from storage.notes_repository import NotesRepository
from utils.html_text import html_to_plain_text

logger = logging.getLogger(__name__)


class NoteManager:
    def __init__(self, repository: NotesRepository):
        self._repository = repository
        self._current_note: Optional[Note] = None
        self._anchor_note_id: Optional[int] = None

    @property
    def current_note(self) -> Optional[Note]:
        return self._current_note

    def _set_current(self, note: Optional[Note], *, reset_anchor: bool) -> None:
        self._current_note = note
        if reset_anchor and note is not None:
            self._anchor_note_id = note.id

    def create_note(self) -> Note:
        note = self._repository.create(content_html="", plain_text="")
        self._set_current(note, reset_anchor=True)
        logger.info("Created new note id=%s", note.id)
        return note

    def open_note(self, note_id: int) -> Optional[Note]:
        note = self._repository.get(note_id)
        if note is not None:
            self._set_current(note, reset_anchor=True)
        return note

    def save_current_note(self, content_html: str) -> Optional[Note]:
        plain_text = html_to_plain_text(content_html)

        if self._current_note is None:
            note = self._repository.create(content_html=content_html, plain_text=plain_text)
            self._set_current(note, reset_anchor=True)
            return note

        updated = self._repository.update(
            self._current_note.id, content_html=content_html, plain_text=plain_text
        )
        self._current_note = updated
        return updated

    def delete_note(self, note_id: int) -> None:
        self._repository.delete(note_id)
        if self._current_note is not None and self._current_note.id == note_id:
            self._current_note = None
            self._anchor_note_id = None
        logger.info("Deleted note id=%s", note_id)

    def get_all_notes(self) -> List[Note]:
        return self._repository.get_all()

    def search_notes(self, query: str) -> List[Note]:
        return self._repository.search(query)

    def compute_previous_note(self) -> Optional[Note]:
        notes = self._repository.get_all()
        if not notes:
            return None

        anchor_id = self._anchor_note_id
        if anchor_id is None:
            return notes[0]

        for index, note in enumerate(notes):
            if note.id == anchor_id:
                if index + 1 < len(notes):
                    return notes[index + 1]
                return notes[0]

        return notes[0]

    def navigate_to_previous_note(self) -> Optional[Note]:
        target = self.compute_previous_note()
        if target is not None:
            self._current_note = target
        return target

    def is_showing_previous_note(self) -> bool:
        if self._current_note is None:
            return False
        target = self.compute_previous_note()
        return target is not None and target.id == self._current_note.id
