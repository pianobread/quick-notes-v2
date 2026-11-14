"""The startup state machine: first run, crash detection, damage, shrink, legacy import."""
import hashlib
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.startup import (
    KEEP_CURRENT,
    QUIT,
    RESTORE,
    START_EMPTY,
    StartupAborted,
    open_store,
)
from storage.database import SCHEMA
from storage.notes_repository import NotesRepository


def never_ask(prompt):  # pragma: no cover - failing here means we asked unexpectedly
    raise AssertionError(f"unexpected prompt: {prompt.health.kind} {prompt.health.problems}")


def paths(tmp_path):
    profile = tmp_path / "profile"
    return profile, profile / "db" / "notes.db", profile / "config" / "settings.json"


def start(tmp_path, ask=never_ask, **kw):
    profile, db, settings = paths(tmp_path)
    kw.setdefault("legacy_dirs", [])
    return open_store(profile, db, settings, ask, **kw)


def add_notes(result, n, text="note"):
    repo = NotesRepository(result.database)
    for i in range(n):
        repo.create(f"<p>{text} {i} " + "x" * 800 + "</p>", f"{text} {i}")


def shutdown(result, clean=True):
    count = result.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    size = Path(result.database.db_path).stat().st_size
    if clean:
        result.store.mark_clean_shutdown(count, size)
    result.database.close()


# ---- first run and crash detection ---------------------------------------------

def test_first_run_creates_identity_and_snapshot(tmp_path):
    r = start(tmp_path)
    assert r.first_run is True
    assert r.store.identity()["store_uuid"]
    assert any(s.name.endswith(".db.xz") for s in r.store.backups_dir.iterdir())   # new snapshots are compressed
    assert r.database.applied_pragmas["journal_mode"] == "delete"
    shutdown(r)


def test_second_start_is_not_first_run_and_clean_exit_is_recognised(tmp_path):
    r = start(tmp_path)
    shutdown(r, clean=True)
    r2 = start(tmp_path)
    assert r2.first_run is False and r2.unclean_previous_exit is False
    shutdown(r2, clean=False)  # simulate a crash: no clean-shutdown mark
    r3 = start(tmp_path)
    assert r3.unclean_previous_exit is True
    shutdown(r3)


# ---- never an empty store behind the user's back ------------------------------------

def test_missing_database_with_history_asks_and_offers_restore(tmp_path):
    r = start(tmp_path)
    add_notes(r, 4)
    shutdown(r)
    r = start(tmp_path)  # takes a snapshot containing the 4 notes
    shutdown(r)
    _, db, _ = paths(tmp_path)
    db.unlink()

    seen = {}

    def ask(prompt):
        seen["kind"] = prompt.health.kind
        seen["choices"] = list(prompt.choices)
        return RESTORE

    r = start(tmp_path, ask=ask)
    assert seen["kind"] == "missing_with_history"
    assert RESTORE in seen["choices"] and QUIT in seen["choices"]
    assert r.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 4
    shutdown(r)


def test_truncated_database_is_quarantined_then_restored(tmp_path):
    r = start(tmp_path)
    add_notes(r, 30)
    shutdown(r)
    r = start(tmp_path)
    shutdown(r)
    _, db, _ = paths(tmp_path)
    original = db.read_bytes()
    with open(db, "r+b") as handle:
        handle.truncate(16384)
    damaged_bytes = db.read_bytes()

    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return RESTORE

    r = start(tmp_path, ask=ask)
    assert len(prompts) == 1 and prompts[0].health.kind == "damaged"
    assert prompts[0].quarantine_folder is not None
    # the damaged original was preserved byte-for-byte in quarantine
    kept = list(prompts[0].quarantine_folder.glob("notes.db"))
    assert kept and kept[0].read_bytes() == damaged_bytes
    assert r.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 30
    assert original != damaged_bytes
    shutdown(r)


def test_quit_leaves_everything_untouched(tmp_path):
    r = start(tmp_path)
    add_notes(r, 3)
    shutdown(r)
    _, db, _ = paths(tmp_path)
    with open(db, "r+b") as handle:
        handle.truncate(4096)
    before = db.read_bytes()
    with pytest.raises(StartupAborted):
        start(tmp_path, ask=lambda p: QUIT)
    assert db.read_bytes() == before


