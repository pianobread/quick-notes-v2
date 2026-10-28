"""Thin SQLite connection/schema management.

This is the only module allowed to hold a raw SQLite connection. All SQL
lives here, in notes_repository.py and in catalog.py (assets, manifests, drafts); nothing above the storage layer
should ever see a sqlite3 connection or write raw SQL (spec section 10).
"""
from __future__ import annotations

import contextlib
import logging
import sqlite3
import uuid
from pathlib import Path
from typing import Iterator, Optional

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_html TEXT NOT NULL,
    plain_text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    modified_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notes_modified_at
    ON notes (modified_at DESC);
"""


REVISIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS note_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note_id INTEGER NOT NULL,
    content_html TEXT NOT NULL,
    plain_text TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revisions_note ON note_revisions (note_id, saved_at DESC);
CREATE INDEX IF NOT EXISTS idx_notes_deleted_at ON notes (deleted_at);
"""

APPLICATION_ID = 0x514E4F54  # "QNOT": marks the file as a Quick Notes database
SCHEMA_VERSION = 3

#: Format 3 (assets and components; storage plan section 4.3). All additive.
#: ``notes.uuid`` is added separately because SQLite cannot add a UNIQUE column;
#: it gets a unique index after the backfill instead.
ASSETS_SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    hash TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    kind TEXT NOT NULL,
    mime TEXT,
    derived INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'present'
        CHECK (state IN ('present', 'missing', 'quarantined')),
    created_at TEXT NOT NULL
);

-- A derived index of "who uses what", rebuilt from the HTML on every save.
-- GC never trusts it (plan 4.5); it exists for "where is this used" queries.
CREATE TABLE IF NOT EXISTS asset_refs (
    owner_type TEXT NOT NULL CHECK (owner_type IN ('note', 'revision', 'manifest')),
    owner_id TEXT NOT NULL,
    hash TEXT NOT NULL,
    PRIMARY KEY (owner_type, owner_id, hash)
);
CREATE INDEX IF NOT EXISTS idx_asset_refs_hash ON asset_refs (hash);

