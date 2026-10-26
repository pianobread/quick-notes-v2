"""Editing an equation in place: click in, type, leave -- through real key and mouse events.

Step 3 of inline editing.  Uses a real NoteEditor and the fake layout engine, so it runs
anywhere; the vertical-geometry checks that need the real engine are in test_inline_equation_live.
"""
import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFocusEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from equations import model as equation_model
from equations import renderer, resources
from equations.wysiwyg.fake_layout import FakeLayout
from tests.caret_ink import text_caret_comes_back, text_caret_painted
from tests.equation_fakes import FakeRaTeXBridge
from ui.editor import NoteEditor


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


@pytest.fixture(params=["fake", "real"])
def editor(qt_app, request):
    """Every test runs on the fake engine (anywhere) and on the real one (when it is available)."""
    if request.param == "real":
        renderer.set_bridge_factory(None)
        resources.clear_cache()
        if not (renderer.is_available() and renderer.layout_available()):
            pytest.skip("real RaTeX bridge with layout support not available")
    ed = NoteEditor()
    ed.resize(640, 320)
    ed.set_equation_appearance("#202020", 16)
    ed._live_layout_provider = FakeLayout() if request.param == "fake" else None
    ed.set_html("")
    ed.show()
    ed.setFocus()
    qt_app.processEvents()
    yield ed
    ed.close()


def build(editor, latex="a+b", before="before ", after=" after"):
    editor.setPlainText(before)
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation(latex, cursor=cursor)
    editor.textCursor().insertText(after)
    QApplication.processEvents()
    editor.document().clearUndoRedoStacks()
    editor.setFocus()
    return editor.document().toPlainText().index("￼")


def stored(editor, position):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(position)
    cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
    fmt = cursor.charFormat()
    if not fmt.isImageFormat():
        return None
    resource = equation_model.decode_equation_uri(fmt.toImageFormat().name())
    return resource.latex if resource else None


