"""Compact formatting toolbar for the note editor."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QInputDialog, QToolBar, QToolButton

from ui.editor import NoteEditor
from ui.equation_dialog import EquationDialog


class EditorToolbar(QToolBar):
    def __init__(self, editor: NoteEditor, parent=None):
        super().__init__(parent)
        self._editor = editor
        self.setMovable(False)
        self.setFloatable(False)

        self._add_action("B", "Bold", editor.toggle_bold)
        self._add_action("I", "Italic", editor.toggle_italic)
        self._add_action("U", "Underline", editor.toggle_underline)
        self._add_action("S", "Strikethrough", editor.toggle_strikethrough)
        self.addSeparator()

        heading_box = QComboBox()
        heading_box.addItems(["Normal", "Heading 1", "Heading 2", "Heading 3"])
        heading_box.currentIndexChanged.connect(editor.set_heading)
        self.addWidget(heading_box)
        self.addSeparator()

        self._add_action("\u2022", "Bulleted list", editor.toggle_bullet_list)
        self._add_action("1.", "Numbered list", editor.toggle_numbered_list)
        self._add_action("\u2611", "Checkbox", editor.insert_checkbox)
        self.addSeparator()

        self._add_action("\U0001F517", "Insert link", self._prompt_link)
        self._add_action("</>", "Code", editor.toggle_code_format)
        self._add_action("\u2211", "Insert equation", self._prompt_equation)

    def _add_action(self, label: str, tooltip: str, callback) -> QToolButton:
        button = QToolButton()
        button.setText(label)
        button.setToolTip(tooltip)
        button.clicked.connect(callback)
        self.addWidget(button)
        return button

    def _prompt_link(self) -> None:
        url, ok = QInputDialog.getText(self, "Insert Link", "URL:")
        if ok and url.strip():
            self._editor.insert_link(url.strip())

    def _prompt_equation(self) -> None:
        dialog = EquationDialog(self)
        if dialog.exec():
            text = dialog.equation_text()
            if text:
                self._editor.insert_equation(text)
