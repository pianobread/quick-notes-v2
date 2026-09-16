"""Top-level application wiring: creates every component and connects
them together. This is the only module that knows about *all* the
layers (storage, application logic, UI, shortcuts); everything else
only knows about the layer(s) directly below it (spec section 11).
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox, QStyle

from app.note_manager import NoteManager
from app.settings import SettingsManager
from storage.database import Database, StorageError
from storage.notes_repository import NotesRepository
from ui.main_window import MainWindow
from ui.settings_window import SettingsWindow
from ui.tray import TrayIcon
from utils.paths import get_database_path, get_settings_path

logger = logging.getLogger(__name__)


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
        self.window.delete_requested.connect(self.delete_note)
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
        if self._shortcut_manager is None:
            return

        failed: list[str] = []

        def bind(name: str, shortcut: str, callback) -> None:
            if not shortcut:
                # An empty shortcut is a deliberate "disabled" state (only
                # the move-window shortcuts can be cleared this way - new
                # note/previous note always fall back to a default instead).
                self._shortcut_manager.unregister(name)
                return
            if not self._shortcut_manager.register(name, shortcut, callback):
                failed.append(shortcut)

        bind("new_note", self.settings.shortcut_new_note, self.create_new_note)
        bind(
            "previous_note",
            self.settings.shortcut_previous_note,
            self.handle_previous_note_shortcut,
        )
        bind("move_up", self.settings.shortcut_move_up, lambda: self._move_window(0, -1))
        bind("move_down", self.settings.shortcut_move_down, lambda: self._move_window(0, 1))
        bind("move_left", self.settings.shortcut_move_left, lambda: self._move_window(-1, 0))
        bind("move_right", self.settings.shortcut_move_right, lambda: self._move_window(1, 0))

        if failed:
            QMessageBox.warning(
                self.window,
                "Quick Notes",
                "These global shortcuts could not be registered - they may "
                "already be used by another application: " + ", ".join(failed) +
                ". You can change them in Settings.",
            )

    def _move_window(self, dx: int, dy: int) -> None:
        step = self.settings.window_move_step
        self.window.move_by(dx * step, dy * step)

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

    def delete_note(self, note_id: int) -> None:
        try:
            self.note_manager.delete_note(note_id)
        except StorageError:
            logger.exception("Delete failed")
            self._show_transient_error("Could not delete that note.")
            return
        if self.note_manager.current_note is None:
            self._open_most_recent_or_new()
        else:
            self._refresh_note_list()

    def search_notes(self, query: str) -> None:
        notes = self.note_manager.search_notes(query)
        current = self.note_manager.current_note
        self.window.refresh_note_list(notes, current.id if current else None)

    def _refresh_note_list(self) -> None:
        notes = self.note_manager.get_all_notes()
        current = self.note_manager.current_note
        self.window.refresh_note_list(notes, current.id if current else None)

    # -- shortcut behaviors -------------------------------------------------

    def handle_previous_note_shortcut(self) -> None:
        """Implements the previous-note shortcut's show/navigate/hide
        behavior described in NoteManager.compute_previous_note()."""
        self.window.flush_pending_edits()
        if self.note_manager.is_current_note_empty() and self.note_manager.current_note is not None:
            self.note_manager.delete_note(self.note_manager.current_note.id)

        if self.window.isVisible() and self.note_manager.is_showing_previous_note():
            self.hide_window()
            return

        note = self.note_manager.navigate_to_previous_note()
        if note is not None:
            self.window.load_note_html(note.content_html)
        self.show_window()
        self._refresh_note_list()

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
