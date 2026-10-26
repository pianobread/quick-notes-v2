"""One appearance for every window: translucent controls, live following, no black dialogs."""
from __future__ import annotations

import dataclasses
import os
import sys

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


def test_popups_are_opaque_unless_blurred():
    """Pop-ups never follow the window opacity: opaque, or (Acrylic) blurred with a small see-through."""
    css = build_stylesheet(appearance().theme, transparent_surfaces=True)
    for selector in ("QMenu {", "QListWidget#popupList {"):
        block = css[css.index(selector):].split("}")[0]
        assert "background-color: rgba(45,45,45,255)" in block, selector
    glass = css[css.index('QMenu[popupBlur="true"]'):].split("}")[0]
    assert "rgba(45,45,45,140)" in glass
    # hover / selected rows are solid blends, not the translucent overlay colours
    row = css[css.index("QMenu::item:selected"):].split("}")[0]
    assert ",255)" in row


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
    appearance_manager().set(appearance(background_style="acrylic", acrylic_opacity=0.6, corner_radius=14))
    late = Plain(title="late")
    for w in (early, late):
        assert w.styleSheet() == appearance_manager().current.stylesheet
        assert w._bd.opacity == 0.6 and w._bd.radius == 14
        assert w._bd.style == "acrylic"


def test_stragglers_are_on_the_system():
    parent = Plain(title="p")
    for dlg in (CustomPresetDialog(parent), ThemedMessageBox(parent)):
        assert isinstance(dlg, ThemedWindowMixin)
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
    s = dataclasses.replace(Settings(), acrylic_opacity=0.5, background_style="acrylic", corner_radius=16)
    w = MainWindow(s)
    dlg = Plain(title="d")
    assert appearance_manager().current.window_opacity == 0.5
    assert w._bd.radius == 16 and dlg._bd.radius == 16
    w.apply_settings(dataclasses.replace(s, acrylic_opacity=0.8))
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


# ---- pop-up surfaces, hover scroll bars, divider, themed picker ------------------------
def test_over_blends_a_translucent_colour_onto_its_base():
    from ui.theme import over, to_qcolor
    assert over("#000000", "rgba(255,255,255,255)", 200) == "rgba(255,255,255,200)"
    assert over("#000000", "rgba(255, 255, 255, 128)") == "rgba(128,128,128,255)"
    assert to_qcolor("rgba(1,2,3,50%)").alpha() in (127, 128)


def test_menus_and_marked_lists_become_translucent_pop_ups():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QListWidget, QMenu
    from ui import popup_surface
    win = Plain()
    try:
        menu = QMenu(win)
        menu.addAction("x")
        menu.popup(win.mapToGlobal(win.rect().center()))
        QApplication.processEvents()
        assert menu.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        if sys.platform != "win32":   # the Windows plugin rewrites the flags of a shown pop-up
            assert menu.windowFlags() & Qt.WindowType.NoDropShadowWindowHint
        # Acrylic needs a real HWND; under the offscreen platform (even on Windows) it fails
        # and the pop-up correctly falls back to opaque (popupBlur False).
        real_windows = QApplication.platformName() == "windows"
        assert menu.property("popupBlur") == (popup_surface.blur_available() and real_windows)
        lst = QListWidget(win)
        lst.setWindowFlags(Qt.WindowType.ToolTip)
        popup_surface.mark_popup(lst)
        assert lst.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    finally:
        win.close()


def test_autocomplete_lists_use_the_popup_look():
    from ui.latex_line_edit import LatexLineEdit
    win = Plain()
    try:
        edit = LatexLineEdit("", win)
        assert edit._popup.objectName() == "popupList"
        assert edit._popup.property("quickNotesPopup")
    finally:
        win.close()


