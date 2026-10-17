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
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel,
    QMenu, QPushButton, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget,
    QWidgetAction,
)

from equations import renderer
from equations.basic_editor import convert as basic_syntax_to_latex
from equations.renderer import EquationRenderError
from equations.resources import clear_preview_cache, render_equation_image
from equations.wysiwyg import catalog, favorites, matrix
from ui.equation_palette import SymbolPalette
from ui.latex_line_edit import LatexLineEdit

logger = logging.getLogger(__name__)

VISUAL, TEXT = "visual", "text"

_VISUAL_HINT = (
    "Enter: new line   Ctrl+Enter: insert   \\ : symbol list   / : fraction   ^ _ : scripts   "
    "sqrt  cbrt : roots   Tab : next matrix cell"
)
_TEXT_HINT = r"Type LaTeX (\theta, x^2) or simple forms (a/b, sqrt(x)).   Ctrl+Enter: insert"
_NO_ENGINE_NOTICE = (
    "The visual editor needs the updated RaTeX bridge (quick_notes_ratex_bridge.dll with "
    "layout support); until it is rebuilt you can type the LaTeX directly."
)

DEFAULT_THEME: Dict[str, str] = {
    "background_color": "#1e1e1e", "text_color": "#f0f0f0", "secondary_background": "#2d2d2d",
    "border_color": "#3e3e3e", "accent_color": "#4c9ffe", "hover_bg": "rgba(255, 255, 255, 30)",
}


class _GridPicker(QWidget):
    """Hover a size, click to pick it: the 'insert matrix' grid."""

    def __init__(self, on_pick: Callable[[int, int], None], rows: int = 6, cols: int = 6, parent=None):
        super().__init__(parent)
        self._on_pick = on_pick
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
                b.setStyleSheet("background: #4c9ffe;" if i <= r and j <= c else "")


class EquationDialog(QDialog):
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
    ):
        super().__init__(parent)
        self.setWindowTitle("Insert Equation")
        self.setModal(True)
        self._foreground = foreground
        self._font_size = font_size
        self._theme = {**DEFAULT_THEME, **(theme or {})}
        self._prefs_changed = prefs_changed
        self._provider = layout_provider
        self._latex = ""
        self._visual_available = layout_provider is not None or renderer.layout_available()
        self._mode = VISUAL if (mode != TEXT and self._visual_available) else TEXT
        self._editor = None

        root = QVBoxLayout(self)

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
        self._btn_visual.setToolTip("Edit the equation as it will look")
        self._btn_text.setToolTip("Type the LaTeX source")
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
        self._palette_btn = QPushButton("Symbols")
        self._palette_btn.setCheckable(True)
        self._palette_btn.setChecked(bool(palette_open))
        self._palette_btn.setToolTip("Show or hide the symbol list")
        self._palette_btn.toggled.connect(self._on_palette_toggled)
        top.addWidget(self._palette_btn)
        root.addLayout(top)

        # ---- body: editor pages | symbol list ----------------------------------
        self._split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_visual_page(initial_text, font_size))
        self._stack.addWidget(self._build_text_page(initial_text))
        ll.addWidget(self._stack, 1)
        self._hint = QLabel("")
        self._hint.setWordWrap(True)
        ll.addWidget(self._hint)
        self._split.addWidget(left)

        self._palette = SymbolPalette(favorite_items)
        self._palette.setVisible(bool(palette_open))
        self._palette.insertRequested.connect(self._insert_entry)
        self._palette.favoritesChanged.connect(self._on_favorites_changed)
        self._split.addWidget(self._palette)
        self._split.setStretchFactor(0, 3)
        self._split.setStretchFactor(1, 2)
        root.addWidget(self._split, 1)

        self._status = QLabel("")
        self._status.setStyleSheet("color: #d9534f;")
        self._status.setWordWrap(True)
        root.addWidget(self._status)

        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        root.addWidget(self._buttons)

        self._apply_theme()
        self.resize(900, 560)
        self.set_mode(self._mode, carry=False)

    # ---- construction ---------------------------------------------------------
    def _build_visual_page(self, initial_latex: str, font_size: float) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self._context = QWidget()
        cl = QHBoxLayout(self._context)
        cl.setContentsMargins(0, 0, 0, 0)
        self._matrix_bar = QWidget()
        mb = QHBoxLayout(self._matrix_bar)
        mb.setContentsMargins(0, 0, 0, 0)
        mb.addWidget(QLabel("Matrix:"))
        for text, op, tip in (("+ Row", "add_row_below", "Add a row below (Enter in the last row does too)"),
                              ("+ Col", "add_col_right", "Add a column to the right"),
                              ("- Row", "del_row", "Delete this row"),
                              ("- Col", "del_col", "Delete this column")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, op=op: self._matrix_op(op))
            mb.addWidget(b)
        self._env_combo = QComboBox()
        for env, label in matrix.MATRIX_KINDS:
            self._env_combo.addItem(label, env)
        self._env_combo.activated.connect(lambda i: self._matrix_op("set_env", env=self._env_combo.itemData(i)))
        mb.addWidget(self._env_combo)
        cl.addWidget(self._matrix_bar)
        self._root_btn = QPushButton("Add root index")
        self._root_btn.clicked.connect(self._toggle_root_index)
        cl.addWidget(self._root_btn)
        cl.addStretch(1)
        self._context.setVisible(False)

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
        lay.addWidget(self._context)
        return page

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
        lay.addWidget(self._preview, 1)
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
        hl.addWidget(_GridPicker(self._insert_matrix))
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
            self._editor.set_frame_colors(t["secondary_background"], t["border_color"], t["accent_color"])
            self._editor.set_favorites(self._palette.favorite_items())
        self._palette.setStyleSheet(
            f"QLabel {{ color: {t['text_color']}; }}"
        )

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

    def set_mode(self, mode: str, carry: bool = True) -> None:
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
        self._hint.setText(_VISUAL_HINT if mode == VISUAL else _TEXT_HINT)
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
                self._status.setText("This LaTeX is not valid yet; the last valid version is shown.")
            elif m.pending:
                self._status.setText("")
            else:
                self._status.setText("")
            self._update_context()
        elif self._mode == TEXT and self._field.text().strip() and not self._latex:
            self._status.setText("Could not render this equation")
        else:
            self._status.setText("")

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
            self._root_btn.setText("Remove root index" if root[1] else "Add root index")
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
        self._palette.setVisible(on)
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


def initial_text_to_latex(text: str) -> str:
    """A stored equation is LaTeX already; empty stays empty."""
    return text or ""
