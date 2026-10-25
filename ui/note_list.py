"""Side panel for browsing, searching, creating, deleting, exporting, and importing notes
(spec section 9)."""
from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from models.note import Note

_NOTE_ID_ROLE = 1000
_MODIFIED_ROLE = 1001


class _NoteListWidget(QListWidget):
    """A list whose date tooltips are formatted only when actually shown.

    Formatting a date per note on every rebuild was a measurable share of the
    rebuild time; a tooltip is only ever needed for the one row under the mouse.
    """

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            item = self.itemAt(event.pos())
            modified = item.data(_MODIFIED_ROLE) if item is not None else None
            if modified is not None:
                QToolTip.showText(event.globalPos(), modified.strftime("%Y-%m-%d %H:%M"), self)
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)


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

        self._list = _NoteListWidget()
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
        """Replace the list's rows. ``notes`` may be Notes or NoteSummary objects."""
        self._list.blockSignals(True)
        self._list.setUpdatesEnabled(False)
        try:
            self._list.clear()
            for note in notes:
                item = self._make_item(note)
                self._list.addItem(item)
                if selected_id is not None and note.id == selected_id:
                    item.setSelected(True)
                    self._list.setCurrentItem(item)
        finally:
            self._list.setUpdatesEnabled(True)
            self._list.blockSignals(False)

    def update_note(self, note, selected_id: Optional[int] = None) -> None:
        """Refresh a single row after that note was saved.

        A saved note becomes the most recently modified one, so its row moves
        to the top. While a search filter is active the list only shows
        matches, so a note that is not already listed is not added.
        """
        row = self._row_of(note.id)
        if row is None and self._search_box.text().strip():
            return
        self._list.blockSignals(True)
        try:
            if row is not None:
                item = self._list.item(row)
                item.setText(note.display_name)
                item.setData(_MODIFIED_ROLE, note.modified_at)
                if row != 0:
                    was_selected = item.isSelected()
                    item = self._list.takeItem(row)
                    self._list.insertItem(0, item)
                    item.setSelected(was_selected)
            else:
                item = self._make_item(note)
                self._list.insertItem(0, item)
            if selected_id is not None and note.id == selected_id:
                item.setSelected(True)
                self._list.setCurrentItem(item)
        finally:
            self._list.blockSignals(False)

    def _make_item(self, note) -> QListWidgetItem:
        item = QListWidgetItem(note.display_name)
        item.setData(_NOTE_ID_ROLE, note.id)
        item.setData(_MODIFIED_ROLE, note.modified_at)
        return item

    def _row_of(self, note_id: int) -> Optional[int]:
        for i in range(self._list.count()):
            if self._list.item(i).data(_NOTE_ID_ROLE) == note_id:
                return i
        return None

    def focus_search(self) -> None:
        """Put the cursor in the search box with its text selected (typing replaces it)."""
        self._search_box.setFocus()
        self._search_box.selectAll()

    def search_has_focus(self) -> bool:
        return self._search_box.hasFocus()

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
