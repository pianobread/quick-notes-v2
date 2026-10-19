"""The merged equation dialog: one editor, a Visual / LaTeX toggle, a symbol list."""
from __future__ import annotations

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QToolButton

from equations import renderer, resources
from equations.model import decode_equation_uri
from tests.equation_fakes import FakeRaTeXBridge, UnavailableFakeBridge
from ui.editor import NoteEditor
from ui.equation_dialog import EquationDialog


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


def ok_button(d):
    return d._buttons.button(QDialogButtonBox.StandardButton.Ok)


def type_visual(d, text):
    QTest.keyClicks(d.editor, text)


# ---- one editor, a toggle ---------------------------------------------------------

def test_starts_visual_with_no_latex_field_in_visual_mode():
    d = EquationDialog(initial_text=r"\frac{a}{b}")
    d.show()
    assert d.mode == "visual" and d.is_visual and d.editor is not None
    assert d.equation_text() == r"\frac{a}{b}" and ok_button(d).isEnabled()
    assert d._stack.currentWidget().isVisible() and not d.text_field.isVisible()
    assert not hasattr(d, "_source")                      # no extra LaTeX line under the editor


def test_toggle_switches_mode_and_carries_the_equation_both_ways():
    d = EquationDialog()
    d.show()
    type_visual(d, "a/b")
    d._btn_text.click()
    assert d.mode == "text" and d.text_field.text() == r"\frac{a}{b}"
    assert d.editor_kind == "basic"
    d.text_field.setText(r"\sqrt{x}")
    d._btn_visual.click()
    assert d.mode == "visual" and d.editor.latex() == r"\sqrt{x}"
    assert d.editor_kind == "advanced"
    assert d._btn_visual.isChecked() and not d._btn_text.isChecked()


def test_text_mode_converts_simple_syntax_and_previews():
    d = EquationDialog(mode="text")
    d.show()
    d.text_field.setText("a/b")
    d._update_preview()
    assert d.equation_text() == r"\frac{a}{b}" and ok_button(d).isEnabled()
    d.text_field.setText("")
    d._update_preview()
    assert d.equation_text() == "" and not ok_button(d).isEnabled()


def test_unrenderable_text_is_refused():
    d = EquationDialog(mode="text")
    d.text_field.setText(r"\badcommand")
    d._update_preview()
    assert d.equation_text() == "" and not ok_button(d).isEnabled() and d._status.text()


def test_without_the_layout_engine_only_text_mode_is_available():
    renderer.set_bridge_factory(UnavailableFakeBridge)
    d = EquationDialog(initial_text="x", mode="visual")
    assert d.mode == "text" and not d._btn_visual.isEnabled() and d.editor is None
    d.set_mode("visual")
    assert d.mode == "text"
    d._update_preview()
    assert d.equation_text() == "x"


# ---- visual mode behaviour kept from the old advanced dialog ------------------------

def test_typing_builds_structure():
    d = EquationDialog()
    type_visual(d, "a/b")
    assert d.equation_text() == r"\frac{a}{b}" and ok_button(d).isEnabled()


def test_invalid_latex_disables_ok_and_recovers():
    d = EquationDialog(initial_text="x")
    type_visual(d, r"\badcommand+")
    assert d.editor.model.stale
    assert d.equation_text() == "" and not ok_button(d).isEnabled() and d._status.text()
    for _ in range(len(r"\badcommand+")):
        QTest.keyClick(d.editor, Qt.Key.Key_Backspace)
    assert d.equation_text() == "x" and ok_button(d).isEnabled() and d._status.text() == ""


def test_half_typed_command_is_not_insertable():
    d = EquationDialog(initial_text="x")
    d.show()
    type_visual(d, "\\")
    assert d.equation_text() == "" and not ok_button(d).isEnabled()


def test_accept_refused_while_invalid_and_ok_accepts_valid():
    d = EquationDialog(initial_text="x")
    d.show()
    type_visual(d, r"\badcommand+")
    d.accept()
    assert d.result() != QDialog.DialogCode.Accepted and d.isVisible()
    d2 = EquationDialog(initial_text="x^{2}")
    d2.show()
    ok_button(d2).click()
    assert d2.result() == QDialog.DialogCode.Accepted and d2.equation_text() == "x^{2}"


