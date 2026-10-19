"""Themed color dialog: unified window base for color picking.

Subclasses ThemedWindowMixin and QColorDialog:
- Frameless with draggable _TitleStrip and close button
- Translucent/Acrylic rounded backdrop matching Appearance
- Bottom-right size grip
- Drop-in replacement via `ThemedColorDialog.getColor(...)`
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHBoxLayout, QColorDialog, QSizeGrip

from ui.dialog_lifetime import run_modal
from ui.themed_dialog import _TitleStrip
from ui.themed_window import ThemedWindowMixin


class ThemedColorDialog(ThemedWindowMixin, QColorDialog):
    """Themed frameless color dialog that follows the app appearance and acrylic effect."""

    def __init__(self, initial=None, parent=None, title: str = "Choose Color"):
        super().__init__(parent)
        if initial is not None:
            c = initial if isinstance(initial, QColor) else QColor(initial)
            if c.isValid():
                self.setCurrentColor(c)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(title)
        self.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)

        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(10, 4, 10, 4)
            self._strip = _TitleStrip(self, title)
            lay.insertWidget(0, self._strip)
            grip_row = QHBoxLayout()
            grip_row.setContentsMargins(0, 0, 2, 2)
            grip_row.addStretch(1)
            grip_row.addWidget(QSizeGrip(self))
            lay.addLayout(grip_row)

        self.init_themed()

    def setWindowTitle(self, title: str) -> None:  # noqa: N802
        super().setWindowTitle(title)
        strip = getattr(self, "_strip", None)
        if strip is not None:
            strip.label.setText(title)

    @classmethod
    def getColor(cls, initial=None, parent=None, title: str = "Choose Color") -> QColor:  # noqa: N802
        dlg = cls(initial, parent, title=title)
        if run_modal(dlg) == QColorDialog.DialogCode.Accepted:
            return dlg.selectedColor()
        return QColor()
