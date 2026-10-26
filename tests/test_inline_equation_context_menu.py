"""Right-clicking an equation that is part of a bigger selection gives the normal selection menu;
right-clicking an equation on its own (or one outside the selection) gives the equation's menu."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtGui import QTextCursor

from tests.test_inline_equation_boundaries import make_note  # noqa: F401
from tests.test_inline_equation_session import centre_of, editor, fake_bridge, qt_app  # noqa: F401


def texts(menu):
    return [a.text().replace("&", "").split("\t")[0] for a in menu.actions() if a.text()]


def select(editor, start, end):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)


def menu_at(editor, position):
    point = centre_of(editor, position)
    return editor.build_context_menu(point, editor.viewport().mapToGlobal(point))


def note(editor):
    first, second = make_note(editor, "alpha ", ("eq", "a+b"), " beta ", ("eq", "c+d"), " gamma")
    return first, second


def test_an_equation_inside_a_wider_selection_gets_the_selection_menu(editor):
    first, second = note(editor)
    select(editor, 2, len(editor.document().toPlainText()) - 2)      # text + both equations
    for position in (first, second):
        items = texts(menu_at(editor, position))
        assert "Copy" in items and "Select All" in items
        assert "Copy as Markdown ($...$)" in items
        assert "Delete Equation" not in items and "Edit in Window..." not in items


def test_a_selection_of_one_equation_and_text_still_gets_the_selection_menu(editor):
    first, _ = note(editor)
    select(editor, first - 3, first + 1)
    items = texts(menu_at(editor, first))
    assert "Copy" in items and "Delete Equation" not in items


def test_an_equation_alone_gets_its_own_menu(editor):
    first, _ = note(editor)
    for sel in (None, (first, first + 1)):
        if sel:
            select(editor, *sel)
        items = texts(menu_at(editor, first))
        assert "Edit in Window..." in items and "Delete Equation" in items
        assert "Select All" not in items


def test_an_equation_outside_the_selection_gets_its_own_menu(editor):
    first, second = note(editor)
    select(editor, 0, first)                                           # "alpha " only
    items = texts(menu_at(editor, second))
    assert "Delete Equation" in items and "Select All" not in items


def test_plain_text_with_no_selection_is_left_to_qt(editor):
    note(editor)
    cursor = editor.textCursor()
    cursor.clearSelection()
    editor.setTextCursor(cursor)
    assert editor.build_context_menu(QPoint(3, 5), editor.viewport().mapToGlobal(QPoint(3, 5))) is None
