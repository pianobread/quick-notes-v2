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
from storage import snapshot_files
from storage.snapshot_files import SnapshotCompressionError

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
    #: The asset list written next to the snapshot (None for snapshots made before
    #: asset lists existed: those hold their pictures inline and need no assets).
    assets_path: Optional[Path] = None
    asset_count: int = 0
    assets_sha256: Optional[str] = None
    #: ``"xz"`` when ``path`` is a compressed copy; ``sha256`` / ``size`` then describe
    #: the compressed file and ``raw_sha256`` / ``raw_size`` the SQLite file inside it.
    compression: Optional[str] = None
    raw_sha256: Optional[str] = None
    raw_size: Optional[int] = None

    @property
    def db_size(self) -> int:
        """Size of the SQLite database this snapshot restores to."""
        return self.raw_size if self.raw_size is not None else self.size


def _count_notes(connection: sqlite3.Connection) -> int:
    return int(connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0])


def list_snapshots(backups_dir: Path) -> List[SnapshotInfo]:
    """Snapshots with a readable manifest, newest first."""
    out: List[SnapshotInfo] = []
    for manifest in Path(backups_dir).glob("notes-*.json"):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            db_file = snapshot_files.data_file_for(manifest)
            if db_file is None:
                continue
            compression = snapshot_files.compression_of(db_file)
            if compression != (data.get("compression") or None):
                continue  # file and manifest disagree: not a usable pair
            raw_sha256 = raw_size = None
            if compression:
                raw_sha256 = str(data["raw_sha256"])
                raw_size = int(data["raw_size"])
            assets_meta = data.get("assets") if isinstance(data.get("assets"), dict) else None
            out.append(
                SnapshotInfo(
                    path=db_file,
                    manifest_path=manifest,
                    label=str(data["label"]),
                    created_utc=str(data["created_utc"]),
                    note_count=int(data["note_count"]),
                    sha256=str(data["sha256"]),
                    size=int(data["size"]),
                    assets_path=(manifest.with_suffix(".assets") if assets_meta else None),
                    asset_count=int(assets_meta.get("count", 0)) if assets_meta else 0,
                    assets_sha256=str(assets_meta["sha256"]) if assets_meta and assets_meta.get("sha256") else None,
                    compression=compression,
                    raw_sha256=raw_sha256,
                    raw_size=raw_size,
                )
            )
        except (OSError, ValueError, KeyError):
            continue
    out.sort(key=lambda s: (s.created_utc, s.path.name), reverse=True)
    return out


# Files a snapshot in progress leaves behind if the process dies mid-way.
_STALE_TMP_GLOBS = (".notes-*.tmp", ".notes-*.tmp-journal", "notes-*.json.tmp", "notes-*.assets.tmp")
#: A manifest with no database is only ever debris if it is older than this;
#: a younger one may belong to a snapshot being published right now.
_ORPHAN_MANIFEST_MIN_AGE_SECONDS = 600


def _fsync_dir(directory: Path) -> None:
    """Persist a rename or create inside ``directory``. Windows cannot open a
    directory for this, so it is best effort and silently skipped there."""
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _fsync_file(path: Path) -> None:
    """Flush an existing file to disk.

    Opened ``r+b`` on purpose: on Windows ``os.fsync`` calls FlushFileBuffers,
    which needs write access, and fails with EBADF on a read-only handle.
    Nothing is written; the file is only opened for writing so it can be flushed.
    """
    with open(path, "r+b") as handle:
        handle.flush()
        os.fsync(handle.fileno())


