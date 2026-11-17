"""Side panel for browsing, searching, creating, deleting, exporting, and importing notes
(spec section 9)."""
from __future__ import annotations

from typing import List, Optional

from datetime import datetime

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QHBoxLayout,
    QLabel,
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
from ui import icons

_NOTE_ID_ROLE = 1000
_MODIFIED_ROLE = 1001

# Clock style for the times in the note list: True = 2:05 PM, False = 14:05.
USE_12_HOUR_CLOCK = True


def _local_datetime(when: datetime) -> datetime:
    """Convert an aware timestamp to the system's local timezone for display.

    Naive datetimes are already treated as local wall time, matching Python's
    datetime.astimezone() convention without changing legacy values.
    """
    if when.tzinfo is not None and when.utcoffset() is not None:
        return when.astimezone()
    return when


def clock_text(when: datetime) -> str:
    """The time of day of ``when`` in the style chosen by ``USE_12_HOUR_CLOCK``."""
    when = _local_datetime(when)
    if not USE_12_HOUR_CLOCK:
        return when.strftime("%H:%M")
    hour = when.hour % 12 or 12
    return f"{hour}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"


def friendly_date(when: Optional[datetime], now: Optional[datetime] = None) -> str:
    """A short, human date for a note row: ``14:05`` (or ``2:05 PM``), ``Yesterday``, ``Mon``, ``12 Oct``, ``12 Oct 2024``."""
    if when is None:
        return ""
    when = _local_datetime(when)
    now = _local_datetime(now or datetime.now())
    days = (now.date() - when.date()).days
    if days <= 0:
        return clock_text(when)
    if days == 1:
        return "Yesterday"
    if days < 7:
        return when.strftime("%a")
    if when.year == now.year:
        return f"{when.day} {when.strftime('%b')}"
    return f"{when.day} {when.strftime('%b %Y')}"


class _NoteDelegate(QStyledItemDelegate):
    """Draws a row as a title with the modified date beside it. The row background (hover,
    selection) still comes from the stylesheet."""

    ROW_HEIGHT = 40

    def sizeHint(self, option, index) -> QSize:
        return QSize(option.rect.width(), self.ROW_HEIGHT)

    def paint(self, painter, option, index) -> None:
        opt = option.__class__(option)
        self.initStyleOption(opt, index)
        title = opt.text
        opt.text = ""
        opt.state &= ~QStyle.StateFlag.State_HasFocus      # the highlighted row is the focus mark
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        color = opt.palette.color(QPalette.ColorRole.Text)
        muted = QColor(color)
        muted.setAlphaF(0.55)
        rect = opt.rect.adjusted(10, 0, -10, 0)
        date = friendly_date(index.data(_MODIFIED_ROLE))

        painter.save()
        small = QFont(opt.font)
        small.setPointSizeF(max(7.0, opt.font.pointSizeF() * 0.85))
        painter.setFont(small)
        date_w = painter.fontMetrics().horizontalAdvance(date) + 4 if date else 0
        painter.setPen(muted)
        painter.drawText(QRect(rect.right() - date_w, rect.top(), date_w, rect.height()),
                         int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), date)
        painter.setFont(opt.font)
        painter.setPen(color)
        avail = max(10, rect.width() - date_w - 8)
        elided = painter.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, avail)
        painter.drawText(QRect(rect.left(), rect.top(), avail, rect.height()),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)
        painter.restore()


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
                modified = _local_datetime(modified)
                QToolTip.showText(event.globalPos(), f"{modified:%Y-%m-%d} {clock_text(modified)}", self)
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)


