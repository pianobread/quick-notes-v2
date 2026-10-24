"""Walking in and out of equations with the arrow keys, starting one with Ctrl+Shift+E,
and resizing with Ctrl+= / Ctrl+- while editing.  Step 4 of inline editing."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextBlockFormat, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.caret_ink import text_caret_comes_back, text_caret_painted
from tests.test_inline_equation_session import (  # noqa: F401  (fixtures and helpers shared with step 3)
    build, centre_of, click, editor, fake_bridge, qt_app, stored, type_)


def put_cursor(editor, position):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(position)
    editor.setTextCursor(cursor)
    editor.setFocus()


def key(editor, k, mods=Qt.NoModifier):
    QTest.keyClick(editor, k, mods)
    QApplication.processEvents()


# -- in ----------------------------------------------------------------------------------------


def test_right_arrow_before_an_equation_walks_in_at_its_start(editor):
    pos = build(editor, "abc")
    put_cursor(editor, pos)
    key(editor, Qt.Key_Right)
    assert editor.live_equation_active() and editor.live_equation_position() == pos
    assert editor.live_equation_canvas().model.caret == 0
    assert not text_caret_painted(editor)


def test_left_arrow_after_an_equation_walks_in_at_its_end(editor):
    pos = build(editor, "abc")
    put_cursor(editor, pos + 1)
    key(editor, Qt.Key_Left)
    assert editor.live_equation_active() and editor.live_equation_position() == pos
    canvas = editor.live_equation_canvas()
    assert canvas.model.caret == len(canvas.model.text)


def test_arrows_elsewhere_are_ordinary(editor):
    pos = build(editor)
    put_cursor(editor, 1)
    key(editor, Qt.Key_Right)
    assert not editor.live_equation_active()
    assert editor.textCursor().position() == 2


def test_shift_arrow_selects_across_the_equation_instead(editor):
    pos = build(editor)
    put_cursor(editor, pos)
    key(editor, Qt.Key_Right, Qt.ShiftModifier)
    assert not editor.live_equation_active()
    assert editor.textCursor().selectionStart() == pos and editor.textCursor().selectionEnd() == pos + 1


def test_a_selection_is_collapsed_first_not_entered(editor):
    pos = build(editor)
    cursor = QTextCursor(editor.document())
    cursor.setPosition(pos - 2)
    cursor.setPosition(pos, QTextCursor.KeepAnchor)
    editor.setTextCursor(cursor)
    key(editor, Qt.Key_Right)
    assert not editor.live_equation_active()


def test_nothing_happens_when_editing_in_place_is_off(editor):
    pos = build(editor)
    editor.set_inline_equation_editing(False)
    put_cursor(editor, pos)
    key(editor, Qt.Key_Right)
    assert not editor.live_equation_active()
    assert editor.textCursor().position() == pos + 1


# -- out ---------------------------------------------------------------------------------------


def test_right_arrow_off_the_end_leaves_to_the_text_after_it(editor):
    pos = build(editor, "ab")
    put_cursor(editor, pos)
    key(editor, Qt.Key_Right)
    canvas = editor.live_equation_canvas()
    for _ in range(10):                       # more than enough to cross "ab"
        if not editor.live_equation_active():
            break
        key(editor, Qt.Key_Right)
    assert not editor.live_equation_active()
    assert editor.textCursor().position() == pos + 1
    assert text_caret_comes_back(editor)
    type_(editor, "X")
    assert editor.document().toPlainText() == "before ￼X after"


def test_left_arrow_off_the_start_leaves_to_the_text_before_it(editor):
    pos = build(editor, "ab")
    put_cursor(editor, pos + 1)
    key(editor, Qt.Key_Left)
    for _ in range(10):
        if not editor.live_equation_active():
            break
        key(editor, Qt.Key_Left)
    assert not editor.live_equation_active()
    assert editor.textCursor().position() == pos
    type_(editor, "X")
    assert editor.document().toPlainText() == "before X￼ after"


def test_arrows_walk_through_the_whole_note_without_a_gap(editor):
    pos = build(editor, "ab", before="xy", after="zw")
    put_cursor(editor, 0)
    seen = []
    for _ in range(30):
        key(editor, Qt.Key_Right)
        if editor.live_equation_active():
            seen.append("in")
        else:
            seen.append(editor.textCursor().position())
        if not editor.live_equation_active() and editor.textCursor().position() == len(editor.document().toPlainText()):
            break
    assert "in" in seen
    assert seen[-1] == len(editor.document().toPlainText())
    assert editor.document().toPlainText() == "xy￼zw"


def test_leaving_by_arrow_writes_the_edit_back(editor):
    pos = build(editor, "a")
    put_cursor(editor, pos)
    key(editor, Qt.Key_Right)
    editor.live_equation_canvas().model.set_caret(1)
    type_(editor, "+b")
    for _ in range(6):
        key(editor, Qt.Key_Right)
    assert not editor.live_equation_active()
    assert stored(editor, pos) == "a+b"


def test_shift_arrow_inside_selects_and_does_not_leave(editor):
    pos = build(editor, "ab")
    put_cursor(editor, pos)
    key(editor, Qt.Key_Right)
    for _ in range(6):
        key(editor, Qt.Key_Right, Qt.ShiftModifier)
    assert editor.live_equation_active()


def test_down_off_the_equation_carries_on_in_the_text(editor):
    editor.setPlainText("first ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.insert_equation("a", cursor=cursor)
    editor.textCursor().insertText("\nsecond line")
    QApplication.processEvents()
    pos = editor.document().toPlainText().index("￼")
    click(editor, centre_of(editor, pos))
    assert editor.live_equation_active()
    key(editor, Qt.Key_Down)
    assert not editor.live_equation_active()
    assert editor.textCursor().block().blockNumber() == 1


def test_up_off_the_equation_goes_to_the_line_above(editor):
    editor.setPlainText("first line\nsecond ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.insert_equation("a", cursor=cursor)
    QApplication.processEvents()
    pos = editor.document().toPlainText().index("￼")
    click(editor, centre_of(editor, pos))
    key(editor, Qt.Key_Up)
    assert not editor.live_equation_active()
    assert editor.textCursor().block().blockNumber() == 0


def _rtl(editor):
    cursor = QTextCursor(editor.document())
    fmt = QTextBlockFormat()
    fmt.setLayoutDirection(Qt.RightToLeft)
    cursor.select(QTextCursor.Document)
    cursor.mergeBlockFormat(fmt)


def test_right_to_left_paragraph_walks_the_visual_way(editor):
    pos = build(editor, "ab", before="مرحبا ", after=" مرحبا")
    _rtl(editor)
    QApplication.processEvents()
    # the equation sits to the left of the text that follows it: from the logical start we are
    # on its right edge, so "Left" steps in at the END of the maths
    put_cursor(editor, pos)
    key(editor, Qt.Key_Left)
    assert editor.live_equation_active()
    canvas = editor.live_equation_canvas()
    assert canvas.model.caret == len(canvas.model.text)
    # and running off the left end (Left again, at the start) leaves to the logical *after* side
    canvas.model.set_caret(0)
    key(editor, Qt.Key_Left)
    assert not editor.live_equation_active()
    assert editor.textCursor().position() == pos + 1


# -- Ctrl+Shift+E -------------------------------------------------------------------------------


def test_ctrl_shift_e_starts_an_empty_equation_in_place(editor):
    editor.setPlainText("sum is ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    editor.document().clearUndoRedoStacks()
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    assert editor.live_equation_active()
    assert editor.equation_dialog is None
    assert editor.live_equation_canvas().latex() == ""
    assert not editor._image_handler.active_rect().isEmpty()
    type_(editor, "x^2")
    key(editor, Qt.Key_Escape)
    pos = editor.document().toPlainText().index("￼")
    assert stored(editor, pos) == "x^{2}"   # as typed in the visual editor: a script group
    assert editor.document().toPlainText() == "sum is ￼"
    editor.undo()                                  # one step takes it all back
    assert editor.document().toPlainText() == "sum is "
    assert not editor.document().isUndoAvailable()


def test_an_empty_new_equation_leaves_no_trace(editor):
    editor.setPlainText("sum is ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    editor.document().clearUndoRedoStacks()
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    assert editor.live_equation_active()
    key(editor, Qt.Key_Escape)
    assert not editor.live_equation_active()
    assert editor.document().toPlainText() == "sum is "
    assert not editor.document().isUndoAvailable()          # not even an undo step
    assert text_caret_comes_back(editor)


def test_a_new_equation_cleared_again_leaves_no_trace_either(editor):
    editor.setPlainText("sum is ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    editor.document().clearUndoRedoStacks()
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    type_(editor, "x")
    key(editor, Qt.Key_A, Qt.ControlModifier)
    key(editor, Qt.Key_Delete)
    key(editor, Qt.Key_Escape)
    assert editor.document().toPlainText() == "sum is "


def test_the_empty_equation_can_be_seen(editor):
    editor.setPlainText("sum is ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.End)
    editor.setTextCursor(cursor)
    resting = editor.viewport().grab().toImage()
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    shown = editor.viewport().grab().toImage()
    rect = editor._image_handler.active_rect()
    off = editor._live_scroll_offset()
    painted = [(x, y) for y in range(shown.height()) for x in range(shown.width())
               if shown.pixel(x, y) != resting.pixel(x, y)]
    inside = [(x, y) for x, y in painted
              if rect.left() - 3 <= x + off.x() <= rect.right() + 3
              and rect.top() - 6 <= y + off.y() <= rect.bottom() + 6]
    assert rect.width() > 10 and rect.height() > 10
    assert len(inside) > 5                                  # a dashed box (and a caret), in its own slot


def test_selected_text_becomes_the_equation(editor):
    editor.setPlainText("so $x^2+1$ here")
    cursor = editor.textCursor()
    cursor.setPosition(3)
    cursor.setPosition(10, QTextCursor.KeepAnchor)
    assert cursor.selectedText() == "$x^2+1$"
    editor.setTextCursor(cursor)
    editor.document().clearUndoRedoStacks()
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    assert editor.live_equation_active()
    assert editor.live_equation_canvas().latex() == "x^2+1"       # delimiters stripped
    key(editor, Qt.Key_Escape)
    pos = editor.document().toPlainText().index("￼")
    assert stored(editor, pos) == "x^2+1"
    assert editor.document().toPlainText() == "so ￼ here"
    editor.undo()                                                   # the text comes back
    assert editor.document().toPlainText() == "so $x^2+1$ here"


def test_clearing_a_converted_selection_gives_the_text_back(editor):
    editor.setPlainText("so x^2 here")
    cursor = editor.textCursor()
    cursor.setPosition(3)
    cursor.setPosition(6, QTextCursor.KeepAnchor)
    editor.setTextCursor(cursor)
    editor.document().clearUndoRedoStacks()
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    key(editor, Qt.Key_A, Qt.ControlModifier)
    key(editor, Qt.Key_Delete)
    key(editor, Qt.Key_Escape)
    assert editor.document().toPlainText() == "so x^2 here"


def test_the_toolbar_button_starts_one_in_place(editor):
    from ui.editor_toolbar import EditorToolbar
    toolbar = EditorToolbar(editor)
    button = next(b for b in toolbar.findChildren(type(toolbar.findChildren(__import__("PySide6.QtWidgets").QtWidgets.QToolButton)[0]))
                  if b.text() == "∑")
    button.click()
    QApplication.processEvents()
    assert editor.live_equation_active()
    assert editor.equation_dialog is None


def test_without_in_place_editing_it_opens_the_window(editor):
    editor.set_inline_equation_editing(False)
    key(editor, Qt.Key_E, Qt.ControlModifier | Qt.ShiftModifier)
    try:
        assert editor.equation_dialog is not None
        assert not editor.live_equation_active()
    finally:
        editor.close_equation_dialog()


# -- size ----------------------------------------------------------------------------------------


def test_ctrl_plus_and_minus_resize_the_equation_being_edited(editor):
    pos = build(editor, "ab")
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    handler = editor._image_handler
    start_pt = canvas.font_point_size()
    w0 = handler.active_rect().width()
    type_(editor, "z")                                      # something unsaved: it must survive the resize
    key(editor, Qt.Key_Equal, Qt.ControlModifier)
    assert canvas.font_point_size() == pytest.approx(start_pt + 2.0)
    QApplication.processEvents()
    editor.viewport().repaint()
    assert handler.active_rect().width() > w0
    assert editor.live_equation_active()
    assert canvas.latex().endswith("z") or "z" in canvas.latex()
    assert "z" in stored(editor, pos)                       # written when the size was set
    key(editor, Qt.Key_Minus, Qt.ControlModifier)
    assert canvas.font_point_size() == pytest.approx(start_pt)
    assert not handler.has_explicit_size(handler.equation_format_at(editor.document(), pos))


def test_the_toolbar_size_buttons_resize_the_live_equation_too(editor):
    pos = build(editor, "ab")
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    before = canvas.font_point_size()
    editor.increase_font_size()
    assert canvas.font_point_size() == pytest.approx(before + 2.0)
    assert editor.live_equation_active()


def test_resizing_is_part_of_the_one_undo_step_or_its_own_and_never_breaks_the_text(editor):
    pos = build(editor, "ab")
    click(editor, centre_of(editor, pos))
    key(editor, Qt.Key_Equal, Qt.ControlModifier)
    key(editor, Qt.Key_Escape)
    assert editor.document().toPlainText() == "before ￼ after"
    while editor.document().isUndoAvailable():
        editor.undo()
    assert editor.document().toPlainText() == "before ￼ after"
    assert stored(editor, pos) == "ab"
