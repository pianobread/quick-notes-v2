"""Startup state machine for the notes store (no UI imports).

Order of events:

1. Import legacy settings if this store has none.
2. Look at the files on disk (read-only). Damaged or missing-with-history
   stores are reported, a copy is quarantined, and the *user* chooses.
3. If an upgrade is pending, take a verified "premigrate" snapshot of the
   file first (nothing may rewrite the user's data before a backup exists).
   Then open the database (durable single-owner pragmas) and run a full
   integrity check plus a "did it shrink?" comparison with the last
   known-good counts.
4. Import any not-yet-imported notes from the legacy locations (copy-only).
5. Take verified snapshots, record the new known-good state.

The user is never silently given an empty store when a previous one existed.
Choices are made through the ``ask`` callback so the UI stays out of here.
"""
from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Callable, Iterable, List, Optional

from storage.asset_backup import snapshot_coverage
from storage.asset_health import PendingDraft, VerifyReport, check_drafts, verify_assets
from storage.asset_store import AssetStore
from storage.catalog import AssetCatalog
from storage.database import Database, StorageError
from storage.legacy_import import ImportReport, import_legacy_notes, import_legacy_settings
from storage.notes_repository import NotesRepository
from storage.maintenance import vacuum_if_worthwhile
from storage.safety import SnapshotRefused, create_snapshot, create_snapshot_of_file, quarantine_database_files
from storage.store import (
    DAMAGED,
    FIRST_RUN,
    MISSING_WITH_HISTORY,
    OK,
    SHRUNK,
    Store,
    StoreHealth,
)

logger = logging.getLogger(__name__)

# Choices offered to / returned from the user.
RESTORE = "restore"
START_EMPTY = "empty"
KEEP_CURRENT = "continue"
QUIT = "quit"


class StartupAborted(Exception):
    """The user chose to quit instead of continuing with a problem store."""


@dataclasses.dataclass
class RecoveryPrompt:
    health: StoreHealth
    quarantine_folder: Optional[Path]
    snapshot_name: Optional[str]
    snapshot_notes: Optional[int]
    choices: List[str]
    #: Asset files the newest verified backup needs that this machine lacks (0 when
    #: complete or when the backup predates asset lists). Restoring is still offered:
    #: missing pictures show placeholders and can be fetched from an off-site copy.
    snapshot_missing_assets: int = 0


AskFn = Callable[[RecoveryPrompt], str]


@dataclasses.dataclass
class StartupResult:
    database: Database
    store: Store
    first_run: bool
    unclean_previous_exit: bool
    import_report: Optional[ImportReport]
    events: List[str]
    asset_store: Optional[AssetStore] = None
    catalog: Optional[AssetCatalog] = None
    asset_report: Optional[VerifyReport] = None
    #: Component editing checkpoints left by an editor that closed abnormally.
    pending_drafts: List[PendingDraft] = dataclasses.field(default_factory=list)


def _count_notes(database: Database) -> int:
    return int(database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0])


def _snapshot(database: Database, store: Store, label: str, events: List[str]) -> bool:
    """Take a snapshot; True if it succeeded."""
    try:
        info = create_snapshot(database, store.backups_dir, label)
        events.append(f"snapshot {label}: {info.note_count} notes")
        return True
    except SnapshotRefused as exc:
        logger.error("Snapshot '%s' refused: %s", label, exc)
        events.append(f"snapshot {label} refused: {exc}")
    except Exception:  # noqa: BLE001 - a failed backup must not stop the app
        logger.exception("Snapshot '%s' failed", label)
        events.append(f"snapshot {label} failed")
    return False


def _premigration_snapshot(store: Store, db_path: Path, events: List[str]) -> Optional[StoreHealth]:
    """Back up the file before an upgrade changes it.

    Returns None when the snapshot exists and the upgrade may proceed. Returns
    a DAMAGED health when the file fails its integrity check (the normal
    recovery prompt then takes over, and no upgrade runs on a damaged file).
    Raises StorageError if a backup cannot be written at all: upgrading
    without one is the one thing this step exists to prevent.
    """
    try:
        info = create_snapshot_of_file(db_path, store.backups_dir, "premigrate")
    except SnapshotRefused as exc:
        logger.error("Pre-migration snapshot refused: %s", exc)
        events.append(f"snapshot premigrate refused: {exc}")
        return StoreHealth(DAMAGED, [f"The database failed its check before an upgrade: {exc}"])
    except Exception as exc:  # noqa: BLE001
        logger.exception("Pre-migration snapshot failed")
        events.append("snapshot premigrate failed")
        raise StorageError(
            f"Could not back up the notes database before upgrading it ({exc}). "
            "Nothing was changed. Free some disk space or check the backups folder and start again."
        ) from exc
    events.append(f"snapshot premigrate: {info.note_count} notes")
    return None