class NoteListPanel(QWidget):
    # -- button icons (New / Delete / Export / Import) -------------------------------------
    # Icons are switched off for now. To bring them back set SHOW_BUTTON_ICONS = True (the
    # files resources/icons/plus.svg, trash.svg, export.svg and import.svg must exist; they
    # are currently renamed "... (not used).svg").
    SHOW_BUTTON_ICONS = True
    BUTTON_ICON_SIZE = 14        # icon width/height in pixels (it was 16)
    BUTTON_ICON_GAP = 6          # pixels between an icon and its label

    note_selected = Signal(int)
    new_note_requested = Signal()
    delete_requested = Signal(list)
    export_requested = Signal(list)
    # (note ids, one separate PDF per note?)
    export_pdf_requested = Signal(list, bool)
    import_requested = Signal()
    search_changed = Signal(str)
    #: The user is done with the list (Esc, or Enter on a note): the window should hand the
    #: keyboard back to the editor. ``True`` when a note was opened.
    leave_requested = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(4)
        self._search_box = QLineEdit()
        self._search_box.setPlaceholderText("Search notes\u2026")
        self._search_box.setClearButtonEnabled(True)
        self._search_box.textChanged.connect(self.search_changed)
        top_row.addWidget(self._search_box, 1)

        new_button = QPushButton("New")
        new_button.setToolTip("Create a new note")
        new_button.setProperty("primary", True)     # accent-filled by ui/theme.py
        new_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._icon_buttons = [(new_button, "plus")] if self.SHOW_BUTTON_ICONS else []
        new_button.clicked.connect(self.new_note_requested)
        top_row.addWidget(new_button)
        layout.addLayout(top_row)

        self._list = _NoteListWidget()
        self._list.setItemDelegate(_NoteDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._show_context_menu)
        self._list.itemClicked.connect(self._on_item_clicked)
        self._list.itemActivated.connect(self._on_item_activated)
        layout.addWidget(self._list, 1)

        # Keyboard: Down/Up/Enter/Esc in the search box, Enter/Delete/Esc/typing in the list.
        self._search_box.installEventFilter(self)
        self._list.installEventFilter(self)
        # Shown over the list when there is nothing to list.
        self._empty = QLabel(self._list.viewport())
        self._empty.setObjectName("emptyHint")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setWordWrap(True)
        self._empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._empty.hide()
        self._list.viewport().installEventFilter(self)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(4)

        self._delete_button = QPushButton("Delete")
        self._delete_button.setToolTip("Delete selected note(s)")
        self._delete_button.clicked.connect(self._on_delete_clicked)
        bottom_row.addWidget(self._delete_button)
        if self.SHOW_BUTTON_ICONS:
            self._icon_buttons.append((self._delete_button, "trash"))

        self._export_button = QPushButton("Export")
        self._export_button.setToolTip("Export selected note(s) as QNotes or PDF")
        export_menu = QMenu(self._export_button)
        export_menu.addAction("As QNotes\u2026", self._on_export_clicked)
        export_menu.addAction("As PDF\u2026", lambda: self._on_export_pdf_clicked(False))
        export_menu.addAction("As separate PDFs\u2026", lambda: self._on_export_pdf_clicked(True))
        self._export_button.setMenu(export_menu)
        bottom_row.addWidget(self._export_button)
        if self.SHOW_BUTTON_ICONS:
            self._icon_buttons.append((self._export_button, "export"))

        self._import_button = QPushButton("Import")
        self._import_button.setToolTip("Import notes from a QNotes file")
        self._import_button.clicked.connect(self.import_requested)
        bottom_row.addWidget(self._import_button)
        if self.SHOW_BUTTON_ICONS:
            self._icon_buttons.append((self._import_button, "import"))

        layout.addLayout(bottom_row)

        self._search_box.setAccessibleName("Search notes")
        self._list.setAccessibleName("Notes")
        for button in (new_button, self._delete_button, self._export_button, self._import_button):
            button.setAccessibleName(button.text())
        self.setTabOrder(self._search_box, self._list)
        self.setTabOrder(self._list, new_button)
        self.setTabOrder(new_button, self._delete_button)
        self.setTabOrder(self._delete_button, self._export_button)
        self.setTabOrder(self._export_button, self._import_button)
        self._search_box.textChanged.connect(lambda _t: self._refresh_empty())

    def apply_icons(self, color: str, primary_color: Optional[str] = None) -> None:
        """Tint the button icons (text stays beside them) with the theme's text colour; the
        accent-filled New button uses ``primary_color`` (the colour readable on the accent)."""
        for button, name in self._icon_buttons:
            tint = primary_color if (primary_color and button.property("primary")) else color
            if button.property("qnIconName"):
                icons.retint(button, tint)
            else:
                icons.set_icon(button, name, tint, keep_text=True,
                               size=self.BUTTON_ICON_SIZE, gap=self.BUTTON_ICON_GAP)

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
        self._refresh_empty()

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
            # Don't disturb a selection the user is building (Ctrl/Shift-click) just because
            # the open note autosaved.
            if selected_id is not None and note.id == selected_id and not self._list.selectedItems():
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

    # -- keyboard and empty state -------------------------------------------------------

    def _refresh_empty(self) -> None:
        if self._list.count():
            self._empty.hide()
            return
        query = self._search_box.text().strip()
        self._empty.setText(f"No notes match \u201c{query}\u201d." if query
                            else "No notes yet.\nPress New (Ctrl+N) to write one.")
        self._empty.setGeometry(self._list.viewport().rect().adjusted(12, 12, -12, -12))
        self._empty.show()
        self._empty.raise_()

    def _open_current(self) -> None:
        item = self._list.currentItem()
        if item is None and self._list.count():
            item = self._list.item(0)
            self._list.setCurrentItem(item)
        nid = item.data(_NOTE_ID_ROLE) if item is not None else None
        if nid is not None:
            self.note_selected.emit(nid)
            self.leave_requested.emit(True)

    def _step_list(self, delta: int) -> None:
        """Move the current row by ``delta`` (clamped) and give the list the keyboard."""
        count = self._list.count()
        if not count:
            return
        row = self._list.currentRow()
        row = 0 if row < 0 else max(0, min(count - 1, row + delta))
        self._list.setCurrentRow(row)
        self._list.setFocus()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._list.viewport() and event.type() == QEvent.Type.Resize:
            if self._empty.isVisible():
                self._empty.setGeometry(self._list.viewport().rect().adjusted(12, 12, -12, -12))
            return False
        if event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(obj, event)
        key, mods = event.key(), event.modifiers()
        plain = not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                             | Qt.KeyboardModifier.MetaModifier))
        if obj is self._search_box:
            if key == Qt.Key.Key_Down:
                self._step_list(+1 if self._list.currentRow() >= 0 else 0)
                return True
            if key == Qt.Key.Key_Up:
                self._step_list(-1 if self._list.currentRow() >= 0 else 0)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._open_current()
                return True
            if key == Qt.Key.Key_Escape:
                if self._search_box.text():
                    self._search_box.clear()
                else:
                    self.leave_requested.emit(False)
                return True
        elif obj is self._list:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._open_current()
                return True
            if key == Qt.Key.Key_Delete and plain:
                self._on_delete_clicked()
                return True
            if key == Qt.Key.Key_Escape:
                self.leave_requested.emit(False)
                return True
            if key == Qt.Key.Key_Up and self._list.currentRow() <= 0 and plain:
                self.focus_search()          # past the top: back to the search box
                return True
            # Type-to-search: a printable key in the list continues in the search box.
            text = event.text()
            if plain and text and text.isprintable() and not text.isspace():
                self._search_box.setFocus()
                self._search_box.setText(self._search_box.text() + text)
                return True
        return super().eventFilter(obj, event)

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

    def search_text(self) -> str:
        """What is currently typed in the search box (empty when no search is active)."""
        return self._search_box.text()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        """A click opens the note, except Ctrl/Shift-clicks, which only change the selection
        (like a file manager) -- opening would rebuild the list and throw the selection away."""
        mods = QApplication.keyboardModifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return
        self._on_item_activated(item)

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
