"""Trash (soft delete) and note history (revisions)."""
from datetime import datetime, timedelta, timezone

import pytest

from storage.database import Database, SCHEMA_VERSION
from storage.notes_repository import (
    NoteNotFoundError,
    NotesRepository,
    REVISION_MIN_INTERVAL,
    TRASH_RETENTION,
)


@pytest.fixture
def repo(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    yield NotesRepository(db)
    db.close()


def _age_revisions(repo, note_id, delta):
    """Make every history entry of a note look ``delta`` older."""
    conn = repo._db.connection
    for row in conn.execute("SELECT id, saved_at FROM note_revisions WHERE note_id = ?", (note_id,)).fetchall():
        old = (datetime.fromisoformat(row["saved_at"]) - delta).isoformat()
        conn.execute("UPDATE note_revisions SET saved_at = ? WHERE id = ?", (old, row["id"]))


def test_delete_moves_to_trash_and_hides_from_lists(repo):
    a = repo.create("<p>alpha</p>", "alpha")
    b = repo.create("<p>beta</p>", "beta")
    assert repo.delete_many([a.id]) == 1
    assert [n.id for n in repo.get_all()] == [b.id]
    assert repo.get(a.id) is None
    assert repo.search("alpha") == []
    trash = repo.list_trash()
    assert [n.id for n in trash] == [a.id] and trash[0].deleted_at is not None


def test_restore_from_trash(repo):
    a = repo.create("<p>alpha</p>", "alpha")
    repo.delete(a.id)
    assert repo.restore_from_trash([a.id]) == 1
    assert repo.get(a.id).plain_text == "alpha"
    assert repo.list_trash() == []


def test_purge_only_touches_trash(repo):
    live = repo.create("<p>live</p>", "live")
    gone = repo.create("<p>gone</p>", "gone")
    repo.delete(gone.id)
    assert repo.purge([live.id, gone.id]) == 1  # the live note is refused
    assert repo.get(live.id) is not None
    assert repo.list_trash() == []
    assert repo.list_revisions(gone.id) == []


def test_purge_expired_respects_30_days(repo):
    old = repo.create("<p>old</p>", "old")
    fresh = repo.create("<p>fresh</p>", "fresh")
    repo.delete_many([old.id, fresh.id])
    conn = repo._db.connection
    conn.execute(
        "UPDATE notes SET deleted_at = ? WHERE id = ?",
        ((datetime.now(timezone.utc) - TRASH_RETENTION - timedelta(hours=1)).isoformat(), old.id),
    )
    assert repo.purge_expired() == 1
    assert [n.id for n in repo.list_trash()] == [fresh.id]


def test_update_of_deleted_note_raises_not_found(repo):
    a = repo.create("<p>alpha</p>", "alpha")
    repo.delete(a.id)
    with pytest.raises(NoteNotFoundError):
        repo.update(a.id, "<p>x</p>", "x")


def test_blank_notes_are_still_hard_deleted_by_cleanup(repo):
    blank = repo.create("", "")
    assert repo.delete_empty_notes() == 1
    assert repo.list_trash() == [] and repo.get(blank.id) is None


def test_history_is_rate_limited_and_captures_previous_state(repo):
    n = repo.create("<p>v0</p>", "v0")
    repo.update(n.id, "<p>v1</p>", "v1")  # first change -> keeps v0
    repo.update(n.id, "<p>v2</p>", "v2")  # within 5 min -> no new entry
    revs = repo.list_revisions(n.id)
    assert [r.plain_text for r in revs] == ["v0"]
    _age_revisions(repo, n.id, REVISION_MIN_INTERVAL + timedelta(seconds=1))
    repo.update(n.id, "<p>v3</p>", "v3")
    assert [r.plain_text for r in repo.list_revisions(n.id)] == ["v2", "v0"]


def test_restore_revision_is_itself_undoable(repo):
    n = repo.create("<p>original</p>", "original")
    repo.update(n.id, "<p>changed</p>", "changed")
    rev = repo.list_revisions(n.id)[0]
    restored = repo.restore_revision(n.id, rev.id)
    assert restored.plain_text == "original"
    reasons = [r.reason for r in repo.list_revisions(n.id)]
    assert "before-restore" in reasons
    undo = next(r for r in repo.list_revisions(n.id) if r.reason == "before-restore")
    assert undo.plain_text == "changed"


def test_delete_records_final_state(repo):
    n = repo.create("<p>x</p>", "x")
    repo.update(n.id, "<p>final words</p>", "final words")
    repo.delete(n.id)
    assert any(r.reason == "deleted" and r.plain_text == "final words" for r in repo.list_revisions(n.id))


def test_old_revisions_thin_out_to_one_per_day(repo):
    n = repo.create("<p>0</p>", "0")
    conn = repo._db.connection
    base = datetime.now(timezone.utc) - timedelta(days=10)
    for i in range(6):  # six auto entries on the same day, ten days ago
        conn.execute(
            "INSERT INTO note_revisions (note_id, content_html, plain_text, saved_at, reason) VALUES (?,?,?,?,'auto')",
            (n.id, f"<p>{i}</p>", str(i), (base + timedelta(minutes=i)).isoformat()),
        )
    repo.update(n.id, "<p>1</p>", "1")  # triggers pruning
    old = [r for r in repo.list_revisions(n.id) if datetime.now(timezone.utc) - r.saved_at > timedelta(days=9)]
    assert len(old) == 1


def test_upgrade_from_v1_database_keeps_notes(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE notes (id INTEGER PRIMARY KEY AUTOINCREMENT, content_html TEXT NOT NULL,
            plain_text TEXT NOT NULL, created_at TEXT NOT NULL, modified_at TEXT NOT NULL);
        INSERT INTO notes (content_html, plain_text, created_at, modified_at)
            VALUES ('<p>keep</p>', 'keep', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
        PRAGMA user_version = 1;
        """
    )
    conn.commit()
    conn.close()
    db = Database(path)
    db.connect()
    try:
        repo = NotesRepository(db)
        assert [n.plain_text for n in repo.get_all()] == ["keep"]
        assert db.applied_pragmas["user_version"] == SCHEMA_VERSION
        repo.delete(1)
        assert len(repo.list_trash()) == 1
    finally:
        db.close()


def test_deleting_a_blank_note_erases_it_instead_of_trashing(repo):
    blank = repo.create("", "")
    real = repo.create("<p>text</p>", "text")
    repo.delete_many([blank.id, real.id])
    assert [n.id for n in repo.list_trash()] == [real.id]
    assert repo._db.connection.execute("SELECT COUNT(*) FROM notes WHERE id = ?", (blank.id,)).fetchone()[0] == 0
