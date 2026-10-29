"""Garbage collection of assets and manifests (storage plan 4.5). No Qt.

**Main thread only** (it uses the catalog). It is a separate, rare, conservative
job; a delete never triggers it. Nothing here trusts ``asset_refs``: reachability
is recomputed by scanning the data itself, so a wrong scan can only keep too much.

What is kept ("the mark set", a union):

* every ``asset://`` and ``component://`` reference in live notes, the Trash and
  **every revision**; the blobs of every manifest that is referenced;
* the checkpoint of every component draft;
* every asset listed by **every retained snapshot's** ``.assets`` list (so
  restoring a retained backup never finds a deleted file). A list that should exist
  but is missing or damaged **refuses the whole run**: not knowing is not
  permission.

What is removed, and how:

1. A candidate is an object (or catalog row) that is not marked **and** older than
   the grace period (default 14 days; age is the newer of the catalog time and the
   file's mtime, which a repeated ``put`` refreshes).
2. Candidates are **moved** to ``hold/<yyyymmdd>/<hash>``, never deleted, and their
   catalog rows are dropped (file first, database second: a crash in between leaves
   a row without a file, which the next run drops).
3. A held object that has become referenced again is **rescued** (moved back after
   a full check). This also covers the narrow race where a worker re-stored an old
   object while a run was in progress.
4. Holds older than ``hold_keep`` (default 30 days) are erased, after one more
   check that they are still unreferenced.
5. Manifests that nothing references and that are older than the grace period are
   removed; their blobs then become ordinary candidates on the same run.

Circuit breakers (a run is **refused**, nothing is touched): the caller says the
database integrity check failed or start-up verification has not completed; a
snapshot's asset list is unreadable; the database holds no notes while the store
holds objects (it looks wiped); or more than ``max_fraction`` of the store (and
more than ``min_allowed`` objects) would be held at once.

The first release runs with ``dry_run=True`` (the default): it computes and reports
exactly what it would do and changes nothing.

``erase_now`` is the explicit "Erase now": it ignores snapshots and holds, but never
touches anything a live note, Trash note, revision, referenced manifest or draft
still needs, and records a tombstone so a later restore can say "erased by you".
"""
from __future__ import annotations

import dataclasses
import logging
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

from storage.asset_backup import AssetListError, read_asset_list
from storage.asset_store import OK, AssetError, AssetStore, _fsync_dir, check_hash
from storage.catalog import AssetCatalog
from storage.database import StorageError
from storage.manifest import parse_stored
from storage.refs import extract_asset_hashes, extract_manifest_hashes
from storage.safety import list_snapshots

logger = logging.getLogger(__name__)

_DATE_FORMAT = "%Y%m%d"


@dataclasses.dataclass
class GcOptions:
    dry_run: bool = True
    grace: timedelta = timedelta(days=14)
    hold_keep: timedelta = timedelta(days=30)
    #: refuse if more than this share of the store would be held at once ...
    max_fraction: float = 0.25
    #: ... unless it is no more than this many objects (tiny stores)
    min_allowed: int = 10
    now: Optional[datetime] = None


@dataclasses.dataclass
class GcReport:
    dry_run: bool
    #: why the run did nothing, or None
    refused: Optional[str] = None
    objects: int = 0
    marked: int = 0
    #: objects held (or that would be)
    held: List[str] = dataclasses.field(default_factory=list)
    #: catalog rows dropped that had no file (or that would be)
    rows_dropped: List[str] = dataclasses.field(default_factory=list)
    rescued: List[str] = dataclasses.field(default_factory=list)
    holds_erased: List[str] = dataclasses.field(default_factory=list)
    manifests_removed: List[str] = dataclasses.field(default_factory=list)
    bytes_held: int = 0
    #: things that could not be moved or removed (left as they were)
    errors: List[str] = dataclasses.field(default_factory=list)

    @property
    def changed_nothing(self) -> bool:
        return not (self.held or self.rows_dropped or self.rescued or self.holds_erased or self.manifests_removed)

    def summary(self) -> str:
        mode = "dry run" if self.dry_run else "run"
        if self.refused:
            return f"Asset cleanup {mode} refused: {self.refused}"
        return (
            f"Asset cleanup {mode}: {self.objects} objects, {self.marked} in use; "
            f"{len(self.held)} to hold ({self.bytes_held} bytes), {len(self.rescued)} rescued, "
            f"{len(self.holds_erased)} holds erased, {len(self.manifests_removed)} manifests removed"
        )