def open_store(
    profile_dir: Path,
    db_path: Path,
    settings_path: Path,
    ask: AskFn,
    *,
    backups_dir: Optional[Path] = None,
    quarantine_dir: Optional[Path] = None,
    legacy_dirs: Optional[Iterable[Path]] = None,
    use_legacy: bool = True,
) -> StartupResult:
    store = Store(profile_dir, backups_dir=backups_dir, quarantine_dir=quarantine_dir)
    events: List[str] = []
    legacy = list(legacy_dirs) if legacy_dirs is not None else None

    if use_legacy:
        copied = import_legacy_settings(settings_path, legacy)
        if copied:
            events.append(f"settings copied from {copied}")

    requested = store.take_restore_request()
    if requested:
        snapshot = store.find_snapshot(requested)
        if snapshot is None:
            events.append(f"requested restore of {requested} skipped: not found or failed verification")
            logger.error("Requested restore of %s skipped (missing or unverified)", requested)
        else:
            store.restore_snapshot(snapshot, db_path)
            events.append(f"restored {snapshot.path.name} at the user's request")

    health = store.evaluate_before_open(db_path)
    database: Optional[Database] = None

    for _attempt in range(4):
        if health.kind in (DAMAGED, MISSING_WITH_HISTORY):
            health = _resolve(store, db_path, health, ask, events)

        if Database.needs_migration(db_path):
            blocked = _premigration_snapshot(store, db_path, events)
            if blocked is not None:
                health = blocked
                continue

        database = Database(db_path)
        try:
            database.connect()
        except StorageError as exc:
            logger.error("Could not open the database: %s", exc)
            health = StoreHealth(DAMAGED, [str(exc)])
            database = None
            continue

        post = store.evaluate_after_open(database)
        if post.kind == DAMAGED:
            database.close()
            database = None
            health = post
            continue
        if post.kind == SHRUNK:
            choice = _ask(store, db_path, post, ask, events, allow_keep=True)
            if choice == KEEP_CURRENT:
                events.append("user kept the current (smaller) store")
                break
            database.close()
            database = None
            # The user has already decided; do not ask again for the same problem.
            health = StoreHealth(OK)
            if choice == RESTORE:
                _apply_restore(store, db_path, events)
            elif choice == START_EMPTY:
                store.start_empty(db_path)
                events.append("started a new empty store at the user's request")
            continue
        break

    if database is None:
        raise StorageError("The notes database could not be opened or recovered.")

    first_run = store.identity() is None
    store.ensure_identity()
    repository = NotesRepository(database)

    report: Optional[ImportReport] = None
    if use_legacy:
        before = _count_notes(database)
        if before > 0:
            _snapshot(database, store, "preimport", events)
        report = import_legacy_notes(repository, profile_dir, legacy)
        if report.imported:
            events.append(f"imported {report.imported} notes from legacy locations")

    snapshot_ok = _snapshot(database, store, "startup", events)
    # Compact the file if deletes have left a lot of free space (at most once a day, and only
    # with the snapshot just taken to fall back on). Never stops the app.
    vacuum = vacuum_if_worthwhile(database, store, has_verified_snapshot=snapshot_ok)
    if vacuum.ran or vacuum.problem:
        events.append(vacuum.summary())
    store.record_known_good(_count_notes(database), _db_size(db_path))
    previous_clean = store.mark_started()
    asset_store, asset_catalog, asset_report, drafts = _prepare_assets(
        database, store, previous_clean, events, verify_all=any(e.startswith('restored ') for e in events)
    )
    return StartupResult(
        database=database,
        store=store,
        first_run=first_run,
        unclean_previous_exit=previous_clean is False,
        import_report=report,
        events=events,
        asset_store=asset_store,
        catalog=asset_catalog,
        asset_report=asset_report,
        pending_drafts=drafts,
    )


