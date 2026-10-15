"""Tests for ui/latex_line_edit.py -- the basic equation editor's input
field -- driven with real key events."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from ui.latex_line_edit import LatexLineEdit

CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def edit(qt_app):
    widget = LatexLineEdit()
    widget.resize(400, 30)
    widget.show()
    widget.setFocus()
    yield widget
    widget.close()


def type_text(widget, text):
    for char in text:
        QTest.keyClicks(widget, char)


def press(widget, key, modifier=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(widget, key, modifier)


def put(widget, text, cursor):
    widget.setText(text)
    widget.setCursorPosition(cursor)


# -- autocomplete -----------------------------------------------------------------


def test_backslash_opens_popup_and_more_characters_filter(edit):
    type_text(edit, "\\")
    assert edit.popup_visible()
    assert edit.popup_items()[0] == r"\frac"
    type_text(edit, "fr")
    assert edit.popup_items() == [r"\frac", r"\frak", r"\frown"]
    type_text(edit, "o")
    assert edit.popup_items() == [r"\frown"]


def test_popup_closes_when_nothing_matches_or_prefix_ends(edit):
    type_text(edit, "\\zq")
    assert not edit.popup_visible()
    edit.clear()
    type_text(edit, "\\fr ")
    assert not edit.popup_visible()


def test_backspace_widens_the_filter_again(edit):
    type_text(edit, "\\fro")
    assert edit.popup_items() == [r"\frown"]
    press(edit, Qt.Key.Key_Backspace)
    assert r"\frac" in edit.popup_items()


def test_enter_accepts_selected_suggestion_without_leaving_the_field(edit):
    type_text(edit, "\\fr")
    press(edit, Qt.Key.Key_Return)
    assert edit.text() == r"\frac"
    assert edit.cursorPosition() == 5
    assert not edit.popup_visible()


def test_tab_accepts_selected_suggestion(edit):
    type_text(edit, "x+\\al")
    press(edit, Qt.Key.Key_Tab)
    assert edit.text() == r"x+\alpha"
    assert not edit.popup_visible()


def test_arrow_keys_move_selection_and_wrap(edit):
    type_text(edit, "\\fr")
    press(edit, Qt.Key.Key_Down)
    press(edit, Qt.Key.Key_Return)
    assert edit.text() == r"\frak"
    edit.clear()
    type_text(edit, "\\fr")
    press(edit, Qt.Key.Key_Up)  # wraps to the last entry
    press(edit, Qt.Key.Key_Return)
    assert edit.text() == r"\frown"


def test_escape_dismisses_without_changing_text_and_can_retrigger(edit):
    type_text(edit, "\\fr")
    press(edit, Qt.Key.Key_Escape)
    assert not edit.popup_visible()
    assert edit.text() == r"\fr"
    type_text(edit, "a")
    assert edit.text() == r"\fra"
    assert edit.popup_visible() and edit.popup_items() == [r"\frac", r"\frak"]


def test_enter_without_popup_is_not_swallowed(edit):
    pressed = []
    edit.returnPressed.connect(lambda: pressed.append(True))
    type_text(edit, "x")
    press(edit, Qt.Key.Key_Return)
    assert pressed


def test_popup_hides_when_cursor_leaves_the_command(edit):
    type_text(edit, "\\fr")
    press(edit, Qt.Key.Key_Home)
    assert not edit.popup_visible()


def test_accepting_in_the_middle_keeps_following_text(edit):
    put(edit, r"\al + b", 3)
    type_text(edit, "p")  # \alp| + b
    press(edit, Qt.Key.Key_Return)
    assert edit.text() == r"\alpha + b"
    assert edit.cursorPosition() == 6


# -- bracket pairing ---------------------------------------------------------------


@pytest.mark.parametrize("opener,closer", [("{", "}"), ("(", ")"), ("[", "]")])
def test_opener_inserts_closer_with_cursor_inside(edit, opener, closer):
    type_text(edit, opener)
    assert edit.text() == opener + closer
    assert edit.cursorPosition() == 1


def test_typing_closer_skips_instead_of_duplicating(edit):
    type_text(edit, "{a}")
    assert edit.text() == "{a}"
    assert edit.cursorPosition() == 3
    type_text(edit, "((x))")
    assert edit.text() == "{a}((x))"


def test_fraction_can_be_typed_straight_through(edit):
    type_text(edit, r"\frac{a}{b}")
    assert edit.text() == r"\frac{a}{b}"
    assert edit.cursorPosition() == len(edit.text())


def test_closer_without_matching_closer_ahead_is_typed_normally(edit):
    type_text(edit, "a)")
    assert edit.text() == "a)"


def test_escaped_brace_is_not_paired(edit):
    type_text(edit, "\\{")
    assert edit.text() == "\\{"


def test_selection_is_replaced_not_paired(edit):
    put(edit, "abc", 0)
    edit.setSelection(0, 3)
    type_text(edit, "(")
    assert edit.text() == "("  # normal QLineEdit replace behaviour, nothing extra added


# -- paired deletion ---------------------------------------------------------------


def test_backspace_removes_auto_inserted_empty_pair(edit):
    type_text(edit, "x{")
    assert edit.text() == "x{}"
    press(edit, Qt.Key.Key_Backspace)
    assert edit.text() == "x"
    assert edit.cursorPosition() == 1


def test_backspace_removes_nested_empty_pairs_one_at_a_time(edit):
    type_text(edit, "{(")
    assert edit.text() == "{()}"
    press(edit, Qt.Key.Key_Backspace)
    assert edit.text() == "{}"
    press(edit, Qt.Key.Key_Backspace)
    assert edit.text() == ""


def test_backspace_in_non_empty_pair_deletes_one_character(edit):
    type_text(edit, "(a")
    press(edit, Qt.Key.Key_Backspace)
    assert edit.text() == "()"
    press(edit, Qt.Key.Key_Backspace)  # now an empty auto pair again
    assert edit.text() == ""


def test_backspace_keeps_the_closer_of_pre_existing_pairs(edit):
    put(edit, "{}", 1)  # loaded/pasted, not auto-inserted
    press(edit, Qt.Key.Key_Backspace)
    assert edit.text() == "}"


def test_backspace_after_text_moved_the_pair_still_pairs(edit):
    type_text(edit, "(")
    press(edit, Qt.Key.Key_Home)
    type_text(edit, "ab")  # shifts the auto closer right
    press(edit, Qt.Key.Key_End)
    press(edit, Qt.Key.Key_Left)
    press(edit, Qt.Key.Key_Backspace)
    assert edit.text() == "ab"


# -- bracket navigation ------------------------------------------------------------


def test_ctrl_right_and_left_jump_fraction_arguments(edit):
    put(edit, r"\frac{a}{b}", 5)
    press(edit, Qt.Key.Key_Right, CTRL)
    assert edit.cursorPosition() == 8
    press(edit, Qt.Key.Key_Right, CTRL)
    assert edit.cursorPosition() == 11
    press(edit, Qt.Key.Key_Left, CTRL)
    assert edit.cursorPosition() == 8
    press(edit, Qt.Key.Key_Left, CTRL)
    assert edit.cursorPosition() == 5


def test_ctrl_navigation_handles_nested_groups(edit):
    put(edit, r"\frac{a{b}}{c}", 5)
    press(edit, Qt.Key.Key_Right, CTRL)
    assert edit.cursorPosition() == 11
    put(edit, r"\frac{a{b}}{c}", 7)
    press(edit, Qt.Key.Key_Right, CTRL)
    assert edit.cursorPosition() == 10  # over the inner group only
    put(edit, r"\frac{a{b}}{c}", 11)
    press(edit, Qt.Key.Key_Left, CTRL)
    assert edit.cursorPosition() == 5  # back over the whole outer group


@pytest.mark.parametrize("text,start", [("alpha beta gamma", 0), ("a{b", 1), ("a}b c", 3), ("x + y", 2)])
@pytest.mark.parametrize("key", [Qt.Key.Key_Right, Qt.Key.Key_Left])
def test_ctrl_navigation_falls_back_to_stock_word_movement(edit, text, start, key):
    stock = QLineEdit(text)
    stock.show()
    stock.setCursorPosition(start)
    press(stock, key, CTRL)

    put(edit, text, start)
    press(edit, key, CTRL)
    assert edit.cursorPosition() == stock.cursorPosition()
    stock.close()


def test_shift_ctrl_still_selects_by_word(edit):
    put(edit, r"{a} b", 0)
    press(edit, Qt.Key.Key_Right, CTRL | Qt.KeyboardModifier.ShiftModifier)
    assert edit.hasSelectedText()


def test_ctrl_jump_clears_selection(edit):
    put(edit, r"{a}", 0)
    edit.setSelection(0, 1)
    edit.setCursorPosition(0)
    press(edit, Qt.Key.Key_Right, CTRL)
    assert not edit.hasSelectedText()
    assert edit.cursorPosition() == 3


# -- inside the real dialog ----------------------------------------------------------


def test_dialog_uses_the_field_and_popup_keys_do_not_close_it(qt_app):
    from equations import renderer
    from tests.equation_fakes import FakeRaTeXBridge
    from ui.equation_dialog import EquationDialog

    renderer.set_bridge_factory(FakeRaTeXBridge)
    try:
        dialog = EquationDialog(mode="text")
        field = dialog.text_field
        dialog.set_mode("text")
        assert isinstance(field, LatexLineEdit)
        dialog.show()
        field.setFocus()

        type_text(field, "\\fr")
        press(field, Qt.Key.Key_Escape)  # dismisses the popup only
        assert dialog.isVisible() and field.text() == r"\fr"

        type_text(field, "a")
        press(field, Qt.Key.Key_Return)  # accepts the suggestion only
        assert dialog.isVisible() and field.text() == r"\frac"

        type_text(field, "{x}{y}")  # closers are stepped over, not duplicated
        assert field.text() == r"\frac{x}{y}"
        assert dialog.equation_text() == r"\frac{x}{y}"
        dialog.close()
    finally:
        renderer.set_bridge_factory(None)
