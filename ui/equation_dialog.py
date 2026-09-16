"""Small dialog for entering and previewing a math equation before
inserting it into a note."""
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

from ui.equations import render_equation_image


class EquationDialog(QDialog):
    def __init__(
        self,
        parent=None,
        initial_text: str = "",
        foreground: str = "#ffffff",
        font_size: float = 13,
        fontset: str = "dejavusans",
    ):
        super().__init__(parent)
        self.setWindowTitle("Insert Equation")
        self.setModal(True)
        self._foreground = foreground
        self._font_size = font_size
        self._fontset = fontset

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(r"Enter a formula (e.g. \frac{x^2+y^2}{z}):"))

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
        text = self._input.text().strip()
        if not text:
            self._preview.setText("Preview will appear here")
            self._preview.setPixmap(QPixmap())
            return

        image = render_equation_image(
            text,
            foreground=self._foreground,
            font_size=self._font_size,
            fontset=self._fontset,
        )
        if image is None:
            self._preview.setPixmap(QPixmap())
            self._preview.setText("Could not render this equation")
        else:
            self._preview.setText("")
            # Scale pixmap to logical pixels (devicePixelRatio already set on image)
            pixmap = QPixmap.fromImage(image)
            # Display at half physical size so it looks correct at high DPI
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
        return self._input.text().strip()

