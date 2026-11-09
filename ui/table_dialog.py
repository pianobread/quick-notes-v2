"""Small window that asks how many rows and columns a new table gets."""
from __future__ import annotations

from typing import Tuple

from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QSpinBox

from ui.table_support import MAX_COLUMNS, MAX_ROWS
from ui.themed_dialog import ThemedDialog


class TableSizeDialog(ThemedDialog):
    def __init__(self, parent=None, rows: int = 3, columns: int = 3):
        super().__init__(parent, title="Insert table")
        self.setMinimumWidth(260)
        form = QFormLayout()
        self.body_layout().addLayout(form)
        self._rows = QSpinBox()
        self._rows.setRange(1, MAX_ROWS)
        self._rows.setValue(rows)
        self._columns = QSpinBox()
        self._columns.setRange(1, MAX_COLUMNS)
        self._columns.setValue(columns)
        form.addRow("Rows:", self._rows)
        form.addRow("Columns:", self._columns)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.body_layout().addWidget(buttons)
        self._rows.setFocus()
        self._rows.selectAll()

    def size(self) -> Tuple[int, int]:
        return self._rows.value(), self._columns.value()
