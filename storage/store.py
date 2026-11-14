"""Store identity, clean-shutdown state, health evaluation, and recovery actions.

A *store* is one profile folder. This module decides whether what is on disk
can be trusted at startup and implements the two recovery actions the user
can choose when it cannot:

* restore the newest verified snapshot, or
* start a new empty store (after moving the old files into quarantine).

It never starts an empty store on its own when evidence of an earlier store
exists (identity file or snapshots): that situation is reported as a failure.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from storage.database import Database
from storage.safety import (
    SIDECAR_SUFFIXES,
    SnapshotInfo,
    _fsync_file,
    _sha256,
    inspect_database_file,
    list_snapshots,
    quarantine_database_files,
)
from storage.snapshot_files import SnapshotCompressionError, decompress_file

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1

# Health kinds
OK = "ok"
FIRST_RUN = "first_run"
MISSING_WITH_HISTORY = "missing_with_history"
DAMAGED = "damaged"
SHRUNK = "shrunk"


@dataclasses.dataclass
class StoreHealth:
    kind: str
    problems: List[str] = dataclasses.field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.kind in (OK, FIRST_RUN)


def _discard(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


class Store:
    def __init__(self, profile_dir: Path, backups_dir: Optional[Path] = None, quarantine_dir: Optional[Path] = None):
        self.profile_dir = Path(profile_dir)
        self.backups_dir = Path(backups_dir) if backups_dir else self.profile_dir / "backups"
        self.quarantine_dir = Path(quarantine_dir) if quarantine_dir else self.profile_dir / "quarantine"
        self.assets_dir = self.profile_dir / "assets"
        self.identity_path = self.profile_dir / "identity.json"
        self.state_path = self.profile_dir / "state.json"
        self.restore_request_path = self.profile_dir / "restore-request.json"

    # -- identity -------------------------------------------------------------

    def identity(self) -> Optional[Dict[str, Any]]:
        return _read_json(self.identity_path)

    def ensure_identity(self) -> Dict[str, Any]:
        existing = self.identity()
        if existing:
            return existing
        identity = {
            "store_uuid": str(uuid.uuid4()),
            "created_utc": _utc_now(),
            "format_version": FORMAT_VERSION,
        }
        _write_json_atomic(self.identity_path, identity)
        return identity

    def has_history(self) -> bool:
        """True if there is evidence a real store existed here before."""
        if self.identity_path.exists():
            return True
        return bool(list_snapshots(self.backups_dir)) if self.backups_dir.exists() else False

    # -- state (clean shutdown, last known good) -------------------------------

    def state(self) -> Dict[str, Any]:
        return _read_json(self.state_path) or {}

    def _update_state(self, **changes: Any) -> None:
        state = self.state()
        state.update(changes)
        try:
            _write_json_atomic(self.state_path, state)
        except OSError:
            logger.exception("Could not write %s", self.state_path)

    def mark_started(self) -> Optional[bool]:
        """Record that a session began. Returns whether the previous session
        ended cleanly (None if unknown / first run)."""
        previous = self.state().get("clean_shutdown")
        self._update_state(clean_shutdown=False, last_start_utc=_utc_now(), last_pid=os.getpid())
        return previous if isinstance(previous, bool) else None

    def record_vacuum(self) -> None:
        """Remember when the database was last compacted (see ``storage.maintenance``)."""
        self._update_state(last_vacuum_utc=_utc_now())

    def mark_refs_dirty(self) -> None:
        """The derived reference index could not be updated during a save (the save
        itself succeeded). Remembered across a crash; start-up rebuilds the index."""
        self._update_state(refs_dirty=True)

    def clear_refs_dirty(self) -> None:
        self._update_state(refs_dirty=False)

    def record_known_good(self, notes: int, db_size: int) -> None:
        self._update_state(last_good={"notes": int(notes), "db_size": int(db_size), "time_utc": _utc_now()})

    def mark_clean_shutdown(self, notes: int, db_size: int) -> None:
        self._update_state(
            clean_shutdown=True,
            last_clean_shutdown_utc=_utc_now(),
            last_good={"notes": int(notes), "db_size": int(db_size), "time_utc": _utc_now()},
        )

    # -- health ------------------------------------------------------------------

    def evaluate_before_open(self, db_path: Path) -> StoreHealth:
        """Look at the files on disk (read-only), before opening the database."""
        report = inspect_database_file(db_path)
        if not report.exists:
            if self.has_history():
                return StoreHealth(
                    MISSING_WITH_HISTORY,
                    ["The notes database file is missing, but this store has been used before."],
                )
            return StoreHealth(FIRST_RUN)
        if report.suspicious:
            return StoreHealth(DAMAGED, list(report.problems))
        return StoreHealth(OK)

    def evaluate_after_open(self, database: Database) -> StoreHealth:
        """Integrity check plus a comparison with the last known-good counts."""
        problems = database.quick_check()
        if problems:
            return StoreHealth(DAMAGED, problems[:5])
        try:
            notes = int(database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
        except Exception as exc:  # noqa: BLE001
            return StoreHealth(DAMAGED, [f"could not read notes: {exc}"])

        good = (self.state().get("last_good") or {})
        before = good.get("notes")
        if isinstance(before, int):
            collapsed = before >= 3 and notes == 0
            halved = before >= 6 and notes < before / 2
            if collapsed or halved:
                return StoreHealth(
                    SHRUNK,
                    [f"The store held {before} notes when it was last known to be good and now holds {notes}."],
                )
        return StoreHealth(OK)

    # -- user-requested restore (applied at the next start) -----------------------

    def request_restore(self, snapshot_name: str) -> None:
        """Ask for a snapshot to be restored the next time the app starts, while
        nothing has the database open."""
        _write_json_atomic(
            self.restore_request_path, {"snapshot": snapshot_name, "requested_utc": _utc_now()}
        )

    def take_restore_request(self) -> Optional[str]:
        """Read and delete the request (deleted first, so a failure cannot loop)."""
        data = _read_json(self.restore_request_path)
        try:
            self.restore_request_path.unlink()
        except OSError:
            pass
        name = data.get("snapshot") if data else None
        return str(name) if name else None

    def find_snapshot(self, name: str) -> Optional[SnapshotInfo]:
        for snap in list_snapshots(self.backups_dir):
            if snap.path.name == name:
                try:
                    return snap if _sha256(snap.path) == snap.sha256 else None
                except OSError:
                    return None
        return None

    # -- recovery actions -----------------------------------------------------------

    def newest_verified_snapshot(self) -> Optional[SnapshotInfo]:
        for snap in list_snapshots(self.backups_dir):
            try:
                if _sha256(snap.path) == snap.sha256:
                    return snap
            except OSError:
                continue
        return None

    def move_to_quarantine(self, db_path: Path, reason: str) -> Optional[Path]:
        """Copy the database files into quarantine, then remove the originals
        so a replacement can take their place. Only used after an explicit
        user choice."""
        folder = quarantine_database_files(db_path, self.quarantine_dir, reason)
        if folder is None:
            return None
        for suffix in ("",) + SIDECAR_SUFFIXES:
            victim = Path(str(db_path) + suffix)
            if victim.exists():
                try:
                    victim.unlink()
                except OSError:
                    logger.exception("Could not remove %s after quarantining it", victim)
                    raise
        return folder

    def restore_snapshot(self, snapshot: SnapshotInfo, db_path: Path) -> Path:
        """Replace the (damaged) database with a verified snapshot. The current
        files are quarantined first, never overwritten."""
        if _sha256(snapshot.path) != snapshot.sha256:
            raise ValueError("Snapshot failed verification; refusing to restore it.")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = db_path.with_name(db_path.name + ".restore.tmp")
        try:
            tmp.unlink()  # debris from an interrupted earlier restore
        except OSError:
            pass
        # Prepare the replacement first: if a compressed snapshot cannot be unpacked
        # (or unpacks to something other than what was backed up) the current files
        # are still exactly where they were.
        if snapshot.compression:
            if not snapshot.raw_sha256:
                raise ValueError("Snapshot has no checksum for its contents; refusing to restore it.")
            try:
                digest, size = decompress_file(snapshot.path, tmp)
            except (SnapshotCompressionError, OSError) as exc:
                _discard(tmp)
                raise ValueError(f"Snapshot could not be unpacked; refusing to restore it ({exc}).") from exc
            if digest != snapshot.raw_sha256 or size != snapshot.db_size:
                _discard(tmp)
                raise ValueError("Snapshot unpacked to different data than was backed up; refusing to restore it.")
        else:
            shutil.copy2(snapshot.path, tmp)
        _fsync_file(tmp)
        folder = self.move_to_quarantine(db_path, "before-restore")
        os.replace(tmp, db_path)
        logger.warning("Restored %s over %s (previous files: %s)", snapshot.path.name, db_path, folder)
        # The user chose this state; the old known-good counts no longer apply.
        self.record_known_good(snapshot.note_count, snapshot.db_size)
        return db_path

    def start_empty(self, db_path: Path) -> Optional[Path]:
        folder = self.move_to_quarantine(db_path, "before-empty-start")
        logger.warning("Starting a new empty store; previous files kept in %s", folder)
        self.record_known_good(0, 0)
        return folder
