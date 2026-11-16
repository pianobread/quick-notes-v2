"""Top-level application wiring: creates every component and connects
them together. This is the only module that knows about *all* the
layers (storage, application logic, UI, shortcuts); everything else
only knows about the layer(s) directly below it (spec section 11).
"""
from __future__ import annotations

import dataclasses

import json
import logging
import re
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QStyle

import pdfexport

from app.note_manager import NoteManager
from app.picture_validation import qt_can_decode
from app.settings import SettingsManager
from app.window_group import WindowGroup
from models.note import NoteSummary
from storage.asset_health import verify_hashes
from storage import bundle as note_bundle
from storage.asset_inline import inline_asset_uris
from storage.database import Database, StorageError
from storage.components import ComponentService
from storage.gc import GcOptions, GcRefused, erase_notes_now, mark_in_use, run_gc
from storage.picture_migration import MigrationAborted, PictureMigration, snapshot_hook
from storage.refs import asset_uri
from storage.notes_repository import NotesRepository
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow
from ui.tray import TrayIcon
from app.startup import (
    KEEP_CURRENT,
    QUIT,
    RESTORE,
    START_EMPTY,
    RecoveryPrompt,
    StartupAborted,
    open_store,
)
from storage.maintenance import reclaimable_bytes, vacuum_if_worthwhile
from storage.safety import SnapshotRefused, create_snapshot, spill_note_html
from storage.gdrive import GoogleClient, GoogleDriveProvider, TokenStore, authorize
from storage.offsite import FolderProvider, OffsiteManager
from ui.data_dialog import DataDialog
from ui import message_box
from ui.dialog_lifetime import run_modal
from ui.message_box import ThemedMessageBox
from utils.paths import (
    get_google_client_path,
    get_google_token_path,
    get_offsite_config_path,
    get_app_data_dir,
    get_classifier_dir,
    get_database_path,
    get_profile,
    get_recovered_dir,
    get_settings_path,
)

logger = logging.getLogger(__name__)

EXPORT_FORMAT_VERSION = 1

#: Asset cleanup (storage plan 4.5). Live: at start-up, unused asset files older than the
#: grace period are *moved* to the hold folder (erased only after a further 30 days, and
#: rescued if referenced again). Set False to go back to a report-only run (a line in the log).
ASSET_GC_LIVE = True
#: The same for asset copies at the off-site destination (folder destinations only): report-only
#: until set to True, then unused copies are moved to ``assets-hold`` there, never deleted outright.
OFFSITE_ASSET_GC_LIVE = False

#: Pictures in the asset store (storage plan 4.8 steps 2 and 3). When True, newly inserted
#: pictures go to the store instead of being embedded in the note, and existing embedded
#: pictures are moved there in small slices after start-up (a safety snapshot is taken and
#: pinned first). Backups carry the pictures for folder destinations; Google Drive cannot
#: hold them yet (they are then reported as NOT backed up). Not yet run on Windows.
PICTURES_IN_STORE = True
_MIGRATION_SLICE_SECONDS = 0.15
_MIGRATION_PAUSE_MS = 60
_MIGRATION_START_DELAY_MS = 3000


def _mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "note"
    return cleaned[:60]


