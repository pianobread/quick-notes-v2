"""Editing in place must never touch a text position that does not exist.

Qt answers a bad ``QTextCursor.setPosition`` with the console line
``QTextCursor::setPosition: Position 'N' out of range`` (it does not raise), so these tests
listen to Qt's own message stream.  Each situation here used to print that line: an equation
that is the very last thing in the note, then removed, undone, or left while the note is swapped.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, qInstallMessageHandler
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from equations import renderer, resources
from equations.wysiwyg.fake_layout import FakeLayout
from tests.equation_fakes import FakeRaTeXBridge
from ui.editor import NoteEditor
from ui.inline_images import InlineImageHandler


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def fake_bridge(qt_app):
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


@pytest.fixture
def qt_messages():
    """Every message Qt prints while the test runs."""
    seen: list[str] = []
    previous = qInstallMessageHandler(lambda mode, context, message: seen.append(message))
    yield seen
    qInstallMessageHandler(previous)


def bad_positions(messages):
    return [m for m in messages if "out of range" in m]


@pytest.fixture
def editor(qt_app):
    ed = NoteEditor()
    ed.resize(640, 320)
    ed.set_equation_appearance("#202020", 16)
    ed._live_layout_provider = FakeLayout()
    ed.set_html("")
    ed.show()
    ed.setFocus()
    qt_app.processEvents()
    yield ed
    ed.close()


def note_ending_in_equation(editor, latex="a+b"):
    """A note whose last character is an equation (nothing typed after it)."""
    editor.setPlainText("text ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation(latex, cursor=cursor)
    QApplication.processEvents()
    editor.document().clearUndoRedoStacks()
    editor.setFocus()
    return editor.document().toPlainText().index("￼")


def press(editor, key, mods=Qt.NoModifier):
    QTest.keyClick(editor, key, mods)
    QApplication.processEvents()


# -- the probe itself --------------------------------------------------------------------------


def test_asking_about_a_position_that_does_not_exist_is_a_quiet_no(editor, qt_messages):
    note_ending_in_equation(editor)
    count = editor.document().characterCount()
    for position in (count - 1, count, count + 40, -1):
        assert InlineImageHandler.equation_format_at(editor.document(), position) is None
    assert bad_positions(qt_messages) == []


def test_the_last_character_of_the_note_is_still_found(editor, qt_messages):
    pos = note_ending_in_equation(editor)
    assert pos == editor.document().characterCount() - 2
    assert InlineImageHandler.equation_format_at(editor.document(), pos) is not None
    assert bad_positions(qt_messages) == []


# -- leaving an equation that ends the note -----------------------------------------------------


def test_a_new_equation_at_the_end_taken_back_with_escape(editor, qt_messages):
    editor.setPlainText("text ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.setTextCursor(cursor)
    editor.new_equation()
    assert editor.live_equation_active()
    press(editor, Qt.Key_Escape)
    assert not editor.live_equation_active()
    assert editor.document().toPlainText() == "text "
    assert bad_positions(qt_messages) == []


def test_emptying_the_last_equation_of_the_note(editor, qt_messages):
    pos = note_ending_in_equation(editor, "x")
    editor.begin_equation_edit(pos, caret="end")
    press(editor, Qt.Key_Backspace)
    press(editor, Qt.Key_Escape)
    assert not editor.live_equation_active()
    assert "￼" not in editor.document().toPlainText()
    assert bad_positions(qt_messages) == []


def test_walking_out_past_an_equation_that_ends_the_note(editor, qt_messages):
    pos = note_ending_in_equation(editor)
    editor.begin_equation_edit(pos, caret="end")
    press(editor, Qt.Key_Right)                      # off the end: the note's cursor is after it
    assert not editor.live_equation_active()
    assert editor.textCursor().position() == pos + 1
    assert bad_positions(qt_messages) == []


def test_escape_on_an_equation_that_ends_the_note(editor, qt_messages):
    pos = note_ending_in_equation(editor)
    editor.begin_equation_edit(pos, caret="end")
    press(editor, Qt.Key_Escape)
    assert editor.textCursor().position() == pos + 1
    assert bad_positions(qt_messages) == []


# -- the note changing under a live equation ------------------------------------------------------


def test_loading_a_shorter_note_while_an_equation_is_live(editor, qt_messages):
    pos = note_ending_in_equation(editor)
    editor.begin_equation_edit(pos, caret="end")
    editor.set_html("<p>x</p>")
    QApplication.processEvents()
    assert not editor.live_equation_active()
    assert bad_positions(qt_messages) == []


def test_clearing_the_note_under_a_live_equation_ends_the_session_quietly(editor, qt_messages):
    pos = note_ending_in_equation(editor)
    editor.begin_equation_edit(pos, caret="end")
    editor.clear()                                   # not via set_html: nothing told the session
    QApplication.processEvents()
    editor.to_html()                                 # autosave
    editor.hide()
    editor.show()
    assert bad_positions(qt_messages) == []
    assert not editor.live_equation_active()


def test_undoing_the_equation_away_while_it_is_live(editor, qt_messages):
    editor.setPlainText("text ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation("a", cursor=cursor)       # one undo step
    QApplication.processEvents()
    pos = editor.document().toPlainText().index("￼")
    editor.begin_equation_edit(pos, caret="end")
    editor.document().undo()                         # the toolbar / menu can do this
    QApplication.processEvents()
    editor.to_html()
    press(editor, Qt.Key_Escape)
    assert bad_positions(qt_messages) == []
