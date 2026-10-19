"""Themed replacement for ``QMessageBox``.

A plain ``QMessageBox`` is a native dialog: it ignores the app's look (colours, Acrylic,
opacity). ``ThemedMessageBox`` is a ``ThemedDialog``, so it follows the appearance like
every other Quick Notes window. It offers the part of the ``QMessageBox`` API the app
uses, so call sites stay the same::

    from ui import message_box
    message_box.warning(parent, "Quick Notes", "Something went wrong")
    if message_box.question(parent, "Quick Notes", "Sure?") == QMessageBox.StandardButton.Yes: ...

    box = ThemedMessageBox(parent)           # custom buttons
    box.setText("Exported."); open_btn = box.addButton("Open", QMessageBox.ButtonRole.AcceptRole)
    box.exec(); box.clickedButton() is open_btn
"""
from __future__ import annotations

from typing import Dict, Optional, Union

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QStyle, QVBoxLayout,
)

from ui.themed_dialog import ThemedDialog

SB = QMessageBox.StandardButton
Role = QMessageBox.ButtonRole

_STANDARD = [          # (button, label, role): the order buttons appear in
    (SB.Yes, "Yes", Role.AcceptRole),
    (SB.Ok, "OK", Role.AcceptRole),
    (SB.Open, "Open", Role.AcceptRole),
    (SB.Save, "Save", Role.AcceptRole),
    (SB.Discard, "Discard", Role.DestructiveRole),
    (SB.No, "No", Role.RejectRole),
    (SB.Close, "Close", Role.RejectRole),
    (SB.Cancel, "Cancel", Role.RejectRole),
]
_ICONS = {
    QMessageBox.Icon.Information: QStyle.StandardPixmap.SP_MessageBoxInformation,
    QMessageBox.Icon.Warning: QStyle.StandardPixmap.SP_MessageBoxWarning,
    QMessageBox.Icon.Critical: QStyle.StandardPixmap.SP_MessageBoxCritical,
    QMessageBox.Icon.Question: QStyle.StandardPixmap.SP_MessageBoxQuestion,
}


class ThemedMessageBox(ThemedDialog):
    def __init__(self, parent=None, *, title: str = "Quick Notes"):
        super().__init__(parent, title=title)
        self.setModal(True)
        self.setMinimumWidth(360)
        top = parent.window() if parent is not None else None
        if top is not None and bool(top.windowFlags() & Qt.WindowType.WindowStaysOnTopHint):
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)   # the note window floats

        body = self.body_layout()
        row = QHBoxLayout()
        row.setSpacing(12)
        self._icon = QLabel()
        self._icon.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._icon.hide()
        row.addWidget(self._icon)
        texts = QVBoxLayout()
        self._text = QLabel()
        self._info = QLabel()
        for lab in (self._text, self._info):
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lab.setMaximumWidth(520)
        self._info.hide()
        texts.addWidget(self._text)
        texts.addWidget(self._info)
        row.addLayout(texts, 1)
        body.addLayout(row)
        self._button_row = QHBoxLayout()
        self._button_row.addStretch(1)
        body.addLayout(self._button_row)

        self._buttons: Dict[QPushButton, Optional[SB]] = {}
        self._roles: Dict[QPushButton, Role] = {}
        self._clicked: Optional[QPushButton] = None
        self._escape: Optional[QPushButton] = None

    # ---- QMessageBox-like API ------------------------------------------------------
    def setIcon(self, icon) -> None:  # noqa: N802
        sp = _ICONS.get(icon)
        if sp is None:
            self._icon.hide()
            return
        self._icon.setPixmap(self.style().standardIcon(sp).pixmap(32, 32))
        self._icon.show()

    def setText(self, text: str) -> None:  # noqa: N802
        self._text.setText(text)

    def setInformativeText(self, text: str) -> None:  # noqa: N802
        self._info.setText(text)
        self._info.setVisible(bool(text))

    def addButton(self, what: Union[str, SB], role: Role = Role.ActionRole) -> QPushButton:  # noqa: N802
        std: Optional[SB] = None
        if isinstance(what, str):
            label = what
        else:
            std = what
            label, role = next((l, r) for b, l, r in _STANDARD if b == what)
        button = QPushButton(label)
        button.clicked.connect(lambda _=False, b=button: self._pressed(b))
        self._buttons[button] = std
        self._roles[button] = role
        self._button_row.addWidget(button)
        if len(self._buttons) == 1 or (role == Role.AcceptRole and not self._has_default()):
            button.setDefault(True)
        return button

    def _has_default(self) -> bool:
        return any(b.isDefault() for b in self._buttons)

    def setDefaultButton(self, button) -> None:  # noqa: N802
        for b in self._buttons:
            b.setDefault(False)
        if isinstance(button, QPushButton):
            button.setDefault(True)
            button.setFocus()

    def setEscapeButton(self, button: QPushButton) -> None:  # noqa: N802
        self._escape = button

    def clickedButton(self) -> Optional[QPushButton]:  # noqa: N802
        return self._clicked

    def standardButton(self, button: Optional[QPushButton]) -> SB:  # noqa: N802
        return self._buttons.get(button) or SB.NoButton

    # ---- running -------------------------------------------------------------------
    def _pressed(self, button: QPushButton) -> None:
        self._clicked = button
        if self._roles[button] in (Role.RejectRole, Role.DestructiveRole):
            super().reject()
        else:
            super().accept()

    def reject(self) -> None:
        """Esc or the close button: counts as the escape button, else Cancel/No/Close."""
        if self._clicked is None:
            self._clicked = self._escape or next(
                (b for sb in (SB.Cancel, SB.No, SB.Close, SB.Ok)
                 for b, s in self._buttons.items() if s == sb), None)
        super().reject()

    def exec(self) -> int:  # noqa: A003
        if not self._buttons:
            self.addButton(SB.Ok)
        try:
            super().exec()
            return int(self.standardButton(self._clicked).value)
        finally:
            self.deleteLater()


def _show(icon, parent, title: str, text: str, buttons: SB, default: SB) -> SB:
    box = ThemedMessageBox(parent, title=title)
    box.setIcon(icon)
    box.setText(text)
    made: Dict[SB, QPushButton] = {}
    for b, _label, _role in _STANDARD:
        if buttons & b:
            made[b] = box.addButton(b)
    if default != SB.NoButton and default in made:
        box.setDefaultButton(made[default])
    box.exec()
    return box.standardButton(box.clickedButton())


def information(parent, title: str, text: str, buttons: SB = SB.Ok, default: SB = SB.NoButton) -> SB:
    return _show(QMessageBox.Icon.Information, parent, title, text, buttons, default)


def warning(parent, title: str, text: str, buttons: SB = SB.Ok, default: SB = SB.NoButton) -> SB:
    return _show(QMessageBox.Icon.Warning, parent, title, text, buttons, default)


def critical(parent, title: str, text: str, buttons: SB = SB.Ok, default: SB = SB.NoButton) -> SB:
    return _show(QMessageBox.Icon.Critical, parent, title, text, buttons, default)


def question(parent, title: str, text: str, buttons: SB = SB.Yes | SB.No, default: SB = SB.NoButton) -> SB:
    return _show(QMessageBox.Icon.Question, parent, title, text, buttons, default)
