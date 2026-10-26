"""Small controls the equation window and the in-place side panel share.

* :class:`MatrixPickerButton` -- "Matrix v": a menu with the kind of matrix and a size grid.
* :class:`ContextTools` -- the tools that only make sense for where the caret is: row and
  column buttons while it is inside a matrix, "Add / Remove root index" while it is in a root.

They only emit signals and read the editor model's ``matrix_context()`` / ``root_context()``;
what to do with a click (insert a matrix, call ``model.matrix_op``) is the host's business, so
one copy of the controls serves both the window (``ui/equation_dialog.py``) and the panel
(``ui/equation_panel.py``).
"""
from __future__ import annotations

from typing import List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget,
    QWidgetAction,
)

from equations.wysiwyg import matrix

#: Shown (status line, tooltip) while the LaTeX being typed does not parse yet.
INVALID_LATEX_HINT = "This LaTeX is not valid yet; the last valid version is shown."


class GridPicker(QWidget):
    """Hover a size, click to pick it: the 'insert matrix' grid."""

    def __init__(self, on_pick, rows: int = 6, cols: int = 6, parent=None, accent: str = "#4c9ffe"):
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
                b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                b.enterEvent = lambda _e, r=r, c=c: self._hover(r, c)       # type: ignore[assignment]
                b.clicked.connect(lambda _=False, r=r, c=c: self._on_pick(r + 1, c + 1))
                grid.addWidget(b, r, c)
                row.append(b)
            self._buttons.append(row)
        lay = QVBoxLayout(self)
        lay.addLayout(grid)
        lay.addWidget(self._label)

    def set_accent(self, accent: str) -> None:
        self._accent = accent

    def _hover(self, r: int, c: int) -> None:
        self._label.setText(f"{r + 1} x {c + 1}")
        for i, row in enumerate(self._buttons):
            for j, b in enumerate(row):
                b.setStyleSheet(f"background: {self._accent};" if i <= r and j <= c else "")


class MatrixPickerButton(QToolButton):
    """"Matrix v": pick the kind (parentheses, brackets, cases...) and a size in one menu."""

    picked = Signal(str, int, int)          # environment, rows, columns

    def __init__(self, accent: str = "#4c9ffe", parent=None):
        super().__init__(parent)
        self.setText("Matrix ▾")
        self.setToolTip("Insert a matrix of a chosen size")
        self.setStyleSheet("QToolButton::menu-indicator { image: none; } QToolButton { padding: 4px 10px; }")
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        menu = QMenu(self)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        self._env = QComboBox()
        for env, label in matrix.MATRIX_KINDS:
            self._env.addItem(label, env)
        hl.addWidget(self._env)
        self._grid = GridPicker(self._on_pick, accent=accent)
        hl.addWidget(self._grid)
        action = QWidgetAction(menu)
        action.setDefaultWidget(holder)
        menu.addAction(action)
        self.setMenu(menu)

    def env(self) -> str:
        """The matrix kind chosen in the menu (a LaTeX environment name)."""
        return self._env.currentData() or "pmatrix"

    def set_accent(self, accent: str) -> None:
        self._grid.set_accent(accent)

    def _on_pick(self, rows: int, cols: int) -> None:
        self.menu().hide()
        self.picked.emit(self.env(), rows, cols)


class ContextTools(QWidget):
    """Matrix row / column buttons and the root-index button; each shows only where it applies.

    Compact on purpose (short labels, no frame text): it sits in one fixed-height row, in the
    equation window's bottom bar and in the side panel.  :meth:`icon_buttons` lists the buttons
    that have an icon in ``resources/icons`` so the host can tint them with its theme.
    """

    matrixOp = Signal(str, object)          # operation (``EditorModel.matrix_op``), environment or None
    rootIndexToggled = Signal()

    ROOT_ADD_TIP = "Add a root index (the 3 in a cube root)"
    ROOT_REMOVE_TIP = "Remove the root index"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._icon_buttons: list = []          # (button, icon name, text shown when there is no icon)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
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
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)          # the equation keeps the keyboard
            b.clicked.connect(lambda _=False, op=op: self.matrixOp.emit(op, None))
            mb.addWidget(b)
            self._icon_buttons.append((b, icon, text))
        self._env_combo = QComboBox()
        self._env_combo.setToolTip("Brackets of this matrix")
        self._env_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for env, label in matrix.MATRIX_KINDS:
            self._env_combo.addItem(label, env)
        self._env_combo.activated.connect(lambda i: self.matrixOp.emit("set_env", self._env_combo.itemData(i)))
        mb.addWidget(self._env_combo)
        lay.addWidget(self._matrix_bar)
        self._root_btn = QToolButton()
        self._root_btn.setText("+ Index")
        self._root_btn.setToolTip(self.ROOT_ADD_TIP)
        self._root_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._root_btn.clicked.connect(self.rootIndexToggled)
        lay.addWidget(self._root_btn)
        self.setVisible(False)

    def icon_buttons(self) -> list:
        """``(button, icon name, fallback text)`` for every button that can show an icon."""
        return list(self._icon_buttons)

    def update_context(self, matrix_context, root_context) -> bool:
        """Show what applies at the caret (either argument may be None).  True: something shows."""
        self._matrix_bar.setVisible(matrix_context is not None)
        self._root_btn.setVisible(root_context is not None)
        if matrix_context is not None:
            i = self._env_combo.findData(matrix_context.env)
            self._env_combo.blockSignals(True)
            self._env_combo.setCurrentIndex(max(0, i))
            self._env_combo.blockSignals(False)
        if root_context is not None:
            has_index = bool(root_context[1])
            self._root_btn.setToolTip(self.ROOT_REMOVE_TIP if has_index else self.ROOT_ADD_TIP)
            self._root_btn.setText("\u2212 Index" if has_index else "+ Index")
        shown = matrix_context is not None or root_context is not None
        self.setVisible(shown)
        return shown
