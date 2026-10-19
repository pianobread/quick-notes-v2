"""A dialog that looks like the main window.

Frameless, with a slim title strip you can drag, the same rounded translucent
background (opacity / Acrylic / Mica, see ``ui/backdrop.py``) and a size grip.
It is meant to be shown *non-modally* (``show()``), so the main window can still be
moved and used while it is open.

Subclasses put their widgets in ``body_layout()`` and call ``apply_appearance(theme)``
with the resolved theme dict (the keys ``window_opacity``, ``background_style``,
``backdrop_tint`` and ``corner_radius`` are optional).
"""
from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QSizeGrip, QVBoxLayout, QWidget,
)

from ui.backdrop import BackdropConfig, BackdropMixin, is_dark


class _TitleStrip(QWidget):
    """Draggable title bar with a close button."""

    def __init__(self, dialog: "ThemedDialog", title: str):
        super().__init__(dialog)
        self._dialog = dialog
        self._offset: Optional[QPoint] = None
        self.setFixedHeight(28)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 4, 0)
        lay.setSpacing(2)
        self.label = QLabel(title)
        lay.addWidget(self.label)
        lay.addStretch(1)
        self.close_button = QPushButton("✕")
        self.close_button.setObjectName("titleCloseBtn")      # styled by ui/theme.py
        self.close_button.setToolTip("Close (Esc)")
        self.close_button.setFixedSize(28, 24)
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.clicked.connect(dialog.reject)
        lay.addWidget(self.close_button)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        handle = self._dialog.windowHandle()
        if handle is not None and handle.startSystemMove():     # native move: snapping, multi-monitor
            return
        self._offset = event.globalPosition().toPoint() - self._dialog.pos()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._offset is not None:
            self._dialog.move(event.globalPosition().toPoint() - self._offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._offset = None


class ThemedDialog(BackdropMixin, QDialog):
    def __init__(self, parent=None, *, title: str = ""):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.init_backdrop()
        self.setWindowTitle(title)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._strip = _TitleStrip(self, title)
        outer.addWidget(self._strip)
        self._body = QWidget()
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(10, 4, 10, 2)
        outer.addWidget(self._body, 1)
        grip_row = QHBoxLayout()
        grip_row.setContentsMargins(0, 0, 2, 2)
        grip_row.addStretch(1)
        grip_row.addWidget(QSizeGrip(self))
        outer.addLayout(grip_row)

    def body_layout(self) -> QVBoxLayout:
        return self._body_layout

    def setWindowTitle(self, title: str) -> None:  # noqa: N802 - keep the strip in sync
        super().setWindowTitle(title)
        strip = getattr(self, "_strip", None)
        if strip is not None:
            strip.label.setText(title)

    def apply_appearance(self, theme: Dict[str, object]) -> None:
        bg = str(theme.get("background_color", "#1e1e1e"))
        self.configure_backdrop(BackdropConfig(
            style=str(theme.get("background_style", "solid")),
            background=bg,
            border=str(theme.get("border_color", "#3e3e3e")),
            opacity=float(theme.get("window_opacity", 0.92)),
            tint=float(theme.get("backdrop_tint", 0.55)),
            radius=int(theme.get("corner_radius", 10)),
            dark=is_dark(bg),
        ))

    def paintEvent(self, event) -> None:  # noqa: N802
        self.paint_backdrop()
        super().paintEvent(event)
