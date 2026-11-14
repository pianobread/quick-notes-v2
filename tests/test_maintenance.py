"""Database compaction (VACUUM): when it runs, when it refuses, and that it never costs data."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from storage import maintenance
from storage.database import Database
from storage.maintenance import vacuum_if_worthwhile
from storage.notes_repository import NotesRepository
from storage.store import Store


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "profile" / "notes.db")
    db.connect()
    repo = NotesRepository(db)
    store = Store(tmp_path / "profile")
    yield db, repo, store, tmp_path
    db.close()


def bloat(db, repo, keep=3, total=60):
    """Many big notes, then delete most: leaves lots of free pages in the file."""
    ids = [repo.create("<p>" + ("x" * 60000) + "</p>", f"n{i}").id for i in range(total)]
    with db.transaction() as cur:
        cur.execute("DELETE FROM notes WHERE id > ?", (ids[keep - 1],))
    return keep


def size(db):
    return db.db_path.stat().st_size


def test_compacts_a_file_full_of_free_pages_and_keeps_every_note(env):
    db, repo, store, _ = env
    kept = bloat(db, repo)
    before = size(db)
    result = vacuum_if_worthwhile(db, store)
    assert result.ran and not result.problem and result.bytes_after < result.bytes_before / 4
    assert size(db) < before / 4
    assert db.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == kept
    assert db.quick_check() == []
    assert store.state()["last_vacuum_utc"]
    assert sorted(n.id for n in repo.get_all()) == [1, 2, 3]                        # ids survive


def test_runs_at_most_once_a_day_unless_told_otherwise(env):
    db, repo, store, _ = env
    bloat(db, repo)
    assert vacuum_if_worthwhile(db, store).ran
    bloat(db, repo)
    again = vacuum_if_worthwhile(db, store)
    assert not again.ran and "within the last day" in again.skipped
    assert vacuum_if_worthwhile(db, store, ignore_interval=True).ran
    bloat(db, repo)
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1, minutes=1)
    assert vacuum_if_worthwhile(db, store, now=tomorrow).ran


def test_skips_when_there_is_little_free_space(env):
    db, repo, store, _ = env
    for i in range(5):
        repo.create(f"<p>{i}</p>", str(i))
    result = vacuum_if_worthwhile(db, store)
    assert not result.ran and "free space" in result.skipped
    assert "last_vacuum_utc" not in store.state()


def test_never_runs_without_a_verified_snapshot_or_inside_a_transaction(env):
    db, repo, store, _ = env
    bloat(db, repo)
    assert "snapshot" in vacuum_if_worthwhile(db, store, has_verified_snapshot=False).skipped
    db.connection.execute("BEGIN IMMEDIATE")
    try:
        assert "transaction" in vacuum_if_worthwhile(db, store).skipped
    finally:
        db.connection.execute("ROLLBACK")
    assert vacuum_if_worthwhile(db, store).ran


def test_skips_when_the_disk_is_too_full(env, monkeypatch):
    db, repo, store, _ = env
    bloat(db, repo)
    monkeypatch.setattr(maintenance.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    result = vacuum_if_worthwhile(db, store)
    assert not result.ran and "disk space" in result.skipped
    assert db.quick_check() == [] and "last_vacuum_utc" not in store.state()


def test_a_failing_vacuum_is_rolled_back_and_does_not_repeat_every_start(env, monkeypatch):
    db, repo, store, _ = env
    kept = bloat(db, repo)
    real = db.connection

    class Failing:
        in_transaction = False

        def __getattr__(self, name):
            return getattr(real, name)

        def execute(self, sql, *a):
            if sql.startswith("VACUUM"):
                raise sqlite3.OperationalError("database or disk is full")
            return real.execute(sql, *a)

    monkeypatch.setattr(db, "_connection", Failing())
    result = vacuum_if_worthwhile(db, store)
    assert not result.ran and "rolled back" in result.skipped
    monkeypatch.undo()
    assert db.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == kept
    assert store.state()["last_vacuum_utc"]


def test_damage_found_after_compaction_is_reported_loudly(env, monkeypatch):
    db, repo, store, _ = env
    bloat(db, repo)
    monkeypatch.setattr(db, "quick_check", lambda: ["*** broken ***"])
    result = vacuum_if_worthwhile(db, store)
    assert result.ran and result.problem and "restore" in result.problem


def test_never_raises(env, monkeypatch):
    db, repo, store, _ = env
    monkeypatch.setattr(maintenance, "_pragma", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    assert vacuum_if_worthwhile(db, store).problem


def test_a_manual_request_lowers_the_bar_but_not_the_safety_rules(env):
    db, repo, store, _ = env
    ids = [repo.create("<p>" + "y" * 9000 + "</p>", str(i)).id for i in range(30)]
    with db.transaction() as cur:
        cur.execute("DELETE FROM notes WHERE id > ?", (ids[2],))        # a few hundred KB free: under the automatic bar
    assert not vacuum_if_worthwhile(db, store).ran
    assert maintenance.reclaimable_bytes(db) > 64 * 1024
    assert "snapshot" in vacuum_if_worthwhile(db, store, force=True, has_verified_snapshot=False).skipped
    assert vacuum_if_worthwhile(db, store, force=True, ignore_interval=True).ran
    assert maintenance.reclaimable_bytes(db) == 0


def test_app_compact_takes_a_backup_first_and_reports(env, monkeypatch):
    import types
    from app import application
    from storage.safety import list_snapshots
    db, repo, store, tmp = env
    kept = bloat(db, repo)
    app = application.QuickNotesApp.__new__(application.QuickNotesApp)
    app.database, app.store = db, store
    message = app.compact_database()
    assert message.startswith("Done:")
    labels = [s.label for s in list_snapshots(store.backups_dir)]
    assert "precompact" in labels
    assert db.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == kept
    assert app.compact_database().startswith("Nothing to do")           # nothing left to reclaim
    monkeypatch.setattr(application, "create_snapshot", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    bloat(db, repo)
    size_before = db.db_path.stat().st_size
    assert "Nothing was changed" in app.compact_database()              # no backup, no compaction
    assert db.db_path.stat().st_size == size_before


def test_nothing_compacts_automatically_at_start_up():
    import inspect
    from app import startup
    assert "vacuum" not in inspect.getsource(startup).lower()
