"""The main Quick Notes window: borderless and semi-transparent, with a
minimal custom drag strip (a few icon buttons) instead of the normal
Windows title bar (spec section 2)."""
from __future__ import annotations

import logging
from typing import List, Optional

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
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
from ui.equation_panel import EquationPanelController
from ui.note_list import NoteListPanel
from ui.appearance import Appearance, appearance_manager
from ui import icons
from ui.theme import detect_dark_system
from ui.themed_window import ThemedWindowMixin

logger = logging.getLogger(__name__)



def _blend(front: str, back: str, share: float) -> str:
    """``front`` at ``share`` over ``back`` as a #rrggbb colour (soft lines that read on any theme)."""
    a, b = QColor(front), QColor(back)
    mix = lambda x, y: round(x * share + y * (1 - share))  # noqa: E731
    return QColor(mix(a.red(), b.red()), mix(a.green(), b.green()), mix(a.blue(), b.blue())).name()


class _DragStrip(QWidget):
    """Thin top bar used to move the window, since there is no native
    title bar to drag."""

    def __init__(self, main_window: "MainWindow"):
        super().__init__(main_window)
        self._window = main_window
        self._drag_offset: Optional[QPoint] = None
        self.setFixedHeight(26)
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self._window.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._window.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None


class MainWindow(ThemedWindowMixin, QWidget):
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
    equation_prefs_changed = Signal(dict)  # symbol favourites / last mode / list visibility
    geometry_committed = Signal(int, int, int, int)  # width, height, x, y after the user resized / moved it
    equation_panel_created = Signal(object)  # the side panel, built on first use (so a window group can track it)
    toggle_backdrop_requested = Signal()   # the Solid <-> Acrylic shortcut was pressed

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool  # keeps it off the taskbar, like a utility panel
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self._settings = settings
        self._resolved_bg = settings.background_color
        self._resolved_border = "#3e3e3e"
        self._settings_size = None        # the (w, h) the settings asked for last time
        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(500)
        self._geometry_timer.timeout.connect(self._commit_geometry)
        self.init_themed()
        self._build_ui()
        self._move_shortcuts = self._create_move_shortcuts()
        self._backdrop_shortcut = self._create_local_shortcut(self.toggle_backdrop_requested.emit)
        self._search_shortcut = self._create_local_shortcut(self.toggle_note_search)
        self._highlights_shortcut = self._create_local_shortcut(self.editor.classifier_overlay.toggle)
        self.apply_settings(settings)
        self._apply_icons(str(self.appearance.theme.get("text_color", "#f0f0f0")))
        self._restore_position(settings)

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
        strip_layout.setContentsMargins(10, 0, 5, 0)
        strip_layout.setSpacing(2)

        self._title_label = QLabel("Quick Notes")
        self._title_label.setObjectName("titleLabel")
        strip_layout.addWidget(self._title_label)
        strip_layout.addStretch(1)

        self._browse_button = QPushButton("\u2630")
        self._browse_button.setObjectName("titleBrowseBtn")
        self._browse_button.setToolTip("Browse notes")
        self._browse_button.setFixedSize(22, 20)
        self._browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._browse_button.clicked.connect(self._toggle_note_list)
        strip_layout.addWidget(self._browse_button)

        self._settings_button = QPushButton("\u2699")
        self._settings_button.setObjectName("titleSettingsBtn")
        self._settings_button.setToolTip("Settings")
        self._settings_button.setFixedSize(22, 20)
        self._settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._settings_button.clicked.connect(self.settings_requested)
        strip_layout.addWidget(self._settings_button)

        self._hide_button = QPushButton("\u2715")
        self._hide_button.setObjectName("titleCloseBtn")
        self._hide_button.setToolTip("Hide (Quick Notes keeps running in the tray)")
        self._hide_button.setFixedSize(22, 20)
        self._hide_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hide_button.clicked.connect(self.hide_requested)
        strip_layout.addWidget(self._hide_button)

        outer.addWidget(self._drag_strip)
        self._strip_buttons = (
            (self._browse_button, "browse"), (self._settings_button, "settings"), (self._hide_button, "hide"),
        )

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setHandleWidth(1)
        self._splitter.setChildrenCollapsible(False)

        self.note_list = NoteListPanel()
        self.note_list.new_note_requested.connect(self.new_note_requested)
        self.note_list.note_selected.connect(self.note_selected)
        self.note_list.delete_requested.connect(self.delete_requested)
        self.note_list.export_requested.connect(self.export_requested)
        self.note_list.export_pdf_requested.connect(self.export_pdf_requested)
        self.note_list.import_requested.connect(self.import_requested)
        self.note_list.search_changed.connect(self.search_changed)
        self.note_list.leave_requested.connect(self._on_list_leave)
        self.note_list.setVisible(False)
        self._splitter.addWidget(self.note_list)

        editor_container = QWidget()
        editor_layout = QVBoxLayout(editor_container)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(0)

        self.editor = NoteEditor()
        self.editor.content_changed.connect(self._on_editor_changed)
        self.editor.escape_pressed.connect(self._close_note_list)
        self.editor.equation_prefs_changed.connect(self.equation_prefs_changed)
        # The symbol / tools panel beside the window while an equation is edited in place.
        self._equation_panel = EquationPanelController(self, self.editor)
        self._equation_panel.panelCreated.connect(self.equation_panel_created)
        self.toolbar = EditorToolbar(self.editor)
        self.toolbar.setContentsMargins(8, 4, 8, 4)
        editor_layout.addWidget(self.toolbar)
        # a thin line, edge to edge, between the controls and the text
        self._toolbar_divider = QFrame()
        self._toolbar_divider.setObjectName("toolbarDivider")     # coloured by ui/theme.py
        self._toolbar_divider.setFixedHeight(1)
        editor_layout.addWidget(self._toolbar_divider)
        editor_holder = QWidget()
        holder_layout = QVBoxLayout(editor_holder)
        holder_layout.setContentsMargins(10, 8, 6, 4)
        holder_layout.setSpacing(0)
        holder_layout.addWidget(self.editor)
        editor_layout.addWidget(editor_holder, 1)
        self._splitter.addWidget(editor_container)
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)

        outer.addWidget(self._splitter, 1)

        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 2, 2)
        grip_row.addStretch(1)
        grip_row.addWidget(QSizeGrip(self))
        outer.addLayout(grip_row)

        # Ctrl+N: a new note, while this window has the keyboard (the global shortcut in
        # Settings works from any program).
        self._new_note_shortcut = QShortcut(QKeySequence("Ctrl+N"), self)
        self._new_note_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._new_note_shortcut.activated.connect(self.new_note_requested)
        # Icon-only buttons need a name for screen readers and a tooltip that says the key.
        self._browse_button.setToolTip("Browse notes (Ctrl+K to search)")
        for button in (self._browse_button, self._settings_button, self._hide_button):
            button.setAccessibleName(button.toolTip().split(" (")[0])

        # Ctrl+Shift+P: export the note being edited as a PDF.
        self._export_pdf_shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), self)
        self._export_pdf_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._export_pdf_shortcut.activated.connect(self.export_current_pdf_requested)

    # -- public API used by the application layer --------------------------

    def show_and_focus(self) -> None:
        """Show the window and give the keyboard back to the note. The text cursor (and the
        selection and scroll position) stay exactly where they were when the window was hidden;
        a note that is *loaded* puts the cursor at its end (``NoteEditor.set_html``)."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus()

    def equation_panel(self) -> EquationPanelController:
        """The controller of the symbol / tools panel (``.panel`` is None until it was first needed)."""
        return self._equation_panel

    def load_note_html(self, html: str) -> None:
        self.editor.set_html(html)

    def clear_editor(self) -> None:
        self.editor.set_html("")

    def refresh_note_list(self, notes: List[Note], selected_id: Optional[int] = None) -> None:
        self.note_list.set_notes(notes, selected_id)

    def update_note_in_list(self, summary, selected_id: Optional[int] = None) -> None:
        """Update (or add) one row after a save, without rebuilding the list."""
        self.note_list.update_note(summary, selected_id)

    def _toggle_note_list(self) -> None:
        self.note_list.setVisible(not self.note_list.isVisible())
        if self.note_list.isVisible():
            self.note_list.focus_search()

    def _close_note_list(self) -> None:
        """Esc in the editor closes the note list when it is open."""
        if self.note_list.isVisible():
            self.note_list.setVisible(False)

    def _on_list_leave(self, opened: bool) -> None:
        """Esc / Enter in the note list: back to writing. Esc also closes the list."""
        if not opened:
            self.note_list.setVisible(False)
        self.editor.setFocus()

    def toggle_note_search(self) -> None:
        """The "search notes" shortcut: open the note list with the cursor in its search box
        (text selected, so typing replaces the last search). Pressed again while searching, it
        goes back to the note."""
        if self.note_list.isVisible() and self.note_list.search_has_focus():
            self.editor.setFocus()
            return
        self.note_list.setVisible(True)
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

    def _create_local_shortcut(self, callback) -> QShortcut:
        """A shortcut active while any part of this window has the keyboard; its key comes
        from Settings (``apply_settings``)."""
        shortcut = QShortcut(QKeySequence(), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(callback)
        return shortcut

    def _move_by_step(self, dx: int, dy: int) -> None:
        step = self._settings.window_move_step
        self.move_by(dx * step, dy * step)

    # -- settings/appearance -----------------------------------------------

    def apply_settings(self, settings: Settings) -> None:
        self._settings = settings
        # No setWindowOpacity(): that fades the text too and turns the window into a
        # "layered" one, which Windows' backdrop effects do not work with. The opacity
        # setting is the background's alpha (ui/backdrop.py).
        # Resize only when the *settings* asked for a different size (first apply, or the
        # user changed it in Settings). Re-applying other settings must not undo a resize
        # the user did by dragging the grip.
        wanted = (settings.window_width, settings.window_height)
        if wanted != self._settings_size:
            self._settings_size = wanted
            self.resize(*wanted)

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
        self.editor.set_equation_prefs(
            settings.equation_favorites, settings.equation_last_mode,
            settings.equation_palette_open,
            dialog_size=settings.equation_dialog_size,
            dialog_size_compact=settings.equation_dialog_size_compact,
            fav_collapsed=settings.equation_fav_collapsed,
            all_collapsed=settings.equation_all_collapsed,
            templates=settings.equation_templates,
            panel_offset=settings.equation_panel_offset,
            shortcut_mode=settings.shortcut_equation_mode,
            shortcut_symbols=settings.shortcut_equation_symbols,
        )
        self.editor.set_inline_equation_editing(settings.equation_inline_editing)
        self.editor.set_accent_color(accent)
        self.editor.set_table_line_color(_blend(fg, bg, 0.5))
        self.editor.set_latex_clipboard_prefs(settings.latex_paste_mode, settings.latex_copy_format)
        self.editor.classifier_overlay.set_colors(bg, fg)
        if self.editor.classifier_overlay.model_dir is None:
            from classify.training.registry import resolve_model_dir
            from utils.paths import get_classifier_dir
            from utils.resources import find
            self.editor.classifier_overlay.model_dir = resolve_model_dir(
                str(find("models", "note-classifier")), str(get_classifier_dir()))
        self.editor.classifier_overlay.configure(
            settings.classifier_enabled,
            [part for part in settings.classifier_labels.split(",") if part],
            settings.classifier_engine,
        )

        # Publish the look. Every themed window (this one, Settings, the equation editor,
        # the Data window...) follows it, see ui/appearance.py.
        appearance_manager().set(Appearance.from_settings(settings, is_dark_system))
        self._equation_panel.refresh()          # "show the symbol panel" may have changed

        self._move_shortcuts["up"].setKey(QKeySequence(settings.shortcut_move_up))
        self._move_shortcuts["down"].setKey(QKeySequence(settings.shortcut_move_down))
        self._move_shortcuts["left"].setKey(QKeySequence(settings.shortcut_move_left))
        self._move_shortcuts["right"].setKey(QKeySequence(settings.shortcut_move_right))
        self._backdrop_shortcut.setKey(QKeySequence(settings.shortcut_toggle_backdrop))
        self._search_shortcut.setKey(QKeySequence(settings.shortcut_search_notes))
        self._highlights_shortcut.setKey(QKeySequence(settings.shortcut_toggle_highlights))

    def on_appearance_changed(self, appearance: Appearance) -> None:
        self._resolved_bg = appearance.background
        self._resolved_border = str(appearance.theme.get("border_color", "#3e3e3e"))
        self._apply_icons(str(appearance.theme.get("text_color", "#f0f0f0")))

    def _apply_icons(self, color: str) -> None:
        """Tint the SVG icons (``resources/icons``) with the theme's text colour. Runs during
        construction too, before the buttons exist."""
        for button, name in getattr(self, "_strip_buttons", ()):
            if button.property("qnIconName"):
                icons.retint(button, color)
            else:
                icons.set_icon(button, name, color, size=14)
        note_list = getattr(self, "note_list", None)
        if note_list is not None:
            from ui.theme import on_accent_color
            note_list.apply_icons(color, on_accent_color(self.appearance.theme))
        toolbar = getattr(self, "toolbar", None)
        if toolbar is not None:
            toolbar.apply_icons(color)

    # -- remembered size and position ----------------------------------------

    def _restore_position(self, settings: Settings) -> None:
        x, y = settings.window_x, settings.window_y
        if x is None or y is None:
            return
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QGuiApplication
        # Only if the saved spot is still on a screen (a monitor may have been unplugged).
        for screen in QGuiApplication.screens():
            if screen.availableGeometry().adjusted(0, 0, -40, -40).contains(QPoint(x, y)):
                self.move(x, y)
                return

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self._geometry_timer.start()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self.isVisible():
            self._geometry_timer.start()

    def _commit_geometry(self) -> None:
        if not self.isVisible():
            return
        self.geometry_committed.emit(self.width(), self.height(), self.x(), self.y())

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
