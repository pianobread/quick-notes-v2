"""The note window remembers its size and position, and re-applying settings keeps a resize."""
from __future__ import annotations

import dataclasses
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.settings import Settings
from ui.main_window import MainWindow


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def window():
    w = MainWindow(Settings(window_width=400, window_height=300))
    w.show()
    QApplication.processEvents()
    yield w
    w.close()


def test_first_apply_uses_the_saved_size(window):
    assert (window.width(), window.height()) == (400, 300)


def test_reapplying_other_settings_keeps_a_manual_resize(window):
    window.resize(555, 333)
    window.apply_settings(dataclasses.replace(window._settings, text_size=14))
    assert (window.width(), window.height()) == (555, 333)


def test_changing_the_size_setting_resizes(window):
    window.resize(555, 333)
    window.apply_settings(dataclasses.replace(window._settings, window_width=450, window_height=350))
    assert (window.width(), window.height()) == (450, 350)


def test_resize_is_committed_after_a_pause_with_position(window):
    got = []
    window.geometry_committed.connect(lambda *a: got.append(a))
    window.move(30, 40)
    window.resize(480, 360)
    assert got == []                       # debounced
    QTest.qWait(700)
    assert got and got[-1][0:2] == (480, 360)
    assert got[-1][2:] == (window.x(), window.y())


def test_commit_does_not_shrink_a_later_apply_back(window):
    window.resize(500, 380)
    QTest.qWait(700)
    window.apply_settings(dataclasses.replace(window._settings, text_size=15))
    assert (window.width(), window.height()) == (500, 380)


def test_position_coordinates_are_cleaned():
    s = Settings(window_x=-1200, window_y="oops").clamped()
    assert s.window_x == -1200 and s.window_y is None
