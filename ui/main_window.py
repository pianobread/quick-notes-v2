"""The main Quick Notes window: borderless and semi-transparent, with a
minimal custom drag strip (a few icon buttons) instead of the normal
Windows title bar (spec section 2)."""
from __future__ import annotations

import logging
from typing import List, Optional

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizeGrip,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.settings import Settings
from models.note import Note
from ui.editor import NoteEditor
from ui.editor_toolbar import EditorToolbar
from ui.note_list import NoteListPanel

logger = logging.getLogger(__name__)


class _DragStrip(QWidget):
    """Thin top bar used to move the window, since there is no native
    title bar to drag."""

    def __init__(self, main_window: "MainWindow"):
        super().__init__(main_window)
        self._window = main_window
        self._drag_offset: Optional[QPoint] = None
        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self._window.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._window.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None


class MainWindow(QWidget):
    new_note_requested = Signal()
    note_selected = Signal(int)
    delete_requested = Signal(int)
    search_changed = Signal(str)
    settings_requested = Signal()
    hide_requested = Signal()
    content_edited = Signal(str)  # emits current HTML after a debounce

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool  # keeps it off the taskbar, like a utility panel
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self._settings = settings
        self._build_ui()
        self.apply_settings(settings)

        self._autosave_timer = QTimer(self)
        self._autosave_timer.setSingleShot(True)
        self._autosave_timer.setInterval(600)
        self._autosave_timer.timeout.connect(self._emit_content_edited)

    # -- construction -----------------------------------------------------

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._drag_strip = _DragStrip(self)
        strip_layout = QHBoxLayout(self._drag_strip)
        strip_layout.setContentsMargins(8, 0, 4, 0)

        self._title_label = QLabel("Quick Notes")
        strip_layout.addWidget(self._title_label)
        strip_layout.addStretch(1)

        self._browse_button = QPushButton("\u2630")
        self._browse_button.setToolTip("Browse notes")
        self._browse_button.setFixedSize(24, 22)
        self._browse_button.clicked.connect(self._toggle_note_list)
        strip_layout.addWidget(self._browse_button)

        self._settings_button = QPushButton("\u2699")
        self._settings_button.setToolTip("Settings")
        self._settings_button.setFixedSize(24, 22)
        self._settings_button.clicked.connect(self.settings_requested)
        strip_layout.addWidget(self._settings_button)

        self._hide_button = QPushButton("\u2715")
        self._hide_button.setToolTip("Hide (Quick Notes keeps running in the tray)")
        self._hide_button.setFixedSize(24, 22)
        self._hide_button.clicked.connect(self.hide_requested)
        strip_layout.addWidget(self._hide_button)

        outer.addWidget(self._drag_strip)

        self._splitter = QSplitter(Qt.Orientation.Horizontal)

        self.note_list = NoteListPanel()
        self.note_list.new_note_requested.connect(self.new_note_requested)
        self.note_list.note_selected.connect(self.note_selected)
        self.note_list.delete_requested.connect(self.delete_requested)
        self.note_list.search_changed.connect(self.search_changed)
        self.note_list.setVisible(False)
        self._splitter.addWidget(self.note_list)

        editor_container = QWidget()
        editor_layout = QVBoxLayout(editor_container)
        editor_layout.setContentsMargins(4, 4, 4, 4)
        editor_layout.setSpacing(2)

        self.editor = NoteEditor()
        self.editor.content_changed.connect(self._on_editor_changed)
        self.toolbar = EditorToolbar(self.editor)
        editor_layout.addWidget(self.toolbar)
        editor_layout.addWidget(self.editor)
        self._splitter.addWidget(editor_container)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)

        outer.addWidget(self._splitter, 1)

        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 2, 2)
        grip_row.addStretch(1)
        grip_row.addWidget(QSizeGrip(self))
        outer.addLayout(grip_row)

    # -- public API used by the application layer --------------------------

    def show_and_focus(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus()
        self.editor.moveCursor(QTextCursor.MoveOperation.End)

    def load_note_html(self, html: str) -> None:
        self.editor.set_html(html)

    def clear_editor(self) -> None:
        self.editor.set_html("")

    def refresh_note_list(self, notes: List[Note], selected_id: Optional[int] = None) -> None:
        self.note_list.set_notes(notes, selected_id)

    def _toggle_note_list(self) -> None:
        self.note_list.setVisible(not self.note_list.isVisible())
        if self.note_list.isVisible():
            self.note_list.focus_search()

    # -- settings/appearance -----------------------------------------------

    def apply_settings(self, settings: Settings) -> None:
        self._settings = settings
        self.setWindowOpacity(settings.window_opacity)
        self.resize(settings.window_width, settings.window_height)

        font = self.editor.font()
        font.setFamily(settings.editor_font)
        font.setPointSize(settings.text_size)
        self.editor.setFont(font)

        stylesheet = f"""
            QTextEdit {{
                background-color: {settings.background_color};
                color: {settings.text_color};
                border: none;
            }}
            QLabel, QPushButton, QToolButton {{
                color: {settings.text_color};
            }}
            QPushButton, QToolButton {{
                background: transparent;
                border: none;
            }}
            QPushButton:hover, QToolButton:hover {{
                background-color: rgba(255, 255, 255, 30);
                border-radius: 4px;
            }}
        """
        self.setStyleSheet(stylesheet)
        self.update()

    def paintEvent(self, event) -> None:
        # A translucent frameless QWidget has a fully transparent (and
        # therefore square-cornered) surface by default, so the rounded
        # background is painted here explicitly.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        radius = self._settings.corner_radius
        path.addRoundedRect(self.rect().adjusted(0, 0, -1, -1), radius, radius)
        painter.fillPath(path, QColor(self._settings.background_color))
        super().paintEvent(event)

    # -- autosave debouncing -------------------------------------------------

    def _on_editor_changed(self) -> None:
        self._autosave_timer.start()

    def _emit_content_edited(self) -> None:
        self.content_edited.emit(self.editor.to_html())

    def flush_pending_edits(self) -> None:
        """Force any pending debounced autosave to happen immediately -
        called before hiding/closing/switching notes so nothing is lost.
        """
        if self._autosave_timer.isActive():
            self._autosave_timer.stop()
            self._emit_content_edited()

    def closeEvent(self, event) -> None:
        # Closing the window (e.g. Alt+F4) hides it instead of quitting;
        # actual quitting happens via the tray menu.
        event.ignore()
        self.flush_pending_edits()
        self.hide_requested.emit()