def centre_of(editor, position):
    """Viewport point in the middle of the (resting) equation at ``position``."""
    left, right = QTextCursor(editor.document()), QTextCursor(editor.document())
    left.setPosition(position)
    right.setPosition(position + 1)
    a, b = editor.cursorRect(left), editor.cursorRect(right)
    return QPoint((a.x() + b.x()) // 2, a.y() + a.height() // 2)


def click(editor, point, double=False):
    if double:
        QTest.mouseDClick(editor.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    else:
        QTest.mouseClick(editor.viewport(), Qt.LeftButton, Qt.NoModifier, point)
    QApplication.processEvents()


def type_(editor, text):
    QTest.keyClicks(editor, text)
    QApplication.processEvents()


# -- entering ---------------------------------------------------------------------------------


def test_clicking_an_equation_makes_it_live(editor):
    pos = build(editor)
    assert not editor.live_equation_active()
    click(editor, centre_of(editor, pos))
    assert editor.live_equation_active()
    assert editor.live_equation_position() == pos
    assert editor.live_equation_canvas().latex() == "a+b"
    assert not text_caret_painted(editor)  # the note's own caret is hidden
    assert not editor._image_handler.active_rect().isEmpty()
    assert editor.live_equation_canvas().is_focused()


def test_clicking_plain_text_does_not(editor):
    build(editor)
    click(editor, QPoint(8, 14))
    assert not editor.live_equation_active()
    assert text_caret_comes_back(editor)


def test_switched_off_means_the_old_behaviour(editor):
    pos = build(editor)
    editor.set_inline_equation_editing(False)
    click(editor, centre_of(editor, pos))
    assert not editor.live_equation_active()


def test_shift_click_still_selects_instead_of_editing(editor):
    pos = build(editor)
    QTest.mouseClick(editor.viewport(), Qt.LeftButton, Qt.ShiftModifier, centre_of(editor, pos))
    assert not editor.live_equation_active()


def test_where_you_click_decides_the_caret(editor):
    pos = build(editor, "abcdef")
    c = centre_of(editor, pos)
    # a first click goes in; further clicks inside move the caret
    click(editor, c)
    canvas = editor.live_equation_canvas()
    rect = editor._image_handler.active_rect()
    offset = editor._live_scroll_offset()
    y = int(rect.center().y() - offset.y())
    click(editor, QPoint(int(rect.left() + rect.width() * 0.1 - offset.x()), y))
    near_start = canvas.model.caret
    click(editor, QPoint(int(rect.left() + rect.width() * 0.9 - offset.x()), y))
    near_end = canvas.model.caret
    assert near_start < near_end
    assert editor.live_equation_active()              # still the same live equation


def test_drag_inside_selects(editor):
    pos = build(editor, "abcdef")
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    rect = editor._image_handler.active_rect()
    off = editor._live_scroll_offset()
    y = int(rect.center().y() - off.y())
    start = QPoint(int(rect.left() + 3 - off.x()), y)
    end = QPoint(int(rect.right() - 3 - off.x()), y)
    QTest.mousePress(editor.viewport(), Qt.LeftButton, Qt.NoModifier, start)
    QTest.mouseMove(editor.viewport(), end)
    QTest.mouseRelease(editor.viewport(), Qt.LeftButton, Qt.NoModifier, end)
    QApplication.processEvents()
    assert canvas.model.has_selection()
    assert editor.live_equation_active()


def test_double_click_inside_selects_not_the_dialog(editor):
    pos = build(editor, "abc")
    click(editor, centre_of(editor, pos))
    rect = editor._image_handler.active_rect()
    off = editor._live_scroll_offset()
    click(editor, QPoint(int(rect.center().x() - off.x()), int(rect.center().y() - off.y())), double=True)
    assert editor.equation_dialog is None
    assert editor.live_equation_active()


# -- typing -------------------------------------------------------------------------------------


def test_typing_goes_to_the_equation_not_the_text(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(len(canvas.model.text))
    text_before = editor.document().toPlainText()
    type_(editor, "+c")
    assert canvas.latex() == "a+b+c"
    assert editor.document().toPlainText() == text_before      # not a single character in the note
    assert stored(editor, pos) == "a+b"                          # the note itself is unchanged...
    editor.to_html()
    assert stored(editor, pos) == "a+b+c"                        # ...until it is saved


def test_the_text_reflows_while_typing(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(len(canvas.model.text))
    after = QTextCursor(editor.document())
    after.setPosition(pos + 1)
    x0 = editor.cursorRect(after).x()
    type_(editor, "+c+d+e")
    QApplication.processEvents()
    assert editor.cursorRect(after).x() > x0


def test_keys_the_equation_does_not_use_do_not_edit_the_note(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    before = editor.document().toPlainText()
    QTest.keyClick(editor, Qt.Key_F5)
    QTest.keyClick(editor, Qt.Key_B, Qt.ControlModifier)       # bold: the text, not the equation
    assert editor.document().toPlainText() == before
    assert editor.live_equation_active()


def test_enter_is_a_new_line_inside_the_equation(editor):
    pos = build(editor, "a")
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(1)
    blocks = editor.document().blockCount()
    QTest.keyClick(editor, Qt.Key_Return)
    assert editor.document().blockCount() == blocks            # no paragraph added to the note
    assert "\\\\" in editor.live_equation_canvas().latex() or "\n" in editor.live_equation_canvas().latex()


def test_undo_inside_the_equation_is_the_equations_own(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(len(canvas.model.text))
    type_(editor, "+c")
    assert canvas.latex() == "a+b+c"
    QTest.keyClick(editor, Qt.Key_Z, Qt.ControlModifier)
    assert canvas.latex() != "a+b+c"
    assert editor.live_equation_active()


# -- leaving ------------------------------------------------------------------------------------


def test_escape_keeps_the_edit_and_puts_the_cursor_after_it(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(len(canvas.model.text))
    type_(editor, "+c")
    QTest.keyClick(editor, Qt.Key_Escape)
    assert not editor.live_equation_active()
    assert stored(editor, pos) == "a+b+c"
    assert editor.textCursor().position() == pos + 1
    assert text_caret_comes_back(editor)  # the note's caret is back
    type_(editor, "X")                                          # typing carries on in the text
    assert editor.document().toPlainText().endswith("X after") or "X" in editor.document().toPlainText()
    assert editor.document().toPlainText().count("￼") == 1
    assert "equation://" not in editor.toPlainText()


def test_ctrl_enter_finishes_too(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(len(canvas.model.text))
    type_(editor, "z")
    QTest.keyClick(editor, Qt.Key_Return, Qt.ControlModifier)
    assert not editor.live_equation_active()
    assert stored(editor, pos) == "a+bz"


def test_clicking_the_text_leaves_and_writes_back(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(len(canvas.model.text))
    type_(editor, "+c")
    click(editor, QPoint(6, 14))
    assert not editor.live_equation_active()
    assert stored(editor, pos) == "a+b+c"
    assert editor.textCursor().position() <= 2                  # and the click did its usual job


def test_clicking_another_equation_moves_the_session(editor):
    pos = build(editor, "a+b", after=" and ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation("x^2", cursor=cursor)
    QApplication.processEvents()
    positions = [m.start() for m in re.finditer("￼", editor.document().toPlainText())]
    assert len(positions) == 2
    click(editor, centre_of(editor, positions[0]))
    editor.live_equation_canvas().model.set_caret(3)
    type_(editor, "!")
    click(editor, centre_of(editor, positions[1]))
    assert editor.live_equation_position() == positions[1]
    assert editor.live_equation_canvas().latex() == "x^2"
    assert stored(editor, positions[0]) == "a+b!"               # the first was written back


def test_emptying_an_equation_removes_it(editor):
    pos = build(editor, "ab")
    click(editor, centre_of(editor, pos))
    QTest.keyClick(editor, Qt.Key_A, Qt.ControlModifier)
    QTest.keyClick(editor, Qt.Key_Delete)
    assert editor.live_equation_canvas().latex() == ""
    QTest.keyClick(editor, Qt.Key_Escape)
    assert not editor.live_equation_active()
    assert "￼" not in editor.document().toPlainText()
    assert editor.document().toPlainText() == "before  after"


def test_nothing_changed_means_no_edit_and_no_undo_step(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    QTest.keyClick(editor, Qt.Key_Escape)
    assert stored(editor, pos) == "a+b"
    assert not editor.document().isUndoAvailable()


def test_invalid_latex_is_kept_as_typed(editor):
    pos = build(editor, "a")
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(1)
    type_(editor, r"\badcommand")
    QTest.keyClick(editor, Qt.Key_Escape)
    assert stored(editor, pos).startswith("a") and "badcommand" in stored(editor, pos)


def test_losing_focus_to_another_control_leaves_the_equation(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(3)
    type_(editor, "z")
    editor.focusOutEvent(QFocusEvent(QFocusEvent.Type.FocusOut, Qt.TabFocusReason))
    assert not editor.live_equation_active()
    assert stored(editor, pos) == "a+bz"


def test_the_window_losing_activation_keeps_it_live(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.focusOutEvent(QFocusEvent(QFocusEvent.Type.FocusOut, Qt.ActiveWindowFocusReason))
    assert editor.live_equation_active()
    assert not editor.live_equation_canvas().is_focused()
    editor.focusInEvent(QFocusEvent(QFocusEvent.Type.FocusIn, Qt.ActiveWindowFocusReason))
    assert editor.live_equation_canvas().is_focused()


# -- keeping the note safe and the undo history sane -------------------------------------------------


def test_saving_writes_the_edit_and_keeps_the_equation_live(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(3)
    type_(editor, "z")
    html = editor.to_html()
    assert editor.live_equation_active()
    assert editor.live_equation_position() == pos
    assert stored(editor, pos) == "a+bz"
    assert "equation://" in html
    type_(editor, "y")                                           # and editing carries on
    assert canvas.latex() == "a+bzy"


def test_saving_twice_without_changes_does_not_touch_the_note(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(3)
    type_(editor, "z")
    editor.to_html()
    changes = []
    editor.content_changed.connect(lambda: changes.append(1))
    editor.to_html()
    editor.to_html()
    assert changes == []


def test_hiding_the_window_saves_the_edit(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(3)
    type_(editor, "z")
    editor.hide()
    assert stored(editor, pos) == "a+bz"
    assert editor.live_equation_active()


def test_typing_asks_for_an_autosave(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(3)
    asked = []
    editor.content_changed.connect(lambda: asked.append(1))
    type_(editor, "z")
    assert asked


def test_one_undo_step_for_the_whole_session(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(3)
    type_(editor, "+c")
    editor.to_html()                                             # a save in the middle of editing
    type_(editor, "+d")
    editor.to_html()
    QTest.keyClick(editor, Qt.Key_Escape)
    assert stored(editor, pos) == "a+b+c+d"
    editor.undo()
    assert stored(editor, pos) == "a+b"                          # one Ctrl+Z undoes all of it
    assert editor.document().toPlainText() == "before ￼ after"
    editor.redo()
    assert stored(editor, pos) == "a+b+c+d"


def test_loading_another_note_drops_the_session_without_writing(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(3)
    type_(editor, "z")
    editor.set_html("<p>another note</p>")
    assert not editor.live_equation_active()
    assert editor.toPlainText() == "another note"
    assert text_caret_comes_back(editor)


def test_opening_the_window_ends_the_session_first(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(3)
    type_(editor, "z")
    editor.open_equation_dialog()
    try:
        assert not editor.live_equation_active()
        assert stored(editor, pos) == "a+bz"
    finally:
        editor.close_equation_dialog()


def test_right_click_leaves_the_equation(editor, monkeypatch):
    from PySide6.QtWidgets import QMenu
    monkeypatch.setattr(QMenu, "exec", lambda self, *a, **k: None)
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    editor.live_equation_canvas().model.set_caret(3)
    type_(editor, "z")
    QTest.mouseClick(editor.viewport(), Qt.RightButton, Qt.NoModifier, QPoint(6, 14))
    QApplication.processEvents()
    assert not editor.live_equation_active()
    assert stored(editor, pos) == "a+bz"


def test_edits_before_the_equation_while_live_do_not_lose_it(editor):
    pos = build(editor)
    click(editor, centre_of(editor, pos))
    canvas = editor.live_equation_canvas()
    canvas.model.set_caret(3)
    cursor = QTextCursor(editor.document())
    cursor.setPosition(0)
    cursor.insertText("hello ")                                 # e.g. a sync or script edits the note
    type_(editor, "z")
    QTest.keyClick(editor, Qt.Key_Escape)
    assert stored(editor, pos + 6) == "a+bz"


def test_scrolled_note_clicks_land_on_the_equation(editor):
    editor.setPlainText("\n".join(f"line {i}" for i in range(80)) + "\nbefore ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation("abcdef", cursor=cursor)
    editor.textCursor().insertText(" after")
    editor.verticalScrollBar().setValue(editor.verticalScrollBar().maximum())
    QApplication.processEvents()
    assert editor.verticalScrollBar().value() > 0
    pos = editor.document().toPlainText().index("￼")
    click(editor, centre_of(editor, pos))
    assert editor.live_equation_active()
    canvas = editor.live_equation_canvas()
    rect = editor._image_handler.active_rect()
    off = editor._live_scroll_offset()
    y = int(rect.center().y() - off.y())
    click(editor, QPoint(int(rect.left() + rect.width() * 0.1 - off.x()), y))
    a = canvas.model.caret
    click(editor, QPoint(int(rect.left() + rect.width() * 0.9 - off.x()), y))
    assert canvas.model.caret > a
    assert editor.live_equation_active()