-- Immutable component manifests (plan 4.1a), identified by their own SHA-256.
CREATE TABLE IF NOT EXISTS component_manifests (
    hash TEXT PRIMARY KEY,
    json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- One draft slot per component being edited (plan 4.1c).
CREATE TABLE IF NOT EXISTS component_drafts (
    note_id INTEGER NOT NULL,
    slot TEXT NOT NULL,
    native_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (note_id, slot)
);

-- Assets the user explicitly erased (plan 4.5, "Erase now"). A snapshot restored
-- later may still list them; this tells the app they were erased on purpose.
CREATE TABLE IF NOT EXISTS erased_assets (
    hash TEXT PRIMARY KEY,
    erased_at TEXT NOT NULL
);
"""


class StorageError(Exception):
    """Raised when a storage operation fails.

    Callers (the application layer) should catch this, log/report it,
    and never let a raw sqlite3 exception escape the storage layer.
    """


class Database:
    """Owns the SQLite connection and schema for Quick Notes.

    A single long-lived connection is used (SQLite handles this well for
    a single-process desktop app). By default it runs with the rollback
    (``DELETE``) journal, ``synchronous=FULL`` and an exclusive lock; see
    ``__init__`` for why. WAL is used only by tests that open two connections.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        journal_mode: str = "DELETE",
        synchronous: str = "FULL",
        exclusive: bool = True,
    ):
        """Defaults are the durable single-owner configuration:

        * ``DELETE`` journal: the database stays one self-contained file
          between writes (no -wal/-shm to lose, orphan, or half-copy).
        * ``FULL`` sync: a commit that returned is on disk.
        * ``exclusive``: SQLite itself refuses any second connection, a third
          ownership layer behind the instance guard.

        Tests that deliberately open two connections pass
        ``journal_mode="WAL", exclusive=False``.
        """
        self.db_path = db_path
        self._journal_mode = journal_mode.upper()
        self._synchronous = synchronous.upper()
        self._exclusive = exclusive
        self._connection: Optional[sqlite3.Connection] = None
        #: Pragmas as read back from SQLite after being set (for diagnostics).
        self.applied_pragmas: dict = {}

    @staticmethod
    def needs_migration(db_path: Path) -> bool:
        """True if ``db_path`` is an existing, non-empty database older than
        this build's schema, i.e. ``connect()`` would change it.

        Lets the caller take a backup *before* the first migration touches the
        file. Opens a short-lived connection (no pragmas, no schema work) and
        closes it before returning. A brand-new or empty file, or one that
        cannot be read, answers False: the normal open path and its health
        checks deal with those.
        """
        db_path = Path(db_path)
        try:
            if not db_path.exists() or db_path.stat().st_size == 0:
                return False
            conn = sqlite3.connect(str(db_path))
        except (OSError, sqlite3.Error):
            return False
        try:
            has_notes = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'notes'"
            ).fetchone()
            if has_notes is None:
                return False
            version = conn.execute("PRAGMA user_version;").fetchone()[0]
            return version < SCHEMA_VERSION
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def connect(self) -> None:
        try:
            # Ensure the parent directory exists; a fresh install may not
            # have created it yet.
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._connection = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
                isolation_level=None,  # autocommit; we manage transactions explicitly
            )
            self._connection.row_factory = sqlite3.Row
            conn = self._connection
            if self._exclusive:
                conn.execute("PRAGMA locking_mode = EXCLUSIVE;")
            conn.execute(f"PRAGMA journal_mode = {self._journal_mode};")
            conn.execute(f"PRAGMA synchronous = {self._synchronous};")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA cell_size_check = ON;")
            conn.execute("PRAGMA trusted_schema = OFF;")
            self._check_application_id(conn)
            conn.executescript(SCHEMA)
            self._migrate(conn)
            self._heal_asset_tables(conn)
            self._stamp_format(conn)
            self._read_back_pragmas(conn)
        except sqlite3.Error as exc:
            logger.exception("Failed to open/initialize database at %s", self.db_path)
            # Do not leave a half-initialised connection (and its file
            # handles/locks) open after a failed start.
            self.close()
            raise StorageError(f"Could not open the notes database: {exc}") from exc

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Additive, transactional upgrades. Nothing is dropped or rewritten,
        so an interrupted upgrade rolls back and the old data is untouched.
        Each step is its own transaction and is safe to run again.

        v2: ``notes.deleted_at`` (Trash) and the ``note_revisions`` table.
        v3: asset catalog, component manifests/drafts, and ``notes.uuid``.
        """
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
        if version < 2:
            self._migrate_v2(conn)
        if version < 3:
            self._migrate_v3(conn)

    def _heal_asset_tables(self, conn: sqlite3.Connection) -> None:
        """A format-3 database whose derived tables were lost (damage, a manual edit)
        gets them back empty; ``asset_refs`` is then rebuilt from the notes at start-up.
        Only runs for a file already at format 3 (older files are upgraded by
        ``_migrate`` after their backup)."""
        if conn.execute("PRAGMA user_version;").fetchone()[0] >= 3:
            self._create_asset_tables(conn)

    def _migrate_v2(self, conn: sqlite3.Connection) -> None:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(notes);")}
        statements = ["BEGIN IMMEDIATE;"]
        if "deleted_at" not in columns:
            statements.append("ALTER TABLE notes ADD COLUMN deleted_at TEXT;")
        statements.append(REVISIONS_SCHEMA)
        statements.append("COMMIT;")
        self._run_script(conn, "\n".join(statements))
        logger.info("Database upgraded to format 2 (Trash and note history).")

    def _migrate_v3(self, conn: sqlite3.Connection) -> None:
        """Create the asset tables and give every note a UUID, in one transaction.

        The UUID is only a stable identity for import/export de-duplication on
        one device. Existing rows are small and their HTML is not touched.
        """
        try:
            conn.execute("BEGIN IMMEDIATE;")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(notes);")}
            if "uuid" not in columns:
                conn.execute("ALTER TABLE notes ADD COLUMN uuid TEXT;")
            missing = conn.execute("SELECT id FROM notes WHERE uuid IS NULL OR uuid = '';").fetchall()
            conn.executemany(
                "UPDATE notes SET uuid = ? WHERE id = ?;",
                [(str(uuid.uuid4()), row[0]) for row in missing],
            )
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_notes_uuid ON notes (uuid);")
            # executescript() would commit our transaction, so run the schema
            # statement by statement. Comment lines are dropped first so a ";"
            # inside a comment cannot split a statement.
            self._create_asset_tables(conn)
            conn.execute("COMMIT;")
        except sqlite3.Error:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        logger.info("Database upgraded to format 3 (assets, components, note UUIDs).")

    @staticmethod
    def _create_asset_tables(conn: sqlite3.Connection) -> None:
        """Create the format-3 tables that are missing (``IF NOT EXISTS``, so safe to
        repeat). Statement by statement because ``executescript`` would commit the
        caller's transaction; comment lines are dropped first so a ";" inside a
        comment cannot split a statement."""
        code = "\n".join(l for l in ASSETS_SCHEMA.splitlines() if not l.lstrip().startswith("--"))
        for statement in code.split(";"):
            if statement.strip():
                conn.execute(statement)

    @staticmethod
    def _run_script(conn: sqlite3.Connection, script: str) -> None:
        try:
            conn.executescript(script)
        except sqlite3.Error:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise

    def _check_application_id(self, conn: sqlite3.Connection) -> None:
        current = conn.execute("PRAGMA application_id;").fetchone()[0]
        if current not in (0, APPLICATION_ID):
            raise StorageError(
                "This file is not a Quick Notes database (it belongs to another application)."
            )

    def _stamp_format(self, conn: sqlite3.Connection) -> None:
        """Mark the file as ours and record the schema version. Never lowers a
        version written by a newer build."""
        if conn.execute("PRAGMA application_id;").fetchone()[0] == 0:
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID};")
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise StorageError(
                f"This database was written by a newer version of Quick Notes "
                f"(format {version}; this build understands up to {SCHEMA_VERSION}). "
                "Update Quick Notes instead of opening it with this older build."
            )
        if version < SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION};")

    def _read_back_pragmas(self, conn: sqlite3.Connection) -> None:
        names = ("journal_mode", "synchronous", "locking_mode", "foreign_keys", "application_id", "user_version")
        self.applied_pragmas = {n: conn.execute(f"PRAGMA {n};").fetchone()[0] for n in names}
        logger.info("Database opened %s with %s", self.db_path, self.applied_pragmas)

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.close()
            except sqlite3.Error:
                logger.exception("Error closing database connection")
            finally:
                self._connection = None

    @property
    def connection(self) -> sqlite3.Connection:
        if self._connection is None:
            raise StorageError("Database is not connected.")
        return self._connection

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Cursor]:
        """Run a block of statements atomically.

        Commits on success; rolls back and raises StorageError on
        failure, so a failed save can never leave the database (or the
        user's note) in a half-written state.
        """
        conn = self.connection
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE;")
            yield cursor
            conn.commit()
        except BaseException as exc:
            # Roll back on *any* exception, not only sqlite3 errors. A domain
            # error (e.g. "no such note") raised inside the block used to skip
            # the rollback and leave the connection inside an open write
            # transaction, blocking every other writer.
            self._rollback_quietly(conn)
            if isinstance(exc, sqlite3.Error):
                logger.exception("Database transaction failed")
                raise StorageError(f"A database operation failed: {exc}") from exc
            raise
        finally:
            cursor.close()

    @staticmethod
    def _rollback_quietly(conn: sqlite3.Connection) -> None:
        try:
            if conn.in_transaction:
                conn.rollback()
        except sqlite3.Error:
            logger.exception("Rollback failed")

    def quick_check(self) -> list:
        """Run SQLite's full integrity check; returns a list of problem
        strings (empty when the database is healthy). The database is small,
        so the full check is cheap enough to run at every start."""
        try:
            rows = self.connection.execute("PRAGMA integrity_check;").fetchall()
        except sqlite3.Error as exc:
            return [f"integrity_check failed to run: {exc}"]
        messages = [str(r[0]) for r in rows]
        return [] if messages == ["ok"] else messages
