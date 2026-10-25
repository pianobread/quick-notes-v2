"""The equation editor: one dialog, two ways of typing.

* **Visual** -- the equation is shown as it will appear in the note and edited in
  place (``equations.wysiwyg``): click, type, ``/`` for a fraction, ``^`` ``_``
  for scripts, ``\\`` for a list of symbols, Enter for a new line, Tab between
  matrix cells.
* **LaTeX** -- a text field that takes LaTeX or the simple forms (``a/b``,
  ``sqrt(x)``) with a live preview.

A toggle at the top switches between them (the equation carries over); the
symbol list on the right works in both.  Either way the dialog only hands back a
LaTeX string -- RaTeX remains the only thing that turns LaTeX into pixels.
"""
from __future__ import annotations

import logging
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel,
    QFrame, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QToolButton, QVBoxLayout,
    QWidget, QWidgetAction,
)

from equations import renderer
from equations.basic_editor import convert as basic_syntax_to_latex
from equations.renderer import EquationRenderError
from equations.resources import clear_preview_cache, render_equation_image
from equations.wysiwyg import catalog, favorites, matrix
from ui import icons
from ui.equation_palette import SymbolPalette
from ui.latex_line_edit import LatexLineEdit
from ui.theme import EDITOR_ALPHA
from ui.themed_dialog import ThemedDialog

logger = logging.getLogger(__name__)

VISUAL, TEXT = "visual", "text"

_VISUAL_HELP = (
    "Enter: new line\nCtrl+Enter: insert the equation\nEsc: cancel\n"
    "\\ : open the symbol list\n/ : fraction\n^  _ : superscript / subscript\n"
    "sqrt  cbrt : roots\nTab : next matrix cell"
)
_TEXT_HELP = (
    "Type LaTeX (\\theta, x^2, \\frac{a}{b}) or simple forms (a/b, sqrt(x)).\n"
    "Ctrl+Enter: insert the equation\nEsc: cancel"
)
DEFAULT_SIZE = (760, 460)
COMPACT_SIZE = (580, 380)
MIN_WIDTH = 540        # the bottom bar holds the matrix / root tools, OK and Cancel
_NO_ENGINE_NOTICE = (
    "The visual editor needs the updated RaTeX bridge (quick_notes_ratex_bridge.dll with "
    "layout support); until it is rebuilt you can type the LaTeX directly."
)

DEFAULT_THEME: Dict[str, str] = {
    "background_color": "#1e1e1e", "text_color": "#f0f0f0", "secondary_background": "#2d2d2d",
    "border_color": "#3e3e3e", "accent_color": "#4c9ffe", "hover_bg": "rgba(255, 255, 255, 30)",
}


