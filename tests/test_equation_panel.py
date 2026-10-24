"""The side panel for editing an equation in place, and the polish around it (step 6 and 7).

The panel is shown by ``EquationPanelController`` only while an equation is live, docked against
the note window, and never takes the keyboard.  The same tests run on the fake layout engine
(anywhere); the ones that need matrices use the real engine and skip without it.
"""
import dataclasses
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QHelpEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolTip

from app.settings import Settings
from app.settings_schema import fields_for
from equations import renderer, resources
from equations.wysiwyg import catalog
from equations.wysiwyg.fake_layout import FakeLayout
from tests.equation_fakes import FakeRaTeXBridge
from ui.equation_panel import PANEL_GAP, EquationPanel
from ui.equation_tools import INVALID_LATEX_HINT, ContextTools, MatrixPickerButton
from ui.main_window import MainWindow

SETTLE_MS = 300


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
def window(qt_app):
    w = MainWindow(Settings(window_width=400, window_height=320))
    w.editor._live_layout_provider = FakeLayout()
    w.move(20, 40)
    w.show_and_focus()
    QApplication.processEvents()
    yield w
    w.editor.end_equation_edit()
    w.close()
    panel = w.equation_panel().panel
    if panel is not None:
        panel.close()


def two_equations(window, first="a+b", second="c"):
    ed = window.editor
    ed.setPlainText("one ")
    cursor = ed.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    ed.insert_equation(first, cursor=cursor)
    ed.textCursor().insertText(" two ")
    cursor = ed.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    ed.insert_equation(second, cursor=cursor)
    ed.textCursor().insertText(" end")
    QApplication.processEvents()
    ed.document().clearUndoRedoStacks()
    text = ed.document().toPlainText()
    return text.index("￼"), text.rindex("￼")


def settle():
    QTest.qWait(SETTLE_MS)
    QApplication.processEvents()


def panel_of(window):
    return window.equation_panel().panel


# -- the shared controls ---------------------------------------------------------------------


def test_the_matrix_menu_reports_kind_and_size():
    button = MatrixPickerButton()
    seen = []
    button.picked.connect(lambda env, rows, cols: seen.append((env, rows, cols)))
    button._on_pick(2, 3)
    assert seen == [(button.env(), 2, 3)]
    assert button.env() == "pmatrix"


def test_the_context_tools_show_only_what_applies():
    tools = ContextTools()
    tools.show()
    assert not tools.update_context(None, None) and not tools.isVisible()
    assert tools.update_context(None, ("root", False)) and tools.isVisible()
    assert tools._root_btn.text() == "Add root index"
    tools.update_context(None, ("root", True))
    assert tools._root_btn.text() == "Remove root index"
    assert not tools._matrix_bar.isVisible()
    assert not tools.update_context(None, None) and not tools.isVisible()


# -- the symbol list without its search box --------------------------------------------------------


def test_the_search_box_can_be_hidden_and_the_list_narrowed_from_outside(window):
    panel = EquationPanel()
    panel.show()
    assert not panel.palette._search.isVisible()
    everything = len(panel.palette.all_flow().items())
    panel.palette.set_filter("alpha")
    narrowed = panel.palette.all_flow().items()
    assert 0 < len(narrowed) < everything
    panel.palette.set_filter("")
    assert len(panel.palette.all_flow().items()) == everything
    panel.palette.set_collapsed("all", True)             # collapsing and opening must not bring it back
    panel.palette.set_collapsed("all", False)
    assert not panel.palette._search.isVisible()
    panel.close()


# -- the panel on its own ------------------------------------------------------------------------------


def test_the_panel_never_takes_the_keyboard():
    panel = EquationPanel()
    assert panel.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert panel.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    for button in panel.findChildren(type(panel._close)):
        assert button.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_clicking_a_symbol_inserts_it_into_the_live_equation(window):
    pos, _ = two_equations(window, "x")
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    panel.palette.insertRequested.emit(catalog.get(r"\frac{}{}"))
    assert ed.live_equation_canvas().latex() == r"x\frac{}{}"
    assert ed.hasFocus()                                         # the note kept the keyboard


def test_a_matrix_from_the_panel_goes_into_the_equation(window):
    pos, _ = two_equations(window, "x")
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel_of(window)._matrix_btn._on_pick(2, 2)
    assert r"\begin{pmatrix}" in ed.live_equation_canvas().latex()


def test_an_invalid_equation_is_explained_in_the_panel(window):
    pos, _ = two_equations(window, "x")
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    assert panel.status_text() == ""
    QTest.keyClicks(ed, r"\badcommand")                           # not LaTeX: the old picture stays
    QApplication.processEvents()
    assert ed.live_equation_canvas().model.stale
    assert panel.status_text() == INVALID_LATEX_HINT
    ed.live_equation_canvas().set_latex("x")
    assert panel.status_text() == ""


def test_typing_a_command_narrows_the_symbol_list(window):
    pos, _ = two_equations(window, "x")
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    everything = len(panel.palette.all_flow().items())
    QTest.keyClicks(ed, "\\alp")
    QApplication.processEvents()
    assert 0 < len(panel.palette.all_flow().items()) < everything
    QTest.keyClick(ed, Qt.Key_Escape)                             # leaves the equation
    settle()


