"""Database compaction (``VACUUM``).

SQLite never gives deleted rows' space back to the file: deleting notes, history or Trash
leaves *free pages* inside ``notes.db``, and every snapshot copies them too. ``VACUUM``
rewrites the database compactly.

Safety rules (a compaction must never be able to cost data):

* it only runs when a **verified snapshot already exists** (start-up has just taken one);
* only when enough of the file is free space to be worth it (a user-requested run uses a lower bar);
  it is started by the user from the Backups tab, never automatically, because the database
  connection is busy while it runs;
* only with enough free disk space for the copy SQLite builds (in the database folder and
  in the temp folder); SQLite itself rolls a failed ``VACUUM`` back, leaving the old file;
* afterwards the integrity check and the note count are compared with the values from
  before; a mismatch is logged loudly (the snapshot is the way back);
* it never raises: housekeeping must not stop the app.
"""
from __future__ import annotations

import dataclasses
import logging
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from storage.database import Database

logger = logging.getLogger(__name__)

MIN_INTERVAL = timedelta(days=1)
#: Run only if at least this share of the file, and at least this many bytes, is free pages.
MIN_FREE_RATIO = 0.20
MIN_FREE_BYTES = 1 * 1024 * 1024
#: A manual request still skips a file with nothing worth reclaiming.
FORCED_MIN_FREE_BYTES = 64 * 1024
#: Spare disk space required beyond the database size, in the database folder and the temp folder.
DISK_MARGIN_BYTES = 16 * 1024 * 1024


@dataclasses.dataclass
class VacuumResult:
    ran: bool = False
    skipped: Optional[str] = None
    bytes_before: int = 0
    bytes_after: int = 0
    seconds: float = 0.0
    problem: Optional[str] = None

    def summary(self) -> str:
        if self.problem:
            return f"Database compaction PROBLEM: {self.problem}"
        if not self.ran:
            return f"Database compaction skipped: {self.skipped}"
        return (
            f"Database compacted: {self.bytes_before} -> {self.bytes_after} bytes "
            f"({self.bytes_before - self.bytes_after} freed) in {self.seconds:.1f}s"
        )


def _parse(value) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _pragma(conn: sqlite3.Connection, name: str) -> int:
    return int(conn.execute(f"PRAGMA {name};").fetchone()[0])


def reclaimable_bytes(database: Database) -> int:
    """How much of the database file is free pages that a compaction would give back."""
    try:
        conn = database.connection
        return _pragma(conn, "page_size") * _pragma(conn, "freelist_count")
    except Exception:  # noqa: BLE001
        return 0


def vacuum_if_worthwhile(
    database: Database,
    store,
    *,
    ignore_interval: bool = False,
    force: bool = False,
    has_verified_snapshot: bool = True,
    now: Optional[datetime] = None,
    temp_dir: Optional[Path] = None,
) -> VacuumResult:
    """Compact the database if it is worth it and safe. ``store`` provides ``state()`` and
    ``record_vacuum()``. ``force`` (a user asked for it) drops the size thresholds but keeps every
    safety rule. Never raises."""
    try:
        return _vacuum(database, store, ignore_interval, force, has_verified_snapshot, now, temp_dir)
    except Exception as exc:  # noqa: BLE001 - housekeeping must never stop the app
        logger.exception("Database compaction failed")
        return VacuumResult(problem=f"unexpected error: {exc}")


def _vacuum(database, store, ignore_interval, force, has_verified_snapshot, now, temp_dir) -> VacuumResult:
    now = now or datetime.now(timezone.utc)
    conn = database.connection
    if not has_verified_snapshot:
        return VacuumResult(skipped="no verified snapshot to fall back on")
    if conn.in_transaction:
        return VacuumResult(skipped="a transaction is open")
    if not ignore_interval:
        last = _parse(store.state().get("last_vacuum_utc"))
        if last is not None and now - last < MIN_INTERVAL:
            return VacuumResult(skipped="compacted within the last day")

    page_size, pages, free = _pragma(conn, "page_size"), _pragma(conn, "page_count"), _pragma(conn, "freelist_count")
    size, free_bytes = page_size * pages, page_size * free
    if force:
        too_little = free_bytes < FORCED_MIN_FREE_BYTES
    else:
        too_little = free_bytes < MIN_FREE_BYTES or free < pages * MIN_FREE_RATIO
    if too_little:
        return VacuumResult(skipped=f"only {free_bytes} of {size} bytes are free space", bytes_before=size)

    needed = size + DISK_MARGIN_BYTES
    for folder in (Path(database.db_path).parent, Path(temp_dir or tempfile.gettempdir())):
        try:
            available = shutil.disk_usage(folder).free
        except OSError:
            return VacuumResult(skipped=f"cannot check free disk space in {folder}", bytes_before=size)
        if available < needed:
            return VacuumResult(skipped=f"not enough free disk space in {folder}", bytes_before=size)

    notes_before = int(conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
    store.record_vacuum()  # recorded before the attempt so a failing VACUUM cannot repeat on every start
    started = time.monotonic()
    try:
        conn.execute("VACUUM;")
    except sqlite3.Error as exc:
        # SQLite rolls a failed VACUUM back: the file is as it was.
        logger.warning("VACUUM did not complete (%s); the database is unchanged", exc)
        return VacuumResult(skipped=f"VACUUM failed and was rolled back: {exc}", bytes_before=size)
    result = VacuumResult(ran=True, bytes_before=size, seconds=time.monotonic() - started)
    result.bytes_after = _pragma(conn, "page_size") * _pragma(conn, "page_count")

    problems = database.quick_check()
    notes_after = int(conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
    if problems or notes_after != notes_before:
        result.problem = (
            f"after compaction: integrity {problems[:3] or 'ok'}, notes {notes_before} -> {notes_after}; "
            "restore the latest start-up snapshot"
        )
        logger.error(result.summary())
    else:
        logger.info(result.summary())
    return result
