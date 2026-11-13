"""Schema format 3: asset catalog, component tables, note UUIDs (additive, safe to repeat)."""
import sqlite3
import uuid

import pytest

from app.startup import open_store
from storage import database as database_module
from storage.database import REVISIONS_SCHEMA, SCHEMA, SCHEMA_VERSION, Database, StorageError
from storage.notes_repository import NotesRepository
from storage.safety import list_snapshots
from tests.snapshot_util import open_snapshot

APP_ID = 0x514E4F54


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def columns(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def make_v2(path, live=3, trashed=1):
    """A database exactly as the previous build left it (format 2, no uuid)."""
    conn = sqlite3.connect(str(path))
    conn.executescript(SCHEMA)
    conn.execute("ALTER TABLE notes ADD COLUMN deleted_at TEXT")
    conn.executescript(REVISIONS_SCHEMA)
    for i in range(live + trashed):
        conn.execute(
            "INSERT INTO notes (content_html, plain_text, created_at, modified_at, deleted_at) VALUES (?,?,?,?,?)",
            (f"<p>n{i}</p>", f"n{i}", "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00",
             "2026-02-01T00:00:00+00:00" if i >= live else None),
        )
    conn.execute("INSERT INTO note_revisions (note_id, content_html, plain_text, saved_at, reason) VALUES (1,'<p>old</p>','old','2026-01-01T00:00:00+00:00','auto')")
    conn.execute(f"PRAGMA application_id = {APP_ID}")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()


def test_schema_version_is_3():
    assert SCHEMA_VERSION == 3


def test_fresh_database_has_everything(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    try:
        conn = db.connection
        assert {"assets", "asset_refs", "component_manifests", "component_drafts"} <= tables(conn)
        assert "uuid" in columns(conn, "notes")
        assert db.applied_pragmas["user_version"] == 3
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        db.close()


def test_v2_database_upgrades_and_keeps_every_note(tmp_path):
    path = tmp_path / "n.db"
    make_v2(path, live=3, trashed=1)
    db = Database(path)
    db.connect()
    try:
        conn = db.connection
        rows = conn.execute("SELECT id, content_html, deleted_at, uuid FROM notes ORDER BY id").fetchall()
        assert [r["content_html"] for r in rows] == ["<p>n0</p>", "<p>n1</p>", "<p>n2</p>", "<p>n3</p>"]
        assert rows[3]["deleted_at"] is not None  # Trash survives
        uuids = [r["uuid"] for r in rows]
        assert len(set(uuids)) == 4 and all(str(uuid.UUID(u)) == u for u in uuids)
        assert conn.execute("SELECT COUNT(*) FROM note_revisions").fetchone()[0] == 1
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    finally:
        db.close()


def test_migration_is_repeatable_and_keeps_existing_uuids(tmp_path):
    path = tmp_path / "n.db"
    make_v2(path)
    db = Database(path)
    db.connect()
    first = [r[0] for r in db.connection.execute("SELECT uuid FROM notes ORDER BY id")]
    db.close()
    # Reopen (no migration needed) and force the v3 step to run again.
    db = Database(path)
    db.connect()
    db._migrate_v3(db.connection)
    second = [r[0] for r in db.connection.execute("SELECT uuid FROM notes ORDER BY id")]
    db.close()
    assert first == second


def test_failed_migration_rolls_back_completely(tmp_path, monkeypatch):
    path = tmp_path / "n.db"
    make_v2(path)
    monkeypatch.setattr(database_module, "ASSETS_SCHEMA", "CREATE TABLE ok_one (x);\nTHIS IS NOT SQL;")
    db = Database(path)
    with pytest.raises(StorageError):
        db.connect()
    monkeypatch.undo()
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        assert "uuid" not in columns(conn, "notes")  # the ALTER was rolled back too
        assert "ok_one" not in tables(conn)
        assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 4
    finally:
        conn.close()
    # And the next start, with working code, succeeds.
    db = Database(path)
    db.connect()
    assert db.applied_pragmas["user_version"] == 3
    db.close()


def test_new_and_imported_notes_get_distinct_uuids(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    repo = NotesRepository(db)
    a = repo.create("<p>a</p>", "a")
    b = repo.import_note("<p>b</p>", "b")
    got = {r["id"]: r["uuid"] for r in db.connection.execute("SELECT id, uuid FROM notes")}
    assert got[a.id] and got[b.id] and got[a.id] != got[b.id]
    db.close()


def test_uuid_must_be_unique(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    repo = NotesRepository(db)
    a = repo.create("<p>a</p>", "a")
    b = repo.create("<p>b</p>", "b")
    existing = db.connection.execute("SELECT uuid FROM notes WHERE id=?", (a.id,)).fetchone()[0]
    with pytest.raises(sqlite3.IntegrityError):
        db.connection.execute("UPDATE notes SET uuid=? WHERE id=?", (existing, b.id))
    db.close()


def test_catalog_constraints(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    conn = db.connection
    conn.execute("INSERT INTO assets (hash, size, kind, created_at) VALUES ('a',1,'media','t')")
    assert conn.execute("SELECT state, derived FROM assets").fetchone()[:] == ("present", 0)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO assets (hash, size, kind, state, created_at) VALUES ('b',1,'media','bogus','t')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO asset_refs VALUES ('weird','1','a')")
    conn.execute("INSERT INTO asset_refs VALUES ('note','1','a')")
    with pytest.raises(sqlite3.IntegrityError):  # primary key
        conn.execute("INSERT INTO asset_refs VALUES ('note','1','a')")
    conn.execute("INSERT INTO component_drafts VALUES (1,'main','h','t')")
    with pytest.raises(sqlite3.IntegrityError):  # one draft slot per component
        conn.execute("INSERT INTO component_drafts VALUES (1,'main','h2','t2')")
    db.close()


def test_old_build_refuses_a_format_3_file(tmp_path):
    path = tmp_path / "n.db"
    db = Database(path)
    db.connect()
    db.close()
    conn = sqlite3.connect(str(path))
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(StorageError, match="newer version"):
        Database(path).connect()


def test_upgrade_from_v2_takes_a_premigrate_snapshot_in_the_old_format(tmp_path):
    profile = tmp_path / "profile"
    db_path = profile / "db" / "notes.db"
    db_path.parent.mkdir(parents=True)
    make_v2(db_path)

    def never(prompt):  # pragma: no cover
        raise AssertionError(prompt.health.kind)

    r = open_store(profile, db_path, profile / "config" / "settings.json", never, legacy_dirs=[])
    try:
        snaps = [s for s in list_snapshots(r.store.backups_dir) if s.label == "premigrate"]
        assert len(snaps) == 1
        conn = open_snapshot(snaps[0])
        try:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
            assert "uuid" not in columns(conn, "notes")
        finally:
            conn.close()
        assert r.database.applied_pragmas["user_version"] == 3
        assert r.store.assets_dir == profile / "assets"
    finally:
        r.database.close()