def _write_text_durable(path: Path, text: str) -> None:
    """temp file, flush, fsync, rename: the file is either absent or complete.

    Written with ``newline="\n"`` so the bytes on disk are exactly ``text`` encoded.
    Text mode would turn every ``\n`` into ``\r\n`` on Windows, and a checksum
    computed over ``text`` (the asset list's) would then never match the file."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def sweep_stale_snapshot_files(backups_dir: Path) -> List[Path]:
    """Remove debris from interrupted snapshots: leftover temp files, and
    manifests whose database never arrived. A database *without* a manifest is
    left alone (it may be the only copy of something); it is simply not listed.
    Returns what was removed."""
    backups_dir = Path(backups_dir)
    removed: List[Path] = []
    if not backups_dir.exists():
        return removed
    for pattern in _STALE_TMP_GLOBS:
        for leftover in backups_dir.glob(pattern):
            try:
                leftover.unlink()
                removed.append(leftover)
            except OSError:
                logger.exception("Could not remove stale snapshot temp file %s", leftover)
    now = time.time()
    for manifest in backups_dir.glob("notes-*.json"):
        if snapshot_files.data_file_for(manifest) is not None:
            continue
        try:
            if now - manifest.stat().st_mtime < _ORPHAN_MANIFEST_MIN_AGE_SECONDS:
                continue
            manifest.unlink()
            removed.append(manifest)
        except OSError:
            logger.exception("Could not remove orphan manifest %s", manifest)
    for listing in backups_dir.glob("notes-*.assets"):
        if snapshot_files.data_file_for(listing) is not None:
            continue
        try:
            if now - listing.stat().st_mtime < _ORPHAN_MANIFEST_MIN_AGE_SECONDS:
                continue
            listing.unlink()
            removed.append(listing)
        except OSError:
            logger.exception("Could not remove orphan asset list %s", listing)
    if removed:
        logger.info("Removed %d stale snapshot file(s) from %s", len(removed), backups_dir)
    return removed


def _asset_set_of(conn: sqlite3.Connection) -> Dict[str, Optional[int]]:
    from storage.catalog import collect_asset_set  # late import: catalog -> asset_store -> this module

    return collect_asset_set(conn)


def _integrity_problems(connection: sqlite3.Connection) -> List[str]:
    rows = [str(r[0]) for r in connection.execute("PRAGMA integrity_check;").fetchall()]
    return [] if rows == ["ok"] else rows


def create_snapshot(
    database: Database,
    backups_dir: Path,
    label: str,
    keep_per_label: int = 10,
    protect_with_notes: int = 3,
    compress: bool = True,
) -> SnapshotInfo:
    """Take a verified snapshot of the live database.

    Raises ``SnapshotRefused`` if the live database fails its integrity
    check, so a damaged store can never rotate good backups out. The copy is
    stored xz-compressed unless ``compress`` is False (or compressing fails:
    an uncompressed backup is always better than none).
    """
    problems = database.quick_check()
    if problems:
        raise SnapshotRefused("; ".join(problems[:3]))
    return _publish_snapshot(
        database.connection, database.db_path, backups_dir, label, keep_per_label, protect_with_notes, compress
    )


def create_snapshot_of_file(
    db_path: Path,
    backups_dir: Path,
    label: str,
    keep_per_label: int = 10,
    protect_with_notes: int = 3,
    compress: bool = True,
) -> SnapshotInfo:
    """Like :func:`create_snapshot`, for a database file nothing has open yet.

    Used before an upgrade runs (the migration step must never be the first
    thing to touch the user's data). Opens its own short-lived connection with
    no pragmas, no schema work and no migration, and closes it again, so the
    caller can open the database normally afterwards. Opening normally also
    lets SQLite roll back a hot journal left by a crash.
    """
    db_path = Path(db_path)
    if not db_path.exists():
        raise SnapshotRefused(f"{db_path} does not exist")
    try:
        live = sqlite3.connect(str(db_path))
    except sqlite3.Error as exc:
        raise SnapshotRefused(f"cannot open database: {exc}") from exc
    try:
        try:
            problems = _integrity_problems(live)
            if problems:
                raise SnapshotRefused("; ".join(problems[:3]))
            return _publish_snapshot(
                live, db_path, backups_dir, label, keep_per_label, protect_with_notes, compress
            )
        except sqlite3.Error as exc:
            raise SnapshotRefused(f"cannot read database: {exc}") from exc
    finally:
        live.close()


def _publish_snapshot(
    live: sqlite3.Connection,
    source_path: Path,
    backups_dir: Path,
    label: str,
    keep_per_label: int,
    protect_with_notes: int,
    compress: bool = True,
) -> SnapshotInfo:
    """Copy ``live`` into the backups folder and publish it crash-safely.

    Order, so that a crash at any point leaves only debris, never a listed
    snapshot that is incomplete:

    1. backup API into ``.notes-<...>.db.tmp``, verified independently, fsynced;
    2. unless ``compress`` is off, an xz copy is written to ``.notes-<...>.db.xz.tmp``
       and decoded again; it is used only if it decodes to exactly the verified bytes
       (otherwise the plain copy is kept: a backup is never lost to a compression problem);
    3. asset list and manifest written (temp, fsync, rename);
    4. the data file renamed to its final name. Listing needs *both* files, so the
       snapshot becomes visible at this last step.

    A crash before step 4 leaves a temp file or a manifest without a data file;
    ``sweep_stale_snapshot_files`` removes both on the next snapshot.
    """
    backups_dir = Path(backups_dir)
    backups_dir.mkdir(parents=True, exist_ok=True)
    sweep_stale_snapshot_files(backups_dir)

    note_count = _count_notes(live)

    stamp = _utc_stamp()
    base_name = f"notes-{label}-{stamp}"
    final_manifest = backups_dir / (base_name + ".json")
    final_assets = backups_dir / (base_name + ".assets")
    tmp_db = backups_dir / f".{base_name}.db.tmp"

    dest = sqlite3.connect(str(tmp_db))
    try:
        live.backup(dest)
    finally:
        dest.close()

    # Verify the copy independently before it counts as a backup.
    check = sqlite3.connect(str(tmp_db))
    asset_set: Dict[str, Optional[int]] = {}
    try:
        rows = [str(r[0]) for r in check.execute("PRAGMA integrity_check;").fetchall()]
        copied_count = _count_notes(check)
        if rows == ["ok"]:
            # Computed from the verified copy itself, so the list matches exactly
            # what a restore of this snapshot will need.
            asset_set = _asset_set_of(check)
    finally:
        check.close()
    if rows != ["ok"] or copied_count != note_count:
        try:
            tmp_db.unlink()
        except OSError:
            pass
        raise SnapshotRefused(f"snapshot failed verification: {rows[:3]} notes {copied_count}/{note_count}")

    assets_text = json.dumps(
        {"format": 1, "assets": [{"hash": h, "size": asset_set[h]} for h in sorted(asset_set)]}, indent=1
    )
    _fsync_file(tmp_db)
    raw_digest = _sha256(tmp_db)
    raw_size = tmp_db.stat().st_size
    stored_tmp, digest, size = tmp_db, raw_digest, raw_size
    compression: Optional[str] = None
    final_db = backups_dir / (base_name + snapshot_files.SUFFIX_RAW)
    if compress:
        xz_tmp = backups_dir / f".{base_name}{snapshot_files.SUFFIX_XZ}.tmp"
        try:
            snapshot_files.compress_file(tmp_db, xz_tmp)
            if snapshot_files.decompressed_digest(xz_tmp) != (raw_digest, raw_size):
                raise SnapshotCompressionError("the compressed copy does not decode to the verified database")
            stored_tmp, digest, size = xz_tmp, _sha256(xz_tmp), xz_tmp.stat().st_size
            compression = snapshot_files.XZ
            final_db = backups_dir / (base_name + snapshot_files.SUFFIX_XZ)
        except (OSError, SnapshotCompressionError):
            logger.exception("Could not compress snapshot %s; keeping the plain copy", base_name)
            try:
                xz_tmp.unlink()
            except OSError:
                pass
    created = datetime.now(timezone.utc).isoformat()
    _write_text_durable(final_assets, assets_text)  # before the manifest that vouches for it
    manifest_data: Dict[str, object] = {
        "label": label,
        "created_utc": created,
        "note_count": note_count,
        "sha256": digest,
        "size": size,
        "source": str(source_path),
        "assets": {
            "count": len(asset_set),
            "sha256": hashlib.sha256(assets_text.encode("utf-8")).hexdigest(),
        },
    }
    if compression:
        manifest_data.update({"compression": compression, "raw_sha256": raw_digest, "raw_size": raw_size})
    _write_text_durable(final_manifest, json.dumps(manifest_data, indent=2))
    os.replace(stored_tmp, final_db)
    if stored_tmp is not tmp_db:
        try:
            tmp_db.unlink()  # the plain copy is only a stepping stone now
        except OSError:
            logger.warning("Could not remove %s", tmp_db)
    _fsync_dir(backups_dir)
    info = SnapshotInfo(
        path=final_db,
        manifest_path=final_manifest,
        label=label,
        created_utc=created,
        note_count=note_count,
        sha256=digest,
        size=size,
        assets_path=final_assets,
        asset_count=len(asset_set),
        assets_sha256=hashlib.sha256(assets_text.encode("utf-8")).hexdigest(),
        compression=compression,
        raw_sha256=raw_digest if compression else None,
        raw_size=raw_size if compression else None,
    )
    logger.info(
        "Snapshot %s created (%d notes, %d bytes%s)", final_db.name, note_count, size,
        f", {raw_size} before compression" if compression else "",
    )
    prune_snapshots(backups_dir, keep_per_label=keep_per_label, protect_with_notes=protect_with_notes)
    return info


_PINS_FILE = "pins.json"


def _read_pins(backups_dir: Path) -> List[str]:
    try:
        data = json.loads((Path(backups_dir) / _PINS_FILE).read_text(encoding="utf-8"))
        return [str(n) for n in data.get("pinned", [])]
    except (OSError, ValueError, AttributeError):
        return []


def pinned_snapshots(backups_dir: Path) -> List[str]:
    """File names of snapshots that retention must never remove."""
    return _read_pins(backups_dir)


def _write_pins(backups_dir: Path, names: List[str]) -> None:
    _write_text_durable(Path(backups_dir) / _PINS_FILE, json.dumps({"pinned": sorted(set(names))}, indent=2))


def pin_snapshot(backups_dir: Path, snapshot_name: str) -> None:
    """Exempt a snapshot from pruning (the one taken before a data-rewriting
    migration, until the owner releases it)."""
    _write_pins(backups_dir, _read_pins(backups_dir) + [snapshot_name])


def unpin_snapshot(backups_dir: Path, snapshot_name: str) -> None:
    _write_pins(backups_dir, [n for n in _read_pins(backups_dir) if n != snapshot_name])


def prune_snapshots(backups_dir: Path, keep_per_label: int = 10, protect_with_notes: int = 3) -> List[Path]:
    """Delete old snapshots. Keeps the newest ``keep_per_label`` of each label,
    and additionally always keeps the newest ``protect_with_notes`` snapshots
    that actually contain notes, so a run of empty snapshots cannot push out
    the ones that matter. Pinned snapshots (``pin_snapshot``) are never removed."""
    snapshots = list_snapshots(backups_dir)
    keep: set = {snap.path for snap in snapshots if snap.path.name in set(_read_pins(backups_dir))}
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
        for victim in (snap.path, snap.manifest_path, snap.manifest_path.with_suffix(".assets")):
            try:
                victim.unlink()
            except FileNotFoundError:
                pass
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
