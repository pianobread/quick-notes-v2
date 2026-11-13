import json
import sqlite3

import pytest

from storage.database import SCHEMA, Database
from storage.notes_repository import NotesRepository
from tests.snapshot_util import open_snapshot
from storage.safety import (
    SnapshotRefused,
    create_snapshot,
    inspect_database_file,
    list_snapshots,
    prune_snapshots,
    quarantine_database_files,
)


def make_db(path, notes=60):
    database = Database(path)
    database.connect()
    repo = NotesRepository(database)
    for i in range(notes):
        repo.create("<p>" + "x" * 900 + "</p>", f"note {i}")
    return database


def checkpoint_and_close(database):
    database.connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    database.close()


# ---- inspection -------------------------------------------------------------

def test_inspect_missing_file(tmp_path):
    report = inspect_database_file(tmp_path / "none.db")
    assert report.exists is False and not report.suspicious


def test_inspect_healthy_database(tmp_path):
    path = tmp_path / "ok.db"
    checkpoint_and_close(make_db(path))
    report = inspect_database_file(path)
    assert report.exists and report.magic_ok and not report.suspicious
    assert report.declared_size == report.size


def test_inspect_fresh_empty_schema_is_fine(tmp_path):
    path = tmp_path / "fresh.db"
    d = Database(path)
    d.connect()
    checkpoint_and_close(d)
    report = inspect_database_file(path)
    assert report.size == report.declared_size and report.size > 0
    assert not inspect_database_file(path).suspicious


def test_inspect_detects_truncated_database(tmp_path):
    """The incident signature: a big database cut down to 16,384 bytes."""
    path = tmp_path / "trunc.db"
    checkpoint_and_close(make_db(path))
    with open(path, "r+b") as handle:
        handle.truncate(16384)
    report = inspect_database_file(path)
    assert report.truncated is True
    assert report.suspicious
    # and SQLite itself agrees it is malformed, matching the production log
    conn = sqlite3.connect(str(path))
    with pytest.raises(sqlite3.DatabaseError, match="malformed"):
        conn.execute("PRAGMA journal_mode = WAL;")
    conn.close()


def test_inspect_flags_non_sqlite_file(tmp_path):
    path = tmp_path / "junk.db"
    path.write_bytes(b"\0" * 208896)
    assert inspect_database_file(path).suspicious


def test_truncation_with_live_wal_is_only_possible_not_certain(tmp_path):
    path = tmp_path / "w.db"
    checkpoint_and_close(make_db(path))
    with open(path, "r+b") as handle:
        handle.truncate(16384)
    (tmp_path / "w.db-wal").write_bytes(b"\x01" * 64)
    report = inspect_database_file(path)
    assert report.truncated is False and report.truncated_possible is True


# ---- quarantine -------------------------------------------------------------

def test_quarantine_copies_without_touching_originals(tmp_path):
    path = tmp_path / "q.db"
    path.write_bytes(b"original-bytes")
    (tmp_path / "q.db-wal").write_bytes(b"wal-bytes")
    before = (path.read_bytes(), (tmp_path / "q.db-wal").read_bytes())
    folder = quarantine_database_files(path, tmp_path / "quarantine", "open failed!")
    assert folder is not None and folder.exists()
    assert (path.read_bytes(), (tmp_path / "q.db-wal").read_bytes()) == before
    assert (folder / "q.db").read_bytes() == b"original-bytes"
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["reason"] == "open failed!"
    assert {f["name"] for f in manifest["files"]} == {"q.db", "q.db-wal"}


def test_quarantine_dedupes_identical_sets(tmp_path):
    path = tmp_path / "d.db"
    path.write_bytes(b"same")
    first = quarantine_database_files(path, tmp_path / "qq", "r")
    second = quarantine_database_files(path, tmp_path / "qq", "r")
    assert first == second
    assert len(list((tmp_path / "qq").iterdir())) == 1


def test_quarantine_nothing_to_copy(tmp_path):
    assert quarantine_database_files(tmp_path / "absent.db", tmp_path / "qq", "r") is None


# ---- snapshots ----------------------------------------------------------------

def test_snapshot_is_verified_and_restorable(tmp_path):
    database = make_db(tmp_path / "live.db", notes=5)
    info = create_snapshot(database, tmp_path / "backups", "startup")
    assert info.note_count == 5
    conn = open_snapshot(info)
    assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 5
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    conn.close()
    manifest = json.loads(info.manifest_path.read_text())
    assert manifest["sha256"] == info.sha256 and manifest["note_count"] == 5
    assert not list((tmp_path / "backups").glob(".*.tmp"))
    database.close()


def test_snapshot_refused_when_live_database_fails_check(tmp_path, monkeypatch):
    database = make_db(tmp_path / "live.db", notes=3)
    monkeypatch.setattr(Database, "quick_check", lambda self: ["*** in database main ***"])
    with pytest.raises(SnapshotRefused):
        create_snapshot(database, tmp_path / "backups", "startup")
    assert list_snapshots(tmp_path / "backups") == []
    database.close()


def test_pruning_keeps_newest_per_label(tmp_path):
    database = make_db(tmp_path / "live.db", notes=2)
    for _ in range(6):
        create_snapshot(database, tmp_path / "backups", "startup", keep_per_label=3, protect_with_notes=0)
    assert len(list_snapshots(tmp_path / "backups")) == 3
    database.close()


def test_empty_snapshots_cannot_push_out_snapshots_with_notes(tmp_path):
    full = make_db(tmp_path / "full.db", notes=4)
    for _ in range(2):
        create_snapshot(full, tmp_path / "backups", "startup", keep_per_label=2, protect_with_notes=3)
    full.close()
    empty = Database(tmp_path / "empty.db")
    empty.connect()
    for _ in range(6):
        create_snapshot(empty, tmp_path / "backups", "startup", keep_per_label=2, protect_with_notes=3)
    with_notes = [s for s in list_snapshots(tmp_path / "backups") if s.note_count > 0]
    assert len(with_notes) == 2  # the two good ones survived the empty ones
    empty.close()


def test_prune_never_touches_unknown_files(tmp_path):
    backups = tmp_path / "backups"
    backups.mkdir()
    stray = backups / "my-own-copy.db"
    stray.write_bytes(b"keep me")
    prune_snapshots(backups, keep_per_label=1, protect_with_notes=0)
    assert stray.exists()