def test_start_empty_keeps_old_files_in_quarantine(tmp_path):
    r = start(tmp_path)
    add_notes(r, 5)
    shutdown(r)
    _, db, _ = paths(tmp_path)
    with open(db, "r+b") as handle:
        handle.truncate(4096)
    damaged = db.read_bytes()
    r = start(tmp_path, ask=lambda p: START_EMPTY)
    assert r.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
    kept = [p for p in r.store.quarantine_dir.rglob("notes.db") if p.read_bytes() == damaged]
    assert kept, "the damaged database must still exist in quarantine"
    shutdown(r)


def test_unexpected_shrink_prompts_and_can_be_accepted(tmp_path):
    r = start(tmp_path)
    add_notes(r, 12)
    shutdown(r)
    # Something deletes most notes behind the app's back (no clean-shutdown update).
    _, db, _ = paths(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute("DELETE FROM notes WHERE id > 3")
    conn.commit()
    conn.close()

    seen = {}

    def ask(prompt):
        seen["kind"] = prompt.health.kind
        seen["choices"] = list(prompt.choices)
        return KEEP_CURRENT

    r = start(tmp_path, ask=ask)
    assert seen["kind"] == "shrunk" and KEEP_CURRENT in seen["choices"]
    assert r.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 3
    shutdown(r)


def test_unexpected_shrink_can_be_restored_from_snapshot(tmp_path):
    r = start(tmp_path)
    add_notes(r, 12)
    shutdown(r)
    r = start(tmp_path)  # snapshot with 12 notes
    shutdown(r)
    _, db, _ = paths(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.execute("DELETE FROM notes WHERE id > 2")
    conn.commit()
    conn.close()
    r = start(tmp_path, ask=lambda p: RESTORE)
    assert r.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 12
    shutdown(r)


def test_legitimate_deletion_before_clean_exit_does_not_alarm(tmp_path):
    r = start(tmp_path)
    add_notes(r, 12)
    r.database.connection.execute("DELETE FROM notes WHERE id > 2")
    shutdown(r, clean=True)  # known-good is updated to the smaller count
    r = start(tmp_path)  # never_ask would raise
    assert r.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 2
    shutdown(r)


# ---- legacy import -------------------------------------------------------------------

def make_legacy(folder: Path, notes, wal=False):
    folder.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(folder / "notes.db"), isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL" if wal else "PRAGMA journal_mode=DELETE")
    conn.executescript(SCHEMA)
    for html, text, created in notes:
        conn.execute(
            "INSERT INTO notes (content_html, plain_text, created_at, modified_at) VALUES (?,?,?,?)",
            (html, text, created, created),
        )
    return conn


def ts(day):
    return datetime(2026, 10, day, 12, 0, tzinfo=timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_legacy_import_copies_notes_skips_blank_and_never_touches_source(tmp_path):
    legacy = tmp_path / "legacy"
    conn = make_legacy(legacy, [
        ("<p>keep me</p>", "keep me", ts(1)),
        ("<p>and me</p>", "and me", ts(2)),
        ("", "", ts(3)),                                   # blank
        ('<p><img src="equation://v2/x"></p>', "", ts(4)), # image-only note is NOT blank
    ])
    conn.close()
    before = sha(legacy / "notes.db")
    r = start(tmp_path, legacy_dirs=[legacy], use_legacy=True)
    texts = sorted(n.plain_text for n in NotesRepository(r.database).get_all())
    assert texts == ["", "and me", "keep me"]
    assert r.import_report.imported == 3
    assert sha(legacy / "notes.db") == before
    assert not list(legacy.glob("*-journal")) and not list(legacy.glob("*.tmp"))
    shutdown(r)


def test_legacy_import_reads_uncheckpointed_wal_from_a_copy(tmp_path):
    legacy = tmp_path / "legacy"
    conn = make_legacy(legacy, [("<p>only in wal</p>", "only in wal", ts(5))], wal=True)
    assert (legacy / "notes.db-wal").stat().st_size > 0  # still in the WAL
    wal_before = sha(legacy / "notes.db-wal")
    r = start(tmp_path, legacy_dirs=[legacy])
    assert [n.plain_text for n in NotesRepository(r.database).get_all()] == ["only in wal"]
    assert sha(legacy / "notes.db-wal") == wal_before
    shutdown(r)
    conn.close()


def test_importing_twice_never_duplicates_and_unchanged_source_is_skipped(tmp_path):
    legacy = tmp_path / "legacy"
    make_legacy(legacy, [("<p>a</p>", "a", ts(1)), ("<p>b</p>", "b", ts(2))]).close()
    r = start(tmp_path, legacy_dirs=[legacy])
    shutdown(r)
    r = start(tmp_path, legacy_dirs=[legacy])
    assert r.import_report.sources[0].skipped_unchanged is True
    assert len(NotesRepository(r.database).get_all()) == 2
    shutdown(r)


def test_changed_source_imports_only_the_new_notes(tmp_path):
    legacy = tmp_path / "legacy"
    conn = make_legacy(legacy, [("<p>a</p>", "a", ts(1))])
    r = start(tmp_path, legacy_dirs=[legacy])
    shutdown(r)
    conn.execute(
        "INSERT INTO notes (content_html, plain_text, created_at, modified_at) VALUES (?,?,?,?)",
        ("<p>new</p>", "new", ts(9), ts(9)),
    )
    conn.close()
    r = start(tmp_path, legacy_dirs=[legacy])
    assert sorted(n.plain_text for n in NotesRepository(r.database).get_all()) == ["a", "new"]
    shutdown(r)


def test_two_legacy_locations_with_overlap_merge_without_duplicates(tmp_path):
    a, b = tmp_path / "localcache", tmp_path / "roaming"
    make_legacy(a, [("<p>shared</p>", "shared", ts(1)), ("<p>only a</p>", "only a", ts(2))]).close()
    make_legacy(b, [("<p>shared</p>", "shared", ts(1)), ("<p>only b</p>", "only b", ts(3))]).close()
    r = start(tmp_path, legacy_dirs=[a, b])
    assert sorted(n.plain_text for n in NotesRepository(r.database).get_all()) == ["only a", "only b", "shared"]
    shutdown(r)


def test_damaged_legacy_database_is_best_effort_and_does_not_crash(tmp_path):
    legacy = tmp_path / "legacy"
    make_legacy(legacy, [("<p>x</p>" + "y" * 900, f"n{i}", ts(1 + i % 20)) for i in range(60)]).close()
    with open(legacy / "notes.db", "r+b") as handle:
        handle.truncate(16384)
    before = sha(legacy / "notes.db")
    r = start(tmp_path, legacy_dirs=[legacy])
    assert r.import_report.sources[0].errors  # reported, not raised
    assert sha(legacy / "notes.db") == before
    shutdown(r)


def test_legacy_settings_copied_once_and_never_overwrite(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "settings.json").write_text('{"text_size": 21}', encoding="utf-8")
    r = start(tmp_path, legacy_dirs=[legacy])
    _, _, settings = paths(tmp_path)
    assert '"text_size": 21' in settings.read_text(encoding="utf-8")
    shutdown(r)
    settings.write_text('{"text_size": 30}', encoding="utf-8")
    r = start(tmp_path, legacy_dirs=[legacy])
    assert '"text_size": 30' in settings.read_text(encoding="utf-8")
    shutdown(r)


# -- user-requested restore ---------------------------------------------------------

def test_requested_restore_is_applied_at_next_start_and_quarantines_current(tmp_path):
    r = start(tmp_path)
    add_notes(r, 4, "old")
    snap = r.store.newest_verified_snapshot()
    from storage.safety import create_snapshot
    snap = create_snapshot(r.database, r.store.backups_dir, "manual")
    assert snap.note_count == 4
    add_notes(r, 3, "newer")
    r.store.request_restore(snap.path.name)
    shutdown(r)

    r2 = start(tmp_path)  # no prompt allowed: the user already chose
    count = r2.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
    assert count == 4
    assert any("at the user's request" in e for e in r2.events)
    assert list(r2.store.quarantine_dir.iterdir()), "the replaced files must be kept"
    assert not r2.store.restore_request_path.exists()
    shutdown(r2)


def test_requested_restore_of_missing_snapshot_is_skipped_safely(tmp_path):
    r = start(tmp_path)
    add_notes(r, 2)
    r.store.request_restore("notes-manual-nope.db")
    shutdown(r)
    r2 = start(tmp_path)
    assert r2.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 2
    assert any("skipped" in e for e in r2.events)
    shutdown(r2)
