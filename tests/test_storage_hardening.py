"""Stage 0 of the storage/asset redesign: hazard fixes that need no schema change.

* one definition of "blank note" (a note holding only a component must survive)
* crash-ordered snapshot publication and clean-up of crash debris
* a verified backup before any upgrade touches the database
"""
import json
import os
import sqlite3
import time

import pytest

from app.note_manager import NoteManager
from app.startup import open_store
from storage import safety
from storage.content_rules import has_embedded_object, is_blank, sql_has_embedded_object
from storage.database import SCHEMA, SCHEMA_VERSION, Database
from storage.notes_repository import NotesRepository
from tests.snapshot_util import open_snapshot
from storage.safety import (
    SnapshotRefused,
    create_snapshot,
    create_snapshot_of_file,
    list_snapshots,
    sweep_stale_snapshot_files,
)


def repo_for(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    return db, NotesRepository(db)


# ---- blank-note rule -------------------------------------------------------------

@pytest.mark.parametrize(
    "html",
    [
        '<p><img src="equation://v2/abc"></p>',
        '<p><IMG SRC="x"></p>',
        '<p><img src="component://v1/0123"></p>',
        '<p><img src="asset://sha256/0123"></p>',
        '<object data="x"></object>',
        "<svg></svg>",
    ],
)
def test_embedded_object_is_not_blank(html):
    assert has_embedded_object(html)
    assert not is_blank(html, "")


@pytest.mark.parametrize("html,plain", [("", ""), (None, None), ("<p></p>", "   \n"), ("<p>&lt;img&gt;</p>", "")])
def test_blank_cases(html, plain):
    assert is_blank(html, plain)


def test_text_alone_is_not_blank():
    assert not is_blank("<p>hi</p>", "hi")


def test_sql_rule_agrees_with_python_rule(tmp_path):
    """The SQL clean-up and the Python check must never disagree."""
    db, repo = repo_for(tmp_path)
    samples = [
        '<p><img src="component://v1/aa"></p>',
        '<p><IMG src="x"></p>',
        "<svg></svg>",
        "<p></p>",
        "",
    ]
    for html in samples:
        row = db.connection.execute(
            f"SELECT {sql_has_embedded_object('h')} FROM (SELECT ? AS h)", (html,)
        ).fetchone()
        assert bool(row[0]) == has_embedded_object(html), html
    db.close()


def test_delete_empty_notes_keeps_every_embedded_object_kind(tmp_path):
    db, repo = repo_for(tmp_path)
    keep = [
        repo.create('<p><img src="component://v1/aa"></p>', ""),
        repo.create('<p><img src="asset://sha256/bb"></p>', ""),
        repo.create('<p><IMG SRC="x"></p>', ""),
    ]
    repo.create("<p></p>", "")
    assert repo.delete_empty_notes() == 1
    assert {n.id for n in repo.get_all()} == {n.id for n in keep}
    db.close()


def test_manager_and_repository_agree(tmp_path):
    db, repo = repo_for(tmp_path)
    manager = NoteManager(repo)
    manager.create_note()
    manager.save_current_note('<p><img src="component://v1/aa"></p>')
    assert manager.is_current_note_empty() is False
    assert manager.clean_empty_notes() == 0
    db.close()


def test_deleting_a_component_only_note_goes_to_trash_with_history(tmp_path):
    db, repo = repo_for(tmp_path)
    note = repo.create('<p><img src="component://v1/aa"></p>', "")
    repo.delete(note.id)
    assert [n.id for n in repo.list_trash()] == [note.id]
    assert repo.list_revisions(note.id)
    db.close()


# ---- snapshot publication ----------------------------------------------------------

def test_snapshot_files_are_complete_and_no_temp_left(tmp_path):
    db, repo = repo_for(tmp_path)
    repo.create("<p>a</p>", "a")
    info = create_snapshot(db, tmp_path / "bk", "manual")
    names = sorted(p.name for p in (tmp_path / "bk").iterdir())
    assert names == sorted([info.path.name, info.manifest_path.name, info.assets_path.name])
    manifest = json.loads(info.manifest_path.read_text())
    assert manifest["sha256"] == safety._sha256(info.path)
    assert [s.path for s in list_snapshots(tmp_path / "bk")] == [info.path]
    assert info.created_utc == manifest["created_utc"]
    db.close()


def test_crash_after_manifest_before_database_rename_lists_nothing(tmp_path, monkeypatch):
    db, repo = repo_for(tmp_path)
    repo.create("<p>a</p>", "a")
    real_replace = os.replace

    def crash_on_db_rename(src, dst):
        if str(dst).endswith((".db", ".db.xz")):
            raise KeyboardInterrupt("simulated crash")
        return real_replace(src, dst)

    monkeypatch.setattr(safety.os, "replace", crash_on_db_rename)
    with pytest.raises(KeyboardInterrupt):
        create_snapshot(db, tmp_path / "bk", "manual")
    monkeypatch.undo()

    bk = tmp_path / "bk"
    assert list_snapshots(bk) == []  # never listed as a backup
    debris = {p.name for p in bk.iterdir()}
    assert any(n.endswith(".db.tmp") for n in debris)
    assert any(n.endswith(".json") for n in debris)  # orphan manifest

    # The next snapshot cleans temp files; the orphan manifest only once it is old enough.
    create_snapshot(db, bk, "manual")
    assert len(list_snapshots(bk)) == 1
    assert not any(p.name.endswith(".tmp") for p in bk.iterdir())
    db.close()


def test_orphan_manifest_removed_only_when_old(tmp_path):
    bk = tmp_path / "bk"
    bk.mkdir()
    fresh = bk / "notes-manual-fresh.json"
    old = bk / "notes-manual-old.json"
    for p in (fresh, old):
        p.write_text("{}")
    past = time.time() - 3600
    os.utime(old, (past, past))
    removed = sweep_stale_snapshot_files(bk)
    assert removed == [old]
    assert fresh.exists() and not old.exists()


def test_sweep_never_deletes_a_database_without_manifest(tmp_path):
    bk = tmp_path / "bk"
    bk.mkdir()
    lonely = bk / "notes-manual-x.db"
    lonely.write_bytes(b"precious")
    sweep_stale_snapshot_files(bk)
    assert lonely.exists()


def test_snapshot_of_damaged_live_database_is_refused(tmp_path):
    db, repo = repo_for(tmp_path)
    db.close()
    (tmp_path / "n.db").write_bytes(b"not a database at all" * 100)
    with pytest.raises(SnapshotRefused):
        create_snapshot_of_file(tmp_path / "n.db", tmp_path / "bk", "premigrate")


# ---- pre-migration backup ------------------------------------------------------------

def make_v1_database(path, notes=3):
    """A database as older builds wrote it: no deleted_at, no revisions, version 0."""
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    for i in range(notes):
        conn.execute(
            "INSERT INTO notes (content_html, plain_text, created_at, modified_at) VALUES (?,?,?,?)",
            (f"<p>n{i}</p>", f"n{i}", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
    conn.commit()
    conn.execute("PRAGMA application_id = %d" % 0x514E4F54)
    conn.commit()
    conn.close()


def test_needs_migration(tmp_path):
    missing = tmp_path / "missing.db"
    assert Database.needs_migration(missing) is False

    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    assert Database.needs_migration(empty) is False

    old = tmp_path / "old.db"
    make_v1_database(old)
    assert Database.needs_migration(old) is True

    current = tmp_path / "cur.db"
    db = Database(current)
    db.connect()
    db.close()
    assert Database.needs_migration(current) is False

    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"x" * 5000)
    assert Database.needs_migration(garbage) is False


def paths(tmp_path):
    profile = tmp_path / "profile"
    return profile, profile / "db" / "notes.db", profile / "config" / "settings.json"


def never_ask(prompt):  # pragma: no cover
    raise AssertionError(f"unexpected prompt: {prompt.health.kind}")


def test_upgrade_takes_a_premigrate_snapshot_of_the_old_file_first(tmp_path):
    profile, db_path, settings = paths(tmp_path)
    db_path.parent.mkdir(parents=True)
    make_v1_database(db_path, notes=3)

    result = open_store(profile, db_path, settings, never_ask, legacy_dirs=[])
    try:
        snaps = [s for s in list_snapshots(result.store.backups_dir) if s.label == "premigrate"]
        assert len(snaps) == 1
        assert snaps[0].note_count == 3
        # The snapshot holds the *old* format: proof it was taken before migrating.
        check = open_snapshot(snaps[0])
        try:
            assert check.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION
            cols = {r[1] for r in check.execute("PRAGMA table_info(notes)")}
            assert "deleted_at" not in cols
        finally:
            check.close()
        assert result.database.applied_pragmas["user_version"] == SCHEMA_VERSION
        assert any("premigrate" in e for e in result.events)
    finally:
        result.database.close()


def test_no_premigrate_snapshot_when_nothing_to_upgrade(tmp_path):
    profile, db_path, settings = paths(tmp_path)
    first = open_store(profile, db_path, settings, never_ask, legacy_dirs=[])
    first.store.mark_clean_shutdown(0, 0)
    first.database.close()
    second = open_store(profile, db_path, settings, never_ask, legacy_dirs=[])
    try:
        assert not [s for s in list_snapshots(second.store.backups_dir) if s.label == "premigrate"]
    finally:
        second.database.close()


def test_upgrade_does_not_run_when_the_backup_cannot_be_written(tmp_path, monkeypatch):
    from app import startup
    from storage.database import StorageError

    profile, db_path, settings = paths(tmp_path)
    db_path.parent.mkdir(parents=True)
    make_v1_database(db_path)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(startup, "create_snapshot_of_file", boom)
    with pytest.raises(StorageError, match="back up"):
        open_store(profile, db_path, settings, never_ask, legacy_dirs=[])
    # Untouched: still the old format.
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION
    finally:
        conn.close()


# ---- fsync must work the way Windows requires ---------------------------------------

def test_fsync_file_uses_a_writable_handle(tmp_path, monkeypatch):
    """Windows' os.fsync fails with EBADF on a read-only descriptor. Linux does
    not, so emulate the Windows rule: refuse to fsync a descriptor that is not
    writable."""
    import errno

    fcntl = pytest.importorskip("fcntl")  # POSIX only; real Windows enforces the rule itself

    real_fsync = os.fsync

    def windows_like_fsync(fd):
        if (fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE) == os.O_RDONLY:
            raise OSError(errno.EBADF, "Bad file descriptor")
        return real_fsync(fd)

    monkeypatch.setattr(safety.os, "fsync", windows_like_fsync)
    target = tmp_path / "f.bin"
    target.write_bytes(b"data")
    safety._fsync_file(target)  # must not raise
    assert target.read_bytes() == b"data"  # opening for write did not alter it

    db, repo = repo_for(tmp_path)
    repo.create("<p>a</p>", "a")
    create_snapshot(db, tmp_path / "bk", "manual")  # whole publish path under the same rule
    assert len(list_snapshots(tmp_path / "bk")) == 1
    db.close()
