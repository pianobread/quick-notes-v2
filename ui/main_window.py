"""The main Quick Notes window: borderless and semi-transparent, with a
minimal custom drag strip (a few icon buttons) instead of the normal
Windows title bar (spec section 2)."""
from __future__ import annotations

import logging
import sys
from typing import List, Optional

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizeGrip,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app.settings import Settings, resolve_theme
from models.note import Note
from ui.editor import NoteEditor
from ui.editor_toolbar import EditorToolbar
from ui.note_list import NoteListPanel
from ui.theme import build_stylesheet, detect_dark_system
from utils.win_compositor import apply_acrylic, apply_mica, remove_compositor_effect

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
    delete_requested = Signal(list)
    export_requested = Signal(list)
    export_pdf_requested = Signal(list, bool)
    export_current_pdf_requested = Signal()
    import_requested = Signal()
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
        self._resolved_bg = settings.background_color
        self._resolved_border = "#3e3e3e"
        self._build_ui()
        self._move_shortcuts = self._create_move_shortcuts()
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
        strip_layout.setSpacing(2)

        self._title_label = QLabel("Quick Notes")
        strip_layout.addWidget(self._title_label)
        strip_layout.addStretch(1)

        self._browse_button = QPushButton("\u2630")
        self._browse_button.setObjectName("titleBrowseBtn")
        self._browse_button.setToolTip("Browse notes")
        self._browse_button.setFixedSize(28, 24)
        self._browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._browse_button.clicked.connect(self._toggle_note_list)
        strip_layout.addWidget(self._browse_button)

        self._settings_button = QPushButton("\u2699")
        self._settings_button.setObjectName("titleSettingsBtn")
        self._settings_button.setToolTip("Settings")
        self._settings_button.setFixedSize(28, 24)
        self._settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_button.clicked.connect(self.settings_requested)
        strip_layout.addWidget(self._settings_button)

        self._hide_button = QPushButton("\u2715")
        self._hide_button.setObjectName("titleCloseBtn")
        self._hide_button.setToolTip("Hide (Quick Notes keeps running in the tray)")
        self._hide_button.setFixedSize(28, 24)
        self._hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hide_button.clicked.connect(self.hide_requested)
        strip_layout.addWidget(self._hide_button)

        outer.addWidget(self._drag_strip)

        self._splitter = QSplitter(Qt.Orientation.Horizontal)

        self.note_list = NoteListPanel()
        self.note_list.new_note_requested.connect(self.new_note_requested)
        self.note_list.note_selected.connect(self.note_selected)
        self.note_list.delete_requested.connect(self.delete_requested)
        self.note_list.export_requested.connect(self.export_requested)
        self.note_list.export_pdf_requested.connect(self.export_pdf_requested)
        self.note_list.import_requested.connect(self.import_requested)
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

        # Ctrl+Shift+P: export the note being edited as a PDF.
        self._export_pdf_shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), self)
        self._export_pdf_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._export_pdf_shortcut.activated.connect(self.export_current_pdf_requested)

    # -- public API used by the application layer --------------------------

    def show_and_focus(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus()
        self.editor.moveCursor(QTextCursor.MoveOperation.End)

    def load_note_html(self, html: str) -> None:
        self.editor.set_html(html)

    def hideEvent(self, event) -> None:
        # Drives the advanced equation editor's WebView2 release timeout
        # (implementation plan section 14) -- fires whenever the window is
        # hidden for any reason (tray, toggle shortcut, etc.).
        self.editor.notify_window_hidden()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        self.editor.notify_window_shown()
        super().showEvent(event)

    def clear_editor(self) -> None:
        self.editor.set_html("")

    def refresh_note_list(self, notes: List[Note], selected_id: Optional[int] = None) -> None:
        self.note_list.set_notes(notes, selected_id)

    def _toggle_note_list(self) -> None:
        self.note_list.setVisible(not self.note_list.isVisible())
        if self.note_list.isVisible():
            self.note_list.focus_search()

    def move_by(self, dx: int, dy: int) -> None:
        """Move the window by (dx, dy) pixels."""
        screen = self.screen()
        new_pos = self.pos() + QPoint(dx, dy)
        if screen is not None:
            geo = screen.availableGeometry()
            margin = 40
            min_x = geo.left() - self.width() + margin
            max_x = geo.right() - margin
            min_y = geo.top()
            max_y = geo.bottom() - margin
            new_pos.setX(min(max(new_pos.x(), min_x), max_x))
            new_pos.setY(min(max(new_pos.y(), min_y), max_y))
        self.move(new_pos)

    def _create_move_shortcuts(self) -> dict:
        """Build local move-window shortcuts active only when focused."""
        directions = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
        shortcuts = {}
        for direction, (dx, dy) in directions.items():
            shortcut = QShortcut(QKeySequence(), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda dx=dx, dy=dy: self._move_by_step(dx, dy))
            shortcuts[direction] = shortcut
        return shortcuts

    def _move_by_step(self, dx: int, dy: int) -> None:
        step = self._settings.window_move_step
        self.move_by(dx * step, dy * step)

    # -- settings/appearance -----------------------------------------------

    def apply_settings(self, settings: Settings) -> None:
        self._settings = settings
        self.setWindowOpacity(settings.window_opacity)
        self.resize(settings.window_width, settings.window_height)

        is_dark_system = detect_dark_system()
        theme = resolve_theme(settings, is_dark_system)
        bg = theme["background_color"]
        fg = theme["text_color"]
        accent = theme["accent_color"]

        self._resolved_bg = bg
        self._resolved_border = theme["border_color"]

        font = self.editor.font()
        font.setFamily(settings.editor_font)
        font.setPointSize(settings.text_size)
        self.editor.setFont(font)
        
        eq_color = settings.equation_color or fg
        self.editor.set_equation_appearance(eq_color, settings.equation_font_size)
        self.editor.set_accent_color(accent)
        self.editor.configure_advanced_equation_lifecycle(
            settings.advanced_equation_idle_timeout_seconds,
            settings.advanced_equation_inactive_release_seconds,
        )

        self._apply_background_style(settings.background_style, bg)

        self._move_shortcuts["up"].setKey(QKeySequence(settings.shortcut_move_up))
        self._move_shortcuts["down"].setKey(QKeySequence(settings.shortcut_move_down))
        self._move_shortcuts["left"].setKey(QKeySequence(settings.shortcut_move_left))
        self._move_shortcuts["right"].setKey(QKeySequence(settings.shortcut_move_right))

        stylesheet = build_stylesheet(theme)
        self.editor.set_dialog_stylesheet(stylesheet)
        self.setStyleSheet(stylesheet)
        self.update()

    def _apply_background_style(self, style: str, bg_hex: str) -> None:
        """Apply (or remove) the Windows Acrylic/Mica compositor backdrop."""
        if sys.platform != "win32":
            return
        try:
            hwnd = int(self.winId())
        except Exception:
            logger.debug("Could not resolve a native window handle", exc_info=True)
            return

        remove_compositor_effect(hwnd)
        if style == "acrylic":
            color = QColor(bg_hex)
            if not color.isValid():
                color = QColor("#1e1e1e")
            tint = (0x80 << 24) | (color.blue() << 16) | (color.green() << 8) | color.red()
            apply_acrylic(hwnd, tint)
        elif style == "mica":
            apply_mica(hwnd)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        radius = self._settings.corner_radius
        rect = self.rect().adjusted(0, 0, -1, -1)
        path.addRoundedRect(rect, radius, radius)

        bg_color = QColor(self._resolved_bg)
        if self._settings.background_style == "acrylic":
            bg_color.setAlpha(int(self._settings.window_opacity * 140))
        elif self._settings.background_style == "mica":
            bg_color.setAlpha(int(self._settings.window_opacity * 100))
        else:
            bg_color.setAlpha(int(self._settings.window_opacity * 255))

        painter.fillPath(path, bg_color)

        pen_color = QColor(self._resolved_border)
        pen_color.setAlpha(120)
        painter.setPen(pen_color)
        painter.drawPath(path)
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
