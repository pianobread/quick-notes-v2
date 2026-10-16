"""Protective helpers around the notes database file.

Three jobs, none of which ever modifies the original database:

* ``inspect_database_file``: read-only look at the file on disk (header,
  declared vs actual size, sidecar files). Catches a *truncated* database,
  which SQLite itself may only report later as "malformed".
* ``quarantine_database_files``: copy a suspect database and its sidecars
  into a timestamped folder with a manifest. Originals stay where they are.
* ``create_snapshot``: take a verified, point-in-time copy of the live
  database with SQLite's online backup API, then prune old snapshots
  without ever letting empty snapshots push out ones that hold notes.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import struct
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from storage.database import Database

logger = logging.getLogger(__name__)

SQLITE_MAGIC = b"SQLite format 3\x00"
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class DbFileReport:
    path: str
    exists: bool = False
    size: int = 0
    magic_ok: Optional[bool] = None
    page_size: Optional[int] = None
    declared_pages: Optional[int] = None
    declared_size: Optional[int] = None
    sidecars: Dict[str, int] = dataclasses.field(default_factory=dict)
    #: True only when the file is definitely shorter than its own header says
    #: and no WAL could explain it.
    truncated: bool = False
    #: Shorter than the header says, but a non-empty WAL exists, which can
    #: legitimately be the middle of a checkpoint. Worth logging, not alarming.
    truncated_possible: bool = False
    problems: List[str] = dataclasses.field(default_factory=list)

    @property
    def suspicious(self) -> bool:
        return bool(self.problems)

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


def inspect_database_file(path: Path) -> DbFileReport:
    path = Path(path)
    report = DbFileReport(path=str(path))

    for suffix in SIDECAR_SUFFIXES:
        side = Path(str(path) + suffix)
        try:
            if side.exists():
                report.sidecars[suffix] = side.stat().st_size
        except OSError:
            pass

    try:
        stat = path.stat()
    except FileNotFoundError:
        return report
    except OSError as exc:
        report.problems.append(f"cannot stat database file: {exc}")
        return report

    report.exists = True
    report.size = stat.st_size
    if report.size == 0:
        # A zero-length file is a valid brand-new database for SQLite.
        if report.sidecars.get("-wal", 0) > 0:
            report.problems.append("database file is empty but a non-empty WAL exists")
        return report

    try:
        with open(path, "rb") as handle:
            header = handle.read(100)
    except OSError as exc:
        report.problems.append(f"cannot read database header: {exc}")
        return report

    if len(header) < 100 or header[:16] != SQLITE_MAGIC:
        report.magic_ok = False
        report.problems.append("file does not start with a valid SQLite header")
        return report
    report.magic_ok = True

    (page_size,) = struct.unpack(">H", header[16:18])
    report.page_size = 65536 if page_size == 1 else page_size
    change_counter = struct.unpack(">I", header[24:28])[0]
    declared = struct.unpack(">I", header[28:32])[0]
    version_valid_for = struct.unpack(">I", header[92:96])[0]
    # The in-header page count is only trustworthy when these two agree
    # (SQLite's own rule); otherwise SQLite falls back to the file size.
    if declared > 0 and change_counter == version_valid_for and report.page_size:
        report.declared_pages = declared
        report.declared_size = declared * report.page_size
        if report.size < report.declared_size:
            if report.sidecars.get("-wal", 0) > 0:
                report.truncated_possible = True
            else:
                report.truncated = True
                report.problems.append(
                    f"database file is {report.size} bytes but its header says "
                    f"{report.declared_size} bytes ({declared} pages): it looks truncated"
                )
    if report.size % (report.page_size or 1) != 0 and not report.truncated:
        report.problems.append("file size is not a whole number of database pages")
    return report


# ---------------------------------------------------------------------------
# Quarantine (copy only; never move or modify originals)
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def quarantine_database_files(db_path: Path, quarantine_root: Path, reason: str) -> Optional[Path]:
    """Copy the database and any sidecars into ``quarantine_root`` with a
    manifest. Returns the folder, or None if there was nothing to copy.

    If an identical set of files was already quarantined, the existing
    folder is returned instead of piling up duplicates.
    """
    db_path = Path(db_path)
    quarantine_root = Path(quarantine_root)
    candidates = [db_path] + [Path(str(db_path) + s) for s in SIDECAR_SUFFIXES]
    present = [p for p in candidates if p.exists()]
    if not present:
        return None

    signature: Dict[str, str] = {}
    for p in present:
        try:
            signature[p.name] = _sha256(p)
        except OSError as exc:
            signature[p.name] = f"unreadable: {exc}"

    quarantine_root.mkdir(parents=True, exist_ok=True)
    for manifest in quarantine_root.glob("*/manifest.json"):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("signature") == signature:
            return manifest.parent

    safe_reason = "".join(c if c.isalnum() or c in "-_" else "-" for c in reason)[:40] or "unknown"
    folder = quarantine_root / f"{_utc_stamp()}-{safe_reason}"
    folder.mkdir(parents=True, exist_ok=False)

    files = []
    for p in present:
        entry = {"name": p.name, "sha256": signature[p.name]}
        try:
            shutil.copy2(p, folder / p.name)
            entry["size"] = (folder / p.name).stat().st_size
        except OSError as exc:
            entry["error"] = str(exc)
        files.append(entry)

    (folder / "manifest.json").write_text(
        json.dumps(
            {
                "reason": reason,
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "source": str(db_path),
                "signature": signature,
                "files": files,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    logger.warning("Quarantined %d database file(s) to %s (reason: %s)", len(files), folder, reason)
    return folder


# ---------------------------------------------------------------------------
# Verified snapshots
# ---------------------------------------------------------------------------

class SnapshotRefused(Exception):
    """The live database failed its own check, so no snapshot was taken."""


@dataclasses.dataclass
class SnapshotInfo:
    path: Path
    manifest_path: Path
    label: str
    created_utc: str
    note_count: int
    sha256: str
    size: int


def _count_notes(connection: sqlite3.Connection) -> int:
    return int(connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0])


def list_snapshots(backups_dir: Path) -> List[SnapshotInfo]:
    """Snapshots with a readable manifest, newest first."""
    out: List[SnapshotInfo] = []
    for manifest in Path(backups_dir).glob("notes-*.json"):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            db_file = manifest.with_suffix(".db")
            if not db_file.exists():
                continue
            out.append(
                SnapshotInfo(
                    path=db_file,
                    manifest_path=manifest,
                    label=str(data["label"]),
                    created_utc=str(data["created_utc"]),
                    note_count=int(data["note_count"]),
                    sha256=str(data["sha256"]),
                    size=int(data["size"]),
                )
            )
        except (OSError, ValueError, KeyError):
            continue
    out.sort(key=lambda s: (s.created_utc, s.path.name), reverse=True)
    return out


def create_snapshot(
    database: Database,
    backups_dir: Path,
    label: str,
    keep_per_label: int = 10,
    protect_with_notes: int = 3,
) -> SnapshotInfo:
    """Take a verified snapshot of the live database.

    Raises ``SnapshotRefused`` if the live database fails its integrity
    check, so a damaged store can never rotate good backups out.
    """
    backups_dir = Path(backups_dir)
    backups_dir.mkdir(parents=True, exist_ok=True)

    problems = database.quick_check()
    if problems:
        raise SnapshotRefused("; ".join(problems[:3]))

    live = database.connection
    note_count = _count_notes(live)

    stamp = _utc_stamp()
    final_db = backups_dir / f"notes-{label}-{stamp}.db"
    final_manifest = final_db.with_suffix(".json")
    tmp_db = backups_dir / f".{final_db.name}.tmp"

    dest = sqlite3.connect(str(tmp_db))
    try:
        live.backup(dest)
    finally:
        dest.close()

    # Verify the copy independently before it counts as a backup.
    check = sqlite3.connect(str(tmp_db))
    try:
        rows = [str(r[0]) for r in check.execute("PRAGMA integrity_check;").fetchall()]
        copied_count = _count_notes(check)
    finally:
        check.close()
    if rows != ["ok"] or copied_count != note_count:
        try:
            tmp_db.unlink()
        except OSError:
            pass
        raise SnapshotRefused(f"snapshot failed verification: {rows[:3]} notes {copied_count}/{note_count}")

    digest = _sha256(tmp_db)
    size = tmp_db.stat().st_size
    os.replace(tmp_db, final_db)
    final_manifest.write_text(
        json.dumps(
            {
                "label": label,
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "note_count": note_count,
                "sha256": digest,
                "size": size,
                "source": str(database.db_path),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    info = SnapshotInfo(
        path=final_db,
        manifest_path=final_manifest,
        label=label,
        created_utc=datetime.now(timezone.utc).isoformat(),
        note_count=note_count,
        sha256=digest,
        size=size,
    )
    logger.info("Snapshot %s created (%d notes, %d bytes)", final_db.name, note_count, size)
    prune_snapshots(backups_dir, keep_per_label=keep_per_label, protect_with_notes=protect_with_notes)
    return info


def prune_snapshots(backups_dir: Path, keep_per_label: int = 10, protect_with_notes: int = 3) -> List[Path]:
    """Delete old snapshots. Keeps the newest ``keep_per_label`` of each label,
    and additionally always keeps the newest ``protect_with_notes`` snapshots
    that actually contain notes, so a run of empty snapshots cannot push out
    the ones that matter."""
    snapshots = list_snapshots(backups_dir)
    keep: set = set()
    per_label: Dict[str, int] = {}
    for snap in snapshots:  # newest first
        per_label[snap.label] = per_label.get(snap.label, 0) + 1
        if per_label[snap.label] <= keep_per_label:
            keep.add(snap.path)
    protected = 0
    for snap in snapshots:
        if snap.note_count > 0 and protected < protect_with_notes:
            keep.add(snap.path)
            protected += 1

    removed: List[Path] = []
    for snap in snapshots:
        if snap.path in keep:
            continue
        for victim in (snap.path, snap.manifest_path):
            try:
                victim.unlink()
            except OSError:
                logger.exception("Could not remove old snapshot file %s", victim)
        removed.append(snap.path)
    return removed


# ---------------------------------------------------------------------------
# Text that could not be saved
# ---------------------------------------------------------------------------

def spill_note_html(recovered_dir: Path, note_id: Optional[int], content_html: str) -> Path:
    """Write text that the database refused to a plain file, so what the
    user typed is never held only in memory. One file per note, rewritten on
    each failed save, so it always holds the latest text."""
    recovered_dir = Path(recovered_dir)
    recovered_dir.mkdir(parents=True, exist_ok=True)
    name = f"note-{note_id if note_id is not None else 'unsaved'}.html"
    target = recovered_dir / name
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(content_html)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    return target
