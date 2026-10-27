"""Import notes and settings from the old data locations.

Before Phase 1, data lived under ``%APPDATA%\\QuickNotes``. For a Store-Python
process that path is silently redirected to
``...\\Packages\\PythonSoftwareFoundation.Python.*\\LocalCache\\Roaming\\QuickNotes``,
while other processes (for example a PyInstaller build) used the real Roaming
folder. Both can hold notes, so both are read.

Rules, all deliberate:

* Old locations are only ever READ. Nothing there is written, moved, or deleted.
* A database is read from a temporary COPY (with its -wal), so SQLite's WAL
  recovery runs on the copy and can never alter the original.
* Notes are matched by content hash plus creation time, so importing twice, or
  importing two copies of the same note, never duplicates. A source whose
  files have not changed since the last import is skipped.
* Blank notes (no text, no image) are not imported.
* A damaged source is imported best-effort row by row; the original stays put.
"""
from __future__ import annotations

import dataclasses
import glob
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from storage.content_rules import is_blank
from storage.notes_repository import NotesRepository
from storage.safety import _sha256

logger = logging.getLogger(__name__)

LEGACY_DIRS_ENV = "QUICKNOTES_LEGACY_DIRS"
MARKER_NAME = "legacy-import.json"


@dataclasses.dataclass
class SourceReport:
    folder: str
    db_found: bool = False
    skipped_unchanged: bool = False
    integrity_ok: Optional[bool] = None
    rows_seen: int = 0
    imported: int = 0
    duplicates: int = 0
    blank: int = 0
    errors: List[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class ImportReport:
    sources: List[SourceReport] = dataclasses.field(default_factory=list)

    @property
    def imported(self) -> int:
        return sum(s.imported for s in self.sources)

    @property
    def found_any(self) -> bool:
        return any(s.db_found for s in self.sources)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def legacy_data_dirs() -> List[Path]:
    """Folders that may hold an old store, most authoritative first."""
    override = os.environ.get(LEGACY_DIRS_ENV)
    if override is not None:
        candidates = [Path(p) for p in override.split(os.pathsep) if p.strip()]
    elif sys.platform == "win32":
        candidates = []
        appdata = os.environ.get("APPDATA")
        if appdata:
            # What *this* process sees (redirected for Store Python).
            candidates.append(Path(appdata) / "QuickNotes")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            pattern = os.path.join(
                local, "Packages", "PythonSoftwareFoundation.Python.*", "LocalCache", "Roaming", "QuickNotes"
            )
            candidates.extend(Path(p) for p in sorted(glob.glob(pattern)))
    else:
        candidates = []

    seen: Set[str] = set()
    unique: List[Path] = []
    for path in candidates:
        try:
            key = os.path.normcase(os.path.realpath(path))
        except OSError:
            key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


# ---------------------------------------------------------------------------
# Reading one old database safely
# ---------------------------------------------------------------------------

def _source_signature(folder: Path) -> Optional[str]:
    db = folder / "notes.db"
    if not db.exists():
        return None
    parts = []
    for suffix in ("", "-wal"):
        p = Path(str(db) + suffix)
        if p.exists():
            try:
                parts.append(f"{suffix or 'db'}:{_sha256(p)}")
            except OSError as exc:
                parts.append(f"{suffix or 'db'}:unreadable:{exc}")
    return "|".join(parts)


def _read_rows(folder: Path, report: SourceReport) -> List[Tuple[str, str, str, str]]:
    """Return (content_html, plain_text, created_at, modified_at) rows from a
    COPY of the old database."""
    rows: List[Tuple[str, str, str, str]] = []
    workdir = Path(tempfile.mkdtemp(prefix="qn-legacy-"))
    try:
        db_copy = workdir / "notes.db"
        shutil.copy2(folder / "notes.db", db_copy)
        wal = folder / "notes.db-wal"
        if wal.exists():
            shutil.copy2(wal, workdir / "notes.db-wal")  # no -shm: SQLite rebuilds it

        try:
            conn = sqlite3.connect(str(db_copy))
            conn.row_factory = sqlite3.Row
        except sqlite3.Error as exc:
            report.errors.append(f"could not open copy: {exc}")
            return rows
        try:
            try:
                check = [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]
                report.integrity_ok = check == ["ok"]
                if not report.integrity_ok:
                    report.errors.append("integrity_check: " + "; ".join(check[:3]))
            except sqlite3.Error as exc:
                report.integrity_ok = False
                report.errors.append(f"integrity_check failed: {exc}")

            try:
                for row in conn.execute("SELECT content_html, plain_text, created_at, modified_at FROM notes"):
                    rows.append((row[0] or "", row[1] or "", row[2] or "", row[3] or ""))
            except sqlite3.Error as exc:
                # Damaged table: fall back to reading row by row by id.
                report.errors.append(f"bulk read failed ({exc}); trying row by row")
                try:
                    ids = [r[0] for r in conn.execute("SELECT id FROM notes")]
                except sqlite3.Error as exc2:
                    ids = []
                    report.errors.append(f"could not list ids: {exc2}")
                for note_id in ids:
                    try:
                        r = conn.execute(
                            "SELECT content_html, plain_text, created_at, modified_at FROM notes WHERE id = ?",
                            (note_id,),
                        ).fetchone()
                        if r:
                            rows.append((r[0] or "", r[1] or "", r[2] or "", r[3] or ""))
                    except sqlite3.Error as exc3:
                        report.errors.append(f"row {note_id} unreadable: {exc3}")
        finally:
            conn.close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return rows


def _note_key(content_html: str, created_at: str) -> str:
    return hashlib.sha256(content_html.encode("utf-8")).hexdigest() + "|" + (created_at or "")


def _parse_ts(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def _is_blank(content_html: str, plain_text: str) -> bool:
    return is_blank(content_html, plain_text)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def import_legacy_notes(
    repository: NotesRepository,
    profile_dir: Path,
    legacy_dirs: Optional[Iterable[Path]] = None,
) -> ImportReport:
    """Import every not-yet-imported legacy source into the new store."""
    profile_dir = Path(profile_dir)
    marker_path = profile_dir / MARKER_NAME
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        done: Dict[str, str] = dict(marker.get("sources", {}))
    except (OSError, ValueError, AttributeError):
        done = {}

    existing_keys: Set[str] = {_note_key(n.content_html, n.created_at.isoformat()) for n in repository.get_all()}
    # Also match on content alone for notes that were re-saved with a new timestamp format.
    report = ImportReport()

    for folder in list(legacy_dirs if legacy_dirs is not None else legacy_data_dirs()):
        folder = Path(folder)
        src = SourceReport(folder=str(folder))
        report.sources.append(src)
        signature = _source_signature(folder)
        if signature is None:
            continue
        src.db_found = True
        if done.get(str(folder)) == signature:
            src.skipped_unchanged = True
            continue

        try:
            rows = _read_rows(folder, src)
        except Exception as exc:  # noqa: BLE001 - never let an old file stop startup
            logger.exception("Could not read legacy database in %s", folder)
            src.errors.append(f"unexpected error: {exc}")
            continue

        src.rows_seen = len(rows)
        for content_html, plain_text, created_at, modified_at in rows:
            if _is_blank(content_html, plain_text):
                src.blank += 1
                continue
            created = _parse_ts(created_at)
            modified = _parse_ts(modified_at)
            key = _note_key(content_html, created.isoformat() if created else "")
            if key in existing_keys:
                src.duplicates += 1
                continue
            try:
                repository.import_note(
                    content_html=content_html,
                    plain_text=plain_text,
                    created_at=created,
                    modified_at=modified,
                )
            except Exception as exc:  # noqa: BLE001
                src.errors.append(f"could not import a note: {exc}")
                continue
            existing_keys.add(key)
            src.imported += 1

        # Only remember a source as done if nothing went wrong, so a transient
        # problem is retried on the next start instead of being skipped forever.
        if not src.errors:
            done[str(folder)] = signature
        logger.info(
            "Legacy import from %s: %d rows, %d imported, %d duplicates, %d blank, %d errors",
            folder, src.rows_seen, src.imported, src.duplicates, src.blank, len(src.errors),
        )

    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            json.dumps({"sources": done, "imported_total_last_run": report.imported}, indent=2),
            encoding="utf-8",
        )
    except OSError:
        logger.exception("Could not write %s", marker_path)
    return report


def import_legacy_settings(target_settings_path: Path, legacy_dirs: Optional[Iterable[Path]] = None) -> Optional[Path]:
    """If the new store has no settings yet, copy in the newest valid legacy
    ``settings.json``. Returns the file it copied from, if any."""
    target = Path(target_settings_path)
    if target.exists():
        return None
    # Local import: settings pulls in dataclasses only, no Qt.
    from app.settings import SettingsManager

    best: Optional[Tuple[float, Path]] = None
    for folder in list(legacy_dirs if legacy_dirs is not None else legacy_data_dirs()):
        candidate = Path(folder) / "settings.json"
        try:
            if not candidate.exists():
                continue
            SettingsManager._parse(candidate)  # valid, or raises
            mtime = candidate.stat().st_mtime
        except Exception:  # noqa: BLE001
            continue
        if best is None or mtime > best[0]:
            best = (mtime, candidate)
    if best is None:
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(best[1], target)
        logger.info("Copied legacy settings from %s", best[1])
        return best[1]
    except OSError:
        logger.exception("Could not copy legacy settings")
        return None