# -- the controller: when it shows, where it sits --------------------------------------------------------


def test_nothing_is_built_until_an_equation_is_edited(window):
    assert panel_of(window) is None
    pos, _ = two_equations(window)
    assert panel_of(window) is None                               # a resting note costs nothing
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    assert panel_of(window) is not None and panel_of(window).isVisible()


def test_it_appears_with_the_session_and_goes_with_it(window):
    pos, _ = two_equations(window)
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    assert panel_of(window).isVisible()
    window.editor.end_equation_edit()
    settle()
    assert not panel_of(window).isVisible()


def test_it_is_built_once_and_reused(window):
    pos, other = two_equations(window)
    ed = window.editor
    created = []
    window.equation_panel_created.connect(created.append)
    ed.begin_equation_edit(pos, caret="end")
    settle()
    first = panel_of(window)
    ed.end_equation_edit()
    settle()
    ed.begin_equation_edit(other, caret="end")
    settle()
    assert panel_of(window) is first and created == [first]


def test_moving_straight_to_another_equation_does_not_blink_the_panel(window):
    pos, other = two_equations(window)
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    hidden = []
    panel.installEventFilter(_Recorder(panel, hidden))
    ed.begin_equation_edit(other, caret="end")                   # ends the first session, starts the second
    settle()
    assert panel.isVisible() and hidden == []
    assert panel.canvas is ed.live_equation_canvas()              # ...and now serves the new equation


class _Recorder(__import__("PySide6.QtCore", fromlist=["QObject"]).QObject):
    def __init__(self, parent, hidden):
        super().__init__(parent)
        self._hidden = hidden

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.Type.Hide:
            self._hidden.append(obj)
        return False


def test_it_sits_against_the_right_side_of_the_note_window(window):
    pos, _ = two_equations(window)
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    geo = window.geometry()
    assert panel.x() == geo.right() + 1 + PANEL_GAP
    assert panel.y() == geo.top() and panel.height() >= geo.height() - 1


def test_it_goes_to_the_left_when_the_screen_has_no_room_on_the_right(window):
    area = window.screen().availableGeometry()
    window.move(area.right() + 1 - window.width() - 4, 40)
    QApplication.processEvents()
    pos, _ = two_equations(window)
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    assert panel.x() + panel.width() + PANEL_GAP == window.geometry().left()


def test_it_follows_the_note_window(window):
    pos, _ = two_equations(window)
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    window.move(60, 90)
    QApplication.processEvents()
    assert panel.x() == window.geometry().right() + 1 + PANEL_GAP and panel.y() == window.y()
    window.resize(430, 360)
    QApplication.processEvents()
    assert panel.x() == window.geometry().right() + 1 + PANEL_GAP
    assert panel.height() >= window.height() - 1


def test_hiding_the_note_window_hides_the_panel_and_showing_it_brings_it_back(window):
    pos, _ = two_equations(window)
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    window.hide()
    QApplication.processEvents()
    assert not panel_of(window).isVisible()
    assert window.editor.live_equation_active()                   # the edit is still going on
    window.show()
    settle()
    assert panel_of(window).isVisible()


def test_the_close_button_hides_it_and_remembers(window):
    pos, _ = two_equations(window)
    ed = window.editor
    saved = []
    window.equation_prefs_changed.connect(saved.append)
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel_of(window)._close.click()
    QApplication.processEvents()
    assert not panel_of(window).isVisible()
    assert {"palette_open": False} in saved
    assert ed.live_equation_active()                              # the equation itself is untouched
    ed.end_equation_edit()
    ed.begin_equation_edit(pos, caret="end")
    settle()
    assert not panel_of(window).isVisible()                       # and it stays away next time


def test_the_symbols_setting_switches_it_off_and_on(window):
    pos, _ = two_equations(window)
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    window.apply_settings(dataclasses.replace(window._settings, equation_palette_open=False))
    assert not panel_of(window).isVisible()
    window.apply_settings(dataclasses.replace(window._settings, equation_palette_open=True))
    assert panel_of(window).isVisible()


def test_open_in_window_hands_the_equation_over(window):
    pos, _ = two_equations(window, "a+b")
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    QTest.keyClicks(ed, "+c")
    panel_of(window)._window_btn.click()
    QApplication.processEvents()
    assert not ed.live_equation_active()
    dialog = ed.equation_dialog
    assert dialog is not None
    assert dialog.equation_text() == "a+b+c"                      # what was typed came along
    dialog.reject()


def test_the_panel_shares_favourites_with_the_equation_window(window):
    pos, _ = two_equations(window)
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    item = panel.palette.favorite_items()[0]
    panel.palette.favorite_flow().remove(0)
    assert item not in panel.palette.favorite_items()
    assert ed.equation_prefs()["favorites"] == panel.palette.favorite_items()
    # the equation window changed them meanwhile: the panel takes the editor's copy when shown again
    ed.update_equation_prefs({"favorites": [item]})
    ed.end_equation_edit()
    settle()
    ed.begin_equation_edit(pos, caret="end")
    settle()
    assert panel.palette.favorite_items() == [item]


