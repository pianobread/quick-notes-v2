"""One appearance for every window: translucent controls, live following, no black dialogs."""
from __future__ import annotations

import dataclasses
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app.settings import Settings
from ui import message_box
from ui.appearance import Appearance, AppearanceManager, appearance_manager, reset_appearance_manager
from ui.custom_preset_dialog import CustomPresetDialog
from ui.equation_dialog import EquationDialog
from ui.message_box import ThemedMessageBox
from ui.settings_window import SettingsWindow
from ui.theme import build_stylesheet, with_alpha
from ui.themed_dialog import ThemedDialog
from ui.themed_window import ThemedWindowMixin


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def fresh_manager():
    reset_appearance_manager()
    yield
    reset_appearance_manager()


def appearance(**changes) -> Appearance:
    return Appearance.from_settings(dataclasses.replace(Settings(), **changes), is_dark_system=True)


# ---- translucent controls -------------------------------------------------------------
def test_with_alpha_reads_hex_names_and_rgba():
    assert with_alpha("#2d2d2d", 100) == "rgba(45,45,45,100)"
    assert with_alpha("rgba(255,255,255,30)", 9) == "rgba(255,255,255,9)"
    assert with_alpha("red", 5) == "rgba(255,0,0,5)"
    assert with_alpha("not a colour", 5) == "not a colour"


def test_controls_are_translucent_only_on_windows_with_a_backdrop():
    theme = appearance().theme
    glass = build_stylesheet(theme, transparent_surfaces=True)
    solid = build_stylesheet(theme, transparent_surfaces=False)
    sec = theme["secondary_background"]
    for selector in ("QPushButton {", "QComboBox {", "QLineEdit, QSpinBox"):
        block = glass[glass.index(selector):].split("}")[0]
        assert "background-color: rgba(" in block, selector
        solid_block = solid[solid.index(selector):].split("}")[0]
        assert f"background-color: {sec}" in solid_block, selector
    assert "QTabWidget::pane" in glass and "QSlider::groove" in glass


def test_popups_stay_opaque_for_readability():
    css = build_stylesheet(appearance().theme, transparent_surfaces=True)
    menu = css[css.index("QMenu {"):].split("}")[0]
    assert "rgba(" not in menu


def test_toggle_buttons_stay_boldly_filled_when_checked():
    theme = appearance().theme
    css = build_stylesheet(theme, transparent_surfaces=True)
    block = css[css.index("QPushButton:checked {"):].split("}")[0]
    accent = theme["accent_color"]
    # Checked button must have prominent fill (not the faint alpha-80 background)
    assert f"border: 1px solid {accent}" in block
    assert "color: " in block
    assert "background-color: rgba(" in block


# ---- the manager ----------------------------------------------------------------------
def test_manager_emits_only_on_a_real_change():
    m = AppearanceManager()
    got = []
    m.changed.connect(got.append)
    assert not m.set(m.current)
    assert m.set(appearance(window_opacity=0.5))
    assert len(got) == 1 and got[0].window_opacity == 0.5


# ---- windows follow it ---------------------------------------------------------------
class Plain(ThemedDialog):
    """A brand new window: nothing but the base class."""


def test_a_new_window_needs_no_wiring():
    w = Plain(title="x")
    assert w.property("themedWindow") is True
    assert w.styleSheet() == appearance_manager().current.stylesheet


def test_open_and_later_windows_follow_a_change():
    early = Plain(title="early")
    appearance_manager().set(appearance(background_style="acrylic", window_opacity=0.6, corner_radius=14))
    late = Plain(title="late")
    for w in (early, late):
        assert w.styleSheet() == appearance_manager().current.stylesheet
        assert w._bd.opacity == 0.6 and w._bd.radius == 14
        assert w._bd.style == "acrylic"


