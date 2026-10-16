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
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QStyle

import pdfexport

from app.note_manager import NoteManager
from app.settings import SettingsManager
from storage.database import Database, StorageError
from storage.notes_repository import NotesRepository
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow
from ui.tray import TrayIcon
from storage.safety import SnapshotRefused, create_snapshot, inspect_database_file, quarantine_database_files
from utils.paths import (
    get_backups_dir,
    get_database_path,
    get_quarantine_dir,
    get_settings_path,
)

logger = logging.getLogger(__name__)

EXPORT_FORMAT_VERSION = 1


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip(" .") or "note"
    return cleaned[:60]


class QuickNotesApp:
    def __init__(self, qt_app: QApplication):
        self.qt_app = qt_app
        self.qt_app.setQuitOnLastWindowClosed(False)

        self.settings_manager = SettingsManager(get_settings_path())
        self.settings = self.settings_manager.load()

        if self.settings_manager.load_warning:
            logger.warning("Settings: %s", self.settings_manager.load_warning)

        db_path = get_database_path()
        self._preserve_if_suspicious(db_path)

        self.database = Database(db_path)
        try:
            self.database.connect()
        except StorageError as exc:
            # Keep an untouched copy of whatever is on disk before anyone
            # (a user, a recovery tool, a later launch) works on it. The
            # original file is never moved, reset, or replaced here.
            kept = self._quarantine(db_path, "open-failed")
            message = str(exc)
            if kept is not None:
                message += f"\n\nA copy of the database files was saved to:\n{kept}"
            self._show_fatal_error(message)
            raise

        self._take_snapshot("startup")

        self.repository = NotesRepository(self.database)
        self.note_manager = NoteManager(self.repository)

        icon = self.qt_app.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView)
        self.window = MainWindow(self.settings)
        self.window.setWindowIcon(icon)
        self.tray = TrayIcon(icon)

        self._shortcut_manager = None  # created once the window has a native handle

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

        self.tray.show_requested.connect(self.show_window)
        self.tray.new_note_requested.connect(self.create_new_note)
        self.tray.quit_requested.connect(self.quit)

    def start(self) -> None:
        self.tray.show()
        self._register_shortcuts()
        self.window.show_and_focus()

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
            self.settings.shortcut_previous_note,
            self.handle_toggle_window_shortcut,
        )

        if failed:
            QMessageBox.warning(
                self.window,
                "Quick Notes",
                "These global shortcuts could not be registered - they may "
                "already be used by another application: " + ", ".join(failed) +
                ". You can change them in Settings.",
            )

    # -- note operations ----------------------------------------------------

    def _open_most_recent_or_new(self) -> None:
        self.note_manager.clean_empty_notes()
        notes = self.note_manager.get_all_notes()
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
        try:
            self.note_manager.save_current_note(content_html)
        except StorageError:
            logger.exception("Autosave failed")
            self._show_transient_error(
                "Could not save your note. Your recent edits may not have been saved."
            )
        self._refresh_note_list()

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

    def export_notes(self, note_ids: List[int]) -> None:
        notes = self.note_manager.get_notes_by_ids(note_ids)
        if not notes:
            return

        default_name = (
            f"{_safe_filename(notes[0].display_name)}.json"
            if len(notes) == 1
            else "quick_notes_export.json"
        )
        path_str, _ = QFileDialog.getSaveFileName(
            self.window, "Export Notes", default_name, "Quick Notes Export (*.json)"
        )
        if not path_str:
            return
        path = Path(path_str)
        if path.suffix.lower() != ".json":
            path = path.with_suffix(".json")

        payload = {
            "quick_notes_export_version": EXPORT_FORMAT_VERSION,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "notes": [
                {
                    "content_html": note.content_html,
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

        QMessageBox.information(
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
                result = pdfexport.export_notes_to_pdf(batch, path, options)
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

        box = QMessageBox(self.window)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        box.setWindowTitle("Quick Notes")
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
            self.window, "Import Notes", "", "Quick Notes Export (*.json);;All files (*)"
        )
        if not path_str:
            return

        try:
            raw = Path(path_str).read_text(encoding="utf-8")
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
            QMessageBox.information(
                self.window, "Quick Notes", f"Imported {imported} note{'s' if imported != 1 else ''}."
            )
        else:
            self._show_transient_error("No notes were found in that file.")

    def search_notes(self, query: str) -> None:
        notes = self.note_manager.search_notes(query)
        current = self.note_manager.current_note
        self.window.refresh_note_list(notes, current.id if current else None)

    def _refresh_note_list(self) -> None:
        notes = self.note_manager.get_all_notes()
        current = self.note_manager.current_note
        self.window.refresh_note_list(notes, current.id if current else None)

    # -- shortcut behaviors -------------------------------------------------

    def handle_toggle_window_shortcut(self) -> None:
        if self.window.isVisible():
            self.window.flush_pending_edits()
            if self.note_manager.is_current_note_empty() and self.note_manager.current_note is not None:
                self.note_manager.delete_note(self.note_manager.current_note.id)
                self._open_most_recent_or_new()
            self.hide_window()
        else:
            self.show_window()

    def show_window(self) -> None:
        self.window.show_and_focus()

    def hide_window(self) -> None:
        self.window.flush_pending_edits()
        self.window.hide()

    # -- settings ------------------------------------------------------------

    def open_settings(self) -> None:
        dialog = SettingsWindow(self.settings, self.window)
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        if dialog.exec():
            new_settings = dialog.result_settings()
            self.settings_manager.save(new_settings)
            self.settings = new_settings
            self.window.apply_settings(new_settings)
            self._apply_shortcut_bindings()

    def save_equation_prefs(self, prefs: dict) -> None:
        """Remember symbol-list favourites, the last editor mode and list visibility."""
        mapping = {"favorites": "equation_favorites", "last_mode": "equation_last_mode",
                   "palette_open": "equation_palette_open"}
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
        self._take_snapshot("shutdown")
        self.database.close()
        self.tray.hide()
        self.qt_app.quit()

    # -- data protection --------------------------------------------------------

    def _quarantine(self, db_path, reason: str):
        try:
            return quarantine_database_files(db_path, get_quarantine_dir(), reason)
        except Exception:  # noqa: BLE001 - protection must never block startup
            logger.exception("Could not quarantine database files")
            return None

    def _preserve_if_suspicious(self, db_path) -> None:
        try:
            report = inspect_database_file(db_path)
        except Exception:  # noqa: BLE001
            logger.exception("Could not inspect the database file")
            return
        if report.suspicious:
            for problem in report.problems:
                logger.error("Database file problem: %s", problem)
            self._quarantine(db_path, "suspicious-file")

    def _take_snapshot(self, label: str) -> None:
        try:
            create_snapshot(self.database, get_backups_dir(), label)
        except SnapshotRefused as exc:
            logger.error("Snapshot '%s' refused: %s", label, exc)
        except Exception:  # noqa: BLE001 - a failed backup must not stop the app
            logger.exception("Snapshot '%s' failed", label)

    def _show_fatal_error(self, message: str) -> None:
        QMessageBox.critical(None, "Quick Notes", f"Quick Notes could not start:\n\n{message}")

    def _show_transient_error(self, message: str) -> None:
        QMessageBox.warning(self.window, "Quick Notes", message)