class GcRefused(StorageError):
    pass


# ------------------------------------------------------------------------ marking


def _blobs_of(catalog: AssetCatalog, manifest_hashes: Iterable[str]) -> Set[str]:
    blobs: Set[str] = set()
    for manifest_hash in manifest_hashes:
        stored = catalog.get_manifest(manifest_hash)
        if stored is not None:
            blobs |= set(stored.blob_hashes)
    return blobs


def mark_in_use(catalog: AssetCatalog, backups_dir: Optional[Path], *, with_snapshots: bool = True):
    """``(marked asset hashes, referenced manifest hashes)``. Raises ``GcRefused``
    if a retained snapshot's asset list cannot be read."""
    assets, manifests, drafts = catalog.live_references()
    marked = set(assets) | set(drafts) | _blobs_of(catalog, manifests)
    if with_snapshots and backups_dir is not None:
        for snapshot in list_snapshots(backups_dir):
            try:
                needed = read_asset_list(snapshot)
            except AssetListError as exc:
                raise GcRefused(str(exc)) from exc
            for item in needed or []:
                marked.add(item.hash)
    return marked, set(manifests)


# ------------------------------------------------------------------------ helpers


def _now(options: GcOptions) -> datetime:
    return options.now or datetime.now(timezone.utc)


def _parse_utc(text: str) -> Optional[datetime]:
    try:
        value = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _remove_file(path: Path) -> None:
    """Delete an object file. Published objects are read-only, which on Windows
    blocks ``unlink``: clear the attribute first."""
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        path.unlink()


def _hold_folders(store: AssetStore):
    if not store.hold_dir.exists():
        return
    for folder in sorted(store.hold_dir.iterdir()):
        if folder.is_dir():
            try:
                day = datetime.strptime(folder.name, _DATE_FORMAT).replace(tzinfo=timezone.utc)
            except ValueError:
                continue  # not ours: never touched
            yield folder, day


def _held_files(folder: Path):
    for entry in folder.iterdir():
        if entry.is_file():
            try:
                check_hash(entry.name)
            except ValueError:
                continue
            yield entry


def _file_age_time(store: AssetStore, asset_hash: str) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(store.path_for(asset_hash).stat().st_mtime, timezone.utc)
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------------------- run