def test_horizontal_scroll_bar_shows_only_when_the_pointer_is_near_it(monkeypatch):
    """Details of the proximity rule are in tests/test_scroll_reveal.py; this is the smoke test."""
    import time
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QScrollArea, QWidget
    from ui import scroll_reveal
    from ui.scroll_reveal import _Revealer
    win = Plain()
    try:
        area = QScrollArea(win)
        inner = QWidget()
        inner.setFixedSize(2000, 40)
        area.setWidget(inner)
        area.resize(200, 80)
        win.resize(260, 140)
        win.show()
        area.show()
        QApplication.processEvents()
        bar = area.horizontalScrollBar()
        revealer = bar.findChild(_Revealer)
        assert revealer is not None
        near = bar.mapToGlobal(QPoint(bar.width() // 2, bar.height() // 2))
        monkeypatch.setattr(scroll_reveal, "_pointer_position", lambda: near)
        QApplication.sendEvent(area, QEnterEvent(QPoint(5, 5), QPoint(5, 5), QPoint(5, 5)))
        assert revealer.state == "on"
        far = QPoint(near.x(), near.y() - 400)
        monkeypatch.setattr(scroll_reveal, "_pointer_position", lambda: far)
        QApplication.sendEvent(area, QEvent(QEvent.Type.Leave))
        for _ in range(40):
            QApplication.processEvents()
            time.sleep(0.03)
        assert revealer.state == "off"
        assert area.horizontalScrollBar().property("reveal") == "off"
    finally:
        win.close()


def test_main_window_has_a_full_width_divider_under_the_toolbar():
    from ui.main_window import MainWindow
    w = MainWindow(Settings())
    w.resize(500, 400)
    w.show()
    QApplication.processEvents()
    d = w._toolbar_divider
    assert d.height() == 1 and d.width() == w.editor.window().width()
    assert d.y() >= w.toolbar.geometry().bottom()
    w.close()


def test_backup_picker_and_visual_editor_field():
    import inspect
    from ui import data_dialog
    src = inspect.getsource(data_dialog.DataDialog._pick_remote)
    assert "ThemedDialog(" in src and "QDialog(" not in src
    from ui.theme import EDITOR_ALPHA
    assert 0 < EDITOR_ALPHA < 255


def test_scroll_reveal_survives_events_before_init_finishes():
    from ui.scroll_reveal import _Revealer
    r = _Revealer.__new__(_Revealer)            # no __init__ ran: must not raise
    assert r.eventFilter(None, __import__("PySide6.QtCore", fromlist=["QEvent"]).QEvent(
        __import__("PySide6.QtCore", fromlist=["QEvent"]).QEvent.Type.Enter)) is False


def test_latex_preview_scrolls_and_combo_boxes_follow_the_controls():
    css = build_stylesheet(appearance().theme, transparent_surfaces=True)
    block = css[css.index("QComboBox {"):].split("}")[0]
    assert "background-color: rgba(45,45,45,105)" in block
    d = EquationDialog(None, "x^2", mode="text")
    try:
        assert d._preview_scroll.widget() is d._preview
    finally:
        d.close()


def test_check_boxes_and_radio_buttons_have_visible_accent_indicators():
    from pathlib import Path
    # pin the accent: with none set, "system" mode uses the machine's Windows accent colour
    css = build_stylesheet(appearance(accent_color="#4c9ffe").theme, transparent_surfaces=True)
    for sel in ("QCheckBox::indicator:checked", "QRadioButton::indicator:checked"):
        block = css[css.index(sel + " {"):].split("}")[0]
        assert "border: 1px solid #4c9ffe" in block
        assert "url(" in block
    path = css[css.index("url(") + 4:].split(")")[0].strip('"')
    assert Path(path).exists()


def test_stylesheet_survives_a_temp_folder_with_spaces_and_checks_itself(tmp_path, monkeypatch):
    import tempfile
    from ui.theme import stylesheet_parses
    spaced = tmp_path / "Yousef Emad"
    spaced.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(spaced))
    css = build_stylesheet(appearance().theme, transparent_surfaces=True)
    assert 'url("' in css and stylesheet_parses(css)
    assert not stylesheet_parses("QWidget { color: red; } QCheckBox::indicator { image: url(oops; }")
    # spin boxes and combo boxes get drawn arrows, not the square default
    for sel in ("QSpinBox::up-arrow", "QSpinBox::down-arrow", "QComboBox::down-arrow"):
        assert "url(" in css[css.index(sel):].split("}")[0]


def test_scrolling_a_horizontal_bar_does_not_raise_and_shows_it():
    from PySide6.QtWidgets import QScrollArea, QWidget
    from ui.scroll_reveal import _Revealer
    errors = []
    old_hook = __import__("sys").excepthook
    __import__("sys").excepthook = lambda *a: errors.append(a)
    win = Plain()
    try:
        area = QScrollArea(win)
        inner = QWidget()
        inner.setFixedSize(2000, 40)
        area.setWidget(inner)
        area.resize(200, 80)
        area.show()
        QApplication.processEvents()
        bar = area.horizontalScrollBar()
        revealer = bar.findChild(_Revealer)
        revealer._timer.stop()
        revealer._set("off")
        bar.setValue(120)
        QApplication.processEvents()
        assert revealer.state == "on" and not errors
    finally:
        __import__("sys").excepthook = old_hook
        win.close()
