"""Top-level application wiring: creates every component and connects
them together. This is the only module that knows about *all* the
layers (storage, application logic, UI, shortcuts); everything else
only knows about the layer(s) directly below it (spec section 11).
"""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QStyle

from app.note_manager import NoteManager
from app.settings import SettingsManager
from storage.database import Database, StorageError
from storage.notes_repository import NotesRepository
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow
from ui.tray import TrayIcon
from utils.paths import get_database_path, get_settings_path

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

        self.database = Database(get_database_path())
        try:
            self.database.connect()
        except StorageError as exc:
            self._show_fatal_error(str(exc))
            raise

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
        self.window.import_requested.connect(self.import_notes)
        self.window.search_changed.connect(self.search_notes)
        self.window.settings_requested.connect(self.open_settings)
        self.window.hide_requested.connect(self.hide_window)
        self.window.content_edited.connect(self.save_current_note)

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
        # Only new-note/previous-note are *global* (system-wide) shortcuts,
        # registered via RegisterHotKey so they work even when Quick Notes
        # isn't focused - that's the whole point of a "summon from
        # anywhere" hotkey. The move-window shortcuts are handled locally
        # instead (see MainWindow._apply_move_shortcuts): they only need
        # to work while the window is already focused, and going through
        # RegisterHotKey for them was actually counterproductive - Win+Arrow
        # combos are frequently already claimed system-wide (by the shell's
        # own snap handling, PowerToys, etc.), so registration kept failing
        # with a spurious "already used by another application" warning for
        # a shortcut that was never meant to be global in the first place.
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
        """Default Ctrl+Alt+P: a pure show/hide toggle for the window.

        This used to navigate to a "previous note" via NoteManager's
        anchor-tracking logic (compute_previous_note/navigate_to_previous_note/
        is_showing_previous_note - still present there, just unused now).
        That meant pressing the shortcut again after hiding could bring
        back a different, older note instead of the one you were just
        looking at. This version never switches notes at all: whatever
        note is open stays open the whole time it's hidden, so showing
        the window again always brings back that exact same note.
        """
        if self.window.isVisible():
            self.window.flush_pending_edits()
            if self.note_manager.is_current_note_empty() and self.note_manager.current_note is not None:
                # Don't leave an empty note behind just because the window
                # was hidden - matches the cleanup on quit/new note.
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
        if dialog.exec():
            new_settings = dialog.result_settings()
            self.settings_manager.save(new_settings)
            self.settings = new_settings
            self.window.apply_settings(new_settings)
            self._apply_shortcut_bindings()

    # -- lifecycle ------------------------------------------------------

    def quit(self) -> None:
        self.window.flush_pending_edits()
        if self.note_manager.is_current_note_empty() and self.note_manager.current_note is not None:
            self.note_manager.delete_note(self.note_manager.current_note.id)
        self.note_manager.clean_empty_notes()
        if self._shortcut_manager is not None:
            self._shortcut_manager.unregister_all()
        self.database.close()
        self.tray.hide()
        self.qt_app.quit()

    def _show_fatal_error(self, message: str) -> None:
        QMessageBox.critical(None, "Quick Notes", f"Quick Notes could not start:\n\n{message}")

    def _show_transient_error(self, message: str) -> None:
        QMessageBox.warning(self.window, "Quick Notes", message)
