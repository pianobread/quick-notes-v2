"""Side panel for browsing, searching, creating, deleting, exporting, and importing notes
(spec section 9)."""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from models.note import Note

_NOTE_ID_ROLE = 1000


class NoteListPanel(QWidget):
    note_selected = Signal(int)
    new_note_requested = Signal()
    delete_requested = Signal(list)
    export_requested = Signal(list)
    # (note ids, one separate PDF per note?)
    export_pdf_requested = Signal(list, bool)
    import_requested = Signal()
    search_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(4)
        self._search_box = QLineEdit()
        self._search_box.setPlaceholderText("Search notes\u2026")
        self._search_box.textChanged.connect(self.search_changed)
        top_row.addWidget(self._search_box, 1)

        new_button = QPushButton("New")
        new_button.setToolTip("Create a new note")
        new_button.clicked.connect(self.new_note_requested)
        top_row.addWidget(new_button)
        layout.addLayout(top_row)

        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._show_context_menu)
        self._list.itemClicked.connect(self._on_item_activated)
        self._list.itemActivated.connect(self._on_item_activated)
        layout.addWidget(self._list, 1)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(4)

        self._delete_button = QPushButton("Delete")
        self._delete_button.setToolTip("Delete selected note(s)")
        self._delete_button.clicked.connect(self._on_delete_clicked)
        bottom_row.addWidget(self._delete_button)

        self._export_button = QPushButton("Export")
        self._export_button.setToolTip("Export selected note(s) as JSON or PDF")
        export_menu = QMenu(self._export_button)
        export_menu.addAction("As JSON backup\u2026", self._on_export_clicked)
        export_menu.addAction("As PDF\u2026", lambda: self._on_export_pdf_clicked(False))
        export_menu.addAction("As separate PDFs\u2026", lambda: self._on_export_pdf_clicked(True))
        self._export_button.setMenu(export_menu)
        bottom_row.addWidget(self._export_button)

        self._import_button = QPushButton("Import")
        self._import_button.setToolTip("Import notes from JSON file")
        self._import_button.clicked.connect(self.import_requested)
        bottom_row.addWidget(self._import_button)

        layout.addLayout(bottom_row)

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

    def _selected_note_ids(self) -> List[int]:
        selected = self._list.selectedItems()
        if not selected and self._list.currentItem() is not None:
            selected = [self._list.currentItem()]
        ids: List[int] = []
        for item in selected:
            nid = item.data(_NOTE_ID_ROLE)
            if nid is not None and nid not in ids:
                ids.append(nid)
        return ids

    def _all_note_ids(self) -> List[int]:
        ids: List[int] = []
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item is not None:
                nid = item.data(_NOTE_ID_ROLE)
                if nid is not None:
                    ids.append(nid)
        return ids

    def _on_item_activated(self, item: QListWidgetItem) -> None:
        selected_ids = self._selected_note_ids()
        if len(selected_ids) == 1:
            self.note_selected.emit(selected_ids[0])
        else:
            note_id = item.data(_NOTE_ID_ROLE)
            if note_id is not None:
                self.note_selected.emit(note_id)

    def _on_delete_clicked(self) -> None:
        ids = self._selected_note_ids()
        if ids:
            self.delete_requested.emit(ids)

    def _on_export_clicked(self) -> None:
        ids = self._selected_note_ids()
        if not ids:
            ids = self._all_note_ids()
        if ids:
            self.export_requested.emit(ids)

    def _on_export_pdf_clicked(self, separate: bool = False) -> None:
        ids = self._selected_note_ids()
        if not ids:
            ids = self._all_note_ids()
        if ids:
            self.export_pdf_requested.emit(ids, separate)

    def _show_context_menu(self, pos) -> None:
        menu = QMenu(self)
        selected_ids = self._selected_note_ids()

        if selected_ids:
            if len(selected_ids) == 1:
                open_action = menu.addAction("Open Note")
                open_action.triggered.connect(lambda: self.note_selected.emit(selected_ids[0]))

            del_action = menu.addAction(f"Delete ({len(selected_ids)})")
            del_action.triggered.connect(self._on_delete_clicked)

            exp_action = menu.addAction(f"Export Selected ({len(selected_ids)})...")
            exp_action.triggered.connect(self._on_export_clicked)

            pdf_action = menu.addAction(f"Export Selected as PDF ({len(selected_ids)})...")
            pdf_action.triggered.connect(lambda: self._on_export_pdf_clicked(False))
            if len(selected_ids) > 1:
                sep_action = menu.addAction("Export Selected as Separate PDFs...")
                sep_action.triggered.connect(lambda: self._on_export_pdf_clicked(True))
        else:
            exp_all_action = menu.addAction("Export All Notes...")
            exp_all_action.triggered.connect(self._on_export_clicked)
            pdf_all_action = menu.addAction("Export All Notes as PDF...")
            pdf_all_action.triggered.connect(lambda: self._on_export_pdf_clicked(False))

        menu.addSeparator()
        imp_action = menu.addAction("Import Notes...")
        imp_action.triggered.connect(self.import_requested)

        select_all_action = menu.addAction("Select All")
        select_all_action.triggered.connect(self._list.selectAll)

        menu.exec(self._list.mapToGlobal(pos))
