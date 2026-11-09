"""Tables in the note editor (ui/table_support.py): insert, rows and columns, widths, deleting,
moving in and out, saving, and the PDF."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QTextCursor, QTextLength, QTextTable
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from models.note import Note
from pdfexport import PdfExportOptions, compiler
from pdfexport.assets import AssetStore
from pdfexport.exporter import build_typst_source
from storage import content_rules
from ui.editor import NoteEditor
from ui.table_support import MAX_COLUMNS, MAX_ROWS, MIN_COLUMN_PERCENT, normalized

needs_typst = pytest.mark.skipif(not compiler.is_available(), reason="Typst is not installed")


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def editor(qt_app):
    ed = NoteEditor()
    ed.resize(640, 360)
    ed.set_html("")
    ed.show()
    ed.setFocus()
    qt_app.processEvents()
    yield ed
    ed.close()


def key(ed, k, mods=Qt.NoModifier):
    QTest.keyClick(ed, k, mods)
    QApplication.processEvents()


def tables(ed):
    return [f for f in ed.document().rootFrame().childFrames() if isinstance(f, QTextTable)]


def type_in(ed, row, col, text):
    cursor = tables(ed)[0].cellAt(row, col).firstCursorPosition()
    cursor.insertText(text)


def cell_text(table, row, col):
    cell = table.cellAt(row, col)
    cursor = cell.firstCursorPosition()
    cursor.setPosition(cell.lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
    return cursor.selectedText()


def at(ed, row, col):
    ed.setTextCursor(tables(ed)[0].cellAt(row, col).firstCursorPosition())


# -- insert --------------------------------------------------------------------------------------


def test_insert_makes_a_table_of_the_asked_size_with_the_caret_in_the_first_cell(editor):
    table = editor.insert_table(2, 4)
    assert (table.rows(), table.columns()) == (2, 4)
    assert editor.current_table() is not None
    assert table.cellAt(0, 0).firstCursorPosition().position() == editor.textCursor().position()
    assert editor.table_column_percents(table) == pytest.approx([25.0] * 4)
    assert editor.table_width_percent(table) == 100


def test_insert_clamps_the_size(editor):
    table = editor.insert_table(10_000, 10_000)
    assert (table.rows(), table.columns()) == (MAX_ROWS, MAX_COLUMNS)
    editor.set_html("")
    table = editor.insert_table(0, -3)
    assert (table.rows(), table.columns()) == (1, 1)


def test_insert_in_the_middle_of_text_keeps_both_halves_in_paragraphs_around_the_table(editor):
    editor.setPlainText("abcdef")
    cursor = editor.textCursor()
    cursor.setPosition(3)
    editor.setTextCursor(cursor)
    editor.insert_table(2, 2)
    text = editor.toPlainText()
    assert text.startswith("abc") and text.rstrip().endswith("def")
    # the caret can leave the table both ways and type there
    editor.table_exit(below=True)
    editor.insertPlainText("Z")
    assert "Zdef" in editor.toPlainText()
    editor.setTextCursor(tables(editor)[0].cellAt(0, 0).firstCursorPosition())
    editor.table_exit(below=False)
    editor.insertPlainText("Y")
    assert "abcY" in editor.toPlainText().replace(" ", "").replace("\n", "")


def test_insert_inside_a_table_adds_a_second_table_below_not_a_nested_one(editor):
    editor.insert_table(2, 2)
    editor.insert_table(1, 3)
    found = tables(editor)
    assert len(found) == 2
    assert (found[1].rows(), found[1].columns()) == (1, 3)
    assert editor.current_table().columns() == 3


def test_insert_is_one_undo_step(editor):
    editor.document().clearUndoRedoStacks()
    editor.insert_table(3, 3)
    editor.undo()
    assert tables(editor) == []


# -- rows and columns ----------------------------------------------------------------------------


def test_add_rows_above_and_below(editor):
    table = editor.insert_table(2, 2)
    type_in(editor, 0, 0, "a")
    type_in(editor, 1, 0, "b")
    at(editor, 0, 0)
    assert editor.table_insert_rows(below=True)
    assert table.rows() == 3 and cell_text(table, 0, 0) == "a" and cell_text(table, 1, 0) == ""
    assert editor.table_insert_rows(below=False)
    assert table.rows() == 4 and cell_text(table, 0, 0) == "" and cell_text(table, 1, 0) == "a"


def test_add_columns_keeps_the_shares_adding_up_to_a_hundred(editor):
    table = editor.insert_table(2, 3)
    at(editor, 0, 1)
    assert editor.table_insert_columns(right=True)
    assert table.columns() == 4
    shares = editor.table_column_percents(table)
    assert sum(shares) == pytest.approx(100.0) and len(shares) == 4
    assert editor.table_insert_columns(right=False)
    assert table.columns() == 5 and sum(editor.table_column_percents(table)) == pytest.approx(100.0)


def test_added_column_lands_on_the_side_asked(editor):
    table = editor.insert_table(1, 2)
    type_in(editor, 0, 0, "L")
    type_in(editor, 0, 1, "R")
    at(editor, 0, 0)
    editor.table_insert_columns(right=True)
    assert [cell_text(table, 0, c) for c in range(3)] == ["L", "", "R"]
    at(editor, 0, 0)
    editor.table_insert_columns(right=False)
    assert [cell_text(table, 0, c) for c in range(4)] == ["", "L", "", "R"]


def test_selected_rows_are_deleted_together_and_the_caret_stays_in_the_table(editor):
    table = editor.insert_table(4, 2)
    for r in range(4):
        type_in(editor, r, 0, str(r))
    cursor = table.cellAt(1, 0).firstCursorPosition()
    cursor.setPosition(table.cellAt(2, 1).lastCursorPosition().position(), QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    assert editor.table_remove_rows()
    assert table.rows() == 2 and cell_text(table, 0, 0) == "0" and cell_text(table, 1, 0) == "3"
    assert editor.current_table() is not None


def test_delete_column_rebalances_the_widths(editor):
    table = editor.insert_table(2, 4)
    at(editor, 0, 1)
    assert editor.table_remove_columns()
    assert table.columns() == 3
    assert editor.table_column_percents(table) == pytest.approx([100 / 3] * 3)
    assert len(table.format().columnWidthConstraints()) == 3


def test_deleting_the_only_row_or_column_deletes_the_table(editor):
    editor.insert_table(1, 3)
    editor.setPlainText  # (the table is the whole point; text is not touched)
    assert editor.table_remove_rows()
    assert tables(editor) == []
    editor.insert_table(3, 1)
    assert editor.table_remove_columns()
    assert tables(editor) == []


def test_delete_table_removes_it_and_leaves_the_text_around_it(editor):
    editor.setPlainText("top")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.setTextCursor(cursor)
    editor.insert_table(2, 2)
    type_in(editor, 0, 0, "gone")
    editor.table_delete()
    assert tables(editor) == []
    assert "gone" not in editor.toPlainText() and "top" in editor.toPlainText()
    editor.insertPlainText("x")          # the caret is somewhere you can type
    assert "x" in editor.toPlainText()


def test_commands_do_nothing_outside_a_table(editor):
    editor.setPlainText("plain")
    assert not editor.table_insert_rows()
    assert not editor.table_insert_columns()
    assert not editor.table_remove_rows()
    assert not editor.table_remove_columns()
    assert not editor.table_delete()
    assert not editor.table_exit()
    assert not editor.table_next_cell()
    assert editor.toPlainText() == "plain"


def test_row_and_column_changes_are_undoable(editor):
    table = editor.insert_table(2, 2)
    editor.document().clearUndoRedoStacks()
    at(editor, 0, 0)
    editor.table_insert_columns()
    assert table.columns() == 3
    editor.undo()
    assert table.columns() == 2


# -- sizes ---------------------------------------------------------------------------------------


def test_table_width_choices_and_equal_columns(editor):
    table = editor.insert_table(2, 3)
    editor.table_set_width(50)
    assert editor.table_width_percent(table) == 50
    assert editor.table_column_percents(table) == pytest.approx([100 / 3] * 3)
    editor.table_set_width(1)            # clamped, never invisible
    assert editor.table_width_percent(table) >= 10
    editor.table_set_width(500)
    assert editor.table_width_percent(table) == 100
    editor._set_column_percents(table, [10, 20, 70])
    editor.table_equalize_columns()
    assert editor.table_column_percents(table) == pytest.approx([100 / 3] * 3)


def test_normalized():
    assert normalized([1, 1]) == [50, 50]
    assert normalized([0, 0, 0]) == pytest.approx([100 / 3] * 3)
    assert normalized([]) == []


def test_a_table_without_recorded_widths_counts_as_equal_columns(editor):
    editor.set_html("<p>x</p><table border=1><tr><td>a</td><td>b</td></tr></table><p>y</p>")
    table = tables(editor)[0]
    assert editor.table_column_percents(table) == pytest.approx([50, 50])
    assert editor.table_width_percent(table) == 100


def drag(editor, table, edge, to_x):
    """Press on column line ``edge``, move to ``to_x`` and release, with real mouse events."""
    edges = editor._table_edges(table)
    y = int(editor.cursorRect(table.cellAt(0, 0).firstCursorPosition()).center().y())
    viewport = editor.viewport()
    QTest.mousePress(viewport, Qt.LeftButton, Qt.NoModifier, QPointF(edges[edge], y).toPoint())
    QTest.mouseMove(viewport, QPointF(to_x, y).toPoint())
    QApplication.processEvents()
    QTest.mouseRelease(viewport, Qt.LeftButton, Qt.NoModifier, QPointF(to_x, y).toPoint())
    QApplication.processEvents()


def test_the_column_lines_match_where_qt_draws_them(editor):
    """The grab zone must sit on the drawn line: compare with the pixels."""
    editor.setStyleSheet("QTextEdit { background: white; color: black; }")
    table = editor.insert_table(3, 3)
    editor._set_column_percents(table, [20, 30, 50])
    for r in range(3):
        for c in range(3):
            table.cellAt(r, c).firstCursorPosition().insertText("x")
    QApplication.processEvents()
    editor.repaint()
    image = editor.viewport().grab().toImage()
    y = int(editor.cursorRect(table.cellAt(1, 0).firstCursorPosition()).center().y())
    dark = [x for x in range(image.width()) if image.pixelColor(x, y).red() < 200 and image.pixelColor(x, y).alpha() > 0]
    edges = editor._table_edges(table)
    for guess in edges:                   # a drawn line within a few pixels of every guessed one
        assert any(abs(guess - x) <= 2 for x in dark), (edges, dark)


def test_dragging_a_line_between_columns_moves_width_from_one_to_the_other(editor):
    table = editor.insert_table(2, 2)
    editor.document().clearUndoRedoStacks()
    edges = editor._table_edges(table)
    drag(editor, table, 1, edges[1] + 60)
    left, right = editor.table_column_percents(table)
    assert left > 55 and right < 45 and left + right == pytest.approx(100.0)
    editor.undo()                         # one drag is one undo step
    assert editor.table_column_percents(table) == pytest.approx([50, 50])


def test_a_dragged_line_cannot_squash_a_column_away(editor):
    table = editor.insert_table(2, 3)
    edges = editor._table_edges(table)
    drag(editor, table, 1, edges[2] + 400)
    shares = editor.table_column_percents(table)
    assert min(shares) >= MIN_COLUMN_PERCENT - 1e-6
    assert sum(shares) == pytest.approx(100.0)


def test_dragging_the_right_edge_changes_the_table_width(editor):
    table = editor.insert_table(2, 2)
    edges = editor._table_edges(table)
    drag(editor, table, 2, edges[0] + (edges[2] - edges[0]) / 2)
    assert 40 <= editor.table_width_percent(table) <= 60
    assert editor.table_column_percents(table) == pytest.approx([50, 50])


def hover(editor, x, y):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    point = QPointF(x, y)
    editor.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, point, editor.mapToGlobal(point), Qt.NoButton,
                                      Qt.NoButton, Qt.NoModifier))


def test_pointer_over_a_column_line_shows_the_resize_cursor(editor):
    table = editor.insert_table(2, 3)
    edges = editor._table_edges(table)
    y = float(editor.cursorRect(table.cellAt(0, 0).firstCursorPosition()).center().y())
    hover(editor, edges[1], y)
    assert editor.viewport().cursor().shape() == Qt.SplitHCursor
    hover(editor, (edges[1] + edges[2]) / 2, y)
    assert editor.viewport().cursor().shape() != Qt.SplitHCursor


# -- moving --------------------------------------------------------------------------------------


def test_tab_and_shift_tab_walk_the_cells_in_reading_order(editor):
    table = editor.insert_table(2, 2)
    key(editor, Qt.Key_Tab)
    assert table.cellAt(editor.textCursor()).row() == 0 and table.cellAt(editor.textCursor()).column() == 1
    key(editor, Qt.Key_Tab)
    assert (table.cellAt(editor.textCursor()).row(), table.cellAt(editor.textCursor()).column()) == (1, 0)
    key(editor, Qt.Key_Backtab, Qt.ShiftModifier)
    assert (table.cellAt(editor.textCursor()).row(), table.cellAt(editor.textCursor()).column()) == (0, 1)
    key(editor, Qt.Key_Tab, Qt.ShiftModifier)
    assert (table.cellAt(editor.textCursor()).row(), table.cellAt(editor.textCursor()).column()) == (0, 0)


def test_tab_in_the_last_cell_adds_a_row(editor):
    table = editor.insert_table(2, 2)
    at(editor, 1, 1)
    key(editor, Qt.Key_Tab)
    assert table.rows() == 3
    cell = table.cellAt(editor.textCursor())
    assert (cell.row(), cell.column()) == (2, 0)


def test_tab_in_a_table_never_types_a_tab_character(editor):
    editor.insert_table(1, 2)
    key(editor, Qt.Key_Tab)
    assert "\t" not in editor.toPlainText()


def test_tab_outside_a_table_is_unchanged(editor):
    editor.setPlainText("a")
    key(editor, Qt.Key_Tab)
    assert editor.current_table() is None


def test_shift_tab_in_the_first_cell_goes_out_above(editor):
    editor.setPlainText("top")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.setTextCursor(cursor)
    editor.insert_table(2, 2)
    key(editor, Qt.Key_Backtab, Qt.ShiftModifier)
    assert editor.current_table() is None


def test_ctrl_enter_leaves_below_and_ctrl_shift_enter_above(editor):
    editor.insert_table(2, 2)
    key(editor, Qt.Key_Return, Qt.ControlModifier)
    assert editor.current_table() is None
    editor.insertPlainText("below")
    assert editor.toPlainText().rstrip().endswith("below")
    editor.setTextCursor(tables(editor)[0].cellAt(0, 0).firstCursorPosition())
    key(editor, Qt.Key_Return, Qt.ControlModifier | Qt.ShiftModifier)
    assert editor.current_table() is None
    editor.insertPlainText("above")
    assert editor.toPlainText().lstrip().startswith("above")


def test_plain_enter_in_a_cell_stays_in_the_cell(editor):
    table = editor.insert_table(2, 2)
    editor.insertPlainText("a")
    key(editor, Qt.Key_Return)
    editor.insertPlainText("b")
    assert editor.current_table() is table or editor.current_table() is not None
    assert cell_text(table, 0, 0).replace(" ", "\n") == "a\nb"


def test_the_arrow_keys_walk_out_of_a_table_at_its_edges(editor):
    editor.setPlainText("top")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.setTextCursor(cursor)
    table = editor.insert_table(2, 2)
    at(editor, 1, 1)
    for _ in range(4):
        key(editor, Qt.Key_Down)
    assert editor.current_table() is None
    at(editor, 0, 0)
    for _ in range(4):
        key(editor, Qt.Key_Up)
    assert editor.current_table() is None


def test_a_note_that_starts_with_a_table_can_be_left_upward(editor):
    editor.set_html("<table border=1><tr><td>a</td><td>b</td></tr></table><p>after</p>")
    at(editor, 0, 0)
    assert editor.table_exit(below=False)
    editor.insertPlainText("new first line")
    assert editor.toPlainText().startswith("new first line")


def test_a_note_that_ends_with_a_table_can_be_left_downward(editor):
    editor.set_html("<p>x</p><table border=1><tr><td>a</td></tr></table>")
    at(editor, 0, 0)
    assert editor.table_exit(below=True)
    editor.insertPlainText("tail")
    assert editor.toPlainText().rstrip().endswith("tail")


def test_two_tables_in_a_row_keep_a_paragraph_between_them_when_leaving(editor):
    editor.set_html("<table border=1><tr><td>a</td></tr></table><table border=1><tr><td>b</td></tr></table>")
    at(editor, 0, 0)
    assert editor.table_exit(below=True)
    assert editor.current_table() is None
    editor.insertPlainText("between")
    assert len(tables(editor)) == 2 and "between" in editor.toPlainText()


# -- selection, clipboard-free -------------------------------------------------------------------


def test_select_table_selects_every_cell(editor):
    table = editor.insert_table(2, 3)
    assert editor.select_table()
    assert editor.textCursor().selectedTableCells() == (0, 2, 0, 3)
    editor.textCursor().removeSelectedText()
    assert tables(editor) == [table] or len(tables(editor)) == 1   # clearing the cells keeps the table


# -- saving --------------------------------------------------------------------------------------


def test_table_survives_save_and_reload_with_its_sizes(editor):
    table = editor.insert_table(2, 3)
    type_in(editor, 0, 1, "hello")
    editor._set_column_percents(table, [20, 30, 50])
    editor.table_set_width(75)
    html = editor.to_html()
    other = NoteEditor()
    other.set_html(html)
    back = tables(other)[0]
    assert (back.rows(), back.columns()) == (2, 3)
    assert cell_text(back, 0, 1) == "hello"
    assert other.table_column_percents(back) == pytest.approx([20, 30, 50])
    assert other.table_width_percent(back) == 75
    assert other.to_html().count("<table") == 1
    other.close()


def test_loading_a_note_does_not_leave_an_undo_step(editor):
    editor.set_html("<table border=1><tr><td>a</td></tr></table>")
    assert not editor.document().isUndoAvailable()


def test_a_note_holding_only_an_empty_table_is_not_blank(editor):
    editor.insert_table(2, 2)
    html = editor.to_html()
    assert "<table" in html
    assert not content_rules.is_blank(html, editor.toPlainText())
    assert content_rules.has_embedded_object(html)


def test_plain_text_of_a_table_holds_its_cell_text_so_search_finds_it(editor):
    editor.insert_table(2, 2)
    type_in(editor, 1, 1, "needle")
    assert "needle" in editor.toPlainText()


# -- menus ---------------------------------------------------------------------------------------


def test_right_click_in_a_cell_offers_the_table_commands_for_that_cell(editor):
    table = editor.insert_table(3, 3)
    at(editor, 0, 0)
    target = editor.cursorRect(table.cellAt(2, 2).firstCursorPosition()).center()
    menu = editor.build_context_menu(target, editor.mapToGlobal(target))
    assert menu is not None
    sub = next(a.menu() for a in menu.actions() if a.menu() is not None and a.text() == "Table")
    labels = [a.text().split("\t")[0] for a in sub.actions() if a.text()]
    assert {"Row above", "Row below", "Column left", "Column right", "Delete row", "Delete column",
            "Delete table"} <= set(labels)
    assert all(a.isEnabled() for a in sub.actions() if a.text() in ("Row above", "Delete table"))
    cell = table.cellAt(editor.textCursor())
    assert (cell.row(), cell.column()) == (2, 2)          # the click chose the cell
    next(a for a in sub.actions() if a.text() == "Delete row").trigger()
    assert table.rows() == 2


def test_right_click_outside_a_table_has_no_table_menu(editor):
    editor.setPlainText("plain")
    menu = editor.build_context_menu(editor.cursorRect(editor.textCursor()).center(), editor.mapToGlobal(editor.rect().center()))
    assert menu is None


def test_the_fill_menu_greys_out_table_commands_outside_a_table(editor):
    from PySide6.QtWidgets import QMenu
    menu = QMenu()
    editor.setPlainText("plain")
    editor.fill_table_menu(menu)
    by_label = {a.text().split("\t")[0]: a for a in menu.actions() if a.text()}
    assert by_label["Insert table..."].isEnabled()
    assert not by_label["Row below"].isEnabled() and not by_label["Delete table"].isEnabled()
    editor.insert_table(2, 2)
    menu.clear()
    editor.fill_table_menu(menu)
    by_label = {a.text().split("\t")[0]: a for a in menu.actions() if a.text()}
    assert by_label["Row below"].isEnabled()


def test_the_insert_menu_has_a_table_entry_whose_commands_follow_the_caret(editor):
    from PySide6.QtWidgets import QToolButton
    from ui.editor_toolbar import EditorToolbar
    toolbar = EditorToolbar(editor)
    (insert,) = [b for b in toolbar.findChildren(QToolButton) if b.text() == "Insert"]
    assert [a.text() for a in insert.menu().actions()][:2] == ["Image...", "Table"]
    assert not [b for b in toolbar.findChildren(QToolButton) if b.accessibleName() == "Table"]   # not a bar button
    labels = lambda: {a.text().split("\t")[0]: a for a in toolbar._table_menu.actions() if a.text()}   # noqa: E731
    editor.setPlainText("x")
    toolbar._table_menu.aboutToShow.emit()
    assert labels()["Insert table..."].isEnabled() and not labels()["Row below"].isEnabled()
    editor.insert_table(2, 2)
    toolbar._table_menu.aboutToShow.emit()
    assert labels()["Row below"].isEnabled()
    toolbar.apply_icons("#ffffff")
    assert not toolbar._table_menu.menuAction().icon().isNull()


def test_the_table_icon_is_a_grid_in_a_frame():
    from ui import icons
    assert icons.has_icon("table")
    image = icons.load_icon("table", "#000000", 24).pixmap(24, 24).toImage()
    assert image.pixelColor(6, 10).alpha() > 0 and image.pixelColor(9, 15).alpha() > 0   # a rule and a column line
    assert image.pixelColor(12, 12).alpha() == 0                                       # an empty cell


def test_table_lines_use_the_themed_colour_and_follow_a_theme_change(editor):
    table = editor.insert_table(2, 2)
    editor.set_table_line_color("#c0c0c0")
    assert table.format().borderBrush().color().name() == "#c0c0c0"
    other = editor.insert_table(1, 1)
    assert other.format().borderBrush().color().name() == "#c0c0c0"      # new tables start with it
    html = editor.to_html()
    editor.set_table_line_color("#303030")
    editor.set_html(html)                                                  # an old note under a new theme
    assert all(t.format().borderBrush().color().name() == "#303030" for t in tables(editor))
    assert not editor.document().isUndoAvailable()


def test_ctrl_shift_t_asks_for_a_size_and_inserts(editor, monkeypatch):
    from ui import table_dialog
    monkeypatch.setattr(table_dialog.TableSizeDialog, "exec", lambda self: (self._rows.setValue(2), self._columns.setValue(5), self.accept(), 1)[-1])
    key(editor, Qt.Key_T, Qt.ControlModifier | Qt.ShiftModifier)
    found = tables(editor)
    assert len(found) == 1 and (found[0].rows(), found[0].columns()) == (2, 5)


def test_cancelling_the_size_window_inserts_nothing(editor, monkeypatch):
    from ui import table_dialog
    monkeypatch.setattr(table_dialog.TableSizeDialog, "exec", lambda self: (self.reject(), 0)[-1])
    editor.prompt_new_table()
    assert tables(editor) == []


# -- PDF -----------------------------------------------------------------------------------------


def _note(html):
    now = datetime(2026, 11, 8)
    return Note(1, f"<html><body style=\" font-family:'Segoe UI'; font-size:13pt;\">{html}</body></html>", "t", now, now)


def _typst(html):
    warnings = []
    return build_typst_source([_note(html)], PdfExportOptions().clamped(), AssetStore(), warnings)


def test_pdf_uses_the_column_shares_and_the_table_width(editor):
    table = editor.insert_table(2, 3)
    editor._set_column_percents(table, [20, 30, 50])
    editor.table_set_width(50)
    source = _typst(editor.to_html())
    assert "columns: (20.000fr, 30.000fr, 50.000fr,)" in source
    assert "#block(width: 50.00%)[#table(" in source


def test_pdf_of_a_full_width_even_table_is_as_before():
    source = _typst("<table border=\"1\"><tr><td>c1</td><td>c2</td></tr></table>")
    assert "columns: (1fr,) * 2" in source and "#block(width" not in source


@needs_typst
def test_a_note_with_a_resized_table_exports_to_a_pdf(editor):
    from pdfexport import export_notes_to_pdf_bytes
    table = editor.insert_table(3, 2)
    type_in(editor, 0, 0, "name")
    type_in(editor, 0, 1, "value")
    editor._set_column_percents(table, [30, 70])
    editor.table_set_width(75)
    result = export_notes_to_pdf_bytes([_note(editor.to_html())])
    assert result.pdf_bytes.startswith(b"%PDF") and not result.warnings
    from io import BytesIO
    from pypdf import PdfReader
    text = PdfReader(BytesIO(result.pdf_bytes)).pages[0].extract_text()
    assert "name" in text and "value" in text
