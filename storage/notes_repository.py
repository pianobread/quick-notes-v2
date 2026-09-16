"""Persistence for notes. The only module that translates between Note
objects and SQL rows.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import List, Optional

from models.note import Note
from storage.database import Database, StorageError

logger = logging.getLogger(__name__)


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _row_to_note(row) -> Note:
    return Note(
        id=row["id"],
        content_html=row["content_html"],
        plain_text=row["plain_text"],
        created_at=_parse_timestamp(row["created_at"]),
        modified_at=_parse_timestamp(row["modified_at"]),
    )


class NotesRepository:
    """CRUD + search operations for notes, backed by a Database.

    This is the sole boundary between the application layer and SQL.
    Swapping SQLite for another storage engine later only requires a new
    implementation with this same interface (spec section 10).
    """

    def __init__(self, database: Database):
        self._db = database

    def create(self, content_html: str, plain_text: str) -> Note:
        now = _format_timestamp(datetime.now(timezone.utc))
        with self._db.transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO notes (content_html, plain_text, created_at, modified_at)
                VALUES (?, ?, ?, ?)
                """,
                (content_html, plain_text, now, now),
            )
            new_id = cursor.lastrowid

        created = self.get(new_id)
        assert created is not None
        return created

    def import_note(
        self,
        content_html: str,
        plain_text: str,
        created_at: Optional[datetime] = None,
        modified_at: Optional[datetime] = None,
    ) -> Note:
        """Like create(), but lets the caller specify the original
        created/modified timestamps - used when importing a previously
        exported note so it doesn't just look freshly created."""
        now = datetime.now(timezone.utc)
        created = created_at or now
        modified = modified_at or created
        with self._db.transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO notes (content_html, plain_text, created_at, modified_at)
                VALUES (?, ?, ?, ?)
                """,
                (content_html, plain_text, _format_timestamp(created), _format_timestamp(modified)),
            )
            new_id = cursor.lastrowid

        imported = self.get(new_id)
        assert imported is not None
        return imported

    def get(self, note_id: int) -> Optional[Note]:
        cursor = self._db.connection.execute(
            "SELECT * FROM notes WHERE id = ?", (note_id,)
        )
        row = cursor.fetchone()
        return _row_to_note(row) if row else None

    def get_all(self) -> List[Note]:
        cursor = self._db.connection.execute(
            "SELECT * FROM notes ORDER BY modified_at DESC, id DESC"
        )
        return [_row_to_note(row) for row in cursor.fetchall()]

    def get_many(self, note_ids: List[int]) -> List[Note]:
        if not note_ids:
            return []
        placeholders = ",".join("?" for _ in note_ids)
        cursor = self._db.connection.execute(
            f"SELECT * FROM notes WHERE id IN ({placeholders})", tuple(note_ids)
        )
        by_id = {row["id"]: _row_to_note(row) for row in cursor.fetchall()}
        # Preserve the caller's ordering (e.g. selection order in the
        # note list) rather than whatever order SQLite happens to return.
        return [by_id[i] for i in note_ids if i in by_id]

    def update(self, note_id: int, content_html: str, plain_text: str) -> Note:
        now = _format_timestamp(datetime.now(timezone.utc))
        with self._db.transaction() as cursor:
            cursor.execute(
                """
                UPDATE notes
                SET content_html = ?, plain_text = ?, modified_at = ?
                WHERE id = ?
                """,
                (content_html, plain_text, now, note_id),
            )
            if cursor.rowcount == 0:
                raise StorageError(f"No note with id {note_id} to update.")

        updated = self.get(note_id)
        assert updated is not None
        return updated

    def delete(self, note_id: int) -> None:
        with self._db.transaction() as cursor:
            cursor.execute("DELETE FROM notes WHERE id = ?", (note_id,))

    def delete_many(self, note_ids: List[int]) -> int:
        """Delete several notes atomically in one transaction - used for
        the note list's multi-select delete. Returns the number actually
        deleted."""
        if not note_ids:
            return 0
        placeholders = ",".join("?" for _ in note_ids)
        with self._db.transaction() as cursor:
            cursor.execute(f"DELETE FROM notes WHERE id IN ({placeholders})", tuple(note_ids))
            return cursor.rowcount

    def delete_empty_notes(self) -> int:
        with self._db.transaction() as cursor:
            cursor.execute(
                """
                DELETE FROM notes
                WHERE (plain_text IS NULL OR TRIM(plain_text) = '')
                  AND (content_html IS NULL OR content_html NOT LIKE '%<img%')
                """
            )
            return cursor.rowcount

    def search(self, query: str) -> List[Note]:
        query = (query or "").strip()
        if not query:
            return self.get_all()

        like = f"%{query}%"
        cursor = self._db.connection.execute(
            """
            SELECT * FROM notes
            WHERE plain_text LIKE ?
            ORDER BY modified_at DESC, id DESC
            """,
            (like,),
        )
        return [_row_to_note(row) for row in cursor.fetchall()]