def _prepare_assets(
    database: Database,
    store: Store,
    previous_clean: Optional[bool],
    events: List[str],
    verify_all: bool = False,
):
    """Open the asset store and run the cheap start-up checks (plan 4.7).

    Never stops the app: a problem here is logged and reported in ``events``.
    Returns (asset_store, catalog, report, pending_drafts); the store and
    catalog are None only if they could not be created at all.
    """
    catalog = AssetCatalog(database)
    asset_store = AssetStore(store.assets_dir)
    report: Optional[VerifyReport] = None
    drafts: List[PendingDraft] = []
    try:
        asset_store.ensure_layout()
        if store.state().get("refs_dirty") or previous_clean is not True:
            # The reference index is derived: rebuild it from the notes after anything
            # that could have left it stale (a failed index update, an unclean exit).
            try:
                rebuilt = catalog.rebuild_refs()
                store.clear_refs_dirty()
                events.append(f"reference index rebuilt ({rebuilt.refs} references)")
            except Exception:  # noqa: BLE001 - the index is never required to start
                logger.exception("Could not rebuild the reference index")
                events.append("reference index rebuild failed")
        swept = asset_store.sweep_tmp()  # nothing can be in flight at start
        if swept:
            events.append(f"removed {swept} stale asset temp file(s)")
        if verify_all or previous_clean is not True:
            # After a restore the database is an older copy: check every asset it
            # knows. After an unclean (or unknown) exit: re-check what was written
            # since the last clean shutdown, or everything if none was recorded.
            since = None if verify_all else store.state().get("last_clean_shutdown_utc")
            report = verify_assets(catalog, asset_store, catalog.list_assets(created_since=since))
            events.append(f"asset check: {report.summary()}")
        drafts = check_drafts(catalog, asset_store)
        if drafts:
            events.append(f"{len(drafts)} unsaved component draft(s) found")
    except Exception:  # noqa: BLE001 - asset housekeeping must not stop the app
        logger.exception("Asset start-up checks failed")
        events.append("asset start-up checks failed")
    return asset_store, catalog, report, drafts


def _db_size(db_path: Path) -> int:
    try:
        return Path(db_path).stat().st_size
    except OSError:
        return 0


def _ask(
    store: Store,
    db_path: Path,
    health: StoreHealth,
    ask: AskFn,
    events: List[str],
    allow_keep: bool = False,
    folder: Optional[Path] = None,
) -> str:
    snapshot = store.newest_verified_snapshot()
    choices: List[str] = []
    if snapshot is not None:
        choices.append(RESTORE)
    choices.append(START_EMPTY)
    if allow_keep:
        choices.append(KEEP_CURRENT)
    choices.append(QUIT)
    missing_assets = 0
    if snapshot is not None:
        try:
            coverage = snapshot_coverage(snapshot, AssetStore(store.assets_dir))
            missing_assets = len(coverage.problems) + (1 if coverage.list_problem else 0)
        except Exception:  # noqa: BLE001 - informational only
            logger.exception("Could not check the assets of %s", snapshot.path.name)
    prompt = RecoveryPrompt(
        health=health,
        quarantine_folder=folder,
        snapshot_name=snapshot.path.name if snapshot else None,
        snapshot_notes=snapshot.note_count if snapshot else None,
        choices=choices,
        snapshot_missing_assets=missing_assets,
    )
    choice = ask(prompt)
    events.append(f"user chose '{choice}' for {health.kind}")
    if choice == QUIT or choice not in choices:
        raise StartupAborted(health.kind)
    return choice


def _apply_restore(store: Store, db_path: Path, events: List[str]) -> None:
    snapshot = store.newest_verified_snapshot()
    if snapshot is None:
        raise StorageError("No verified snapshot is available to restore.")
    store.restore_snapshot(snapshot, db_path)
    events.append(f"restored {snapshot.path.name}")


def _resolve(store: Store, db_path: Path, health: StoreHealth, ask: AskFn, events: List[str]) -> StoreHealth:
    """Handle a damaged / missing store: preserve evidence, ask, act."""
    folder = quarantine_database_files(db_path, store.quarantine_dir, health.kind)
    if folder is not None:
        events.append(f"quarantined copy at {folder}")
    choice = _ask(store, db_path, health, ask, events, folder=folder)
    if choice == RESTORE:
        _apply_restore(store, db_path, events)
    elif choice == START_EMPTY:
        store.start_empty(db_path)
        events.append("started a new empty store at the user's request")
    # Whatever happened, re-evaluate from the files that are there now.
    return store.evaluate_before_open(db_path) if choice != START_EMPTY else StoreHealth(FIRST_RUN)
