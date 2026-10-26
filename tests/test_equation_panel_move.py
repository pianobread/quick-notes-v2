"""The side panel can be dragged by its title, remembers where it was put (relative to the note),
snaps back when dropped near its docked place, stays on screen, and can be closed and reopened
(Ctrl+Shift+S, the equation's right-click menu, Settings)."""
import dataclasses
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.settings import Settings
from ui.equation_panel import PANEL_GAP, SNAP_PX
from tests.test_equation_panel import (  # noqa: F401  (fixtures and helpers shared with the panel tests)
    fake_bridge, panel_of, qt_app, settle, two_equations, window)

TITLE = QPoint(40, 10)


def start_editing(window):
    pos, _ = two_equations(window)
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    return pos, panel_of(window)


def drag(panel, dx, dy):
    QTest.mousePress(panel, Qt.LeftButton, Qt.NoModifier, TITLE)
    QTest.mouseMove(panel, TITLE + QPoint(dx, dy))
    QTest.mouseRelease(panel, Qt.LeftButton, Qt.NoModifier, TITLE + QPoint(dx, dy))
    QApplication.processEvents()


def docked_pos(panel, window):
    return QPoint(window.geometry().right() + 1 + PANEL_GAP, window.geometry().top())


# -- moving ------------------------------------------------------------------------------------


def test_dragging_the_title_moves_the_panel_and_it_remembers(window):
    saved = []
    window.equation_prefs_changed.connect(saved.append)
    pos, panel = start_editing(window)
    before = panel.pos()
    drag(panel, -150, 40)
    assert panel.pos() == before + QPoint(-150, 40)
    expected = panel.pos() - window.geometry().topLeft()
    assert panel.offset == [expected.x(), expected.y()]
    assert {"panel_offset": panel.offset} in saved
    assert panel._dock_btn.isVisibleTo(panel)                      # a way back is offered
    assert window.editor.live_equation_active()                    # the equation was not disturbed


def test_a_drag_that_starts_below_the_title_does_not_move_it(window):
    _, panel = start_editing(window)
    before = panel.pos()
    QTest.mousePress(panel, Qt.LeftButton, Qt.NoModifier, QPoint(40, 300))
    QTest.mouseMove(panel, QPoint(140, 340))
    QTest.mouseRelease(panel, Qt.LeftButton, Qt.NoModifier, QPoint(140, 340))
    assert panel.pos() == before and panel.offset is None


def test_a_moved_panel_follows_the_note_keeping_its_distance(window):
    _, panel = start_editing(window)
    drag(panel, -150, 40)
    offset = panel.offset
    window.move(window.x() + 25, window.y() + 15)
    QApplication.processEvents()
    delta = panel.pos() - window.geometry().topLeft()
    assert [delta.x(), delta.y()] == offset


