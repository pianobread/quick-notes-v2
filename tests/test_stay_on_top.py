"""Windows opened from an always-on-top window stay on top (PySide 6.12 no longer does it for us)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMenu, QWidget

from ui import stay_on_top

TOP = Qt.WindowType.WindowStaysOnTopHint


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    stay_on_top.install()
    yield app


def make_window(on_top):
    w = QWidget()
    flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
    w.setWindowFlags(flags | TOP if on_top else flags)
    return w


def shown_flags(dialog):
    dialog.show()
    QApplication.processEvents()
    flags = dialog.windowFlags()
    dialog.close()
    return flags


def test_a_dialog_of_an_on_top_window_gets_the_hint():
    owner = make_window(True)
    assert shown_flags(QDialog(owner)) & TOP


def test_a_prompt_built_by_qt_gets_it_too():
    owner = make_window(True)
    prompt = QInputDialog(owner)             # what QInputDialog.getInt builds internally
    assert shown_flags(prompt) & TOP


def test_a_dialog_of_a_normal_window_does_not():
    owner = make_window(False)
    assert not shown_flags(QDialog(owner)) & TOP


def test_a_child_widget_of_a_dialog_in_a_nested_chain():
    owner = make_window(True)
    middle = QDialog(owner)
    inner = QDialog(middle)                  # a dialog opened from a dialog
    middle.show()
    QApplication.processEvents()
    assert shown_flags(inner) & TOP
    middle.close()


def test_menus_and_unowned_windows_are_left_alone():
    owner = make_window(True)
    menu = QMenu(owner)
    assert not shown_flags(menu) & TOP
    assert not shown_flags(QDialog()) & TOP


def test_the_window_keeps_working_after_the_flag_is_added():
    owner = make_window(True)
    d = QDialog(owner)
    d.show()
    QApplication.processEvents()
    assert d.isVisible() and d.windowFlags() & TOP and d.windowType() == Qt.WindowType.Dialog
    d.close()


def test_is_on_top_looks_at_the_whole_window():
    owner = make_window(True)
    child = QWidget(owner)
    assert stay_on_top.is_on_top(child) and stay_on_top.is_on_top(owner)
    assert not stay_on_top.is_on_top(make_window(False)) and not stay_on_top.is_on_top(None)


def test_themed_dialogs_need_no_flag_of_their_own():
    from ui.message_box import ThemedMessageBox
    from ui.themed_dialog import ThemedDialog

    owner = make_window(True)
    assert shown_flags(ThemedMessageBox(owner)) & TOP
    assert shown_flags(ThemedDialog(owner)) & TOP
    assert not shown_flags(ThemedMessageBox(make_window(False))) & TOP
