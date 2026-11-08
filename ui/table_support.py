"""Tables in the note editor: insert, grow, shrink, resize, delete and move around.

A table is an ordinary Qt ``QTextTable``. Qt already saves it in the note's HTML (``<table>`` with
``<td width="..%">``), already paints it, and the PDF export already walks it, so a note's
tables need no storage format of their own. This mixin adds what the editor does with them.

Sizing. Every table keeps its width and its column widths as *percentages* (a table is 100 % /
75 % / 50 % / 25 % of the text width, columns add up to 100 % of the table), so it follows the
window when the window is resized. The mouse resizes them: drag the line between two columns, or
the table's right edge. While dragging only a guide line moves; the table is changed once, when
the button is released, so one drag is one undo step.

Moving. ``Tab`` / ``Shift+Tab`` walk the cells (``Tab`` in the last cell adds a row), the arrow
keys leave the table at its edges (Qt's own behaviour), ``Ctrl+Enter`` jumps to the paragraph
below and ``Ctrl+Shift+Enter`` to the one above, adding an empty paragraph when there is none, so
a table can never trap the caret.

Qt puts an (empty) paragraph before and after every table it inserts at the caret, and when it
loads HTML that starts or ends with a table; that is what gives those two keys somewhere to land.
Where one is missing anyway (two tables side by side) the key adds it.
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QTextCursor, QTextLength, QTextTable, QTextTableFormat
from PySide6.QtWidgets import QMenu

logger = logging.getLogger(__name__)

MAX_ROWS = 200
MAX_COLUMNS = 30
DEFAULT_ROWS = 3
DEFAULT_COLUMNS = 3
MIN_COLUMN_PERCENT = 4.0     # a column can be dragged down to this share of the table
MIN_TABLE_PERCENT = 10.0     # ... and the table down to this share of the text width
TABLE_WIDTH_CHOICES = (100, 75, 50, 25)
EDGE_GRAB_PX = 5             # how close the pointer must be to a column line to grab it

_PERCENT = QTextLength.Type.PercentageLength


def _percent(value: float) -> QTextLength:
    return QTextLength(_PERCENT, value)


def normalized(widths: List[float]) -> List[float]:
    """``widths`` scaled to add up to 100 (equal shares if they are all zero)."""
    total = sum(widths)
    if not widths:
        return []
    if total <= 0:
        return [100.0 / len(widths)] * len(widths)
    return [w * 100.0 / total for w in widths]


class TableMixin:
    """Mixed into ``NoteEditor``."""

    _table_drag: Optional[dict] = None
    _table_line_color = "#808080"
    #: size the "Insert table" window starts with (it remembers the last choice)
    _last_table_size: Tuple[int, int] = (DEFAULT_ROWS, DEFAULT_COLUMNS)

    # -- what is under the caret ---------------------------------------------------------

    def current_table(self, cursor: Optional[QTextCursor] = None) -> Optional[QTextTable]:
        """The (innermost) table holding ``cursor`` (default: the caret), or None."""
        return (cursor or self.textCursor()).currentTable()

    def table_cell_range(self) -> Optional[Tuple[QTextTable, int, int, int, int]]:
        """``(table, first row, rows, first column, columns)`` the commands act on: the selected
        cells, or the single cell holding the caret."""
        cursor = self.textCursor()
        table = cursor.currentTable()
        if table is None:
            return None
        row, rows, column, columns = cursor.selectedTableCells()
        if row >= 0 and rows > 0 and columns > 0:
            return table, row, rows, column, columns
        cell = table.cellAt(cursor)
        if not cell.isValid():
            return None
        return table, cell.row(), cell.rowSpan(), cell.column(), cell.columnSpan()

    # -- line colour ----------------------------------------------------------------------

    def set_table_line_color(self, color: str) -> None:
        """The colour of table lines (the theme's text colour, softened); every table follows."""
        if not QColor(color).isValid() or color == self._table_line_color:
            return
        self._table_line_color = color
        self._restyle_tables()

    def _restyle_tables(self) -> None:
        """Give every table in the note the current line colour (it is not part of the note: a
        note opened under another theme gets that theme's colour)."""
        brush = QBrush(QColor(self._table_line_color))
        was_blocked = self.blockSignals(True)
        try:
            for frame in self.document().rootFrame().childFrames():
                if isinstance(frame, QTextTable) and frame.format().borderBrush() != brush:
                    fmt = frame.format()
                    fmt.setBorderBrush(brush)
                    frame.setFormat(fmt)
        finally:
            self.blockSignals(was_blocked)

    # -- insert --------------------------------------------------------------------------

    def insert_table(self, rows: int = DEFAULT_ROWS, columns: int = DEFAULT_COLUMNS) -> Optional[QTextTable]:
        """Insert an empty ``rows`` x ``columns`` table at the caret and put the caret in its first
        cell. Inside a table the new one goes below it (tables are not nested). Qt leaves an
        empty paragraph before and after, where text can be typed."""
        rows = max(1, min(MAX_ROWS, int(rows)))
        columns = max(1, min(MAX_COLUMNS, int(columns)))
        TableMixin._last_table_size = (rows, columns)
        cursor = self.textCursor()
        cursor.beginEditBlock()
        try:
            existing = cursor.currentTable()
            if existing is not None:
                cursor = self._cursor_below(existing)
            elif cursor.hasSelection():
                cursor.setPosition(cursor.selectionEnd())
            fmt = QTextTableFormat()
            fmt.setBorder(1)
            fmt.setBorderCollapse(True)
            fmt.setBorderStyle(QTextTableFormat.BorderStyle.BorderStyle_Solid)
            fmt.setBorderBrush(QColor(self._table_line_color))
            fmt.setCellPadding(6)
            fmt.setCellSpacing(0)
            fmt.setWidth(_percent(100))
            fmt.setColumnWidthConstraints([_percent(100.0 / columns)] * columns)
            table = cursor.insertTable(rows, columns, fmt)
        finally:
            cursor.endEditBlock()
        self.setTextCursor(table.cellAt(0, 0).firstCursorPosition())
        self.ensureCursorVisible()
        return table

    def prompt_new_table(self) -> None:
        """Ask for the size, then insert (the Insert menu, the toolbar and Ctrl+Shift+T)."""
        from ui.dialog_lifetime import run_modal
        from ui.table_dialog import TableSizeDialog
        dialog = TableSizeDialog(self, *TableMixin._last_table_size)
        chosen: List[Tuple[int, int]] = []
        run_modal(dialog, lambda d: chosen.append(d.size()) if d.result() else None)
        if chosen:
            self.insert_table(*chosen[0])
        self.setFocus()

    # -- rows and columns -----------------------------------------------------------------

    def table_insert_rows(self, below: bool = True) -> bool:
        """Add as many rows as are selected (one when nothing is) above or below them."""
        spot = self.table_cell_range()
        if spot is None:
            return False
        table, row, rows, _column, _columns = spot
        count = min(rows, MAX_ROWS - table.rows())
        if count <= 0:
            return False
        table.insertRows(row + rows if below else row, count)
        return True

    def table_insert_columns(self, right: bool = True) -> bool:
        """Add as many columns as are selected (one when nothing is) left or right of them."""
        spot = self.table_cell_range()
        if spot is None:
            return False
        table, _row, _rows, column, columns = spot
        count = min(columns, MAX_COLUMNS - table.columns())
        if count <= 0:
            return False
        old = self.table_column_percents(table)
        index = column + columns if right else column
        share = 100.0 / (len(old) + count)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        try:
            table.insertColumns(index, count)
            self._set_column_percents(table, normalized(old[:index] + [share] * count + old[index:]))
        finally:
            cursor.endEditBlock()
        return True

    def table_remove_rows(self) -> bool:
        """Delete the selected rows (the caret's row when nothing is selected). Deleting every
        row deletes the table."""
        spot = self.table_cell_range()
        if spot is None:
            return False
        table, row, rows, _column, _columns = spot
        if rows >= table.rows():
            return self.table_delete()
        table.removeRows(row, rows)
        self._caret_into(table, min(row, table.rows() - 1), spot[3])
        return True

    def table_remove_columns(self) -> bool:
        """Delete the selected columns (the caret's column when nothing is selected). Deleting
        every column deletes the table."""
        spot = self.table_cell_range()
        if spot is None:
            return False
        table, row, _rows, column, columns = spot
        if columns >= table.columns():
            return self.table_delete()
        old = self.table_column_percents(table)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        try:
            table.removeColumns(column, columns)
            self._set_column_percents(table, normalized(old[:column] + old[column + columns:]))
        finally:
            cursor.endEditBlock()
        self._caret_into(table, row, min(column, table.columns() - 1))
        return True

    def table_delete(self) -> bool:
        """Remove the whole table, with everything in its cells. The caret lands where it was."""
        table = self.current_table()
        if table is None:
            return False
        document = self.document()
        cursor = QTextCursor(document)
        cursor.setPosition(table.firstPosition() - 1)
        cursor.setPosition(table.lastPosition() + 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.clearSelection()
        self.setTextCursor(cursor)
        return True

    def select_table(self) -> bool:
        """Select every cell (so it can be copied, or cleared with Delete)."""
        table = self.current_table()
        if table is None:
            return False
        cursor = table.cellAt(0, 0).firstCursorPosition()
        cursor.setPosition(table.cellAt(table.rows() - 1, table.columns() - 1).lastCursorPosition().position(),
                           QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
        return True

    # -- sizes ----------------------------------------------------------------------------

    def table_column_percents(self, table: QTextTable) -> List[float]:
        """The columns' shares of the table, adding up to 100 (equal when none are recorded, as
        in a table pasted from a web page)."""
        columns = table.columns()
        constraints = table.format().columnWidthConstraints()
        if len(constraints) == columns and columns and all(c.type() == _PERCENT for c in constraints):
            return normalized([c.rawValue() for c in constraints])
        return [100.0 / max(columns, 1)] * columns

    def table_width_percent(self, table: QTextTable) -> float:
        """The table's width as a percentage of the text width (100 when not recorded)."""
        width = table.format().width()
        if width.type() == _PERCENT and width.rawValue() > 0:
            return min(100.0, width.rawValue())
        return 100.0

    def _set_column_percents(self, table: QTextTable, widths: List[float]) -> None:
        fmt = table.format()
        fmt.setColumnWidthConstraints([_percent(w) for w in widths])
        table.setFormat(fmt)

    def table_equalize_columns(self) -> bool:
        table = self.current_table()
        if table is None:
            return False
        self._set_column_percents(table, [100.0 / table.columns()] * table.columns())
        return True

    def table_set_width(self, percent: float) -> bool:
        """Make the table ``percent`` of the text width wide (its columns keep their shares)."""
        table = self.current_table()
        if table is None:
            return False
        fmt = table.format()
        fmt.setWidth(_percent(max(MIN_TABLE_PERCENT, min(100.0, float(percent)))))
        fmt.setColumnWidthConstraints([_percent(w) for w in self.table_column_percents(table)])
        table.setFormat(fmt)
        return True

    # -- moving around -------------------------------------------------------------------

    def _caret_into(self, table: QTextTable, row: int, column: int) -> None:
        row = max(0, min(row, table.rows() - 1))
        column = max(0, min(column, table.columns() - 1))
        self.setTextCursor(table.cellAt(row, column).firstCursorPosition())

    @staticmethod
    def _inside(table: QTextTable, other: Optional[QTextTable]) -> bool:
        """True when ``table`` is ``other`` or sits (nested) inside it."""
        frame = table
        while frame is not None:
            if other is not None and frame.firstPosition() == other.firstPosition():
                return True
            frame = frame.parentFrame()
        return False

    def _cursor_below(self, table: QTextTable) -> QTextCursor:
        """A cursor at the start of the paragraph after ``table``; one is added if there is none
        (or if another table follows straight away)."""
        last = table.cellAt(table.rows() - 1, table.columns() - 1).lastCursorPosition().block()
        following = last.next()
        if following.isValid():
            cursor = QTextCursor(following)
            other = cursor.currentTable()
            if other is None or self._inside(table, other):   # not another table straight after
                return cursor
        cursor = QTextCursor(self.document())
        cursor.setPosition(table.lastPosition() + 1)
        cursor.insertBlock()
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
        return cursor

    def _cursor_above(self, table: QTextTable) -> QTextCursor:
        """A cursor at the end of the paragraph before ``table``; one is added if there is none."""
        first = table.cellAt(0, 0).firstCursorPosition().block()
        preceding = first.previous()
        if preceding.isValid():
            cursor = QTextCursor(preceding)
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            other = cursor.currentTable()
            if other is None or self._inside(table, other):
                return cursor
        cursor = QTextCursor(self.document())
        cursor.setPosition(table.firstPosition() - 1)
        cursor.insertBlock()
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        return cursor

    def table_exit(self, below: bool = True) -> bool:
        """Move the caret to the paragraph below (or above) the table, adding one if needed."""
        table = self.current_table()
        if table is None:
            return False
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        try:
            target = self._cursor_below(table) if below else self._cursor_above(table)
        finally:
            cursor.endEditBlock()
        self.setTextCursor(target)
        self.ensureCursorVisible()
        return True

    def table_next_cell(self, backwards: bool = False) -> bool:
        """Tab / Shift+Tab. Tab in the last cell adds a row; Shift+Tab in the first leaves above."""
        table = self.current_table()
        if table is None:
            return False
        cell = table.cellAt(self.textCursor())
        if not cell.isValid():
            return False
        row, column = cell.row(), cell.column()
        columns = table.columns()
        index = row * columns + column
        step = -1 if backwards else 1
        index += step
        while 0 <= index < table.rows() * columns:
            target = table.cellAt(index // columns, index % columns)
            if (target.row(), target.column()) == (index // columns, index % columns):
                self.setTextCursor(target.firstCursorPosition())
                self.ensureCursorVisible()
                return True
            index += step                       # covered by a merged cell
        if backwards:
            return self.table_exit(below=False)
        if table.rows() < MAX_ROWS:
            table.appendRows(1)
            self._caret_into(table, table.rows() - 1, 0)
            self.ensureCursorVisible()
            return True
        return self.table_exit(below=True)

    # -- keys ----------------------------------------------------------------------------

    def _table_key_press(self, event) -> bool:
        """Tab, Shift+Tab and Ctrl(+Shift)+Enter inside a table. True when the key was used."""
        if self.current_table() is None:
            return False
        key = event.key()
        modifiers = event.modifiers()
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        if alt:
            return False
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not ctrl:
            self.table_next_cell(backwards=(key == Qt.Key.Key_Backtab or shift))
            event.accept()
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and ctrl:
            self.table_exit(below=not shift)
            event.accept()
            return True
        return False

    # -- menus ----------------------------------------------------------------------------

    def fill_table_menu(self, menu: QMenu) -> None:
        """Add the table commands to ``menu``; the ones that need a table are greyed out when
        the caret is not in one."""
        in_table = self.current_table() is not None
        menu.addAction("Insert table...\tCtrl+Shift+T").triggered.connect(lambda _=False: self.prompt_new_table())
        menu.addSeparator()
        entries = (
            ("Row above", lambda: self.table_insert_rows(below=False)),
            ("Row below", lambda: self.table_insert_rows(below=True)),
            ("Column left", lambda: self.table_insert_columns(right=False)),
            ("Column right", lambda: self.table_insert_columns(right=True)),
            None,
            ("Delete row", self.table_remove_rows),
            ("Delete column", self.table_remove_columns),
            ("Delete table", self.table_delete),
        )
        for entry in entries:
            if entry is None:
                menu.addSeparator()
                continue
            label, callback = entry
            action = menu.addAction(label)
            action.setEnabled(in_table)
            action.triggered.connect(lambda _=False, f=callback: f())
        menu.addSeparator()
        equal = menu.addAction("Equal column widths")
        equal.setEnabled(in_table)
        equal.triggered.connect(lambda _=False: self.table_equalize_columns())
        width_menu = menu.addMenu("Table width")
        width_menu.setEnabled(in_table)
        for percent in TABLE_WIDTH_CHOICES:
            width_menu.addAction(f"{percent} %").triggered.connect(
                lambda _=False, p=percent: self.table_set_width(p))
        select = menu.addAction("Select table")
        select.setEnabled(in_table)
        select.triggered.connect(lambda _=False: self.select_table())
        menu.addSeparator()
        below = menu.addAction("Go below the table\tCtrl+Enter")
        below.setEnabled(in_table)
        below.triggered.connect(lambda _=False: self.table_exit(below=True))
        above = menu.addAction("Go above the table\tCtrl+Shift+Enter")
        above.setEnabled(in_table)
        above.triggered.connect(lambda _=False: self.table_exit(below=False))

    def add_table_menu(self, menu: QMenu) -> None:
        """The right-click menu's "Table" entry."""
        self.fill_table_menu(menu.addMenu("Table"))

    # -- dragging the lines between columns ----------------------------------------------

    def _table_edges(self, table: QTextTable) -> List[float]:
        """Viewport x of the table's vertical lines: left edge, each line between columns, right
        edge. Taken from where the first row's text starts (Qt's own layout), less the cell
        padding and the border, so it is right whatever the column shares are."""
        fmt = table.format()
        inset = fmt.cellPadding() + 2 * fmt.border()
        columns = table.columns()
        edges = [self.cursorRect(table.cellAt(0, c).firstCursorPosition()).x() - inset for c in range(columns)]
        # right edge: the same total width Qt lays out (the text width less the document margin)
        text_width = self.viewport().width() - 3 * self.document().documentMargin()
        edges.append(edges[0] + text_width * self.table_width_percent(table) / 100.0)
        return [float(x) for x in edges]

    def _table_edge_at(self, point: QPointF) -> Optional[Tuple[QTextTable, int]]:
        """The (table, line number) under ``point`` (viewport coordinates), if it is close enough
        to grab. Line 0 is never grabbed; line ``columns`` is the right edge."""
        cursor = self.cursorForPosition(point.toPoint())
        table = cursor.currentTable()
        if table is None:
            probe = self.cursorForPosition((point - QPointF(EDGE_GRAB_PX + 1, 0)).toPoint())
            table = probe.currentTable()
        if table is None:
            return None
        edges = self._table_edges(table)
        for index in range(1, len(edges)):
            if abs(point.x() - edges[index]) <= EDGE_GRAB_PX:
                return table, index
        return None

    def _table_hover(self, point: QPointF) -> bool:
        """Show the resize cursor over a column line. True when it is shown."""
        if self._table_edge_at(point) is None:
            return False
        self.viewport().setCursor(Qt.CursorShape.SplitHCursor)
        return True

    def _begin_table_drag(self, point: QPointF) -> bool:
        hit = self._table_edge_at(point)
        if hit is None:
            return False
        table, index = hit
        edges = self._table_edges(table)
        first = table.cellAt(0, 0).firstCursorPosition()
        last = table.cellAt(table.rows() - 1, 0).lastCursorPosition()
        self._table_drag = {
            "start": table.firstPosition(),
            "edge": index,
            "edges": edges,
            "percents": self.table_column_percents(table),
            "table_percent": self.table_width_percent(table),
            "x": point.x(),
            "top": self.cursorRect(first).top() - 6,
            "bottom": self.cursorRect(last).bottom() + 6,
        }
        self.viewport().setCursor(Qt.CursorShape.SplitHCursor)
        self.viewport().update()
        return True

    def _update_table_drag(self, point: QPointF) -> None:
        drag = self._table_drag
        edges = drag["edges"]
        low = edges[drag["edge"] - 1] + 6
        drag["x"] = max(low, min(point.x(), self.viewport().width() - 2))
        if drag["edge"] < len(edges) - 1:           # a line between two columns stays between them
            drag["x"] = min(drag["x"], edges[drag["edge"] + 1] - 6)
        self.viewport().update()

    def _finish_table_drag(self) -> None:
        drag, self._table_drag = self._table_drag, None
        self.viewport().update()
        cursor = QTextCursor(self.document())
        cursor.setPosition(drag["start"])
        table = cursor.currentTable()
        if table is None:
            return
        edges, edge, x = drag["edges"], drag["edge"], drag["x"]
        percents = list(drag["percents"])
        if edge == len(edges) - 1:                    # the right edge: the table's width
            span = max(edges[-1] - edges[0], 1.0)
            wanted = drag["table_percent"] * (x - edges[0]) / span
            self.table_set_width_of(table, max(MIN_TABLE_PERCENT, min(100.0, wanted)), percents)
            return
        total = max(edges[-1] - edges[0], 1.0)
        delta = (x - edges[edge]) * 100.0 / total
        pair = percents[edge - 1] + percents[edge]
        left = max(MIN_COLUMN_PERCENT, min(pair - MIN_COLUMN_PERCENT, percents[edge - 1] + delta))
        percents[edge - 1], percents[edge] = left, pair - left
        self._set_column_percents(table, percents)

    def table_set_width_of(self, table: QTextTable, percent: float, columns: List[float]) -> None:
        fmt = table.format()
        fmt.setWidth(_percent(percent))
        fmt.setColumnWidthConstraints([_percent(w) for w in columns])
        table.setFormat(fmt)

    def _paint_table_guide(self) -> None:
        """The line that follows the pointer while a column line is being dragged."""
        drag = self._table_drag
        if drag is None:
            return
        painter = QPainter(self.viewport())
        accent = QColor(self._accent_color)
        painter.setPen(QPen(accent, 2))
        painter.drawLine(QPointF(drag["x"], drag["top"]), QPointF(drag["x"], drag["bottom"]))
        painter.end()
