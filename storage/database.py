"""Thin SQLite connection/schema management."""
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
    """Raised when a storage operation fails."""


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._connection: Optional[sqlite3.Connection] = None

    def connect(self) -> None:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._connection = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
                isolation_level=None,
            )
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA journal_mode = WAL;")
            self._connection.execute("PRAGMA foreign_keys = ON;")
            self._connection.execute("PRAGMA synchronous = NORMAL;")
            self._connection.executescript(SCHEMA)
        except sqlite3.Error as exc:
            logger.exception("Failed to open/initialize database at %s", self.db_path)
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
        conn = self.connection
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN;")
            yield cursor
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            logger.exception("Database transaction failed")
            raise StorageError(f"A database operation failed: {exc}") from exc
        finally:
            cursor.close()
