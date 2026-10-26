"""The side panel for editing an equation in place: symbols and tools beside the note window.

Why a panel and not a toolbar on the equation: the note window is small and an equation sits in
the middle of the text, so anything attached to it would cover text and jump around as the
equation grows.  The symbol list is also long (favourites, categories, the user's templates),
which needs real room.

Behaviour
---------
* It exists only while an equation is being edited (``EquationPanelController``), is docked
  against the note window (right side; left when there is no room) and follows it when it is
  moved or resized.
* **It never takes the keyboard.**  It is a "does not accept focus" tool window, so the note
  keeps the focus and the caret blinks on in the equation; clicking a symbol inserts it there.
  For the same reason it has no search box: while a ``\\name`` is being typed in the equation
  the list narrows to it by itself.
* **It can be moved.**  Drag its title to put it anywhere; it remembers the place relative to the
  note window (and follows the note when that moves), is kept on screen, and snaps back to the
  docked place when dropped near it.  Double-clicking the title, or its "Dock" button, docks it
  again.  Its ✕ closes it; Ctrl+Shift+S, the equation's right-click menu or Settings bring it back.
* One copy of everything: the symbol list is :class:`ui.equation_palette.SymbolPalette` and the
  matrix / root tools are :mod:`ui.equation_tools`, the very widgets the equation window uses,
  with the same favourites, templates and collapsed-section settings.
* It is built the first time it is needed and then reused; it is a member of the window group
  (``app/window_group.py``), so hiding the note hides it.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from equations.wysiwyg import matrix
from ui import icons
from ui.equation_palette import SymbolPalette
from ui.equation_tools import INVALID_LATEX_HINT, ContextTools, MatrixPickerButton
from ui.themed_window import ThemedWindowMixin

logger = logging.getLogger(__name__)

PANEL_WIDTH = 290
PANEL_GAP = 6
SNAP_PX = 28              # dropped this close to its docked place, the panel snaps back there
_SETTLE_MS = 120          # how long the panel waits before hiding (moving to another equation keeps it)


class EquationPanel(ThemedWindowMixin, QWidget):
    closeRequested = Signal()          # the user hid the panel with its close button
    openInWindowRequested = Signal()   # "Open in window...": carry on in the equation window
    activated = Signal()               # the window system made the panel the active window anyway
    moved = Signal(object)             # the user moved it: [dx, dy] from the note's top-left, or None = docked

    def __init__(self, parent=None, *, favorite_items=None, templates=None, fav_collapsed: bool = False,
                 all_collapsed: bool = False, prefs_changed: Optional[Callable[[dict], None]] = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus     # the note keeps the keyboard
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedWidth(PANEL_WIDTH)
        self._canvas = None
        self._host: Optional[QWidget] = None
        self._offset: Optional[list] = None          # None: docked beside the note
        self._drag_from: Optional[QPoint] = None
        self._prefs_changed = prefs_changed
        self._theme: dict = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 4, 8, 8)
        outer.setSpacing(6)

        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 0, 0)
        self._title = QLabel("Symbols")
        self._title.setToolTip("Drag to move this panel; double-click to dock it beside the note again")
        header.addWidget(self._title)
        header.addStretch(1)
        self._dock_btn = QPushButton("Dock")
        self._dock_btn.setToolTip("Put the panel back beside the note")
        self._dock_btn.setFixedHeight(24)
        self._dock_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._dock_btn.setVisible(False)                              # only while it has been moved
        self._dock_btn.clicked.connect(self.dock)
        header.addWidget(self._dock_btn)
        self._close = QPushButton("✕")
        self._close.setObjectName("titleCloseBtn")                   # styled by ui/theme.py
        self._close.setToolTip("Hide this panel (Settings > Equations shows it again)")
        self._close.setFixedSize(28, 24)
        self._close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._close.clicked.connect(self.closeRequested)
        header.addWidget(self._close)
        outer.addLayout(header)

        tools = QHBoxLayout()
        tools.setContentsMargins(0, 0, 0, 0)
        self._matrix_btn = MatrixPickerButton()
        self._matrix_btn.picked.connect(self._insert_matrix)
        tools.addWidget(self._matrix_btn)
        tools.addStretch(1)
        self._window_btn = QPushButton("Open in window…")
        self._window_btn.setToolTip("Carry on in the equation window (roomier, for long or many-line equations)")
        self._window_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._window_btn.clicked.connect(self.openInWindowRequested)
        tools.addWidget(self._window_btn)
        outer.addLayout(tools)

        self._context = ContextTools()
        self._context.matrixOp.connect(self._matrix_op)
        self._context.rootIndexToggled.connect(self._toggle_root_index)
        outer.addWidget(self._context)
        # buttons that show a drawn icon when resources/icons has one (tinted with the theme)
        self._icon_buttons = [(self._matrix_btn, "matrix", "Matrix \u25be")] + self._context.icon_buttons()

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet("color: #e5534b;")
        self._status.setVisible(False)
        outer.addWidget(self._status)

        self._palette = SymbolPalette(favorite_items, fav_collapsed=bool(fav_collapsed),
                                      all_collapsed=bool(all_collapsed), templates=templates)
        self._palette.set_search_visible(False)        # a search box would need the keyboard
        self._palette.insertRequested.connect(self._insert_entry)
        self._palette.favoritesChanged.connect(self._on_favorites_changed)
        self._palette.templatesChanged.connect(lambda items: self._emit_prefs(templates=items))
        self._palette.sectionCollapsed.connect(
            lambda which, c: self._emit_prefs(**{"fav_collapsed" if which == "fav" else "all_collapsed": c}))
        outer.addWidget(self._palette, 1)

        for child in self.findChildren(QWidget):          # nothing in here may ever hold the keyboard
            child.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.init_themed()

    def event(self, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.WindowActivate:
            self.activated.emit()
        return super().event(event)

    # -- access ---------------------------------------------------------------------

    @property
    def palette(self) -> SymbolPalette:
        return self._palette

    @property
    def canvas(self):
        return self._canvas

    def status_text(self) -> str:
        return self._status.text()

    # -- following the equation being edited -------------------------------------------

    def set_canvas(self, canvas) -> None:
        """Work on this equation's editor (None: no equation is being edited)."""
        if canvas is self._canvas:
            self.refresh()
            return
        old = self._canvas
        if old is not None:
            for signal in (old.caretMoved, old.latexChanged):
                try:
                    signal.disconnect(self.refresh)
                except (RuntimeError, TypeError):
                    pass
        self._canvas = canvas
        if canvas is not None:
            canvas.caretMoved.connect(self.refresh)
            canvas.latexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self, *_args) -> None:
        """Bring the context tools, the hint and the list filter in line with the caret."""
        canvas = self._canvas
        if canvas is None:
            self._context.update_context(None, None)
            self._set_status("")
            self._palette.set_filter("")
            return
        model = canvas.model
        self._context.update_context(model.matrix_context(), model.root_context())
        invalid = bool(model.text.strip()) and (model.stale or model.error is not None)
        self._set_status(INVALID_LATEX_HINT if invalid else "")
        self._palette.set_filter(model.pending_prefix() or "")     # typing \\alp narrows the list

    def _set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    # -- what the controls do ------------------------------------------------------------

    def _insert_entry(self, entry) -> None:
        if self._canvas is not None:
            self._canvas.insert_entry(entry)

    def _insert_matrix(self, env: str, rows: int, cols: int) -> None:
        if self._canvas is not None:
            source, caret = matrix.template(env, rows, cols)
            self._canvas.insert_snippet(source, caret)

    def _matrix_op(self, op: str, env) -> None:
        if self._canvas is not None:
            self._canvas.model.matrix_op(op, env=env)

    def _toggle_root_index(self) -> None:
        if self._canvas is not None:
            self._canvas.model.toggle_root_index()

    def _on_favorites_changed(self, items: list) -> None:
        if self._canvas is not None:
            self._canvas.set_favorites(items)
        self._emit_prefs(favorites=items)

    def _emit_prefs(self, **prefs) -> None:
        if self._prefs_changed is not None:
            try:
                self._prefs_changed(prefs)
            except Exception:  # noqa: BLE001 - saving a preference must never break editing
                logger.exception("could not save equation panel preferences")

    def sync_prefs(self, favorites, templates) -> None:
        """Take the favourites and templates the note editor holds now (the equation window may
        have changed them since the panel was last shown)."""
        if favorites is not None and favorites != self._palette.favorite_items():
            self._palette.set_favorites(favorites)
        if templates is not None and templates != self._palette.templates():
            self._palette.set_templates(templates)

    # -- look --------------------------------------------------------------------------------

    def on_appearance_changed(self, appearance) -> None:
        theme = dict(appearance.theme)
        self._theme = theme
        if getattr(self, "_palette", None) is None:
            return
        self._palette.set_colors(theme["text_color"], theme["background_color"], theme["accent_color"],
                                 theme["hover_bg"])
        self._matrix_btn.set_accent(theme["accent_color"])
        self._palette.setStyleSheet(f"QLabel {{ color: {theme['text_color']}; }}")
        self._apply_icons(theme["text_color"])

    def _apply_icons(self, color: str) -> None:
        for button, name, fallback in getattr(self, "_icon_buttons", []):
            if button.property("qnIconName"):
                icons.retint(button, color)
            else:
                icons.set_icon(button, name, color, fallback=fallback)

    # -- docking -----------------------------------------------------------------------------

    # -- placing and moving ------------------------------------------------------------------

    @property
    def offset(self) -> Optional[list]:
        """``[dx, dy]`` from the note window's top-left when the panel was moved, else None."""
        return None if self._offset is None else list(self._offset)

    def set_offset(self, offset) -> None:
        """Use a saved offset (None = docked).  Takes effect at the next :meth:`dock_to`."""
        self._offset = None if offset is None else [int(offset[0]), int(offset[1])]
        self._dock_btn.setVisible(self._offset is not None)

    def _screen_area(self, window: QWidget, point: Optional[QPoint] = None) -> QRect:
        screen = QGuiApplication.screenAt(point) if point is not None else None
        screen = screen or window.screen()
        return screen.availableGeometry() if screen is not None else QRect(0, 0, 4000, 4000)

    def _height_for(self, window: QWidget, area: QRect) -> int:
        return min(max(window.geometry().height(), 320), area.height())

    def _docked_position(self, window: QWidget) -> QPoint:
        """The place beside ``window``: on its right, on its left when the screen has no room there."""
        area = self._screen_area(window)
        geo = window.geometry()
        width = self.width()
        x = geo.right() + 1 + PANEL_GAP
        if x + width > area.right() + 1:
            x = geo.left() - PANEL_GAP - width
            if x < area.left():                          # no room on either side: overlap the right edge
                x = max(area.left(), area.right() + 1 - width)
        height = self._height_for(window, area)
        y = min(max(geo.top(), area.top()), area.bottom() + 1 - height)
        return QPoint(x, y)

    def dock_to(self, window: QWidget) -> None:
        """Sit where it belongs relative to ``window``: docked beside it, or at the place the user
        moved it to (kept on screen)."""
        self._host = window
        if self._offset is None:
            area = self._screen_area(window)
            pos = self._docked_position(window)
        else:
            target = window.geometry().topLeft() + QPoint(*self._offset)
            area = self._screen_area(window, target)
            height = self._height_for(window, area)
            x = min(max(target.x(), area.left()), area.right() + 1 - self.width())
            y = min(max(target.y(), area.top()), area.bottom() + 1 - height)
            pos = QPoint(x, y)
        self.setGeometry(pos.x(), pos.y(), self.width(), self._height_for(window, area))

    def dock(self) -> None:
        """Back beside the note."""
        if self._offset is None and self._drag_from is None:
            return
        self.set_offset(None)
        if self._host is not None:
            self.dock_to(self._host)
        self.moved.emit(None)

    def _in_title_bar(self, point: QPoint) -> bool:
        bar = self._close.geometry().bottom() + 4
        return 0 <= point.y() <= bar

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._in_title_bar(event.position().toPoint()):
            self._drag_from = event.globalPosition().toPoint() - self.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_from is not None:
            target = event.globalPosition().toPoint() - self._drag_from
            area = self._screen_area(self._host or self, event.globalPosition().toPoint())
            x = min(max(target.x(), area.left()), area.right() + 1 - self.width())
            y = min(max(target.y(), area.top()), area.bottom() + 1 - self.height())
            self.move(x, y)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_from is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag_from = None
            self._settle_after_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._in_title_bar(event.position().toPoint()):
            self._drag_from = None
            self.dock()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _settle_after_drag(self) -> None:
        host = self._host
        if host is None:
            return
        docked = self._docked_position(host)
        if (self.pos() - docked).manhattanLength() <= SNAP_PX:       # close to home: snap back
            self.set_offset(None)
            self.dock_to(host)
            self.moved.emit(None)
            return
        delta = self.pos() - host.geometry().topLeft()
        self.set_offset([delta.x(), delta.y()])
        self.moved.emit(self.offset)