def run_gc(
    catalog: AssetCatalog,
    store: AssetStore,
    backups_dir: Optional[Path],
    options: Optional[GcOptions] = None,
    *,
    integrity_ok: bool = True,
    startup_verified: bool = True,
) -> GcReport:
    """One garbage-collection pass. Never raises for an expected refusal: the
    reason is in ``report.refused``. See the module docstring."""
    options = options or GcOptions()
    report = GcReport(dry_run=options.dry_run)
    now = _now(options)

    if not integrity_ok:
        report.refused = "the database integrity check failed"
        return report
    if not startup_verified:
        report.refused = "start-up verification has not completed after an unclean exit"
        return report

    try:
        marked, manifests_in_use = mark_in_use(catalog, backups_dir)
    except GcRefused as exc:
        report.refused = str(exc)
        return report
    report.marked = len(marked)

    objects = set(store.iter_hashes())
    report.objects = len(objects)
    if catalog.count_notes() == 0 and len(objects) > options.min_allowed:
        report.refused = f"the database holds no notes but the store holds {len(objects)} objects"
        return report

    # --- rescue: a held object that is in use again goes back
    for folder, _day in _hold_folders(store):
        for held in _held_files(folder):
            if held.name in marked:
                _rescue(catalog, store, held, report, options)

    # --- candidates
    row_hashes = {a.hash: a for a in catalog.list_assets()}
    candidates: List[str] = []
    for asset_hash in sorted(objects | set(row_hashes)):
        if asset_hash in marked:
            continue
        times = []
        row = row_hashes.get(asset_hash)
        if row is not None:
            created = _parse_utc(row.created_at)
            if created:
                times.append(created)
        file_time = _file_age_time(store, asset_hash)
        if file_time:
            times.append(file_time)
        if not times:
            continue  # nothing tells us its age: keep
        if now - max(times) < options.grace:
            continue
        candidates.append(asset_hash)

    with_files = [h for h in candidates if h in objects]
    limit = max(options.min_allowed, int(options.max_fraction * len(objects)))
    if len(with_files) > limit:
        report.refused = (
            f"{len(with_files)} of {len(objects)} objects would be held at once "
            f"(limit {limit}); something looks wrong, so nothing was touched"
        )
        return report

    # --- unreferenced manifests (their blobs are not marked via them, so they are
    # ordinary candidates; this removes the manifest row itself)
    stale_manifests = []
    for manifest_hash, created_text in catalog.list_manifest_rows():
        if manifest_hash in manifests_in_use:
            continue
        created = _parse_utc(created_text)
        if created is not None and now - created >= options.grace:
            stale_manifests.append(manifest_hash)

    report.held = with_files
    report.rows_dropped = [h for h in candidates if h not in objects]
    report.manifests_removed = stale_manifests
    for asset_hash in with_files:
        size = store.size_of(asset_hash)
        report.bytes_held += size or 0

    # --- erase old holds (decided now, executed below)
    expired = _expired_holds(store, marked, now, options, report)

    if options.dry_run:
        report.holds_erased = [p.name for p in expired]
        return report

    # --- act. Re-mark first: a change since the scan removes the candidate.
    try:
        marked2, manifests2 = mark_in_use(catalog, backups_dir)
    except GcRefused as exc:
        report.refused = str(exc)
        report.held, report.rows_dropped, report.manifests_removed = [], [], []
        return report
    to_hold = [h for h in with_files if h not in marked2]
    drop_rows = [h for h in candidates if h not in marked2]
    report.held = []
    report.bytes_held = 0
    day_dir = store.hold_dir / now.strftime(_DATE_FORMAT)
    for asset_hash in to_hold:
        try:
            _hold(store, asset_hash, day_dir)
        except OSError as exc:
            report.errors.append(f"{asset_hash}: {exc}")
            drop_rows = [h for h in drop_rows if h != asset_hash]  # still in the store: keep its row
            continue
        report.held.append(asset_hash)
    try:
        _fsync_dir(day_dir)
        _fsync_dir(store.hold_dir)
    except OSError:
        pass
    if drop_rows:
        catalog.drop_assets(drop_rows)
    report.rows_dropped = [h for h in drop_rows if h not in objects]
    remove_manifests = [h for h in stale_manifests if h not in manifests2]
    if remove_manifests:
        catalog.delete_manifests(remove_manifests)
    report.manifests_removed = remove_manifests

    # holds: re-check against the fresh mark before erasing anything for good
    for path in expired:
        if path.name in marked2:
            continue
        try:
            _remove_file(path)
            report.holds_erased.append(path.name)
        except OSError as exc:
            report.errors.append(f"hold {path.name}: {exc}")
    _remove_empty_hold_days(store)
    if report.held or report.holds_erased or report.rescued:
        logger.info(report.summary())
    return report


def _hold(store: AssetStore, asset_hash: str, day_dir: Path) -> None:
    store._mkdirs_durable(day_dir)  # noqa: SLF001 - same package
    target = day_dir / asset_hash
    source = store.path_for(asset_hash)
    if target.exists():
        # already held earlier today (a re-stored object being collected again)
        _remove_file(target)
    os.replace(source, target)


def _rescue(catalog: AssetCatalog, store: AssetStore, held: Path, report: GcReport, options: GcOptions) -> None:
    asset_hash = held.name
    if options.dry_run:
        report.rescued.append(asset_hash)
        return
    try:
        if store.exists(asset_hash):
            # the object is back already; the held copy is redundant but kept until it expires
            return
        data_ok = AssetStore._check(held, asset_hash, deep=True)  # noqa: SLF001
        if data_ok != OK:
            report.errors.append(f"held {asset_hash} is damaged ({data_ok}); not restored")
            return
        target = store.path_for(asset_hash)
        store._mkdirs_durable(target.parent)  # noqa: SLF001
        os.replace(held, target)
        size = store.size_of(asset_hash) or 0
        catalog.register_asset(asset_hash, size, "media")
        report.rescued.append(asset_hash)
    except (OSError, AssetError) as exc:
        report.errors.append(f"rescue {asset_hash}: {exc}")


def _expired_holds(store: AssetStore, marked: Set[str], now: datetime, options: GcOptions, report: GcReport) -> List[Path]:
    expired: List[Path] = []
    for folder, day in _hold_folders(store):
        if now - day >= options.hold_keep:
            expired.extend(p for p in _held_files(folder) if p.name not in marked)
    return expired


def _remove_empty_hold_days(store: AssetStore) -> None:
    for folder, _day in _hold_folders(store):
        try:
            folder.rmdir()  # only succeeds when empty
        except OSError:
            pass


