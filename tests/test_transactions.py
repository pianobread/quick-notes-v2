"""Regression tests for the transaction / multi-instance hazards found in the
data-loss investigation."""
import sqlite3

import pytest

from app.note_manager import NoteManager
from storage.database import Database, StorageError
from storage.notes_repository import NoteNotFoundError, NotesRepository


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "t.db")
    database.connect()
    yield database
    database.close()


def test_domain_error_inside_transaction_rolls_back(db):
    """A non-sqlite exception used to leave the connection inside BEGIN."""
    with pytest.raises(ValueError):
        with db.transaction() as cursor:
            cursor.execute(
                "INSERT INTO notes (content_html, plain_text, created_at, modified_at) VALUES ('a','a','t','t')"
            )
            raise ValueError("boom")
    assert db.connection.in_transaction is False
    assert db.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0


def test_missing_note_update_does_not_leak_write_lock(tmp_path):
    path = tmp_path / "lock.db"
    a = Database(path)
    a.connect()
    repo = NotesRepository(a)
    with pytest.raises(NoteNotFoundError):
        repo.update(999, "<p>x</p>", "x")
    assert a.connection.in_transaction is False
    # Another writer must not be blocked by a leaked transaction.
    other = sqlite3.connect(str(path), timeout=0.2, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
    finally:
        other.close()
        a.close()


def test_sqlite_error_still_becomes_storage_error(db):
    with pytest.raises(StorageError):
        with db.transaction() as cursor:
            cursor.execute("INSERT INTO nonexistent VALUES (1)")
    assert db.connection.in_transaction is False


def test_failed_connect_closes_connection(tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database" * 100)
    database = Database(bad)
    with pytest.raises(StorageError):
        database.connect()
    with pytest.raises(StorageError):
        _ = database.connection  # no half-open connection left behind


def test_note_deleted_underneath_is_recreated_not_lost(tmp_path):
    """Instance B's cleanup deleting A's blank note must not eat A's typing."""
    path = tmp_path / "multi.db"
    a, b = Database(path), Database(path)
    a.connect()
    b.connect()
    manager_a = NoteManager(NotesRepository(a))
    repo_b = NotesRepository(b)
    note = manager_a.create_note()
    assert repo_b.delete_empty_notes() == 1  # the old, unsafe global purge
    saved = manager_a.save_current_note("<p>typed in A</p>")
    assert saved.plain_text == "typed in A"
    assert saved.id != note.id
    assert [n.plain_text for n in NotesRepository(a).get_all()] == ["typed in A"]
    a.close()
    b.close()


def test_clean_empty_notes_never_deletes_the_open_note(tmp_path):
    db = Database(tmp_path / "c.db")
    db.connect()
    repo = NotesRepository(db)
    manager = NoteManager(repo)
    stale = repo.create("", "")
    current = manager.create_note()
    removed = manager.clean_empty_notes()
    assert removed == 1
    assert repo.get(current.id) is not None
    assert repo.get(stale.id) is None
    db.close()


def test_delete_empty_notes_keeps_image_notes(tmp_path):
    db = Database(tmp_path / "i.db")
    db.connect()
    repo = NotesRepository(db)
    img = repo.create('<p><img src="equation://v2/abc"></p>', "")
    assert repo.delete_empty_notes() == 0
    assert repo.get(img.id) is not None
    db.close()
