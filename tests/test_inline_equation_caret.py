"""Only one caret while editing in place: the equation's, never also the note's.

Seen on Windows: two blinking carets, one at the equation's left edge.  ``setCursorWidth(0)``
hides the note's caret at 100 % scale only; with 125 % / 150 % Qt draws a width-0 caret as a
one-pixel line.  These tests look at the painted pixels at a fractional scale.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent, QTextCursor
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


def test_the_check_itself_sees_a_caret_in_plain_text(editor):
    build(editor)
    put_cursor(editor, 6)                                # right after "before", beside a space
    assert text_caret_comes_back(editor)


def test_no_note_caret_while_an_equation_is_live(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    assert editor.live_equation_active()
    for _ in range(6):                                   # across both halves of the blink
        assert not text_caret_painted(editor)
        QTest.qWait(250)


def test_no_note_caret_after_walking_in_with_the_arrow_keys(editor):
    pos = build(editor)
    put_cursor(editor, pos)
    QTest.keyClick(editor, Qt.Key_Right)
    assert editor.live_equation_active()
    for _ in range(4):
        assert not text_caret_painted(editor)
        QTest.qWait(250)


def test_the_note_caret_returns_when_the_equation_is_left(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    QTest.keyClick(editor, Qt.Key_Escape)
    assert not editor.live_equation_active()
    assert text_caret_comes_back(editor)


def test_no_note_caret_after_the_window_is_deactivated_and_back(editor):
    """Qt tells its text control it has focus again when the window comes back."""
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    QApplication.sendEvent(editor, QFocusEvent(QEvent.FocusOut, Qt.ActiveWindowFocusReason))
    QApplication.sendEvent(editor, QFocusEvent(QEvent.FocusIn, Qt.ActiveWindowFocusReason))
    assert editor.live_equation_active()
    for _ in range(4):
        assert not text_caret_painted(editor)
        QTest.qWait(250)


def test_moving_to_another_equation_never_shows_the_note_caret(editor):
    first = build(editor, "a+b")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation("c", cursor=cursor)
    QApplication.processEvents()
    second = editor.document().toPlainText().rindex("￼")
    click(editor, centre_of(editor, first))
    click(editor, centre_of(editor, second))
    assert editor.live_equation_position() == second
    for _ in range(4):
        assert not text_caret_painted(editor)
        QTest.qWait(250)