class _ElidedLabel(QLabel):
    """A one-line label that shortens its text with an ellipsis instead of widening the
    window (a plain QLabel's minimum width is its full text)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text or ""
        self.setToolTip(self._full)
        self._elide()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, self.width()))
        super().setText(shown)


class _GridPicker(QWidget):
    """Hover a size, click to pick it: the 'insert matrix' grid."""

    def __init__(self, on_pick: Callable[[int, int], None], rows: int = 6, cols: int = 6, parent=None,
                 accent: str = "#4c9ffe"):
        super().__init__(parent)
        self._on_pick = on_pick
        self._accent = accent
        self._buttons: List[List[QPushButton]] = []
        self._label = QLabel("Choose a size")
        grid = QGridLayout()
        grid.setSpacing(2)
        for r in range(rows):
            row = []
            for c in range(cols):
                b = QPushButton()
                b.setFixedSize(22, 22)
                b.setCheckable(False)
                b.enterEvent = lambda _e, r=r, c=c: self._hover(r, c)       # type: ignore[assignment]
                b.clicked.connect(lambda _=False, r=r, c=c: self._on_pick(r + 1, c + 1))
                grid.addWidget(b, r, c)
                row.append(b)
            self._buttons.append(row)
        lay = QVBoxLayout(self)
        lay.addLayout(grid)
        lay.addWidget(self._label)

    def _hover(self, r: int, c: int) -> None:
        self._label.setText(f"{r + 1} x {c + 1}")
        for i, row in enumerate(self._buttons):
            for j, b in enumerate(row):
                b.setStyleSheet(f"background: {self._accent};" if i <= r and j <= c else "")


class EquationDialog(ThemedDialog):
    """Non-modal equation editor. Use ``show()``; connect ``accepted`` / ``rejected``."""

    def __init__(
        self,
        parent=None,
        initial_text: str = "",
        foreground: str = "#ffffff",
        font_size: float = 16.0,
        *,
        mode: Optional[str] = None,
        theme: Optional[Dict[str, str]] = None,
        favorite_items=None,
        palette_open: bool = True,
        prefs_changed: Optional[Callable[[dict], None]] = None,
        layout_provider: Optional[Callable[[str], object]] = None,
        dialog_size=None,
        dialog_size_compact=None,
        fav_collapsed: bool = False,
        all_collapsed: bool = False,
        templates=None,
        shortcut_mode: str = "Ctrl+Shift+L",
        shortcut_symbols: str = "Ctrl+Shift+S",
    ):
        super().__init__(parent, title="Insert Equation")
        self.setModal(False)
        self._foreground = foreground
        self._font_size = font_size
        self._theme = {**DEFAULT_THEME, **self.appearance.theme, **(theme or {})}
        self._prefs_changed = prefs_changed
        self._provider = layout_provider
        self._latex = ""
        self._visual_available = layout_provider is not None or renderer.layout_available()
        self._mode = VISUAL if (mode != TEXT and self._visual_available) else TEXT
        self._editor = None
        self._sizes = {True: _clean_size(dialog_size, DEFAULT_SIZE),
                       False: _clean_size(dialog_size_compact, COMPACT_SIZE)}
        self._size_saved_for: Optional[bool] = None
        self._icon_buttons: list = []         # (button, icon name): SVG from resources/icons if drawn

        root = self.body_layout()

        # ---- top bar: the mode toggle, matrix size, symbol list toggle -------
        top = QHBoxLayout()
        self._btn_visual = QPushButton("Visual")
        self._btn_text = QPushButton("LaTeX")
        group = QButtonGroup(self)
        group.setExclusive(True)
        for b in (self._btn_visual, self._btn_text):
            b.setCheckable(True)
            group.addButton(b)
            top.addWidget(b)
        mode_key = _shortcut_text(shortcut_mode)
        self._btn_visual.setToolTip("Edit the equation as it will look" + mode_key)
        self._btn_text.setToolTip("Type the LaTeX source" + mode_key)
        if not self._visual_available:
            self._btn_visual.setEnabled(False)
            self._btn_visual.setToolTip(_NO_ENGINE_NOTICE)
        self._btn_visual.clicked.connect(lambda: self.set_mode(VISUAL))
        self._btn_text.clicked.connect(lambda: self.set_mode(TEXT))
        top.addStretch(1)
        self._matrix_btn = QToolButton()
        self._matrix_btn.setText("Matrix \u25be")
        self._matrix_btn.setToolTip("Insert a matrix of a chosen size")
        self._matrix_btn.setStyleSheet("QToolButton::menu-indicator { image: none; } QToolButton { padding: 4px 10px; }")
        self._matrix_btn.setPopupMode(QToolButton.InstantPopup)
        self._matrix_btn.setMenu(self._build_matrix_menu())
        top.addWidget(self._matrix_btn)
        self._icon_buttons.append((self._matrix_btn, "matrix", "Matrix \u25be"))
        self._palette_btn = QPushButton("Symbols")
        self._palette_btn.setCheckable(True)
        self._palette_btn.setChecked(bool(palette_open))
        self._palette_btn.setToolTip("Show or hide the symbol list" + _shortcut_text(shortcut_symbols))
        self._palette_btn.toggled.connect(self._on_palette_toggled)
        top.addWidget(self._palette_btn)
        root.addLayout(top)

        # ---- body: editor pages | symbol list ----------------------------------
        self._split = QSplitter(Qt.Horizontal)
        self._split.setChildrenCollapsible(False)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_visual_page(initial_text, font_size))
        self._stack.addWidget(self._build_text_page(initial_text))
        ll.addWidget(self._stack, 1)
        left.setMinimumWidth(200)
        self._split.addWidget(left)

        self._palette = SymbolPalette(favorite_items, fav_collapsed=bool(fav_collapsed),
                                      all_collapsed=bool(all_collapsed), templates=templates)
        self._palette.setVisible(bool(palette_open))
        self._palette.insertRequested.connect(self._insert_entry)
        self._palette.favoritesChanged.connect(self._on_favorites_changed)
        self._palette.templatesChanged.connect(lambda items: self._emit_prefs(templates=items))
        self._palette.sectionCollapsed.connect(
            lambda which, c: self._emit_prefs(**{"fav_collapsed" if which == "fav" else "all_collapsed": c}))
        self._split.addWidget(self._palette)
        self._split.setStretchFactor(0, 3)
        self._split.setStretchFactor(1, 2)
        root.addWidget(self._split, 1)

        # ---- bottom bar: matrix / root tools | status | ? | OK Cancel -------------------
        # One fixed-height row. The tools for the matrix or root the caret is in live here
        # (not under the editor), so showing or hiding them never moves or rescales the
        # editor; the status (error) text takes the space in the middle. The long hint line
        # that used to sit here is the "?" button's menu now.
        self._bar = QWidget()
        bar = QHBoxLayout(self._bar)
        bar.setContentsMargins(0, 2, 0, 2)
        bar.setSpacing(6)
        bar.addWidget(self._build_context_tools())
        self._status = _ElidedLabel()
        bar.addWidget(self._status, 1)
        self._help_btn = QToolButton()
        self._help_btn.setText("?")
        self._help_btn.setToolTip("Show all keys")
        self._help_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._help_btn.setPopupMode(QToolButton.InstantPopup)
        self._help_btn.setStyleSheet("QToolButton::menu-indicator { image: none; } QToolButton { padding: 2px 8px; }")
        help_menu = QMenu(self._help_btn)
        self._help_label = QLabel()
        self._help_label.setContentsMargins(10, 8, 10, 8)
        help_action = QWidgetAction(help_menu)
        help_action.setDefaultWidget(self._help_label)
        help_menu.addAction(help_action)
        self._help_btn.setMenu(help_menu)
        bar.addWidget(self._help_btn)
        self._icon_buttons.append((self._help_btn, "help", "?"))
        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        bar.addWidget(self._buttons)
        root.addWidget(self._bar)
        # Fixed height = the tallest thing the bar can hold, so nothing below the editor
        # can change the editor's size.
        self._context.setVisible(True)
        self._bar.setFixedHeight(max(self._buttons.sizeHint().height(), self._context.sizeHint().height()) + 4)
        self._context.setVisible(False)

        # ---- keyboard shortcuts (this window only; the keys come from Settings) --------
        self._mode_shortcut = self._local_shortcut(shortcut_mode, self.toggle_mode)
        self._symbols_shortcut = self._local_shortcut(shortcut_symbols, self._palette_btn.toggle)

        self.setMinimumSize(MIN_WIDTH, 300)
        self._ui_ready = True
        self._apply_theme()
        self.set_mode(self._mode, carry=False, notify=False)
        self._apply_size(bool(palette_open))

    # ---- construction ---------------------------------------------------------
    def _build_visual_page(self, initial_latex: str, font_size: float) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        if self._visual_available:
            from equations.wysiwyg import WysiwygEquationEditor
            self._editor = WysiwygEquationEditor(
                latex=initial_text_to_latex(initial_latex),
                layout_provider=self._provider,
                font_point_size=max(22.0, float(font_size) * 1.5),
            )
            self._editor.setMinimumHeight(190)
            self._editor.latexChanged.connect(lambda _t: self._refresh_state())
            self._editor.caretMoved.connect(self._refresh_state)
            self._editor.renderFailed.connect(lambda _m: self._refresh_state())
            self._editor.editingFinished.connect(self._on_editing_finished)
            self._editor.cancelled.connect(self.reject)
            lay.addWidget(self._editor, 1)
        else:
            lay.addWidget(QLabel(_NO_ENGINE_NOTICE), 1)
        return page

    def _build_context_tools(self) -> QWidget:
        """The matrix and root-index tools, for the bottom bar. Hidden until the caret is in
        a matrix / a root (``_update_context``)."""
        self._context = QWidget()
        cl = QHBoxLayout(self._context)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(4)
        self._matrix_bar = QWidget()
        mb = QHBoxLayout(self._matrix_bar)
        mb.setContentsMargins(0, 0, 0, 0)
        mb.setSpacing(4)
        for text, op, tip, icon in (
                ("+ Row", "add_row_below", "Add a row below (Enter in the last row does too)", "row-add"),
                ("+ Col", "add_col_right", "Add a column to the right", "col-add"),
                ("\u2212 Row", "del_row", "Delete this row", "row-remove"),
                ("\u2212 Col", "del_col", "Delete this column", "col-remove")):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # the editor keeps the keyboard
            b.clicked.connect(lambda _=False, op=op: self._matrix_op(op))
            mb.addWidget(b)
            self._icon_buttons.append((b, icon, text))
        self._env_combo = QComboBox()
        self._env_combo.setToolTip("Brackets of this matrix")
        self._env_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for env, label in matrix.MATRIX_KINDS:
            self._env_combo.addItem(label, env)
        self._env_combo.activated.connect(lambda i: self._matrix_op("set_env", env=self._env_combo.itemData(i)))
        mb.addWidget(self._env_combo)
        cl.addWidget(self._matrix_bar)
        self._root_btn = QToolButton()
        self._root_btn.setText("+ Index")
        self._root_btn.setToolTip("Add a root index (the 3 in a cube root)")
        self._root_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._root_btn.clicked.connect(self._toggle_root_index)
        cl.addWidget(self._root_btn)
        self._context.setVisible(False)
        return self._context

    def _local_shortcut(self, key: str, callback) -> QShortcut:
        """A shortcut for this window and the widgets in it; an empty key disables it."""
        shortcut = QShortcut(QKeySequence(key or ""), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(callback)
        return shortcut

    def set_shortcuts(self, mode: str, symbols: str) -> None:
        """Change the keys (Settings changed while this window is open)."""
        self._mode_shortcut.setKey(QKeySequence(mode or ""))
        self._symbols_shortcut.setKey(QKeySequence(symbols or ""))
        self._btn_visual.setToolTip("Edit the equation as it will look" + _shortcut_text(mode))
        self._btn_text.setToolTip("Type the LaTeX source" + _shortcut_text(mode))
        self._palette_btn.setToolTip("Show or hide the symbol list" + _shortcut_text(symbols))

    def toggle_mode(self) -> None:
        """Visual <-> LaTeX (the equation carries over). Does nothing when there is no layout
        engine, so the visual editor is not available."""
        if self._mode == VISUAL:
            self.set_mode(TEXT)
        elif self._visual_available:
            self.set_mode(VISUAL)

    def _apply_icons(self) -> None:
        color = self._theme.get("text_color", "#f0f0f0")
        for button, name, fallback in self._icon_buttons:
            if button.property("qnIconName"):
                icons.retint(button, color)
            else:
                icons.set_icon(button, name, color, fallback=fallback)

    def _build_text_page(self, initial_text: str) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel(r"Formula (e.g. a/b, sqrt(x), x^2, or full LaTeX like \theta):"))
        self._field = LatexLineEdit(initial_text)
        lay.addWidget(self._field)
        self._preview = QLabel("Preview will appear here")
        self._preview.setAlignment(Qt.AlignCenter)
        self._preview.setMinimumHeight(110)
        # a big equation scrolls (both ways) instead of running off the window
        self._preview_scroll = QScrollArea()
        self._preview_scroll.setWidgetResizable(True)
        self._preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._preview_scroll.setWidget(self._preview)
        lay.addWidget(self._preview_scroll, 1)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(200)
        self._debounce.timeout.connect(self._update_preview)
        self._field.textChanged.connect(lambda _t: self._debounce.start())
        self._field.returnPressed.connect(self.accept)
        return page

    def _build_matrix_menu(self) -> QMenu:
        menu = QMenu(self)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        self._new_env = QComboBox()
        for env, label in matrix.MATRIX_KINDS:
            self._new_env.addItem(label, env)
        hl.addWidget(self._new_env)
        hl.addWidget(_GridPicker(self._insert_matrix, accent=self._theme.get('accent_color', '#4c9ffe')))
        action = QWidgetAction(menu)
        action.setDefaultWidget(holder)
        menu.addAction(action)
        return menu

    # ---- theme ----------------------------------------------------------------
    def _apply_theme(self) -> None:
        t = self._theme
        self._palette.set_colors(t["text_color"], t["background_color"], t["accent_color"], t["hover_bg"])
        if self._editor is not None:
            fg = QColor(self._foreground)
            if fg.isValid():
                self._editor.set_text_color(fg)
                self._editor.set_caret_color(fg)
            # same fill and outline as the app's other text fields
            field = QColor(t["secondary_background"])
            if field.isValid():
                field.setAlpha(EDITOR_ALPHA)     # a little see-through, whatever the window opacity
            self._editor.set_frame_colors(field if field.isValid() else t["secondary_background"],
                                          t["border_color"], t["accent_color"])
            self._editor.set_favorites(self._palette.favorite_items())
        self._palette.setStyleSheet(
            f"QLabel {{ color: {t['text_color']}; }}"
        )
        self._status.setStyleSheet("color: #e5534b;")
        self._apply_icons()

    def set_theme(self, theme: Dict[str, str]) -> None:
        """Use these colours for the window's own widgets (the symbol list, the fields)."""
        self._theme = {**DEFAULT_THEME, **(theme or {})}
        self._apply_theme()

    def on_appearance_changed(self, appearance) -> None:
        """The app's look changed (Settings): follow it. The window frame, stylesheet and
        backdrop are handled by ``ThemedWindowMixin``; this is the part drawn by hand."""
        if getattr(self, "_ui_ready", False):
            self.set_theme(appearance.theme)

    # ---- size -----------------------------------------------------------------
    def _apply_size(self, with_palette: bool) -> None:
        w, h = self._sizes[with_palette]
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w, h = min(w, avail.width()), min(h, avail.height())
        self.resize(max(w, self.minimumWidth()), max(h, self.minimumHeight()))
        self._size_saved_for = with_palette

    def _remember_size(self) -> None:
        with_palette = self._palette_btn.isChecked() if self._size_saved_for is None else self._size_saved_for
        self._sizes[with_palette] = (self.width(), self.height())

    # ---- modes -----------------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_visual(self) -> bool:
        return self._mode == VISUAL

    @property
    def editor(self):
        """The visual :class:`WysiwygEquationEditor` (None without the layout engine)."""
        return self._editor

    @property
    def text_field(self) -> LatexLineEdit:
        return self._field

    @property
    def palette(self) -> SymbolPalette:
        return self._palette

    @property
    def editor_kind(self) -> str:
        """The marker stored with the equation: ``advanced`` (visual) / ``basic`` (LaTeX field)."""
        return "advanced" if self._mode == VISUAL else "basic"

    def set_mode(self, mode: str, carry: bool = True, notify: bool = True) -> None:
        if mode == VISUAL and not self._visual_available:
            mode = TEXT
        if carry and mode != self._mode:
            if mode == TEXT and self._editor is not None:
                self._field.setText(self._editor.latex())
            elif mode == VISUAL and self._editor is not None:
                self._editor.set_latex(basic_syntax_to_latex(self._field.text()))
        self._mode = mode
        self._btn_visual.setChecked(mode == VISUAL)
        self._btn_text.setChecked(mode == TEXT)
        self._stack.setCurrentIndex(0 if mode == VISUAL else 1)
        self._help_label.setText(_VISUAL_HELP if mode == VISUAL else _TEXT_HELP)
        if notify:
            self._emit_prefs(last_mode=mode)       # remembered even if the window is cancelled
        if mode == TEXT:
            self._update_preview()
            self._field.setFocus()
        elif self._editor is not None:
            self._editor.setFocus()
        self._refresh_state()

    # ---- state -------------------------------------------------------------------
    def _text_latex(self) -> str:
        return basic_syntax_to_latex(self._field.text())

    def _is_valid(self) -> bool:
        if self._mode == VISUAL:
            return self._editor is not None and self._editor.model.is_valid
        return bool(self._latex)

    def _refresh_state(self) -> None:
        self._buttons.button(QDialogButtonBox.Ok).setEnabled(self._is_valid())
        if self._mode == VISUAL and self._editor is not None:
            m = self._editor.model
            if m.text.strip() and (m.stale or m.error is not None):
                self._show_status("This LaTeX is not valid yet; the last valid version is shown.")
            else:
                self._show_status("")
            self._update_context()
        elif self._mode == TEXT and self._field.text().strip() and not self._latex:
            self._show_status("Could not render this equation")
        else:
            self._show_status("")

    def _show_status(self, text: str) -> None:
        """The error text (empty = nothing shown) in the middle of the bottom bar."""
        self._status.setText(text)

    def _update_context(self) -> None:
        if self._editor is None:
            return
        m = self._editor.model
        mx = m.matrix_context()
        root = m.root_context()
        self._matrix_bar.setVisible(mx is not None)
        self._root_btn.setVisible(root is not None)
        if mx is not None:
            i = self._env_combo.findData(mx.env)
            self._env_combo.blockSignals(True)
            self._env_combo.setCurrentIndex(max(0, i))
            self._env_combo.blockSignals(False)
        if root is not None:
            has_index = bool(root[1])
            self._root_btn.setToolTip("Remove the root index" if has_index else "Add a root index (the 3 in a cube root)")
            self._root_btn.setText("\u2212 Index" if has_index else "+ Index")
        self._context.setVisible(mx is not None or root is not None)

    def _update_preview(self) -> None:
        text = self._field.text().strip()
        if not text:
            self._latex = ""
            self._preview.setPixmap(QPixmap())
            self._preview.setText("Preview will appear here")
            self._refresh_state()
            return
        latex = self._text_latex()
        if not renderer.is_available():
            # nothing can be rendered here, so nothing can be checked either: accept the text
            self._latex = latex
            self._preview.setPixmap(QPixmap())
            self._preview.setText("(preview unavailable)")
            self._refresh_state()
            return
        try:
            image = render_equation_image(
                latex, foreground=self._foreground, font_size=self._font_size,
                dpi=round(96 * max(1.0, self.devicePixelRatioF())),
                quiet=True)  # half-typed LaTeX fails on most keystrokes; don't flood the log
        except EquationRenderError:
            image = None
        if image is None:
            self._latex = ""
            self._preview.setPixmap(QPixmap())
            self._preview.setText("Could not render this equation")
        else:
            self._latex = latex
            self._preview.setText("")
            self._preview.setPixmap(QPixmap.fromImage(image))
        self._refresh_state()

    def _on_editing_finished(self) -> None:
        """Ctrl+Enter in the editor commits; losing focus (clicking Cancel...) must not."""
        if self._editor is not None and self._editor.hasFocus() and self._is_valid():
            self.accept()

    # ---- inserting from the list / menu / context bar -------------------------------
    def _insert_entry(self, entry: "catalog.Entry") -> None:
        if self._mode == VISUAL and self._editor is not None:
            self._editor.insert_entry(entry)
        else:
            self._insert_into_field(entry.latex, entry.caret)

    def _insert_matrix(self, rows: int, cols: int) -> None:
        env = self._new_env.currentData() or "pmatrix"
        self._matrix_btn.menu().hide()
        if self._mode == VISUAL and self._editor is not None:
            self._editor.insert_matrix(env, rows, cols)
        else:
            src, at = matrix.template(env, rows, cols)
            self._insert_into_field(src, at)

    def _insert_into_field(self, latex: str, caret: Optional[int]) -> None:
        pos = self._field.cursorPosition()
        self._field.insert(latex)
        self._field.setCursorPosition(pos + (len(latex) if caret is None else caret))
        self._field.setFocus()

    def _matrix_op(self, op: str, env: Optional[str] = None) -> None:
        if self._editor is not None:
            self._editor.model.matrix_op(op, env=env)
            self._editor.setFocus()

    def _toggle_root_index(self) -> None:
        if self._editor is not None:
            self._editor.model.toggle_root_index()
            self._editor.setFocus()

    # ---- preferences --------------------------------------------------------------
    def _on_favorites_changed(self, items: list) -> None:
        if self._editor is not None:
            self._editor.set_favorites(items)
        self._emit_prefs(favorites=items)

    def _on_palette_toggled(self, on: bool) -> None:
        # The window keeps a size for each state, so hiding the list really shrinks it.
        self._remember_size()
        self._palette.setVisible(on)
        self._apply_size(on)
        self._emit_prefs(palette_open=on)

    def _emit_prefs(self, **prefs) -> None:
        if self._prefs_changed is not None:
            try:
                self._prefs_changed(prefs)
            except Exception:  # noqa: BLE001 - saving a preference must never break editing
                logger.exception("could not save equation editor preferences")

    # ---- public API ----------------------------------------------------------------
    def equation_text(self) -> str:
        """The LaTeX to insert, or '' when empty / not valid."""
        self._flush_preview()
        if not self._is_valid():
            return ""
        if self._mode == VISUAL and self._editor is not None:
            return self._editor.latex().strip()
        return self._latex

    def set_initial_latex(self, latex: str) -> None:
        if self._editor is not None:
            self._editor.set_latex(latex or "")
        self._field.setText(latex or "")
        self._update_preview()
        self._refresh_state()

    def _flush_preview(self) -> None:
        if self._debounce.isActive():
            self._debounce.stop()
            self._update_preview()

    def done(self, result: int) -> None:
        # Runs for OK, Cancel, Esc and the close button: remember the size.
        self._remember_size()
        w, h = self._sizes[True]
        cw, ch = self._sizes[False]
        self._emit_prefs(dialog_size=[w, h], dialog_size_compact=[cw, ch])
        # The previews typed while the dialog was open are useless once it
        # closes; don't keep one image per distinct string for the session.
        clear_preview_cache()
        super().done(result)

    def accept(self) -> None:
        self._flush_preview()
        if not self._is_valid():
            return
        self._emit_prefs(last_mode=self._mode)
        super().accept()


def _shortcut_text(key: str) -> str:
    """`` (Ctrl+Shift+L)`` for a tooltip, or nothing when the shortcut is disabled."""
    return f" ({QKeySequence(key).toString()})" if key else ""


def _clean_size(value, default) -> tuple:
    try:
        w, h = int(value[0]), int(value[1])
        if w >= 200 and h >= 150:
            return (w, h)
    except (TypeError, ValueError, IndexError):
        pass
    return tuple(default)


def initial_text_to_latex(text: str) -> str:
    """A stored equation is LaTeX already; empty stays empty."""
    return text or ""