class EquationPanelController(QObject):
    """Shows the panel while an equation is being edited in place, and keeps it docked."""

    panelCreated = Signal(object)        # the panel, so the window group can track it

    def __init__(self, window: QWidget, editor):
        super().__init__(window)
        self._window = window
        self._editor = editor
        self._panel: Optional[EquationPanel] = None
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(_SETTLE_MS)
        self._hide_timer.timeout.connect(self.refresh)
        editor.equation_session_changed.connect(self._on_session_changed)
        editor.equation_prefs_changed.connect(self._on_prefs_changed)
        window.installEventFilter(self)

    @property
    def panel(self) -> Optional[EquationPanel]:
        """The panel, or None while it has never been needed."""
        return self._panel

    def wanted(self) -> bool:
        prefs = self._editor.equation_prefs()
        return (self._editor.live_equation_active() and bool(prefs.get("palette_open", True))
                and self._window.isVisible())

    def refresh(self) -> None:
        """Show, move or hide the panel to match what is going on."""
        if self.wanted():
            panel = self._ensure_panel()
            prefs = self._editor.equation_prefs()
            panel.sync_prefs(prefs.get("favorites"), prefs.get("templates"))
            panel.set_offset(prefs.get("panel_offset"))
            panel.set_canvas(self._editor.live_equation_canvas())
            panel.dock_to(self._window)
            if not panel.isVisible():
                panel.show()
        elif self._panel is not None:
            self._panel.set_canvas(None)
            self._panel.hide()

    def _on_session_changed(self, active: bool) -> None:
        if active:
            self._hide_timer.stop()
            self.refresh()
        else:
            # Walking from one equation straight into the next ends one session and starts
            # another: wait a moment before hiding so the panel does not blink.
            self._hide_timer.start()

    def _ensure_panel(self) -> EquationPanel:
        if self._panel is None:
            prefs = self._editor.equation_prefs()
            self._panel = EquationPanel(
                self._window,
                favorite_items=prefs.get("favorites"),
                templates=prefs.get("templates"),
                fav_collapsed=bool(prefs.get("fav_collapsed", False)),
                all_collapsed=bool(prefs.get("all_collapsed", False)),
                prefs_changed=self._on_panel_prefs,
            )
            self._panel.closeRequested.connect(self._on_close_requested)
            self._panel.moved.connect(lambda offset: self._editor.update_equation_prefs({"panel_offset": offset}))
            self._panel.activated.connect(self._give_keyboard_back)
            self._panel.openInWindowRequested.connect(self._editor.edit_live_equation_in_window)
            self.panelCreated.emit(self._panel)
        return self._panel

    def _give_keyboard_back(self) -> None:
        """The panel is the active window after all (a window system that ignores "does not
        accept focus", or a dialog opened from it just closed): the note takes the keyboard back."""
        QTimer.singleShot(0, self._return_to_note)

    def _return_to_note(self) -> None:
        if self._window.isVisible() and self._editor.live_equation_active():
            self._window.activateWindow()
            self._editor.setFocus()

    def _on_panel_prefs(self, prefs: dict) -> None:
        self._editor.update_equation_prefs(prefs)

    def _on_prefs_changed(self, prefs: dict) -> None:
        """Ctrl+Shift+S, the right-click menu or Settings opened or closed the panel."""
        if "palette_open" in prefs:
            self.refresh()

    def _on_close_requested(self) -> None:
        self._editor.update_equation_prefs({"palette_open": False})
        self.refresh()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._window and self._panel is not None:
            kind = event.type()
            if kind in (QEvent.Type.Move, QEvent.Type.Resize):
                if self._panel.isVisible():
                    self._panel.dock_to(self._window)
            elif kind == QEvent.Type.Hide:
                self._panel.hide()
            elif kind == QEvent.Type.Show:
                QTimer.singleShot(0, self.refresh)
        return False
