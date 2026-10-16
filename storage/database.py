"""Thin SQLite connection/schema management.

This is the only module allowed to hold a raw SQLite connection. All SQL
lives here and in notes_repository.py; nothing above the storage layer
should ever see a sqlite3 connection or write raw SQL (spec section 10).
"""
from __future__ import annotations

import contextlib
import logging
import sqlite3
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


class StorageError(Exception):
    """Raised when a storage operation fails.

    Callers (the application layer) should catch this, log/report it,
    and never let a raw sqlite3 exception escape the storage layer.
    """


class Database:
    """Owns the SQLite connection and schema for Quick Notes.

    A single long-lived connection is used (SQLite handles this well for
    a single-process desktop app) with WAL journaling enabled so an
    unexpected shutdown mid-write is unlikely to corrupt the file, and so
    reads are not blocked by the occasional autosave write.
    """

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._connection: Optional[sqlite3.Connection] = None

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
            self._connection.execute("PRAGMA journal_mode = WAL;")
            self._connection.execute("PRAGMA foreign_keys = ON;")
            self._connection.execute("PRAGMA synchronous = NORMAL;")
            self._connection.executescript(SCHEMA)
        except sqlite3.Error as exc:
            logger.exception("Failed to open/initialize database at %s", self.db_path)
            # Do not leave a half-initialised connection (and its file
            # handles/locks) open after a failed start.
            self.close()
            raise StorageError(f"Could not open the notes database: {exc}") from exc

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
        """Run SQLite's integrity check; returns a list of problem strings
        (empty when the database is healthy)."""
        try:
            rows = self.connection.execute("PRAGMA integrity_check;").fetchall()
        except sqlite3.Error as exc:
            return [f"integrity_check failed to run: {exc}"]
        messages = [str(r[0]) for r in rows]
        return [] if messages == ["ok"] else messages