def test_stragglers_are_on_the_system():
    parent = Plain(title="p")
    for dlg in (CustomPresetDialog(parent), ThemedMessageBox(parent)):
        assert isinstance(dlg, ThemedWindowMixin)
    from ui.color_dialog import ThemedColorDialog
    from PySide6.QtWidgets import QColorDialog
    assert issubclass(ThemedColorDialog, ThemedWindowMixin) and issubclass(ThemedColorDialog, QColorDialog)
    from ui.data_dialog import DataDialog
    assert issubclass(DataDialog, ThemedDialog)
    assert issubclass(SettingsWindow, ThemedDialog) and issubclass(EquationDialog, ThemedDialog)
    from ui.main_window import MainWindow
    assert issubclass(MainWindow, ThemedWindowMixin)


def test_preset_dialog_gets_the_appearance_without_a_copied_stylesheet():
    appearance_manager().set(appearance(background_style="acrylic"))
    d = CustomPresetDialog(None)
    assert d._bd.style == "acrylic"
    assert d.styleSheet() == appearance_manager().current.stylesheet


def test_equation_dialog_follows_theme_changes():
    d = EquationDialog(None)
    first = d._theme["accent_color"]
    appearance_manager().set(appearance(accent_color="#12ab34", background_style="acrylic"))
    assert d._theme["accent_color"] == "#12ab34" != first
    assert d._bd.style == "acrylic"


def test_main_window_publishes_the_look(tmp_path):
    from ui.main_window import MainWindow
    s = dataclasses.replace(Settings(), window_opacity=0.5, background_style="acrylic", corner_radius=16)
    w = MainWindow(s)
    dlg = Plain(title="d")
    assert appearance_manager().current.window_opacity == 0.5
    assert w._bd.radius == 16 and dlg._bd.radius == 16
    w.apply_settings(dataclasses.replace(s, window_opacity=0.8))
    assert dlg._bd.opacity == 0.8 and w._bd.opacity == 0.8


def test_settings_window_previews_everywhere_at_once():
    other = Plain(title="o")
    win = SettingsWindow(Settings())
    win._changed("window_opacity", 0.5)
    assert other._bd.opacity == 0.5


# ---- themed message box -----------------------------------------------------------------
def _click_later(box_cls_attr, text):
    def press():
        for w in QApplication.topLevelWidgets():
            if isinstance(w, ThemedMessageBox) and w.isVisible():
                for b in w._buttons:
                    if b.text() == text:
                        b.click()
                        return
    QTimer.singleShot(50, press)


def test_question_returns_the_pressed_standard_button():
    _click_later(None, "Yes")
    assert message_box.question(None, "t", "sure?") == QMessageBox.StandardButton.Yes
    _click_later(None, "No")
    assert message_box.question(None, "t", "sure?") == QMessageBox.StandardButton.No


def test_escape_counts_as_no_or_cancel():
    def esc():
        for w in QApplication.topLevelWidgets():
            if isinstance(w, ThemedMessageBox) and w.isVisible():
                w.reject()
    QTimer.singleShot(50, esc)
    assert message_box.question(None, "t", "sure?") == QMessageBox.StandardButton.No


def test_custom_buttons_and_clicked_button():
    box = ThemedMessageBox(None)
    box.setText("Exported.")
    box.setInformativeText("a warning")
    opened = box.addButton("Open", QMessageBox.ButtonRole.AcceptRole)
    box.addButton(QMessageBox.StandardButton.Close)
    QTimer.singleShot(50, opened.click)
    box.exec()
    assert box.clickedButton() is opened


# ---- color dialog and popups -----------------------------------------------------------
def test_themed_color_dialog_follows_appearance():
    from ui.color_dialog import ThemedColorDialog
    from PySide6.QtGui import QColor
    appearance_manager().set(appearance(background_style="acrylic", window_opacity=0.75))
    dlg = ThemedColorDialog(QColor("#123456"), title="Test Picker")
    assert dlg.property("themedWindow") is True
    assert dlg._bd.style == "acrylic"
    assert dlg._bd.opacity == 0.75
    assert dlg.currentColor().name() == "#123456"
    assert dlg.styleSheet() == appearance_manager().current.stylesheet