def test_dropped_near_its_place_it_snaps_back_to_the_dock(window):
    saved = []
    window.equation_prefs_changed.connect(saved.append)
    _, panel = start_editing(window)
    drag(panel, SNAP_PX // 3, SNAP_PX // 3)
    assert panel.offset is None
    assert panel.pos() == docked_pos(panel, window)
    assert {"panel_offset": None} in saved


def test_double_clicking_the_title_docks_it_again(window):
    _, panel = start_editing(window)
    drag(panel, -150, 80)
    assert panel.offset is not None
    QTest.mouseDClick(panel, Qt.LeftButton, Qt.NoModifier, TITLE)
    QApplication.processEvents()
    assert panel.offset is None and panel.pos() == docked_pos(panel, window)
    assert not panel._dock_btn.isVisibleTo(panel)


def test_the_dock_button_docks_it_again(window):
    _, panel = start_editing(window)
    drag(panel, -150, 80)
    panel._dock_btn.click()
    QApplication.processEvents()
    assert panel.offset is None and panel.pos() == docked_pos(panel, window)


def test_it_cannot_be_dragged_off_the_screen(window):
    _, panel = start_editing(window)
    area = window.screen().availableGeometry()
    drag(panel, 10 ** 5, 10 ** 5)
    geo = panel.geometry()
    assert area.left() <= geo.left() and geo.right() <= area.right()
    assert area.top() <= geo.top() and geo.bottom() <= area.bottom()


def test_a_saved_position_is_used_and_clamped(window):
    pos, _ = two_equations(window)
    window.apply_settings(dataclasses.replace(window._settings, equation_panel_offset=[50, 30]))
    window.editor.begin_equation_edit(pos, caret="end")
    settle()
    panel = panel_of(window)
    assert panel.pos() == window.geometry().topLeft() + QPoint(50, 30)
    window.apply_settings(dataclasses.replace(window._settings, equation_panel_offset=[7000, 7000]))
    area = window.screen().availableGeometry()
    assert panel.geometry().right() <= area.right() and panel.geometry().bottom() <= area.bottom()


def test_the_saved_offset_is_cleaned():
    assert Settings(equation_panel_offset=[10, -20]).clamped().equation_panel_offset == [10, -20]
    assert Settings(equation_panel_offset=[99999, -99999]).clamped().equation_panel_offset == [8000, -8000]
    for junk in ("x", [1], [1, 2, 3], ["a", "b"], None):
        assert Settings(equation_panel_offset=junk).clamped().equation_panel_offset is None


# -- closing and reopening ---------------------------------------------------------------------


def test_ctrl_shift_s_closes_and_reopens_the_panel(window):
    saved = []
    window.equation_prefs_changed.connect(saved.append)
    pos, panel = start_editing(window)
    assert panel.isVisible()
    QTest.keyClick(window.editor, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)
    settle()
    assert not panel.isVisible() and {"palette_open": False} in saved
    assert window.editor.live_equation_active()                   # still editing; nothing typed
    assert window.editor.live_equation_canvas().latex() == "a+b"
    QTest.keyClick(window.editor, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)
    settle()
    assert panel.isVisible() and {"palette_open": True} in saved


def test_ctrl_shift_s_types_nothing_into_the_equation(window):
    pos, _ = start_editing(window)
    QTest.keyClick(window.editor, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)
    assert window.editor.live_equation_canvas().latex() == "a+b"


def test_the_equation_menu_can_bring_the_panel_back(window):
    pos, panel = start_editing(window)
    panel._close.click()
    QApplication.processEvents()
    window.editor.end_equation_edit()
    assert not window.editor.symbol_panel_wanted()
    from tests.test_inline_equation_context_menu import menu_at, texts
    menu = menu_at(window.editor, pos)
    assert "Show symbol panel" in texts(menu) and "Hide symbol panel" not in texts(menu)
    next(a for a in menu.actions() if a.text() == "Show symbol panel").trigger()
    settle()
    assert window.editor.symbol_panel_wanted()
    assert window.editor.live_equation_active() and panel_of(window).isVisible()
    window.editor.end_equation_edit()
    menu = menu_at(window.editor, pos)
    assert "Hide symbol panel" in texts(menu)


def test_the_panel_key_is_the_one_from_settings(window):
    """Settings > Shortcuts > "Show / hide symbols" is also the note's key for the side panel."""
    pos, panel = start_editing(window)
    window.apply_settings(dataclasses.replace(window._settings, shortcut_equation_symbols="Ctrl+Alt+Y"))
    QTest.keyClick(window.editor, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)     # the old key: nothing now
    settle()
    assert panel.isVisible() and window.editor.symbol_panel_wanted()
    QTest.keyClick(window.editor, Qt.Key_Y, Qt.ControlModifier | Qt.AltModifier)
    settle()
    assert not panel.isVisible() and not window.editor.symbol_panel_wanted()


def test_an_empty_panel_key_switches_the_shortcut_off(window):
    pos, panel = start_editing(window)
    window.apply_settings(dataclasses.replace(window._settings, shortcut_equation_symbols=""))
    QTest.keyClick(window.editor, Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier)
    settle()
    assert panel.isVisible() and window.editor.symbol_panel_wanted()
