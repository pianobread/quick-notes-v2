"""The in-place side panel looks like the rest of the app: its symbol lists sit on the themed
(translucent) background instead of an opaque default-palette box.  The scroll areas inside a
themed window that is not a QDialog used to fill with the default colour, which is black on a
dark system theme."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QScrollArea

from app.settings import Settings, resolve_theme
from ui.appearance import Appearance, appearance_manager
from ui.equation_panel import EquationPanel
from ui.theme import build_stylesheet, stylesheet_parses


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def themed():
    manager = appearance_manager()
    before = manager.current
    theme = dict(resolve_theme(Settings(), True))
    theme.update(background_color="#20324a", text_color="#f0f0f0", accent_color="#ff8800")
    manager.set(Appearance(theme=theme, window_opacity=0.5, background_style="solid", corner_radius=10))
    yield theme
    manager.set(before)


def pixel(widget_image, x, y):
    return QColor(widget_image.pixel(x, y)).getRgb()


def test_the_symbol_lists_show_the_window_background(themed):
    panel = EquationPanel()
    panel.resize(290, 520)
    panel.show()
    QApplication.processEvents()
    image = panel.grab().toImage()
    background = pixel(image, 4, 200)                       # the panel's own margin: backdrop only
    for area in panel.findChildren(QScrollArea):
        point = area.viewport().mapTo(panel, area.viewport().rect().center())
        # inside the list but away from any symbol's ink: same colour as the bare backdrop
        probe = (area.viewport().mapTo(panel, area.viewport().rect().bottomRight()))
        assert pixel(image, probe.x() - 6, probe.y() - 6) == background, area
    panel.close()


def test_the_panel_follows_a_theme_change_live(themed):
    panel = EquationPanel()
    panel.show()
    QApplication.processEvents()
    manager = appearance_manager()
    other = dict(themed, background_color="#402020")
    manager.set(Appearance(theme=other, window_opacity=0.5, background_style="solid", corner_radius=10))
    QApplication.processEvents()
    image = panel.grab().toImage()
    bg = pixel(image, 4, 200)
    assert bg[0] > bg[2]                                    # the new reddish background, not the old blue one
    panel.close()


def test_the_stylesheet_with_the_new_rule_still_parses(themed):
    assert stylesheet_parses(build_stylesheet(themed, transparent_surfaces=True))
