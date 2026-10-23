"""Small window for creating or editing one of the user's LaTeX templates."""
from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QLabel, QLineEdit

from equations.wysiwyg import catalog, symbols
from ui.themed_dialog import ThemedDialog


class TemplateDialog(ThemedDialog):
    """Name, optional shortcut word and the LaTeX of a template.

    The shortcut is what you type after ``\\`` to find it; the caret mark ``‸`` in the LaTeX
    (or, without one, the first empty ``{}``) is where typing continues after inserting.
    """

    def __init__(self, parent=None, item: Optional[Dict[str, str]] = None):
        super().__init__(parent, title="Edit template" if item else "New template")
        self.setMinimumWidth(420)
        item = item or {}
        body = self.body_layout()
        form = QFormLayout()
        body.addLayout(form)
        self._name = QLineEdit(item.get("name", ""))
        self._name.setPlaceholderText("e.g. Quadratic formula")
        self._alias = QLineEdit(item.get("alias", ""))
        self._alias.setPlaceholderText("optional, letters only, e.g. quad  (type \\quad…)")
        self._latex = QLineEdit(item.get("latex", ""))
        self._latex.setPlaceholderText(r"e.g. \frac{-b \pm \sqrt{b^{2}-4ac}}{2a}")
        form.addRow("Name:", self._name)
        form.addRow("Shortcut:", self._alias)
        form.addRow("LaTeX:", self._latex)
        hint = QLabel(f"Put {catalog.CARET_MARK} where the caret should go after inserting "
                      "(otherwise it goes into the first empty {}).")
        hint.setWordWrap(True)
        body.addWidget(hint)
        self._status = QLabel("")
        self._status.setWordWrap(True)
        body.addWidget(self._status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        body.addWidget(buttons)
        self._result: Optional[Dict[str, str]] = None

    def _accept(self) -> None:
        item = catalog.clean_template({"name": self._name.text(), "latex": self._latex.text(),
                                       "alias": self._alias.text()})
        if item is None:
            self._status.setText("Enter the LaTeX for the template.")
            return
        alias = item["alias"]
        if alias and (symbols.is_valid_command(alias) or symbols.completions(alias, 1)):
            self._status.setText(f"\\{alias} is already a built-in command; choose another shortcut.")
            return
        self._result = item
        self.accept()

    def result_item(self) -> Optional[Dict[str, str]]:
        return self._result