class QuickNotesApp:
    def __init__(self, qt_app: QApplication):
        self.qt_app = qt_app
        self.qt_app.setQuitOnLastWindowClosed(False)

        db_path = get_database_path()
        settings_path = get_settings_path()
        profile_dir = get_app_data_dir()

        # Open (and if necessary recover) the store BEFORE loading settings so
        # legacy settings can be carried over into a brand-new store first.
        try:
            result = open_store(
                profile_dir,
                db_path,
                settings_path,
                self._ask_recovery,
                # Only the production profile adopts the old data locations.
                use_legacy=(get_profile() == "prod"),
            )
        except StartupAborted:
            logger.warning("Startup stopped by the user at a recovery prompt.")
            raise
        except StorageError as exc:
            self._show_fatal_error(str(exc))
            raise
        self.database = result.database
        self.store = result.store
        self.asset_store = result.asset_store
        self.asset_catalog = result.catalog
        self.startup_result = result
        for event in result.events:
            logger.info("Startup: %s", event)
        if result.pending_drafts:
            logger.warning("%d unsaved component draft(s) are waiting to be recovered.", len(result.pending_drafts))
        if result.unclean_previous_exit:
            logger.warning("The previous session did not shut down cleanly (checked and passed).")
        if result.import_report and result.import_report.imported:
            logger.info("Imported %d notes from the old data locations.", result.import_report.imported)

        self.settings_manager = SettingsManager(settings_path)
        self.settings = self.settings_manager.load()
        if self.settings_manager.load_warning:
            logger.warning("Settings: %s", self.settings_manager.load_warning)

        self._save_failing = False
        self._last_snapshot_signature = self._data_signature()
        self._snapshot_timer = QTimer()
        self._snapshot_timer.setInterval(15 * 60 * 1000)
        self._snapshot_timer.timeout.connect(self._periodic_snapshot)
        self._snapshot_timer.start()

        self.repository = NotesRepository(self.database)
        self.repository.on_index_error = self.store.mark_refs_dirty
        self.note_manager = NoteManager(self.repository)

        # Off-site copies (folder or Google Drive). Never blocks or breaks the app.
        self.google_client_path = get_google_client_path()
        self.drive_tokens = TokenStore(get_google_token_path())
        self.offsite = OffsiteManager(
            profile_dir, self.store.backups_dir, get_offsite_config_path(), self._make_provider,
            asset_store=self.asset_store,
        )
        try:
            expired = self.repository.purge_expired()
            if expired:
                logger.info("Erased %d note(s) that had been in the Trash for 30 days.", expired)
        except StorageError:
            logger.exception("Could not clear expired Trash entries")
        self.offsite.sync_in_background()
        self._run_asset_cleanup()
        self._run_offsite_asset_cleanup()
        self._recover_missing_assets()

        icon = self.qt_app.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        self.window = MainWindow(self.settings)
        self.window.setWindowIcon(icon)
        self.tray = TrayIcon(icon)
        self.windows = WindowGroup(self.window, show_main=self.window.show_and_focus)

        self._shortcut_manager = None  # created once the window has a native handle
        self._settings_window = None
        self._training_dialog = None

        self._connect_signals()
        self._open_most_recent_or_new()

    # -- wiring -----------------------------------------------------------

    def _connect_signals(self) -> None:
        self.window.new_note_requested.connect(self.create_new_note)
        self.window.note_selected.connect(self.open_note)
        self.window.delete_requested.connect(self.delete_notes)
        self.window.export_requested.connect(self.export_notes)
        self.window.export_pdf_requested.connect(self.export_notes_pdf)
        self.window.export_current_pdf_requested.connect(self.export_current_note_pdf)
        self.window.import_requested.connect(self.import_notes)
        self.window.search_changed.connect(self.search_notes)
        self.window.settings_requested.connect(self.open_settings)
        self.window.hide_requested.connect(self.hide_window)
        self.window.content_edited.connect(self.save_current_note)
        self.window.equation_prefs_changed.connect(self.save_equation_prefs)
        self.window.geometry_committed.connect(self.save_window_geometry)
        self.window.toggle_backdrop_requested.connect(self.toggle_backdrop_style)
        self.window.editor.equation_dialog_opened.connect(self.windows.register)
        self.window.editor.set_asset_reader(self.read_asset)
        self._migration_timer = None
        self._migration_state = None
        if PICTURES_IN_STORE and self.asset_store is not None and self.asset_catalog is not None:
            self._components = ComponentService(self.asset_store, self.asset_catalog)
            self.window.editor.set_picture_sink(self._store_picture)
        self.web_components = None
        if self.asset_store is not None and self.asset_catalog is not None:
            from app.web_components import WebComponentController
            from storage.preview_cache import PreviewCache

            self.web_components = WebComponentController(
                components=ComponentService(self.asset_store, self.asset_catalog),
                previews=PreviewCache(self.asset_store.cache_dir),
                note_manager=self.note_manager,
                window=self.window,
                show_error=self._show_transient_error,
            )
        self.window.equation_panel_created.connect(self.windows.register)

        self.tray.show_requested.connect(self.show_window)
        self.tray.new_note_requested.connect(self.create_new_note)
        self.tray.data_requested.connect(self.open_data_dialog)
        self.tray.quit_requested.connect(self.quit)

    def start(self) -> None:
        self.tray.show()
        self._register_shortcuts()
        self.window.show_and_focus()
        if PICTURES_IN_STORE:
            QTimer.singleShot(_MIGRATION_START_DELAY_MS, self.begin_picture_migration)

    def _register_shortcuts(self) -> None:
        if sys.platform != "win32":
            logger.info("Global shortcuts are only available on Windows; skipping.")
            return

        from shortcuts.global_shortcut import GlobalShortcutManager

        self._shortcut_manager = GlobalShortcutManager(int(self.window.winId()))
        self.qt_app.installNativeEventFilter(self._shortcut_manager)
        self._apply_shortcut_bindings()

    def _apply_shortcut_bindings(self) -> None:
        if self._shortcut_manager is None:
            return

        failed: list[str] = []

        def bind(name: str, shortcut: str, callback) -> None:
            if not self._shortcut_manager.register(name, shortcut, callback):
                failed.append(shortcut)

        bind("new_note", self.settings.shortcut_new_note, self.create_new_note)
        bind(
            "toggle_window",
            self.settings.shortcut_toggle_window,
            self.handle_toggle_window_shortcut,
        )

        if failed:
            message_box.warning(
                self.window,
                "Quick Notes",
                "These global shortcuts could not be registered - they may "
                "already be used by another application: " + ", ".join(failed) +
                ". You can change them in Settings.",
            )

    # -- note operations ----------------------------------------------------

    def _open_most_recent_or_new(self) -> None:
        self.note_manager.clean_empty_notes()
        notes = self.note_manager.get_note_summaries()
        if notes:
            note = self.note_manager.open_note(notes[0].id)
            self.window.load_note_html(note.content_html)
        else:
            self.note_manager.create_note()
            self.window.clear_editor()
        self._refresh_note_list()

    def create_new_note(self) -> None:
        self.window.flush_pending_edits()
        if self.note_manager.is_current_note_empty():
            self.window.clear_editor()
            self.show_window()
            self._refresh_note_list()
            return

        self.note_manager.create_note()
        self.window.clear_editor()
        self.show_window()
        self._refresh_note_list()

    def open_note(self, note_id: int) -> None:
        self.window.flush_pending_edits()
        if self.note_manager.is_current_note_empty() and self.note_manager.current_note is not None:
            if self.note_manager.current_note.id != note_id:
                self.note_manager.delete_note(self.note_manager.current_note.id)
        note = self.note_manager.open_note(note_id)
        if note is not None:
            self.window.load_note_html(note.content_html)
        self._refresh_note_list()

    def save_current_note(self, content_html: str) -> None:
        previous = self.note_manager.current_note
        previous_id = previous.id if previous is not None else None
        try:
            self.note_manager.save_current_note(content_html)
            self._save_failing = False
            saved = True
        except StorageError:
            saved = False
            logger.exception("Autosave failed")
            # Never rely on the database alone for text the user just typed:
            # keep a copy on disk outside it.
            current = self.note_manager.current_note
            spilled = None
            try:
                spilled = spill_note_html(get_recovered_dir(), current.id if current else None, content_html)
            except Exception:  # noqa: BLE001
                logger.exception("Could not write the recovery copy of the note")
            if not self._save_failing:  # warn once per failure streak, not on every keystroke
                self._save_failing = True
                where = f"\n\nA copy of your text was saved to:\n{spilled}" if spilled else ""
                self._show_transient_error(
                    "Could not save your note to the database. Your recent edits may not have been saved." + where
                )
        if not saved:
            return  # nothing changed in the database, so the list is still right
        current = self.note_manager.current_note
        if current is None or current.id != previous_id:
            # The save created a new note (nothing was open, or the open one
            # vanished): rebuild the list rather than patching one row.
            self._refresh_note_list()
        else:
            # Only this note changed: update its row instead of re-reading and
            # rebuilding every note.
            self.window.update_note_in_list(NoteSummary.from_note(current), current.id)

    def delete_notes(self, note_ids: List[int]) -> None:
        if not note_ids:
            return
        try:
            self.note_manager.delete_notes(note_ids)
        except StorageError:
            logger.exception("Delete failed")
            self._show_transient_error("Could not delete the selected note(s).")
            return
        if self.note_manager.current_note is None:
            self._open_most_recent_or_new()
        else:
            self._refresh_note_list()

    # -- pictures in the asset store ----------------------------------------------------

    def _store_picture(self, png: bytes, mime: str = "image/png"):
        """The editor's picture sink (main thread): file first, then the catalog row.
        Returns the ``asset://`` URI, or None so the editor embeds the picture instead."""
        try:
            asset_hash = self._components.store_blob(png, kind="media", mime=mime)
        except Exception:  # noqa: BLE001
            logger.exception("Could not store a picture; it will be embedded in the note")
            return None
        return asset_uri(asset_hash)

    def begin_picture_migration(self) -> None:
        """Move pictures embedded in notes and history into the asset store, in short
        slices on the main thread so the window stays responsive. Safe to call again;
        resumable and idempotent; the note open in the editor is left for later."""
        if self._migration_timer is not None or self.asset_store is None or self.asset_catalog is None:
            return
        migration = PictureMigration(
            self.repository,
            self.asset_store,
            qt_can_decode,
            take_snapshot=snapshot_hook(self.database, self.store.backups_dir),
        )
        self._migration_state = {
            "migration": migration,
            "skip": set(),          # (kind, id) left inline or failed: not retried in this session
            "notes": 0, "revisions": 0, "pictures": 0, "failures": 0, "slices": 0,
        }
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(self._picture_migration_tick)
        self._migration_timer = timer
        timer.start(0)

    def stop_picture_migration(self) -> None:
        timer = getattr(self, "_migration_timer", None)
        if timer is not None:
            timer.stop()
        self._migration_timer = None

    def _picture_migration_tick(self) -> None:
        import time

        state = self._migration_state
        if state is None or self._migration_timer is None:
            return
        deadline = time.monotonic() + _MIGRATION_SLICE_SECONDS
        current = self.note_manager.current_note
        open_id = current.id if current is not None else None
        skip = state["skip"]
        try:
            result = state["migration"].run(
                should_stop=lambda: time.monotonic() >= deadline,
                exclude=lambda kind, target_id: (kind, target_id) in skip or (kind == "note" and target_id == open_id),
            )
        except MigrationAborted as exc:
            logger.error("Picture migration not started: %s", exc)
            self.stop_picture_migration()
            return
        except Exception:  # noqa: BLE001 - never break the app over housekeeping
            logger.exception("Picture migration failed")
            self.stop_picture_migration()
            return
        state["slices"] += 1
        state["notes"] += result.notes_migrated
        state["revisions"] += result.revisions_migrated
        state["pictures"] += result.pictures_stored
        for kind, target_id, reason in result.left_inline:
            skip.add((kind, target_id))
            logger.warning("Picture migration: %s %s keeps an inline picture (%s)", kind, target_id, reason)
        for target in result.failed:
            skip.add(target)
        for problem in result.errors:
            logger.error("Picture migration: %s", problem)
        state["failures"] += len(result.failed)
        if result.stopped:
            self._migration_timer.start(_MIGRATION_PAUSE_MS)   # more to do
            return
        self.stop_picture_migration()
        logger.info(
            "Picture migration finished in %d slice(s): %d note(s), %d revision(s), %d picture(s); "
            "%d left inline, %d failed.",
            state["slices"], state["notes"], state["revisions"], state["pictures"],
            len(skip) - state["failures"], state["failures"],
        )
        free = reclaimable_bytes(self.database)
        if free:
            logger.info("The database file now holds %d bytes of free space; Data > Backups > Compact database reclaims it.", free)

    def _run_offsite_asset_cleanup(self) -> None:
        """Off-site asset cleanup in the background (files only): the set of hashes this
        computer still needs is worked out here on the main thread, then a worker waits
        for the start-up sync to finish and runs the sweep. Report-only unless
        ``OFFSITE_ASSET_GC_LIVE``. Never stops the app."""
        if self.asset_store is None or self.asset_catalog is None:
            return
        try:
            if not self.offsite.config().enabled:
                return
            keep_local, _manifests = mark_in_use(self.asset_catalog, self.store.backups_dir)
        except GcRefused as exc:
            logger.warning("Off-site asset cleanup skipped: %s", exc)
            return
        except Exception:  # noqa: BLE001
            logger.exception("Off-site asset cleanup could not start")
            return

        def work() -> None:
            sync_thread = getattr(self.offsite, "_thread", None)
            if sync_thread is not None:
                sync_thread.join()
            report = self.offsite.cleanup_remote_assets(keep_local, dry_run=not OFFSITE_ASSET_GC_LIVE)
            if report is not None:
                logger.info(report.summary())
                for problem in report.errors:
                    logger.warning("Off-site asset cleanup: %s", problem)

        threading.Thread(target=work, name="offsite-asset-cleanup", daemon=True).start()

    def compact_database(self):
        """Data > Backups > Compact database: take a ``precompact`` snapshot, then ``VACUUM``.
        Meant for a worker thread (the dialog runs it there); returns a one-line summary."""
        try:
            create_snapshot(self.database, self.store.backups_dir, "precompact")
        except Exception as exc:  # noqa: BLE001
            logger.exception("Snapshot before compaction failed")
            return f"Nothing was changed: the safety backup could not be made ({exc})."
        result = vacuum_if_worthwhile(self.database, self.store, ignore_interval=True, force=True)
        logger.info(result.summary())
        if result.ran and not result.problem:
            return f"Done: the database went from {_mb(result.bytes_before)} to {_mb(result.bytes_after)}."
        if result.problem:
            return result.problem
        return f"Nothing to do: {result.skipped}."

    def erase_trashed_now(self, note_ids: List[int]):
        """Trash "Erase now": delete these notes for good and remove their pictures and
        diagram files from this computer straight away (instead of after the usual
        grace and hold periods). Returns a one-line summary for the user."""
        if self.asset_store is None or self.asset_catalog is None:
            return f"{self.repository.purge(list(note_ids))} note(s) erased."
        try:
            return erase_notes_now(self.repository, self.asset_catalog, self.asset_store, note_ids).summary()
        except Exception:  # noqa: BLE001
            logger.exception("Erase now failed")
            return "Could not erase those notes completely; nothing was left half-done that matters, but please try again."

    def _run_asset_cleanup(self) -> None:
        """Garbage-collect unused assets: a report only unless ``ASSET_GC_LIVE``.
        Runs on the main thread before any background asset work starts. Never
        stops the app."""
        if self.asset_store is None or self.asset_catalog is None:
            return
        result = self.startup_result
        try:
            report = run_gc(
                self.asset_catalog,
                self.asset_store,
                self.store.backups_dir,
                GcOptions(dry_run=not ASSET_GC_LIVE),
                startup_verified=not result.unclean_previous_exit or result.asset_report is not None,
            )
            logger.info(report.summary())
            for problem in report.errors:
                logger.warning("Asset cleanup: %s", problem)
        except Exception:  # noqa: BLE001 - housekeeping must never break start-up
            logger.exception("Asset cleanup failed")

    def _recover_missing_assets(self) -> None:
        """If start-up found assets missing or damaged (typically after restoring an
        older backup), fetch them from the off-site copy in the background. The worker
        touches files only; the result is applied on the main thread by a timer."""
        report = self.startup_result.asset_report
        wanted = (report.missing + report.quarantined) if report else []
        if wanted and self.asset_catalog is not None:
            # Assets the user erased on purpose are not fetched back from a backup.
            erased = self.asset_catalog.erased_among(wanted)
            wanted = [h for h in wanted if h not in erased]
        if not wanted or not self.offsite.config().enabled:
            return
        outcome: dict = {}

        def work() -> None:
            try:
                outcome["report"] = self.offsite.recover_assets(wanted)
            except Exception:  # noqa: BLE001
                logger.exception("Fetching missing assets from the off-site copy failed")
                outcome["report"] = None

        threading.Thread(target=work, name="asset-recovery", daemon=True).start()
        timer = QTimer()
        timer.setInterval(1000)

        def poll() -> None:
            if "report" not in outcome:
                return
            timer.stop()
            self._recovery_timer = None
            recovered = outcome["report"]
            if recovered is not None:
                logger.info("Off-site asset recovery: %s", recovered.summary())
                verify_hashes(self.asset_catalog, self.asset_store, recovered.recovered)  # main thread
                self.window.editor.set_asset_reader(self.read_asset)   # drop cached placeholders

        timer.timeout.connect(poll)
        timer.start()
        self._recovery_timer = timer

    def read_asset(self, asset_hash: str) -> bytes:
        """Verified bytes of a stored asset (raises if missing or damaged)."""
        if self.asset_store is None:
            raise LookupError("no asset store")
        return self.asset_store.read(asset_hash)

    def export_notes(self, note_ids: List[int]) -> None:
        notes = self.note_manager.get_notes_by_ids(note_ids)
        if not notes:
            return

        base = _safe_filename(notes[0].display_name) if len(notes) == 1 else "quick_notes_export"
        bundle_filter = "Quick Notes Bundle (*.qnotes)"
        json_filter = "Quick Notes JSON, pictures inline (*.json)"
        path_str, chosen = QFileDialog.getSaveFileName(
            self.window, "Export Notes", f"{base}.qnotes", f"{bundle_filter};;{json_filter}"
        )
        if not path_str:
            return
        path = Path(path_str)
        as_json = path.suffix.lower() == ".json" or (path.suffix.lower() != ".qnotes" and chosen == json_filter)
        if self.asset_store is None or self.asset_catalog is None:
            as_json = True
        path = path.with_suffix(".json" if as_json else note_bundle.BUNDLE_EXTENSION)

        if not as_json:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                plan = note_bundle.plan_export(self.repository, self.asset_catalog, note_ids)
                report = note_bundle.write_bundle(plan, self.asset_store, path)
            except Exception as exc:  # noqa: BLE001 - never crash the app over an export
                QApplication.restoreOverrideCursor()
                logger.exception("Bundle export failed")
                self._show_transient_error(f"Could not export notes: {exc}")
                return
            QApplication.restoreOverrideCursor()
            text = f"Exported {report.notes} note{'s' if report.notes != 1 else ''} to {path.name}."
            if not report.complete:
                lost = len(report.missing_assets) + len(report.missing_manifests)
                text += (
                    f"\n\nWarning: {lost} picture or diagram file{'s' if lost != 1 else ''} could not be "
                    "read from this installation and are NOT in the file. The notes still refer to them."
                )
            message_box.information(self.window, "Quick Notes", text)
            return

        uuids = self.repository.get_uuids([n.id for n in notes])
        payload = {
            "quick_notes_export_version": EXPORT_FORMAT_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "notes": [
                {
                    "uuid": uuids.get(note.id),
                    # Self-contained: pictures held in the asset store go back inline.
                    "content_html": inline_asset_uris(note.content_html, self.read_asset),
                    "created_at": note.created_at.isoformat(),
                    "modified_at": note.modified_at.isoformat(),
                }
                for note in notes
            ],
        }
        try:
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError as exc:
            logger.exception("Export failed")
            self._show_transient_error(f"Could not export notes: {exc}")
            return

        message_box.information(
            self.window,
            "Quick Notes",
            f"Exported {len(notes)} note{'s' if len(notes) != 1 else ''} to {path.name}.",
        )

    def export_current_note_pdf(self) -> None:
        """Ctrl+Shift+P: export what is on screen (including unsaved edits)."""
        self.window.flush_pending_edits()
        note = self.note_manager.current_note
        if note is None or self.note_manager.is_current_note_empty():
            self._show_transient_error("There is nothing in this note to export.")
            return
        self.export_notes_pdf([note.id], False)

    def export_notes_pdf(self, note_ids: List[int], separate: bool = False) -> None:
        """Export notes as PDF: one combined file, or one file per note
        (into a chosen folder) when ``separate`` is set."""
        notes = self.note_manager.get_notes_by_ids(note_ids)
        if not notes:
            return
        if not pdfexport.is_available():
            self._show_transient_error(
                "PDF export needs the Typst compiler. Install it with:\n\n"
                "    pip install typst\n\nthen restart Quick Notes."
            )
            return

        options = pdfexport.PdfExportOptions.from_settings(self.settings)
        separate = separate and len(notes) > 1

        if separate:
            folder = QFileDialog.getExistingDirectory(self.window, "Export PDFs to folder")
            if not folder:
                return
            targets = []
            used: set = set()
            for note in notes:
                stem = pdfexport.safe_filename(note.display_name)
                name, n = stem, 2
                while name.lower() in used or (Path(folder) / f"{name}.pdf").exists():
                    name, n = f"{stem} ({n})", n + 1
                used.add(name.lower())
                targets.append((note, Path(folder) / f"{name}.pdf"))
        else:
            default_name = (
                f"{pdfexport.safe_filename(notes[0].display_name)}.pdf"
                if len(notes) == 1
                else "quick_notes.pdf"
            )
            path_str, _ = QFileDialog.getSaveFileName(
                self.window, "Export as PDF", default_name, "PDF document (*.pdf)"
            )
            if not path_str:
                return
            path = Path(path_str)
            if path.suffix.lower() != ".pdf":
                path = path.with_suffix(".pdf")
            targets = [(notes, path)]

        warnings: List[str] = []
        written: List[Path] = []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for payload, path in targets:
                batch = payload if isinstance(payload, list) else [payload]
                if self.web_components is not None:
                    batch = self.web_components.notes_for_export(batch)
                result = pdfexport.export_notes_to_pdf(batch, path, options, asset_reader=self.read_asset)
                written.append(path)
                warnings.extend(w for w in result.warnings if w not in warnings)
        except pdfexport.PdfExportError as exc:
            QApplication.restoreOverrideCursor()
            self._show_transient_error(f"Could not export PDF:\n\n{exc}")
            return
        except Exception as exc:  # noqa: BLE001 - never crash the app over an export
            QApplication.restoreOverrideCursor()
            logger.exception("PDF export failed")
            self._show_transient_error(f"Could not export PDF: {exc}")
            return
        QApplication.restoreOverrideCursor()

        box = ThemedMessageBox(self.window)
        box.setIcon(QMessageBox.Icon.Information)
        if len(written) == 1:
            box.setText(f"Exported to {written[0].name}.")
        else:
            box.setText(f"Exported {len(written)} PDFs to {written[0].parent}.")
        if warnings:
            box.setInformativeText("\n".join(warnings[:8]))
        open_button = box.addButton("Open", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is open_button:
            target = written[0] if len(written) == 1 else written[0].parent
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def import_notes(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self.window,
            "Import Notes",
            "",
            "Quick Notes (*.qnotes *.json);;Bundle (*.qnotes);;JSON export (*.json);;All files (*)",
        )
        if not path_str:
            return
        path = Path(path_str)

        if note_bundle.is_bundle(path):
            if self.asset_store is None or self.asset_catalog is None:
                self._show_transient_error("Could not import: the picture store is not available.")
                return
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                result = note_bundle.import_bundle(path, self.repository, self.asset_catalog, self.asset_store)
            except note_bundle.BundleError as exc:
                QApplication.restoreOverrideCursor()
                self._show_transient_error(f"Could not import notes: {exc}")
                return
            except Exception as exc:  # noqa: BLE001
                QApplication.restoreOverrideCursor()
                logger.exception("Bundle import failed")
                self._show_transient_error(f"Could not import notes: {exc}")
                return
            QApplication.restoreOverrideCursor()
            self._refresh_note_list()
            self.window.editor.set_asset_reader(self.read_asset)
            parts = [f"Imported {result.total_notes} note{'s' if result.total_notes != 1 else ''}."]
            if result.skipped_existing:
                parts.append(f"{result.skipped_existing} already here, left as they are.")
            if result.copies:
                parts.append(f"{result.copies} matched an existing note that differs, so they were added as copies.")
            if result.invalid_notes:
                parts.append(f"{result.invalid_notes} entries in the file were unreadable and skipped.")
            missing = len(result.unavailable_assets) + len(result.unavailable_manifests)
            if missing:
                parts.append(
                    f"Warning: {missing} picture or diagram file{'s' if missing != 1 else ''} in the file "
                    "were missing or damaged and could not be imported."
                )
            if result.total_notes or result.skipped_existing:
                message_box.information(self.window, "Quick Notes", "\n".join(parts))
            else:
                self._show_transient_error("No notes were found in that file.")
            return

        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
            entries = data.get("notes") if isinstance(data, dict) else None
            if not isinstance(entries, list):
                raise ValueError("This file doesn't look like a Quick Notes export.")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self._show_transient_error(f"Could not import notes: {exc}")
            return

        imported = self.note_manager.import_notes(entries)
        self._refresh_note_list()
        if imported:
            message_box.information(
                self.window, "Quick Notes", f"Imported {imported} note{'s' if imported != 1 else ''}."
            )
        else:
            self._show_transient_error("No new notes were found in that file.")

    def search_notes(self, query: str) -> None:
        notes = self.note_manager.search_note_summaries(query)
        current = self.note_manager.current_note
        self.window.refresh_note_list(notes, current.id if current else None)

    def _refresh_note_list(self) -> None:
        notes = self.note_manager.get_note_summaries()
        current = self.note_manager.current_note
        self.window.refresh_note_list(notes, current.id if current else None)

    # -- shortcut behaviors -------------------------------------------------

    def handle_toggle_window_shortcut(self) -> None:
        if self.windows.raise_modal_if_any():
            return      # a modal dialog is open: bring it forward, never hide it (that cancels it)
        if self.window.isVisible():
            self.window.flush_pending_edits()
            # An open equation window inserts into this very note: it is "in use", so the
            # empty-note clean-up (which would delete it) is skipped.
            in_use = self.window.editor.equation_dialog is not None
            if (not in_use and self.note_manager.is_current_note_empty()
                    and self.note_manager.current_note is not None):
                self.note_manager.delete_note(self.note_manager.current_note.id)
                self._open_most_recent_or_new()
            self.hide_window()
        else:
            self.show_window()

    def show_window(self) -> None:
        self.windows.show_all()

    def hide_window(self) -> None:
        self.window.flush_pending_edits()
        self.windows.hide_all()

    # -- settings ------------------------------------------------------------

    def open_settings(self) -> None:
        """The Settings window is non-modal and applies every change live."""
        existing = self._settings_window
        if existing is not None:
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return
        dialog = SettingsWindow(self.settings, self.window)
        dialog.settings_changed.connect(self.apply_setting_changes)
        dialog.data_requested.connect(self.open_data_dialog)
        dialog.training_requested.connect(self.open_training_dialog)
        dialog.finished.connect(lambda _r, d=dialog: self._settings_window_closed(d))
        self._settings_window = dialog
        self.windows.register(dialog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _settings_window_closed(self, dialog) -> None:
        if self._settings_window is dialog:
            self._settings_window = None
        dialog.deleteLater()

    def apply_setting_changes(self, changes: dict) -> None:
        """Apply and save the settings the Settings window changed (only those keys, so
        nothing changed meanwhile, such as the window position, is overwritten)."""
        try:
            new_settings = dataclasses.replace(self.settings, **changes).clamped()
        except (TypeError, ValueError):
            logger.exception("Ignoring invalid settings change: %r", changes)
            return
        shortcut_keys = {"shortcut_new_note", "shortcut_toggle_window"}
        shortcuts_changed = bool(shortcut_keys & set(changes))
        try:
            self.settings_manager.save(new_settings)
        except Exception:  # noqa: BLE001 - keep the live change even if the save fails
            logger.exception("Could not save the settings")
        self.settings = new_settings
        self.window.apply_settings(new_settings)
        if shortcuts_changed:
            self._apply_shortcut_bindings()

    def toggle_backdrop_style(self) -> None:
        """The Solid <-> Acrylic shortcut. Each style keeps its own opacity (Settings), so the
        switch changes the material and nothing else. From Mica it goes to Acrylic."""
        from utils import win_backdrop
        target = "solid" if self.settings.background_style == "acrylic" else "acrylic"
        if target not in win_backdrop.supported_styles():
            logger.info("Backdrop switch to %s ignored: not supported on this system", target)
            return
        self.apply_setting_changes({"background_style": target})
        if self._settings_window is not None:        # keep an open Settings window in step
            self._settings_window.apply_external({"background_style": target})

    def save_window_geometry(self, width: int, height: int, x: int, y: int) -> None:
        """Remember where the note window is and how big (called after a short pause)."""
        try:
            new_settings = dataclasses.replace(
                self.settings, window_width=width, window_height=height, window_x=x, window_y=y
            ).clamped()
            if new_settings == self.settings:
                return
            self.settings_manager.save(new_settings)
        except Exception:  # noqa: BLE001 - never lose an edit over a preference
            logger.exception("Could not save the window size and position")
            return
        self.settings = new_settings

    def save_equation_prefs(self, prefs: dict) -> None:
        """Remember symbol-list favourites, the last editor mode and list visibility."""
        mapping = {"favorites": "equation_favorites", "templates": "equation_templates", "last_mode": "equation_last_mode",
                   "palette_open": "equation_palette_open",
                   "panel_offset": "equation_panel_offset",
                   "dialog_size": "equation_dialog_size",
                   "dialog_size_compact": "equation_dialog_size_compact",
                   "fav_collapsed": "equation_fav_collapsed",
                   "all_collapsed": "equation_all_collapsed"}
        changes = {mapping[k]: v for k, v in prefs.items() if k in mapping}
        if not changes:
            return
        try:
            new_settings = dataclasses.replace(self.settings, **changes).clamped()
            self.settings_manager.save(new_settings)
        except Exception:  # noqa: BLE001 - never lose an edit over a preference
            logger.exception("Could not save the equation editor preferences")
            return
        self.settings = new_settings

    # -- lifecycle ------------------------------------------------------

    def quit(self) -> None:
        self.window.flush_pending_edits()
        if self.note_manager.is_current_note_empty() and self.note_manager.current_note is not None:
            self.note_manager.delete_note(self.note_manager.current_note.id)
        # No global empty-note purge on quit: only this session's own blank
        # current note is removed above. Other notes are never touched here.
        if self._shortcut_manager is not None:
            self._shortcut_manager.unregister_all()
        self._snapshot_timer.stop()
        if getattr(self, "web_components", None) is not None:
            self.web_components.shutdown()
        self.stop_picture_migration()
        self._take_snapshot("shutdown")
        self.offsite.sync_blocking(20.0)  # bounded wait; failures are only recorded
        notes = self._count_notes()
        size = self._db_size()
        self.database.close()
        self.store.mark_clean_shutdown(notes, size)
        self.tray.hide()
        self.qt_app.quit()

    # -- data protection --------------------------------------------------------

    # -- Trash, history and off-site backup -----------------------------------------

    def _make_provider(self, cfg):
        if cfg.provider == "folder":
            return FolderProvider(Path(cfg.folder)) if cfg.folder else None
        client = GoogleClient.load(self.google_client_path)
        if client is None or not self.drive_tokens.connected:
            return None
        return GoogleDriveProvider(client, self.drive_tokens, self.store.profile_dir / "gdrive-state.json")

    def google_client_available(self) -> bool:
        return GoogleClient.load(self.google_client_path) is not None

    def connect_drive(self) -> None:
        """Runs on a worker thread: opens the browser, waits for sign-in, saves the token."""
        client = GoogleClient.load(self.google_client_path)
        if client is None:
            raise StorageError("google_client.json is missing or invalid.")
        refresh = authorize(client, lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.drive_tokens.save(refresh)
        self.offsite._update_state(last_error=None, needs_reconnect=False)

    def take_manual_snapshot(self) -> None:
        self._take_snapshot("manual")

    def open_data_dialog(self) -> None:
        self.window.flush_pending_edits()
        current = self.note_manager.current_note
        dialog = DataDialog(self, current.id if current else None, self.window)
        dialog.data_changed.connect(self._refresh_note_list)
        dialog.note_reloaded.connect(self._reload_current_note)
        dialog.quit_requested.connect(self.quit)
        run_modal(dialog)

    def open_training_dialog(self) -> None:
        """Review a stronger model's highlights and train the small one (ui/training_dialog.py)."""
        from classify.training.environment import explain, missing_packages
        missing = missing_packages()
        if missing:
            message_box.information(self.window, "Train highlights", explain(missing))
            return
        from ui.training_dialog import TrainingDialog
        existing = self._training_dialog
        if existing is not None:
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return
        self.window.flush_pending_edits()
        dialog = TrainingDialog(self.repository, self.window)
        dialog.model_changed.connect(self._reload_highlight_model)
        dialog.finished.connect(lambda _r, d=dialog: self._training_dialog_closed(d))
        self._training_dialog = dialog
        self.windows.register(dialog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _training_dialog_closed(self, dialog) -> None:
        if self._training_dialog is dialog:
            self._training_dialog = None
        dialog.deleteLater()

    def _reload_highlight_model(self) -> None:
        from classify.training.registry import resolve_model_dir
        from utils.resources import find
        folder = resolve_model_dir(str(find("models", "note-classifier")), str(get_classifier_dir()))
        self.window.editor.classifier_overlay.reload_model(folder)

    def _reload_current_note(self) -> None:
        current = self.note_manager.current_note
        if current is None:
            return
        note = self.note_manager.open_note(current.id)
        if note is not None:
            self.window.load_note_html(note.content_html)
        self._refresh_note_list()

    def _count_notes(self) -> int:
        try:
            return int(self.database.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0])
        except Exception:  # noqa: BLE001
            return 0

    def _db_size(self) -> int:
        try:
            return get_database_path().stat().st_size
        except OSError:
            return 0

    def _data_signature(self):
        try:
            row = self.database.connection.execute(
                "SELECT COUNT(*), COALESCE(MAX(modified_at), '') FROM notes"
            ).fetchone()
            return (row[0], row[1])
        except Exception:  # noqa: BLE001
            return None

    def _take_snapshot(self, label: str) -> None:
        try:
            create_snapshot(self.database, self.store.backups_dir, label)
            self.store.record_known_good(self._count_notes(), self._db_size())
        except SnapshotRefused as exc:
            logger.error("Snapshot '%s' refused: %s", label, exc)
        except Exception:  # noqa: BLE001 - a failed backup must not stop the app
            logger.exception("Snapshot '%s' failed", label)

    def _periodic_snapshot(self) -> None:
        """Every 15 minutes, but only if notes changed since the last one."""
        signature = self._data_signature()
        if signature is None or signature == self._last_snapshot_signature:
            return
        self._take_snapshot("auto")
        self._last_snapshot_signature = signature
        self.offsite.sync_in_background()
        try:
            self.repository.purge_expired()
        except StorageError:
            logger.exception("Could not clear expired Trash entries")

    def _ask_recovery(self, prompt: RecoveryPrompt) -> str:
        """Show the recovery choices; the user decides, nothing is automatic."""
        kind = prompt.health.kind
        titles = {
            "damaged": "Your notes database looks damaged",
            "missing_with_history": "Your notes database is missing",
            "shrunk": "Your notes database has far fewer notes than before",
        }
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Quick Notes")
        box.setText(titles.get(kind, "Quick Notes found a problem with its data"))
        detail = list(prompt.health.problems)
        if prompt.quarantine_folder:
            detail.append(f"An untouched copy of the files was saved to: {prompt.quarantine_folder}")
        box.setInformativeText(
            "Nothing has been changed or deleted. Choose what to do:\n\n" + "\n".join(f"- {d}" for d in detail)
        )
        buttons = {}
        labels = {
            RESTORE: (
                "Restore latest backup"
                + (f" ({prompt.snapshot_notes} notes)" if prompt.snapshot_notes is not None else "")
                + (f", {prompt.snapshot_missing_assets} picture file(s) missing here" if prompt.snapshot_missing_assets else "")
            ),
            START_EMPTY: "Start empty (old files are kept)",
            KEEP_CURRENT: "Keep what is there now",
            QUIT: "Quit, change nothing",
        }
        for choice in prompt.choices:
            role = (
                QMessageBox.ButtonRole.RejectRole if choice == QUIT else QMessageBox.ButtonRole.ActionRole
            )
            buttons[choice] = box.addButton(labels[choice], role)
        box.setEscapeButton(buttons[QUIT])
        box.exec()
        clicked = box.clickedButton()
        for choice, button in buttons.items():
            if button is clicked:
                if choice == START_EMPTY:
                    sure = QMessageBox.question(
                        None,
                        "Quick Notes",
                        "Start with an empty notes store?\n\nThe current files are kept in the quarantine "
                        "folder and can be restored later.",
                    )
                    if sure != QMessageBox.StandardButton.Yes:
                        return QUIT
                return choice
        return QUIT

    def _show_fatal_error(self, message: str) -> None:
        QMessageBox.critical(None, "Quick Notes", f"Quick Notes could not start:\n\n{message}")

    def _show_transient_error(self, message: str) -> None:
        message_box.warning(self.window, "Quick Notes", message)