def test_ctrl_enter_commits_and_enter_does_not():
    d = EquationDialog(initial_text="x")
    d.show()
    d.activateWindow()
    d.editor.setFocus()
    QApplication.processEvents()
    if not d.editor.hasFocus():
        pytest.skip("this Qt platform does not give the widget focus")
    QTest.keyClick(d.editor, Qt.Key.Key_Return)             # a new line, not "done"
    assert d.result() != QDialog.DialogCode.Accepted and d.editor.latex() == "x\\\\"
    d.editor.set_latex("x")
    d.editor.setFocus()
    QTest.keyClick(d.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert d.result() == QDialog.DialogCode.Accepted


def test_losing_focus_does_not_commit_and_escape_cancels():
    d = EquationDialog(initial_text="x")
    d.show()
    d.editor.setFocus()
    d.editor.clearFocus()
    QApplication.processEvents()
    assert d.result() != QDialog.DialogCode.Accepted and d.isVisible()
    QTest.keyClick(d.editor, Qt.Key.Key_Escape)
    assert d.result() == QDialog.DialogCode.Rejected


def test_set_initial_latex_reuses_the_dialog():
    d = EquationDialog(initial_text="a")
    d.set_initial_latex(r"\frac{x}{y}")
    assert d.editor.latex() == r"\frac{x}{y}" and d.text_field.text() == r"\frac{x}{y}"


def test_theme_colours_reach_the_visual_field():
    theme = {"secondary_background": "#102030", "border_color": "#405060", "accent_color": "#ff8800"}
    d = EquationDialog(foreground="#ff8800", theme=theme)
    assert d.editor.text_color().name() == "#ff8800"
    assert d.editor._background.name() == "#102030"        # same fill as the app's text fields
    assert d.editor._border_color.name() == "#405060" and d.editor._accent_color.name() == "#ff8800"


# ---- the symbol list ---------------------------------------------------------------

def test_palette_click_inserts_in_both_modes():
    from equations.wysiwyg import catalog
    d = EquationDialog()
    d.show()
    d.palette.insertRequested.emit(catalog.get(r"\frac{}{}"))
    assert d.editor.latex() == r"\frac{}{}" and d.editor.model.caret == len(r"\frac{")
    d.set_mode("text")
    d.text_field.setText("x+")
    d.text_field.setCursorPosition(2)
    d.palette.insertRequested.emit(catalog.get(r"\sqrt{}"))
    assert d.text_field.text() == r"x+\sqrt{}" and d.text_field.cursorPosition() == len(r"x+\sqrt{")


def test_matrix_menu_inserts_a_matrix_in_both_modes():
    d = EquationDialog()
    d.show()
    d._insert_matrix(2, 3)
    assert d.editor.latex() == r"\begin{pmatrix}&&\\&&\end{pmatrix}"
    d.set_mode("text")
    d.text_field.setText("")
    d._insert_matrix(1, 2)
    assert d.text_field.text() == r"\begin{pmatrix}&\end{pmatrix}"


def test_palette_toggle_and_preferences_are_reported():
    seen = []
    d = EquationDialog(prefs_changed=seen.append)
    d.show()
    d._palette_btn.setChecked(False)
    assert not d.palette.isVisible() and {"palette_open": False} in seen
    d.palette.favorite_flow().remove(0)
    assert any("favorites" in p for p in seen)
    d.editor.set_latex("x")
    d.accept()
    assert {"last_mode": "visual"} in seen


# ---- note editor integration ----------------------------------------------------------

@pytest.fixture
def editor(qt_app):
    ed = NoteEditor()
    ed.resize(700, 400)
    ed.set_equation_appearance("#202020", 18)
    ed.set_html("")
    ed.show()
    qt_app.processEvents()
    yield ed
    ed.close()


@pytest.fixture
def dialog_script(editor):
    """Runs the real non-modal dialog: each ``open`` types the scripted text, then presses
    OK (``result`` 1) or Cancel (``result`` 0)."""
    state = {"typed": None, "result": 1, "seen": [], "mode": None}
    real_open = editor._open_equation_dialog

    def open_and_finish(initial_latex, cursor_to_replace, mode):
        real_open(initial_latex, cursor_to_replace, mode)
        d = editor.equation_dialog
        state["seen"].append(d)
        if state["mode"]:
            d.set_mode(state["mode"])
        if state["typed"] is not None:
            if d.mode == "visual":
                QTest.keyClicks(d.editor, state["typed"])
            else:
                d.text_field.setText(state["typed"])
                d._update_preview()
        if state["result"]:
            d.accept()
        else:
            d.reject()
        QApplication.processEvents()

    editor._open_equation_dialog = open_and_finish
    return state


def equations_in(editor):
    out = []
    for tag in re.findall(r"<img[^>]*equation://[^>]*>", editor.to_html()):
        name = re.search(r'src="([^"]+)"', tag).group(1)
        out.append(decode_equation_uri(name.replace("&amp;", "&")))
    return out


def test_toolbar_has_one_plain_equation_button(editor):
    from ui.editor_toolbar import EditorToolbar
    bar = EditorToolbar(editor)
    buttons = [b for b in bar.findChildren(QToolButton) if b.text() == "∑"]
    assert len(buttons) == 1 and buttons[0].menu() is None


def test_insert_marks_the_mode_used(editor, dialog_script):
    dialog_script["typed"] = "a/b"
    editor.open_equation_dialog()
    (res,) = equations_in(editor)
    assert res.latex == r"\frac{a}{b}" and res.editor == "advanced"
    dialog_script["mode"] = "text"
    editor.open_equation_dialog()
    assert [r.editor for r in equations_in(editor)] == ["advanced", "basic"]


def test_last_used_mode_and_saved_favorites_are_passed_in(editor, dialog_script):
    editor.set_equation_prefs([{"sep": "Mine"}, {"id": r"\alpha"}], "text", False)
    editor.open_equation_dialog()
    d = dialog_script["seen"][0]
    assert d.mode == "text" and not d._palette_btn.isChecked()
    assert d.palette.favorite_items() == [{"sep": "Mine"}, {"id": r"\alpha"}]


def test_prefs_changes_bubble_up_from_the_dialog(editor, dialog_script):
    got = []
    editor.equation_prefs_changed.connect(got.append)
    editor.open_equation_dialog()
    d = dialog_script["seen"][0]
    d._palette_btn.setChecked(False)
    assert got and got[-1] == {"palette_open": False}


def test_cancel_and_invalid_insert_nothing(editor, dialog_script):
    dialog_script["typed"] = "a/b"
    dialog_script["result"] = 0
    editor.open_equation_dialog()
    dialog_script["result"] = 1
    dialog_script["typed"] = r"\badcommand+"
    editor.open_equation_dialog()
    assert equations_in(editor) == []


def _select_equation(editor):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(0)
    cursor.setPosition(1, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    return cursor


def test_reopening_uses_the_recorded_mode_and_replaces(editor, dialog_script):
    editor.insert_equation(r"\frac{a}{b}", editor="basic")
    (res,) = equations_in(editor)
    editor._open_equation_editor_for(res, _select_equation(editor))
    assert dialog_script["seen"][0].mode == "text"
    editor.insert_equation(r"x^2", editor="advanced")
    res2 = equations_in(editor)[-1]
    cursor = QTextCursor(editor.document())
    cursor.setPosition(1)
    cursor.setPosition(2, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    editor._open_equation_editor_for(res2, cursor)
    assert dialog_script["seen"][1].mode == "visual"


def test_older_equation_without_a_mode_opens_visual(editor, dialog_script):
    editor.insert_equation(r"\sum_{i=0}^n i", editor=None)
    (res,) = equations_in(editor)
    editor._open_equation_editor_for(res, _select_equation(editor))
    assert dialog_script["seen"][0].mode == "visual"


def test_no_old_editor_machinery_is_left():
    import ui.editor as ed
    assert not hasattr(NoteEditor, "open_advanced_equation_dialog")
    with pytest.raises(ImportError):
        __import__("ui.advanced_equation_dialog")
    assert not hasattr(ed, "is_representable_as_basic")


# ---- the non-modal window -------------------------------------------------------------

def test_window_is_not_modal_and_keeps_the_note_usable(editor):
    editor.open_equation_dialog()
    d = editor.equation_dialog
    assert d is not None and not d.isModal() and d.isVisible()
    editor.insertPlainText("typed while the window is open ")
    d.editor.set_latex("x^{2}")
    d.accept()
    QApplication.processEvents()
    assert editor.equation_dialog is None
    assert "typed while the window is open" in editor.toPlainText()
    assert [r.latex for r in equations_in(editor)] == ["x^{2}"]


def test_insert_lands_where_the_caret_was_when_the_window_opened(editor):
    editor.insertPlainText("abc")
    cursor = editor.textCursor()
    cursor.setPosition(1)
    editor.setTextCursor(cursor)
    editor.open_equation_dialog()
    # the user keeps typing at the start of the note while the window is open
    c = editor.textCursor()
    c.setPosition(0)
    editor.setTextCursor(c)
    editor.insertPlainText("ZZ")
    d = editor.equation_dialog
    d.editor.set_latex("y")
    d.accept()
    QApplication.processEvents()
    text = editor.toPlainText()
    assert text.index("\ufffc") == 3 and text.startswith("ZZa") and text.endswith("bc")


def test_second_open_raises_the_same_window(editor):
    editor.open_equation_dialog()
    first = editor.equation_dialog
    editor.open_equation_dialog()
    assert editor.equation_dialog is first
    first.reject()
    QApplication.processEvents()
    assert editor.equation_dialog is None


def test_loading_another_note_closes_the_window_without_inserting(editor):
    editor.open_equation_dialog()
    d = editor.equation_dialog
    d.editor.set_latex("x")
    editor.set_html("<p>other note</p>")
    QApplication.processEvents()
    assert editor.equation_dialog is None and equations_in(editor) == []


def test_replacing_does_nothing_if_the_equation_was_deleted_meanwhile(editor):
    editor.insert_equation("a", editor="advanced")
    (res,) = equations_in(editor)
    cursor = _select_equation(editor)
    editor._open_equation_editor_for(res, cursor)
    d = editor.equation_dialog
    d.editor.set_latex("b")
    c = QTextCursor(editor.document())
    c.select(QTextCursor.SelectionType.Document)
    c.removeSelectedText()
    d.accept()
    QApplication.processEvents()
    assert equations_in(editor) == []


def test_mode_is_saved_when_toggled_even_if_cancelled():
    seen = []
    d = EquationDialog(prefs_changed=seen.append)
    d.show()
    d._btn_text.click()
    assert {"last_mode": "text"} in seen
    d.reject()


def test_size_is_saved_per_list_state_and_restored():
    seen = []
    d = EquationDialog(prefs_changed=seen.append, dialog_size=[800, 500], dialog_size_compact=[540, 400])
    d.show()
    assert (d.width(), d.height()) == (800, 500)
    d._palette_btn.setChecked(False)
    assert (d.width(), d.height()) == (540, 400)
    d.resize(560, 410)
    d.reject()
    sizes = [p for p in seen if "dialog_size" in p][-1]
    assert sizes["dialog_size"] == [800, 500] and sizes["dialog_size_compact"] == [560, 410]


def test_hint_bar_is_one_line_and_errors_replace_it():
    d = EquationDialog(mode="text")
    d.show()
    d.resize(380, 300)
    QApplication.processEvents()
    assert d._msg_stack.currentWidget() is d._hint
    assert d._hint.text().startswith("Ctrl+Enter") and d._hint.width() <= d._msg_stack.width()
    assert d.minimumSizeHint().width() < 700             # a long hint must not force the window wide
    d.text_field.setText(r"\badcommand")
    d._update_preview()
    assert d._msg_stack.currentWidget() is d._status and d._status.text()
    d.text_field.setText("x")
    d._update_preview()
    assert d._msg_stack.currentWidget() is d._hint


def test_section_collapse_state_is_reported():
    seen = []
    d = EquationDialog(prefs_changed=seen.append)
    d.palette.set_collapsed("fav", True)
    assert {"fav_collapsed": True} in seen