# ------------------------------------------------------------------------ erase now


@dataclasses.dataclass
class EraseReport:
    erased: List[str] = dataclasses.field(default_factory=list)
    #: hash -> why it was left alone
    kept: Dict[str, str] = dataclasses.field(default_factory=dict)
    manifests_removed: List[str] = dataclasses.field(default_factory=list)
    errors: List[str] = dataclasses.field(default_factory=list)


def references_in_html(catalog: AssetCatalog, content_html: str):
    """``(asset hashes, manifest hashes)`` an HTML text refers to, with the blobs
    of its manifests included in the first set. Call it *before* the note is
    deleted, then pass the result to ``erase_now`` afterwards."""
    assets = set(extract_asset_hashes(content_html))
    manifests = set(extract_manifest_hashes(content_html))
    assets |= _blobs_of(catalog, manifests)
    return assets, manifests


def erase_now(
    catalog: AssetCatalog,
    store: AssetStore,
    asset_hashes: Iterable[str],
    manifest_hashes: Iterable[str] = (),
) -> EraseReport:
    """Erase these assets (and manifests) immediately, bypassing grace, holds and
    snapshot protection, **except** anything a live note, Trash note, revision,
    referenced manifest or draft still uses. Erased assets get a tombstone.
    Old snapshots keep the note text; that is not scrubbed."""
    report = EraseReport()
    assets_in_use, manifests_in_use, drafts = catalog.live_references()
    in_use = set(assets_in_use) | set(drafts) | _blobs_of(catalog, manifests_in_use)

    for manifest_hash in set(manifest_hashes):
        if manifest_hash in manifests_in_use:
            continue
        if catalog.has_manifest(manifest_hash):
            catalog.delete_manifests([manifest_hash])
            report.manifests_removed.append(manifest_hash)

    done: List[str] = []
    for asset_hash in sorted(set(asset_hashes)):
        if asset_hash in in_use:
            report.kept[asset_hash] = "still used by a note, its history, a diagram or a draft"
            continue
        try:
            _erase_files(store, asset_hash)
        except OSError as exc:
            report.errors.append(f"{asset_hash}: {exc}")
            continue
        done.append(asset_hash)
    if done:
        catalog.drop_assets(done)
        catalog.add_erased(done)
    report.erased = done
    return report


def _erase_files(store: AssetStore, asset_hash: str) -> None:
    path = store.path_for(asset_hash)
    try:
        _remove_file(path)
    except FileNotFoundError:
        pass
    if store.hold_dir.exists():
        for folder, _day in _hold_folders(store):
            held = folder / asset_hash
            try:
                _remove_file(held)
            except FileNotFoundError:
                pass
    if store.quarantine_dir.exists():
        for leftover in store.quarantine_dir.glob(f"{asset_hash}.*"):
            try:
                _remove_file(leftover)
            except FileNotFoundError:
                pass


@dataclasses.dataclass
class EraseNotesReport:
    notes_erased: int
    files: EraseReport

    def summary(self) -> str:
        parts = [f"{self.notes_erased} note(s) erased"]
        parts.append(f"{len(self.files.erased)} picture or diagram file(s) removed from this computer")
        if self.files.kept:
            parts.append(f"{len(self.files.kept)} kept because something else still uses them")
        if self.files.errors:
            parts.append(f"{len(self.files.errors)} could not be removed")
        return "; ".join(parts) + "."


def erase_notes_now(repository, catalog: AssetCatalog, store: AssetStore, note_ids: Iterable[int]) -> EraseNotesReport:
    """"Erase now" for notes in the Trash: collect what they and their history refer
    to, delete the notes for good, then ``erase_now`` those files and manifests (each
    one only if nothing else still uses it). Old backups keep the note text and the
    pictures until they expire; that is stated to the user."""
    wanted = set(note_ids)
    assets: Set[str] = set()
    manifests: Set[str] = set()
    ids: List[int] = []
    for note in repository.list_trash():
        if note.id not in wanted:
            continue
        ids.append(note.id)
        htmls = [note.content_html] + [r.content_html for r in repository.list_revisions(note.id)]
        for html in htmls:
            a, m = references_in_html(catalog, html)
            assets |= a
            manifests |= m
    erased = repository.purge(ids) if ids else 0
    return EraseNotesReport(erased, erase_now(catalog, store, assets, manifests))
