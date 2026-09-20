"""Small dialog for entering and previewing a math equation before
inserting it into a note -- the basic equation editor (implementation
plan section 5).

The text field holds the convenient simplified syntax (``a/b``,
``sqrt(x)``, ...); it is converted to real LaTeX for both the live
preview and the final result, so what gets stored is always LaTeX --
never the raw basic-syntax text -- which is what ``RaTeX`` (and the
advanced editor, if the equation is later reopened there) expects.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from equations.basic_editor import convert as basic_syntax_to_latex
from equations.renderer import EquationRenderError
from equations.resources import render_equation_image


class EquationDialog(QDialog):
    def __init__(
        self,
        parent=None,
        initial_text: str = "",
        foreground: str = "#ffffff",
        font_size: float = 13,
    ):
        super().__init__(parent)
        self.setWindowTitle("Insert Equation")
        self.setModal(True)
        self._foreground = foreground
        self._font_size = font_size
        self._latex = ""

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(r"Enter a formula (e.g. a/b, sqrt(x), x^2, or full LaTeX like \theta):")
        )

        self._input = QLineEdit(initial_text)
        layout.addWidget(self._input)

        self._preview = QLabel("Preview will appear here")
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setMinimumHeight(60)
        self._preview.setScaledContents(False)
        layout.addWidget(self._preview)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(250)
        self._debounce.timeout.connect(self._update_preview)
        self._input.textChanged.connect(lambda: self._debounce.start())

        self._update_preview()

    def _update_preview(self) -> None:
        basic_text = self._input.text().strip()
        if not basic_text:
            self._latex = ""
            self._preview.setText("Preview will appear here")
            self._preview.setPixmap(QPixmap())
            return

        self._latex = basic_syntax_to_latex(basic_text)
        try:
            image = render_equation_image(
                self._latex, foreground=self._foreground, font_size=self._font_size
            )
        except EquationRenderError:
            image = None

        if image is None:
            self._preview.setPixmap(QPixmap())
            self._preview.setText("Could not render this equation")
        else:
            self._preview.setText("")
            # The image's devicePixelRatio is already set for crisp
            # rendering; scale the pixmap back down to logical pixels so
            # it displays at the correct size rather than physical size.
            pixmap = QPixmap.fromImage(image)
            logical_w = int(image.width() / image.devicePixelRatio())
            logical_h = int(image.height() / image.devicePixelRatio())
            self._preview.setPixmap(
                pixmap.scaled(
                    logical_w,
                    logical_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def equation_text(self) -> str:
        """The converted LaTeX (not the raw basic-syntax input) --
        this is what should be stored and rendered."""
        basic_text = self._input.text().strip()
        if not basic_text:
            return ""
        return basic_syntax_to_latex(basic_text)