# -- the switch ---------------------------------------------------------------------------------------------


def test_the_in_place_switch_is_a_setting_that_defaults_on():
    assert Settings().equation_inline_editing is True
    assert Settings(equation_inline_editing=0).clamped().equation_inline_editing is False
    keys = {f.key for f in fields_for("Equations")}
    assert {"equation_inline_editing", "equation_palette_open"} <= keys


def test_switching_it_off_goes_back_to_the_window_only(window):
    pos, _ = two_equations(window)
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    settle()
    window.apply_settings(dataclasses.replace(window._settings, equation_inline_editing=False))
    assert not ed.live_equation_active() and not ed.inline_equation_editing()
    settle()
    assert not panel_of(window).isVisible()
    assert not ed.begin_equation_edit(pos)                        # clicking no longer edits in place
    window.apply_settings(dataclasses.replace(window._settings, equation_inline_editing=True))
    assert ed.begin_equation_edit(pos)


# -- polish: the outline and the hint ---------------------------------------------------------------------------


def test_the_equation_being_edited_has_an_outline_and_a_resting_one_does_not(window):
    pos, _ = two_equations(window)
    ed = window.editor
    ed.set_accent_color("#ff0000")
    QApplication.processEvents()
    ed.begin_equation_edit(pos, caret="end")
    ed.live_equation_canvas().set_focused(False)                  # no caret to confuse the picture
    QApplication.processEvents()
    live = ed.viewport().grab().toImage()
    rect = ed._image_handler.active_rect()
    x, y = int(rect.left()) + 12, int(rect.top())
    reddish = [live.pixelColor(x, yy) for yy in range(y - 2, y + 3)]
    assert any(c.red() > 120 and c.green() < 120 for c in reddish)       # the accent, on the slot's edge
    ed.end_equation_edit()
    QApplication.processEvents()
    after = ed.viewport().grab().toImage()
    still_reddish = [after.pixelColor(x, yy) for yy in range(y - 2, y + 3)]
    assert not any(c.red() > 120 and c.green() < 120 for c in still_reddish)    # the outline went with the session


def test_hovering_an_invalid_live_equation_explains_it(window):
    pos, _ = two_equations(window, "x")
    ed = window.editor
    ed.begin_equation_edit(pos, caret="end")
    QApplication.processEvents()
    inside = ed._image_handler.active_rect().center().toPoint()
    event = QHelpEvent(QEvent.Type.ToolTip, inside, ed.viewport().mapToGlobal(inside))
    QToolTip.hideText()
    assert not ed._live_tooltip(event)                            # valid: nothing to say
    QTest.keyClicks(ed, r"\badcommand")
    QApplication.processEvents()
    assert ed.live_equation_canvas().model.stale
    assert ed._live_tooltip(event)
    assert QToolTip.text() == INVALID_LATEX_HINT
    QToolTip.hideText()


def test_the_session_tells_when_it_starts_and_ends(window):
    pos, other = two_equations(window)
    seen = []
    window.editor.equation_session_changed.connect(seen.append)
    window.editor.begin_equation_edit(pos, caret="end")
    window.editor.end_equation_edit()
    assert seen == [True, False]
    window.editor.end_equation_edit()                             # nothing live: nothing to report
    assert seen == [True, False]


# -- matrices need the real engine --------------------------------------------------------------------------------


@pytest.fixture
def real_window(qt_app):
    renderer.set_bridge_factory(None)
    resources.clear_cache()
    if not (renderer.is_available() and renderer.layout_available()):
        pytest.skip("real RaTeX bridge with layout support not available")
    w = MainWindow(Settings(window_width=400, window_height=320))
    w.move(20, 40)
    w.show_and_focus()
    QApplication.processEvents()
    yield w
    w.editor.end_equation_edit()
    w.close()
    panel = w.equation_panel().panel
    if panel is not None:
        panel.close()


def test_matrix_tools_show_while_the_caret_is_in_a_matrix(real_window):
    ed = real_window.editor
    ed.setPlainText("m ")
    cursor = ed.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    ed.insert_equation(r"\begin{pmatrix}a&b\\c&d\end{pmatrix}+x", cursor=cursor)
    QApplication.processEvents()
    pos = ed.document().toPlainText().index("￼")
    ed.begin_equation_edit(pos, caret="start")
    settle()
    panel = panel_of(real_window)
    canvas = ed.live_equation_canvas()
    canvas.model.set_caret(canvas.latex().index("a&b"))           # inside the first cell
    panel.refresh()
    assert panel._context.isVisible() and panel._context._matrix_bar.isVisible()
    panel._context._matrix_bar.findChildren(type(panel._close))[0].click()    # "+ Row"
    assert canvas.latex().count(r"\\") == 2
    canvas.model.set_caret(len(canvas.latex()))                   # after the matrix, at the end
    panel.refresh()
    assert not panel._context.isVisible()
