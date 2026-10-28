"""Persistence for notes. The only module that translates between Note
objects and SQL rows.
"""
from __future__ import annotations

import logging
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Sequence

from models.note import SUMMARY_TEXT_CHARS, Note, NoteSummary, Revision
from storage.content_rules import is_blank, sql_has_embedded_object
from storage import catalog
from storage.database import Database, StorageError
from storage.refs import extract_manifest_hashes

logger = logging.getLogger(__name__)


class NoteNotFoundError(StorageError):
    """The note being updated no longer exists (for example it was removed
    by another action). Callers can recover by re-creating the note from
    the content they hold rather than losing it."""


def _parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


#: A new history entry is stored at most this often per note while editing.
REVISION_MIN_INTERVAL = timedelta(minutes=5)
#: Deleted notes stay in the Trash this long before they are removed for good.
TRASH_RETENTION = timedelta(days=30)
REVISION_HARD_CAP = 200


def _row_to_revision(row) -> Revision:
    return Revision(
        id=row["id"],
        note_id=row["note_id"],
        content_html=row["content_html"],
        plain_text=row["plain_text"],
        saved_at=_parse_timestamp(row["saved_at"]),
        reason=row["reason"],
    )


def _row_to_summary(row) -> NoteSummary:
    return NoteSummary(
        id=row["id"],
        plain_text=row["plain_text"] or "",
        modified_at=_parse_timestamp(row["modified_at"]),
    )


def _row_to_note(row) -> Note:
    keys = row.keys()
    deleted = row["deleted_at"] if "deleted_at" in keys else None
    return Note(
        id=row["id"],
        content_html=row["content_html"],
        plain_text=row["plain_text"],
        created_at=_parse_timestamp(row["created_at"]),
        modified_at=_parse_timestamp(row["modified_at"]),
        deleted_at=_parse_timestamp(deleted) if deleted else None,
    )


