"""Walking along the edges of an equation with the arrow keys: Left/Right/Up/Down at the start and
end of a note, between lines, and between two equations.

Regression: with a note ``text / blank line / equation / blank line / text``, pressing Left twice
from just left of the equation did not reach the blank line.  The second press walked into the
*same* equation again (live at the paragraph break in front of it, not at the equation), so the
caret then crawled backwards through every caret stop of the equation -- 6 presses for a fraction,
56 for a long formula.  Cause: ``InlineImageHandler.equation_format_at`` asked Qt for the format of
the one-character selection ``(p, p + 1)``; when ``p + 1`` starts a paragraph Qt describes the
character *after* the selection, so the paragraph break in front of an equation counted as that
equation.  The same mistake sent Right from the end of the line above into the equation too.

Every test runs on the fake engine and, when available, the real one (see ``editor`` fixture).
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.test_inline_equation_session import (  # noqa: F401  (fixtures shared with the other inline tests)
    editor, fake_bridge, qt_app, stored)

OBJECT = "￼"
FRACTION = r"\frac{a}{b}"
LONG = r"\text{roots of quadratic function = }\frac{-b \; \pm \;\sqrt{b^{2}-4ac}}{2a}"


def make_note(editor, *parts):
    """Build a note from strings and ``("eq", latex)`` tuples; returns the equation positions."""
    editor.setPlainText("")
    for part in parts:
        cursor = editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        editor.setTextCursor(cursor)
        if isinstance(part, tuple):
            editor.insert_equation(part[1], cursor=cursor)
        else:
            editor.textCursor().insertText(part)
    QApplication.processEvents()
    editor.document().clearUndoRedoStacks()
    editor.setFocus()
    text = editor.document().toPlainText()
    return [i for i, ch in enumerate(text) if ch == OBJECT]


def put_cursor(editor, position):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(position)
    editor.setTextCursor(cursor)
    editor.setFocus()


def press(editor, k, times=1):
    for _ in range(times):
        QTest.keyClick(editor, k)
        QApplication.processEvents()


def at(editor):
    return editor.textCursor().position()


def caret(editor):
    return editor.live_equation_canvas().model.caret


def example(editor, latex=FRACTION):
    """``inline equation test`` / blank line / equation / blank line / ``next test``."""
    (pos,) = make_note(editor, "inline equation test\n\n", ("eq", latex), "\n\nnext test")
    assert editor.document().toPlainText() == f"inline equation test\n\n{OBJECT}\n\nnext test"
    return pos


# -- the reported bug -------------------------------------------------------------------------


@pytest.mark.parametrize("latex", [FRACTION, LONG], ids=["fraction", "long formula"])
def test_left_twice_from_inside_the_start_reaches_the_line_above(editor, latex):
    pos = example(editor, latex)
    assert editor.begin_equation_edit(pos, caret="start")
    assert caret(editor) == 0

    press(editor, Qt.Key_Left)                       # leaves the equation on its left side
    assert not editor.live_equation_active()
    assert at(editor) == pos

    press(editor, Qt.Key_Left)                       # the very next press is an ordinary one
    assert not editor.live_equation_active()
    assert at(editor) == pos - 1                     # the blank line above
    assert editor.live_equation_canvas() is None

    press(editor, Qt.Key_Left)
    assert not editor.live_equation_active()
    assert at(editor) == pos - 2                     # end of "inline equation test"


def test_left_from_just_before_the_equation_is_an_ordinary_step(editor):
    pos = example(editor)
    put_cursor(editor, pos)
    press(editor, Qt.Key_Left)
    assert not editor.live_equation_active()
    assert at(editor) == pos - 1


def test_the_equation_text_is_untouched_by_all_this(editor):
    pos = example(editor, LONG)
    editor.begin_equation_edit(pos, caret="start")
    press(editor, Qt.Key_Left, 3)
    assert stored(editor, pos) == LONG
    assert editor.document().toPlainText() == f"inline equation test\n\n{OBJECT}\n\nnext test"


def test_a_paragraph_break_is_never_reported_as_an_equation(editor):
    pos = example(editor)
    handler = editor._image_handler
    document = editor.document()
    assert handler.equation_format_at(document, pos) is not None       # the equation itself
    for other in range(document.characterCount()):
        if other != pos:
            assert handler.equation_format_at(document, other) is None, other


# -- the mirror image: Right ---------------------------------------------------------------


def test_right_from_the_line_above_steps_down_first_and_enters_next(editor):
    pos = example(editor)
    put_cursor(editor, pos - 1)                       # the blank line above
    press(editor, Qt.Key_Right)
    assert not editor.live_equation_active()          # used to go live one position too early
    assert at(editor) == pos
    press(editor, Qt.Key_Right)
    assert editor.live_equation_active() and editor.live_equation_position() == pos
    assert caret(editor) == 0


@pytest.mark.parametrize("latex", [FRACTION, LONG], ids=["fraction", "long formula"])
def test_right_twice_from_inside_the_end_reaches_the_line_below(editor, latex):
    pos = example(editor, latex)
    assert editor.begin_equation_edit(pos, caret="end")
    press(editor, Qt.Key_Right)
    assert not editor.live_equation_active() and at(editor) == pos + 1
    press(editor, Qt.Key_Right)
    assert not editor.live_equation_active() and at(editor) == pos + 2
    press(editor, Qt.Key_Right)
    assert not editor.live_equation_active() and at(editor) == pos + 3


def test_up_and_down_inside_a_fraction_move_between_its_parts(editor):
    pos = example(editor)
    editor.begin_equation_edit(pos, caret="start")
    before = caret(editor)
    press(editor, Qt.Key_Down)                        # numerator -> denominator, still this equation
    assert editor.live_equation_active() and editor.live_equation_position() == pos
    assert caret(editor) != before


def _walk(editor, pos, key, start, stop, limit=200):
    """Press ``key`` until the note's caret reaches ``stop`` with no live equation; returns the
    presses used.  The equation may only ever be live at ``pos``."""
    put_cursor(editor, start)
    for presses in range(1, limit):
        press(editor, key)
        if editor.live_equation_active():
            assert editor.live_equation_position() == pos
        elif at(editor) == stop:
            return presses
    raise AssertionError(f"never reached {stop}; caret at {at(editor)}")


def test_walking_through_the_whole_note_enters_the_equation_once_each_way(editor):
    """Every press either moves the note's caret or a caret stop inside *the* equation -- never a
    second entry, never a stall.  The fraction has a fixed number of stops: the way right and the
    way left cost the same, and a line of text costs one press per character."""
    pos = example(editor)
    end = len(editor.document().toPlainText())
    right = _walk(editor, pos, Qt.Key_Right, 0, end)
    editor.end_equation_edit()
    left = _walk(editor, pos, Qt.Key_Left, end, 0)
    editor.end_equation_edit()
    stops = right - end                               # presses beyond one-per-character
    assert 0 < stops < 20                             # bounded by the fraction's own stops
    assert left == right


def test_a_long_formula_is_walked_in_a_bounded_number_of_presses(editor):
    pos = example(editor, LONG)
    editor.begin_equation_edit(pos, caret="start")
    presses = 0
    while editor.live_equation_active():
        press(editor, Qt.Key_Left)
        presses += 1
        assert presses < 5                            # out in one press, from the start
    assert at(editor) == pos
    press(editor, Qt.Key_Left)                        # not the 56 presses of the bug
    assert not editor.live_equation_active() and at(editor) == pos - 1


# -- Up / Down ---------------------------------------------------------------------------------


def test_up_from_inside_goes_to_the_line_above_not_back_in(editor):
    pos = example(editor, "a+b")                      # one line: Up has nowhere to go inside it
    editor.begin_equation_edit(pos, caret="start")
    press(editor, Qt.Key_Up)
    assert not editor.live_equation_active()
    assert at(editor) < pos                           # on a line above the equation
    press(editor, Qt.Key_Up)
    assert not editor.live_equation_active()
    assert at(editor) <= 20                           # the "inline equation test" line


def test_down_from_inside_goes_to_the_line_below_not_back_in(editor):
    pos = example(editor, "a+b")
    editor.begin_equation_edit(pos, caret="end")
    press(editor, Qt.Key_Down)
    assert not editor.live_equation_active()
    assert at(editor) > pos + 1                       # past the equation's own line
    press(editor, Qt.Key_Down)
    assert not editor.live_equation_active()
    assert at(editor) >= pos + 3                      # on "next test"


def test_up_and_down_outside_never_start_an_equation(editor):
    pos = example(editor)
    for start in (0, pos - 1, pos + 2, len(editor.document().toPlainText())):
        put_cursor(editor, start)
        press(editor, Qt.Key_Up)
        press(editor, Qt.Key_Down)
        assert not editor.live_equation_active(), start


# -- the very start and end of a note -----------------------------------------------------------


def test_equation_at_the_very_start_of_the_note(editor):
    (pos,) = make_note(editor, ("eq", FRACTION), "\nnext test")
    assert pos == 0
    put_cursor(editor, 0)
    press(editor, Qt.Key_Left)                        # nothing to the left: nothing happens
    assert not editor.live_equation_active() and at(editor) == 0
    press(editor, Qt.Key_Right)                       # in at the start
    assert editor.live_equation_active() and caret(editor) == 0
    press(editor, Qt.Key_Left)                        # out on the left
    assert not editor.live_equation_active() and at(editor) == 0
    press(editor, Qt.Key_Left)                        # still the start of the note
    assert not editor.live_equation_active() and at(editor) == 0


def test_equation_at_the_very_end_of_the_note(editor):
    (pos,) = make_note(editor, "start\n", ("eq", FRACTION))
    end = len(editor.document().toPlainText())
    assert pos == end - 1
    put_cursor(editor, end)
    press(editor, Qt.Key_Right)                       # nothing to the right: nothing happens
    assert not editor.live_equation_active() and at(editor) == end
    press(editor, Qt.Key_Left)                        # in at the end
    assert editor.live_equation_active()
    assert caret(editor) == len(editor.live_equation_canvas().model.text)
    press(editor, Qt.Key_Right)                       # out on the right
    assert not editor.live_equation_active() and at(editor) == end
    press(editor, Qt.Key_Right)
    assert not editor.live_equation_active() and at(editor) == end
    press(editor, Qt.Key_Left)                        # and back in: the first press of a new walk
    assert editor.live_equation_active() and editor.live_equation_position() == pos


def test_lone_equation_note(editor):
    (pos,) = make_note(editor, ("eq", FRACTION))
    for k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
        put_cursor(editor, 0)
        press(editor, k)
        editor.end_equation_edit()
    put_cursor(editor, 1)
    press(editor, Qt.Key_Left)
    assert editor.live_equation_active() and editor.live_equation_position() == 0


# -- two equations side by side ----------------------------------------------------------------


def test_two_equations_in_one_line_are_walked_one_at_a_time(editor):
    first, second = make_note(editor, "x ", ("eq", "a+b"), ("eq", "c+d"), " y")
    assert second == first + 1
    put_cursor(editor, first)
    press(editor, Qt.Key_Right)
    assert editor.live_equation_position() == first and caret(editor) == 0
    editor.begin_equation_edit(first, caret="end")
    press(editor, Qt.Key_Right)                       # out of the first, between the two
    assert not editor.live_equation_active() and at(editor) == second
    press(editor, Qt.Key_Right)                       # into the second
    assert editor.live_equation_position() == second and caret(editor) == 0
    press(editor, Qt.Key_Left)                        # back out, between the two
    assert not editor.live_equation_active() and at(editor) == second
    press(editor, Qt.Key_Left)                        # into the first, at its end
    assert editor.live_equation_position() == first
    assert caret(editor) == len(editor.live_equation_canvas().model.text)


def test_two_equations_on_adjacent_lines(editor):
    first, second = make_note(editor, "top\n", ("eq", "a+b"), "\n", ("eq", "c+d"), "\nbottom")
    assert second == first + 2
    # Right: out of the first at its end, then a plain step down onto the second's line, then in.
    editor.begin_equation_edit(first, caret="end")
    press(editor, Qt.Key_Right)
    assert not editor.live_equation_active() and at(editor) == first + 1
    press(editor, Qt.Key_Right)                       # used to go live at the paragraph break
    assert not editor.live_equation_active() and at(editor) == second
    press(editor, Qt.Key_Right)
    assert editor.live_equation_position() == second and caret(editor) == 0
    # Left: out of the second at its start, a plain step up, then into the first at its end.
    press(editor, Qt.Key_Left)
    assert not editor.live_equation_active() and at(editor) == second
    press(editor, Qt.Key_Left)
    assert not editor.live_equation_active() and at(editor) == first + 1
    press(editor, Qt.Key_Left)
    assert editor.live_equation_position() == first
    assert caret(editor) == len(editor.live_equation_canvas().model.text)
