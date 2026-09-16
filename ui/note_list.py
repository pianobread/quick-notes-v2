"""Side panel for browsing, searching, creating, and deleting notes
(spec section 9)."""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from models.note import Note

_NOTE_ID_ROLE = 1000


class NoteListPanel(QWidget):
    note_selected = Signal(int)
    new_note_requested = Signal()
    delete_requested = Signal(int)
    search_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        top_row = QHBoxLayout()
        self._search_box = QLineEdit()
        self._search_box.setPlaceholderText("Search notes\u2026")
        self._search_box.textChanged.connect(self.search_changed)
        top_row.addWidget(self._search_box)

        new_button = QPushButton("New")
        new_button.clicked.connect(self.new_note_requested)
        top_row.addWidget(new_button)
        layout.addLayout(top_row)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list.itemClicked.connect(self._on_item_activated)
        self._list.itemActivated.connect(self._on_item_activated)
        layout.addWidget(self._list)

        delete_button = QPushButton("Delete Selected")
        delete_button.clicked.connect(self._on_delete_clicked)
        layout.addWidget(delete_button)

    def set_notes(self, notes: List[Note], selected_id: Optional[int] = None) -> None:
        self._list.blockSignals(True)
        self._list.clear()
        for note in notes:
            item = QListWidgetItem(note.display_name)
            item.setData(_NOTE_ID_ROLE, note.id)
            item.setToolTip(note.modified_at.strftime("%Y-%m-%d %H:%M"))
            self._list.addItem(item)
            if selected_id is not None and note.id == selected_id:
                item.setSelected(True)
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)

    def focus_search(self) -> None:
        self._search_box.setFocus()

    def _on_item_activated(self, item: QListWidgetItem) -> None:
        note_id = item.data(_NOTE_ID_ROLE)
        if note_id is not None:
            self.note_selected.emit(note_id)

    def _on_delete_clicked(self) -> None:
        item = self._list.currentItem()
        if item is not None:
            note_id = item.data(_NOTE_ID_ROLE)
            if note_id is not None:
                self.delete_requested.emit(note_id)