class NotesRepository:
    """CRUD + search operations for notes, backed by a Database.

    This is the sole boundary between the application layer and SQL.
    Swapping SQLite for another storage engine later only requires a new
    implementation with this same interface (spec section 10).
    """

    def __init__(self, database: Database):
        self._db = database
        #: True once the derived reference index could not be updated (the user's
        #: save still went through). It is rebuilt from the notes at the next start.
        self.refs_dirty = False
        #: Called (on the main thread) the first time that happens, so the app can
        #: persist the fact in case it exits before the next start.
        self.on_index_error = None

    def _index(self, cursor, work, *args) -> None:
        """Run derived-index maintenance inside the caller's transaction **without
        letting it fail the user's change**. ``asset_refs`` can always be rebuilt
        from the notes, but a lost save cannot be rebuilt. A savepoint undoes only
        the index work if it fails."""
        try:
            cursor.execute("SAVEPOINT index_work")
            work(cursor, *args)
            cursor.execute("RELEASE index_work")
        except sqlite3.Error:
            logger.exception("Reference index update failed; the change itself is saved and the index will be rebuilt")
            try:
                cursor.execute("ROLLBACK TO index_work")
                cursor.execute("RELEASE index_work")
            except sqlite3.Error:
                logger.exception("Could not undo the failed index update")
            first = not self.refs_dirty
            self.refs_dirty = True
            if first and self.on_index_error is not None:
                try:
                    self.on_index_error()
                except Exception:  # noqa: BLE001
                    logger.exception("on_index_error callback failed")

    def create(self, content_html: str, plain_text: str) -> Note:
        now = _format_timestamp(datetime.now(timezone.utc))
        with self._db.transaction() as cursor:
            cursor.execute(
                """
                INSERT INTO notes (content_html, plain_text, created_at, modified_at, uuid)
                VALUES (?, ?, ?, ?, ?)
                """,
                (content_html, plain_text, now, now, str(uuid.uuid4())),
            )
            new_id = cursor.lastrowid
            self._sync_note_refs(cursor, new_id, content_html)

        created = self.get(new_id)
        assert created is not None
        return created

    def import_note(
        self,
        content_html: str,
        plain_text: str,
        created_at: Optional[datetime] = None,
        modified_at: Optional[datetime] = None,
        note_uuid: Optional[str] = None,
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
                INSERT INTO notes (content_html, plain_text, created_at, modified_at, uuid)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    content_html,
                    plain_text,
                    _format_timestamp(created),
                    _format_timestamp(modified),
                    note_uuid or str(uuid.uuid4()),
                ),
            )
            new_id = cursor.lastrowid
            self._sync_note_refs(cursor, new_id, content_html)

        imported = self.get(new_id)
        assert imported is not None
        return imported

    def get_uuids(self, note_ids: Sequence[int]) -> dict:
        """``{note id: uuid}`` for the given notes (live or Trash)."""
        ids = list(note_ids)
        if not ids:
            return {}
        marks = ",".join("?" for _ in ids)
        rows = self._db.connection.execute(f"SELECT id, uuid FROM notes WHERE id IN ({marks})", ids)
        return {r["id"]: r["uuid"] for r in rows}

    def find_by_uuid(self, note_uuid: str):
        """``(id, content_html, in_trash)`` of the note with this UUID, or None."""
        row = self._db.connection.execute(
            "SELECT id, content_html, deleted_at FROM notes WHERE uuid = ?", (note_uuid,)
        ).fetchone()
        if row is None:
            return None
        return row["id"], row["content_html"], row["deleted_at"] is not None

    def get(self, note_id: int) -> Optional[Note]:
        cursor = self._db.connection.execute(
            "SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)
        )
        row = cursor.fetchone()
        return _row_to_note(row) if row else None

    def get_all(self) -> List[Note]:
        cursor = self._db.connection.execute(
            "SELECT * FROM notes WHERE deleted_at IS NULL ORDER BY modified_at DESC, id DESC"
        )
        return [_row_to_note(row) for row in cursor.fetchall()]

    def get_summaries(self) -> List[NoteSummary]:
        """Id, title text and modified time of every live note, newest first.

        Never reads ``content_html``, so cost does not grow with pictures.
        """
        cursor = self._db.connection.execute(
            "SELECT id, substr(plain_text, 1, ?) AS plain_text, modified_at FROM notes "
            "WHERE deleted_at IS NULL ORDER BY modified_at DESC, id DESC",
            (SUMMARY_TEXT_CHARS,),
        )
        return [_row_to_summary(row) for row in cursor.fetchall()]

    def get_many(self, note_ids: List[int]) -> List[Note]:
        if not note_ids:
            return []
        placeholders = ",".join("?" for _ in note_ids)
        cursor = self._db.connection.execute(
            f"SELECT * FROM notes WHERE deleted_at IS NULL AND id IN ({placeholders})", tuple(note_ids)
        )
        by_id = {row["id"]: _row_to_note(row) for row in cursor.fetchall()}
        return [by_id[i] for i in note_ids if i in by_id]

    def update(self, note_id: int, content_html: str, plain_text: str) -> Note:
        now_dt = datetime.now(timezone.utc)
        now = _format_timestamp(now_dt)
        with self._db.transaction() as cursor:
            old = cursor.execute(
                "SELECT content_html, plain_text FROM notes WHERE id = ? AND deleted_at IS NULL",
                (note_id,),
            ).fetchone()
            if old is None:
                raise NoteNotFoundError(f"No note with id {note_id} to update.")
            if old["content_html"] != content_html and self._revision_due(cursor, note_id, now_dt):
                self._insert_revision(cursor, note_id, old["content_html"], old["plain_text"], now, "auto")
                self._prune_revisions(cursor, note_id, now_dt)
            cursor.execute(
                """
                UPDATE notes
                SET content_html = ?, plain_text = ?, modified_at = ?
                WHERE id = ?
                """,
                (content_html, plain_text, now, note_id),
            )
            self._sync_note_refs(cursor, note_id, content_html)

        updated = self.get(note_id)
        assert updated is not None
        return updated

    # -- asset references (derived index; see storage/catalog.py) -------------------

    def _sync_note_refs(self, cursor, note_id: int, content_html: str) -> None:
        """Keep ``asset_refs`` in step with the HTML, inside the save's own
        transaction. The index is derived (GC never trusts it), so this only
        has to be right enough to answer "where is this used"."""
        self._index(cursor, catalog.sync_html_refs, catalog.OWNER_NOTE, note_id, content_html)
        for manifest_hash in extract_manifest_hashes(content_html):
            try:
                known = cursor.execute(
                    "SELECT 1 FROM component_manifests WHERE hash = ?", (manifest_hash,)
                ).fetchone()
            except sqlite3.Error:
                return                      # only a warning depends on it
            if known is None:
                # Never refuse or alter the note: it may come from an import or an
                # older revision. It will show an "unsupported/missing" placeholder.
                logger.warning("Note %s refers to unknown component manifest %s", note_id, manifest_hash)

    # -- in-place content migration (storage/picture_migration.py) -------------------

    _MIGRATION_TABLES = {catalog.OWNER_NOTE: "notes", catalog.OWNER_REVISION: "note_revisions"}

    def _migration_table(self, kind: str) -> str:
        try:
            return self._MIGRATION_TABLES[kind]
        except KeyError:
            raise ValueError(f"cannot migrate content of {kind!r}") from None

    def migration_candidates(self, kind: str, marker: str) -> List[int]:
        """Ids of notes (Trash included) or revisions whose HTML contains ``marker``."""
        table = self._migration_table(kind)
        rows = self._db.connection.execute(
            f"SELECT id FROM {table} WHERE instr(content_html, ?) > 0 ORDER BY id", (marker,)
        ).fetchall()
        return [r[0] for r in rows]

    def migration_read_html(self, kind: str, target_id: int) -> Optional[str]:
        table = self._migration_table(kind)
        row = self._db.connection.execute(f"SELECT content_html FROM {table} WHERE id = ?", (target_id,)).fetchone()
        return row[0] if row else None

    def migration_rewrite(self, kind: str, target_id: int, expected_html: str, new_html: str, assets) -> str:
        """Replace one note's or revision's HTML with ``new_html`` **only if it
        is still exactly ``expected_html``**, registering ``assets`` (an iterable
        of ``(hash, size, mime)`` whose files are already durable) and the new
        references in the same transaction. It is not a user edit, so
        ``modified_at`` is untouched and no revision is made. Returns ``"done"``,
        ``"stale"`` (the content changed meanwhile; nothing written) or ``"gone"``."""
        table = self._migration_table(kind)
        with self._db.transaction() as cursor:
            row = cursor.execute(f"SELECT content_html FROM {table} WHERE id = ?", (target_id,)).fetchone()
            if row is None:
                return "gone"
            if row[0] != expected_html:
                return "stale"
            for asset_hash, size, mime in assets:
                catalog.insert_asset(cursor, asset_hash, size, "media", mime)
            cursor.execute(f"UPDATE {table} SET content_html = ? WHERE id = ?", (new_html, target_id))
            catalog.sync_html_refs(cursor, kind, target_id, new_html)
            return "done"

    # -- history -------------------------------------------------------------

    @staticmethod
    def _is_blank(content_html: str, plain_text: str) -> bool:
        return is_blank(content_html, plain_text)

    def _revision_due(self, cursor, note_id: int, now: datetime) -> bool:
        last = cursor.execute(
            "SELECT MAX(saved_at) FROM note_revisions WHERE note_id = ?", (note_id,)
        ).fetchone()[0]
        if not last:
            return True
        return now - _parse_timestamp(last) >= REVISION_MIN_INTERVAL

    def _insert_revision(self, cursor, note_id, content_html, plain_text, saved_at, reason) -> None:
        if self._is_blank(content_html, plain_text):
            return  # an empty state is not worth keeping
        cursor.execute(
            """
            INSERT INTO note_revisions (note_id, content_html, plain_text, saved_at, reason)
            VALUES (?, ?, ?, ?, ?)
            """,
            (note_id, content_html, plain_text, saved_at, reason),
        )
        self._index(cursor, catalog.sync_html_refs, catalog.OWNER_REVISION, cursor.lastrowid, content_html)

    def _prune_revisions(self, cursor, note_id: int, now: datetime) -> None:
        """Keep everything from the last 24 h, the newest per day for 30 days,
        the newest per month for a year, and never more than REVISION_HARD_CAP.
        Entries recorded for a deletion or a restore are never pruned by age
        rules alone (they are the safety net) but do count toward the cap."""
        rows = cursor.execute(
            "SELECT id, saved_at, reason FROM note_revisions WHERE note_id = ? ORDER BY saved_at DESC, id DESC",
            (note_id,),
        ).fetchall()
        keep, seen = set(), set()
        for row in rows:
            age = now - _parse_timestamp(row["saved_at"])
            saved = _parse_timestamp(row["saved_at"])
            if row["reason"] != "auto" or age < timedelta(hours=24):
                keep.add(row["id"])
            elif age < timedelta(days=30):
                key = ("d", saved.date())
                if key not in seen:
                    seen.add(key)
                    keep.add(row["id"])
            elif age < timedelta(days=365):
                key = ("m", saved.year, saved.month)
                if key not in seen:
                    seen.add(key)
                    keep.add(row["id"])
        ordered = [r["id"] for r in rows if r["id"] in keep][:REVISION_HARD_CAP]
        drop = [r["id"] for r in rows if r["id"] not in set(ordered)]
        if drop:
            self._index(cursor, catalog.clear_owner_refs, catalog.OWNER_REVISION, drop)
            cursor.executemany("DELETE FROM note_revisions WHERE id = ?", [(i,) for i in drop])

    def list_revisions(self, note_id: int) -> List[Revision]:
        cursor = self._db.connection.execute(
            "SELECT * FROM note_revisions WHERE note_id = ? ORDER BY saved_at DESC, id DESC", (note_id,)
        )
        return [_row_to_revision(r) for r in cursor.fetchall()]

    def restore_revision(self, note_id: int, revision_id: int) -> Note:
        """Put an earlier state back. The state being replaced is kept as its
        own history entry first, so a restore can itself be undone."""
        now_dt = datetime.now(timezone.utc)
        now = _format_timestamp(now_dt)
        with self._db.transaction() as cursor:
            rev = cursor.execute(
                "SELECT * FROM note_revisions WHERE id = ? AND note_id = ?", (revision_id, note_id)
            ).fetchone()
            if rev is None:
                raise NoteNotFoundError(f"No history entry {revision_id} for note {note_id}.")
            cur = cursor.execute(
                "SELECT content_html, plain_text FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)
            ).fetchone()
            if cur is None:
                raise NoteNotFoundError(f"No note with id {note_id} to restore into.")
            self._insert_revision(cursor, note_id, cur["content_html"], cur["plain_text"], now, "before-restore")
            cursor.execute(
                "UPDATE notes SET content_html = ?, plain_text = ?, modified_at = ? WHERE id = ?",
                (rev["content_html"], rev["plain_text"], now, note_id),
            )
            self._sync_note_refs(cursor, note_id, rev["content_html"])
            self._prune_revisions(cursor, note_id, now_dt)
        restored = self.get(note_id)
        assert restored is not None
        return restored

    def delete(self, note_id: int) -> None:
        self.delete_many([note_id])

    def delete_many(self, note_ids: List[int]) -> int:
        """Move notes to the Trash (they are not erased). One transaction."""
        if not note_ids:
            return 0
        now = _format_timestamp(datetime.now(timezone.utc))
        placeholders = ",".join("?" for _ in note_ids)
        with self._db.transaction() as cursor:
            rows = cursor.execute(
                f"SELECT id, content_html, plain_text FROM notes WHERE deleted_at IS NULL AND id IN ({placeholders})",
                tuple(note_ids),
            ).fetchall()
            blank_ids = [r["id"] for r in rows if self._is_blank(r["content_html"], r["plain_text"])]
            for row in rows:
                self._insert_revision(cursor, row["id"], row["content_html"], row["plain_text"], now, "deleted")
            cursor.execute(
                f"UPDATE notes SET deleted_at = ? WHERE deleted_at IS NULL AND id IN ({placeholders})",
                (now, *note_ids),
            )
            moved = cursor.rowcount
            if blank_ids:
                # Nothing worth keeping: a blank note is erased, not trashed.
                marks = ",".join("?" for _ in blank_ids)
                self._index(cursor, catalog.forget_notes, blank_ids)
                cursor.execute(f"DELETE FROM note_revisions WHERE note_id IN ({marks})", tuple(blank_ids))
                cursor.execute(f"DELETE FROM notes WHERE id IN ({marks})", tuple(blank_ids))
            return moved

    # -- trash ---------------------------------------------------------------

    def list_trash(self) -> List[Note]:
        cursor = self._db.connection.execute(
            "SELECT * FROM notes WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC, id DESC"
        )
        return [_row_to_note(r) for r in cursor.fetchall()]

    def restore_from_trash(self, note_ids: List[int]) -> int:
        if not note_ids:
            return 0
        placeholders = ",".join("?" for _ in note_ids)
        with self._db.transaction() as cursor:
            cursor.execute(
                f"UPDATE notes SET deleted_at = NULL WHERE deleted_at IS NOT NULL AND id IN ({placeholders})",
                tuple(note_ids),
            )
            return cursor.rowcount

    def purge(self, note_ids: List[int]) -> int:
        """Erase Trash entries for good ("Delete now"). Live notes are never touched."""
        if not note_ids:
            return 0
        placeholders = ",".join("?" for _ in note_ids)
        with self._db.transaction() as cursor:
            ids = [
                r["id"]
                for r in cursor.execute(
                    f"SELECT id FROM notes WHERE deleted_at IS NOT NULL AND id IN ({placeholders})",
                    tuple(note_ids),
                ).fetchall()
            ]
            if not ids:
                return 0
            marks = ",".join("?" for _ in ids)
            self._index(cursor, catalog.forget_notes, ids)
            cursor.execute(f"DELETE FROM note_revisions WHERE note_id IN ({marks})", tuple(ids))
            cursor.execute(f"DELETE FROM notes WHERE id IN ({marks})", tuple(ids))
            return len(ids)

    def empty_trash(self) -> int:
        return self.purge([n.id for n in self.list_trash()])

    def purge_expired(self, now: Optional[datetime] = None, retention: timedelta = TRASH_RETENTION) -> int:
        now = now or datetime.now(timezone.utc)
        expired = [n.id for n in self.list_trash() if n.deleted_at and now - n.deleted_at >= retention]
        return self.purge(expired)

    def delete_empty_notes(self, exclude_ids: Sequence[int] = ()) -> int:
        """Delete blank notes (no text and no embedded object; see
        ``storage.content_rules``), except ``exclude_ids``.

        Callers must always exclude the note that is currently open: it may
        legitimately be blank because the user has not typed yet.
        """
        exclude = [int(i) for i in exclude_ids]
        clause = ""
        if exclude:
            clause = " AND id NOT IN (" + ",".join("?" for _ in exclude) + ")"
        with self._db.transaction() as cursor:
            cursor.execute(
                """
                DELETE FROM notes
                WHERE deleted_at IS NULL
                  AND (plain_text IS NULL OR TRIM(plain_text) = '')
                  AND (content_html IS NULL OR NOT """ + sql_has_embedded_object("content_html") + """)
                """ + clause,
                tuple(exclude),
            )
            removed = cursor.rowcount
            if removed:
                self._index(cursor, catalog.drop_orphans)
            return removed

    def search_summaries(self, query: str) -> List[NoteSummary]:
        """Like :meth:`search` but returns light summaries (no HTML)."""
        query = (query or "").strip()
        if not query:
            return self.get_summaries()
        cursor = self._db.connection.execute(
            """
            SELECT id, substr(plain_text, 1, ?) AS plain_text, modified_at FROM notes
            WHERE deleted_at IS NULL AND plain_text LIKE ?
            ORDER BY modified_at DESC, id DESC
            """,
            (SUMMARY_TEXT_CHARS, f"%{query}%"),
        )
        return [_row_to_summary(row) for row in cursor.fetchall()]

    def search(self, query: str) -> List[Note]:
        query = (query or "").strip()
        if not query:
            return self.get_all()

        like = f"%{query}%"
        cursor = self._db.connection.execute(
            """
            SELECT * FROM notes
            WHERE deleted_at IS NULL AND plain_text LIKE ?
            ORDER BY modified_at DESC, id DESC
            """,
            (like,),
        )
        return [_row_to_note(row) for row in cursor.fetchall()]
