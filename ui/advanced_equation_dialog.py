"""Advanced equation editor: a structural, WYSIWYG editor for LaTeX.

The equation is shown exactly as it will appear in the note (RaTeX's vector
output) and edited in place: click to put the caret anywhere in the maths,
type, and structures such as fractions, roots and scripts are created and
navigated with the keyboard. It is :class:`equations.wysiwyg.WysiwygEquationEditor`
-- no web view, no JavaScript -- sitting on top of RaTeX's layout tree.

Like the basic editor this dialog only ever hands back a LaTeX string; RaTeX
(via ``equations.renderer``) remains the only thing that turns LaTeX into
pixels.

Typing cheat sheet (shown in the dialog): ``/`` fraction, ``^`` / ``_``
scripts, ``sqrt`` root, ``\\alpha`` + Tab completes symbols, two spaces ->
``\\;``, arrows / Home / End / Up / Down to move, Backspace / Delete on empty
structures remove them, Ctrl+Z / Ctrl+Y undo / redo.

If the loaded RaTeX bridge predates the layout export (an old
``quick_notes_ratex_bridge.dll``) the visual editor cannot work; the dialog
then shows a notice and a plain LaTeX field instead of failing, so equations
can still be entered and edited.
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from equations import renderer
from ui.latex_line_edit import LatexLineEdit

logger = logging.getLogger(__name__)

_HINT = (
    "Click to place the caret, then type.  /  fraction   ^  _  scripts   "
    "sqrt  root   \\alp + Tab  symbols   arrows / Home / End to move."
)
_NO_ENGINE_NOTICE = (
    "The visual editor needs the updated RaTeX bridge (quick_notes_ratex_bridge.dll "
    "with layout support). Rebuild it with native\\ratex_bridge\\build_windows.ps1. "
    "Until then you can type the LaTeX directly:"
)


class AdvancedEquationDialog(QDialog):
    """Dialog hosting the structural equation editor.

    ``equation_text()`` is the LaTeX to insert; it is empty while the
    equation is empty or not valid LaTeX, and OK stays disabled meanwhile.
    """

    def __init__(
        self,
        parent=None,
        initial_latex: str = "",
        foreground: str = "#ffffff",
        font_size: float = 16.0,
        layout_provider: Optional[Callable[[str], object]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Insert Equation (Advanced)")
        self.setModal(True)
        self.resize(680, 420)

        self._editor = None
        self._fallback = None
        self._source = None
        self._notice = None

        layout = QVBoxLayout(self)
        visual = layout_provider is not None or renderer.layout_available()
        if visual:
            self._build_visual(layout, initial_latex, foreground, font_size, layout_provider)
        else:
            self._build_fallback(layout, initial_latex)

        self._status = QLabel("")
        self._status.setStyleSheet("color: #d9534f;")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        layout.addWidget(self._buttons)

        self._refresh_state()
        if self._editor is not None:
            self._editor.setFocus()
        elif self._fallback is not None:
            self._fallback.setFocus()

    # -- construction ---------------------------------------------------------

    def _build_visual(self, layout, initial_latex, foreground, font_size, provider) -> None:
        from equations.wysiwyg import WysiwygEquationEditor

        hint = QLabel(_HINT)
        hint.setWordWrap(True)
        layout.addWidget(hint)

        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(4, 4, 4, 4)
        points = max(22.0, float(font_size) * 1.5)
        self._editor = WysiwygEquationEditor(
            latex=initial_latex or "",
            layout_provider=provider,
            font_point_size=points,
        )
        color = QColor(foreground)
        if color.isValid():
            self._editor.set_text_color(color)
            self._editor.set_caret_color(color)
        self._editor.setMinimumHeight(170)
        inner.addWidget(self._editor)
        layout.addWidget(frame, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("LaTeX:"))
        self._source = QLineEdit(self._editor.latex())
        self._source.setToolTip("The equation's LaTeX source. Edit it here or in the visual editor.")
        row.addWidget(self._source, 1)
        layout.addLayout(row)

        self._editor.latexChanged.connect(self._on_editor_changed)
        self._editor.caretMoved.connect(self._refresh_state)
        self._editor.renderFailed.connect(lambda _msg: self._refresh_state())
        self._editor.editingFinished.connect(self._on_editing_finished)
        self._editor.cancelled.connect(self.reject)
        self._source.textEdited.connect(self._on_source_edited)

    def _build_fallback(self, layout, initial_latex) -> None:
        logger.info("RaTeX bridge has no layout export; using the plain LaTeX field")
        self._notice = QLabel(_NO_ENGINE_NOTICE)
        self._notice.setWordWrap(True)
        layout.addWidget(self._notice)
        self._fallback = LatexLineEdit(initial_latex or "")
        self._fallback.textChanged.connect(lambda _t: self._refresh_state())
        layout.addWidget(self._fallback)
        layout.addStretch(1)

    # -- state ------------------------------------------------------------------

    @property
    def is_visual(self) -> bool:
        """True when the structural editor is in use (not the plain fallback)."""
        return self._editor is not None

    @property
    def editor(self):
        """The :class:`WysiwygEquationEditor`, or None in fallback mode."""
        return self._editor

    def _is_valid(self) -> bool:
        if self._editor is not None:
            model = self._editor.model
            return bool(model.text.strip()) and not model.stale and model.error is None
        return bool(self._fallback.text().strip()) if self._fallback is not None else False

    def _refresh_state(self) -> None:
        ok = self._buttons.button(QDialogButtonBox.StandardButton.Ok)
        valid = self._is_valid()
        ok.setEnabled(valid)
        if self._editor is not None:
            model = self._editor.model
            if model.text.strip() and (model.stale or model.error is not None):
                self._status.setText("This LaTeX is not valid yet; the last valid version is shown.")
            else:
                self._status.setText("")

    def _on_editor_changed(self, latex: str) -> None:
        if self._source is not None and self._source.text() != latex:
            self._source.setText(latex)
        self._refresh_state()

    def _on_source_edited(self, text: str) -> None:
        if self._editor is not None and text != self._editor.latex():
            self._editor.set_latex(text)
        self._refresh_state()

    def _on_editing_finished(self) -> None:
        """Enter in the editor commits; losing focus (clicking Cancel, ...) must not."""
        if self._editor is not None and self._editor.hasFocus() and self._is_valid():
            self.accept()

    # -- public API -----------------------------------------------------------

    def equation_text(self) -> str:
        """The LaTeX to insert, or '' when empty / not valid LaTeX."""
        if not self._is_valid():
            return ""
        if self._editor is not None:
            return self._editor.latex().strip()
        return self._fallback.text().strip()

    def set_initial_latex(self, latex: str) -> None:
        """Replace the equation being edited (the dialog can be reused)."""
        if self._editor is not None:
            self._editor.set_latex(latex or "")
            if self._source is not None:
                self._source.setText(self._editor.latex())
        elif self._fallback is not None:
            self._fallback.setText(latex or "")
        self._refresh_state()

    def accept(self) -> None:
        if not self._is_valid():
            return
        super().accept()
