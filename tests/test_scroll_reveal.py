"""Horizontal scroll bars appear only when the pointer is near the bar itself, not whenever it is
somewhere over the scroll area."""
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF
from PySide6.QtGui import QEnterEvent, QHoverEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from ui import scroll_reveal
from ui.scroll_reveal import HIDE_DELAY_MS, NEAR_PX, _Revealer
from ui.themed_dialog import ThemedDialog


class Plain(ThemedDialog):
    pass


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def area(monkeypatch):
    win = Plain()
    scroll = QScrollArea(win)
    inner = QWidget()
    inner.setFixedSize(2000, 200)
    scroll.setWidget(inner)
    scroll.resize(300, 160)
    win.resize(340, 200)
    win.show()                      # the bar only counts as there when its window is shown
    scroll.show()
    QApplication.processEvents()
    pointer = {"at": QPoint(-5000, -5000)}
    monkeypatch.setattr(scroll_reveal, "_pointer_position", lambda: pointer["at"])
    scroll._pointer = pointer
    yield scroll
    win.close()


def revealer_of(area):
    r = area.horizontalScrollBar().findChild(_Revealer)
    assert r is not None
    return r


def point_at(area, dy_from_bar_top):
    bar = area.horizontalScrollBar()
    return bar.mapToGlobal(QPoint(bar.width() // 2, dy_from_bar_top))


def enter(area):
    QApplication.sendEvent(area.viewport(), QEnterEvent(QPoint(5, 5), QPoint(5, 5), QPoint(5, 5)))
    QApplication.processEvents()


def hover(area):
    """The pointer moved over the area (Qt sends a hover event for every move)."""
    event = QHoverEvent(QEvent.Type.HoverMove, QPointF(5, 5), QPointF(5, 5), QPointF(4, 4))
    QApplication.sendEvent(area.viewport(), event)
    QApplication.processEvents()


def wait_for(revealer, state, seconds=2.0):
    end = time.time() + seconds
    while time.time() < end:
        QApplication.processEvents()
        if revealer.state == state:
            return True
        time.sleep(0.02)
    return revealer.state == state


def test_being_over_the_area_away_from_the_bar_does_not_show_it(area):
    revealer = revealer_of(area)
    bar = area.horizontalScrollBar()
    area._pointer["at"] = point_at(area, -(NEAR_PX + 40))          # well above the bar, inside the area
    assert area.rect().contains(area.mapFromGlobal(area._pointer["at"]))
    enter(area)
    time.sleep(0.15)
    QApplication.processEvents()
    assert revealer.state == "off" and bar.property("reveal") == "off"


def test_coming_near_the_bar_shows_it(area):
    revealer = revealer_of(area)
    area._pointer["at"] = point_at(area, -(NEAR_PX - 8))           # just above it
    enter(area)
    assert revealer.state == "on"


def test_on_the_bar_itself_shows_it(area):
    revealer = revealer_of(area)
    bar = area.horizontalScrollBar()
    area._pointer["at"] = point_at(area, bar.height() // 2)
    enter(area)
    assert revealer.state == "on"


def test_moving_away_hides_it_again(area):
    revealer = revealer_of(area)
    area._pointer["at"] = point_at(area, 0)
    enter(area)
    assert revealer.state == "on"
    area._pointer["at"] = point_at(area, -(NEAR_PX + 60))
    hover(area)                                       # moving the pointer is what tells the bar
    assert wait_for(revealer, "off", seconds=HIDE_DELAY_MS / 1000 + 2.0)


def test_moving_the_pointer_towards_the_bar_shows_it(area):
    revealer = revealer_of(area)
    area._pointer["at"] = point_at(area, -(NEAR_PX + 60))
    enter(area)
    assert revealer.state == "off"
    area._pointer["at"] = point_at(area, -4)
    hover(area)
    assert revealer.state == "on"


def test_hover_events_are_switched_on_for_the_area(area):
    from PySide6.QtCore import Qt
    assert area.viewport().testAttribute(Qt.WidgetAttribute.WA_Hover)


def test_dragging_the_handle_keeps_it_shown(area):
    revealer = revealer_of(area)
    bar = area.horizontalScrollBar()
    area._pointer["at"] = point_at(area, 0)
    enter(area)
    bar.setSliderDown(True)
    area._pointer["at"] = point_at(area, -300)                       # the drag wandered off the bar
    revealer._check()
    assert revealer.state == "on"
    bar.setSliderDown(False)
