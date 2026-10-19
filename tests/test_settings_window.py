"""The schema-driven, non-modal, live-applying Settings window."""
from __future__ import annotations

import dataclasses
import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QComboBox, QSlider, QSpinBox

from app.settings import Settings, SettingsManager
from app.settings_schema import CATEGORIES, fields, shortcut_conflicts
from ui.settings_window import SettingsWindow


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def win():
    w = SettingsWindow(Settings())
    w.show()
    QApplication.processEvents()
    yield w
    w.close()


def collect(w):
    got = []
    w.settings_changed.connect(got.append)
    return got


def test_every_schema_field_is_a_real_setting_with_a_row(win):
    names = {f.name for f in dataclasses.fields(Settings)}
    for field in fields():
        assert field.key in names, field.key
        assert field.category in CATEGORIES
        assert field.key in win._rows_by_key


def test_window_is_not_modal(win):
    assert not win.isModal()


def test_a_change_is_reported_alone_and_after_a_pause(win):
    got = collect(win)
    spin = win._rows_by_key["text_size"].control
    assert isinstance(spin, QSpinBox)
    spin.setValue(20)
    assert got == []
    win._flush()
    assert got == [{"text_size": 20}]
    assert win.current_settings().text_size == 20


def test_loading_values_does_not_report_changes(win):
    got = collect(win)
    win._load_all(dataclasses.replace(Settings(), text_size=30, window_opacity=0.5))
    win._flush()
    assert got == []
    assert win._rows_by_key["text_size"].get() == 30


def test_opacity_slider_maps_to_a_fraction(win):
    got = collect(win)
    slider = win._rows_by_key["window_opacity"].control.findChild(QSlider)
    assert slider.value() == 92
    slider.setValue(60)
    win._flush()
    assert got[-1] == {"window_opacity": pytest.approx(0.6)}


def test_choice_row_sets_the_value(win):
    got = collect(win)
    combo = win._rows_by_key["latex_paste_mode"].control
    assert isinstance(combo, QComboBox)
    combo.setCurrentIndex(combo.findData("ask"))
    win._flush()
    assert got[-1] == {"latex_paste_mode": "ask"}


def test_picking_a_theme_keeps_colour_overrides(win):
    win._load_all(dataclasses.replace(Settings(), accent_color="#ff8800"))
    got = collect(win)
    win._pick_theme("nord")
    win._flush()
    assert got[-1] == {"appearance_mode": "nord"}
    assert win.current_settings().accent_color == "#ff8800"
    assert win._tiles["nord"].isChecked()


def test_colour_override_can_be_cleared(win):
    win._load_all(dataclasses.replace(Settings(), accent_color="#ff8800"))
    got = collect(win)
    row = win._rows_by_key["accent_color"]
    reset = [b for b in row.control.findChildren(type(win._reset_btn)) if b.text() == "Follow theme"][0]
    assert reset.isEnabled()
    reset.click()
    win._flush()
    assert got[-1] == {"accent_color": ""}
    assert not reset.isEnabled()


def test_conflicting_shortcut_is_refused(win):
    got = collect(win)
    row = win._rows_by_key["shortcut_move_up"]
    edit = row.control.findChild(type(row.control.findChildren(object)[0]).__mro__[0]) if False else None
    from PySide6.QtWidgets import QKeySequenceEdit
    edit = row.control.findChild(QKeySequenceEdit)
    edit.setKeySequence(QKeySequence(Settings().shortcut_new_note))
    edit.editingFinished.emit()
    win._flush()
    assert got == []
    assert "Already used" in [lbl.text() for lbl in row.control.findChildren(type(win._status))][-1]


def test_global_shortcut_cannot_be_emptied(win):
    from PySide6.QtWidgets import QKeySequenceEdit
    got = collect(win)
    row = win._rows_by_key["shortcut_new_note"]
    edit = row.control.findChild(QKeySequenceEdit)
    edit.clear()
    edit.editingFinished.emit()
    win._flush()
    assert got == []


def test_shortcut_conflict_helper():
    assert shortcut_conflicts({"shortcut_new_note": "Ctrl+A", "shortcut_move_up": "Ctrl+A"})
    assert not shortcut_conflicts({"shortcut_new_note": "Ctrl+A", "shortcut_move_up": ""})


def test_revert_restores_everything_changed(win):
    got = collect(win)
    win._rows_by_key["text_size"].control.setValue(22)
    win._rows_by_key["pdf_page_numbers"].control.setChecked(False)
    win._flush()
    got.clear()
    win._revert()
    assert got and got[-1] == {"text_size": Settings().text_size, "pdf_page_numbers": True}
    assert win._rows_by_key["text_size"].get() == Settings().text_size


def test_reset_page_restores_defaults_for_that_page_only(win):
    win._rows_by_key["text_size"].control.setValue(22)
    win._rows_by_key["equation_font_size"].control.setValue(40)
    win._flush()
    got = collect(win)
    win._categories.setCurrentRow(CATEGORIES.index("Equations"))
    win._reset_page()
    win._flush()
    assert got[-1].get("equation_font_size") == Settings().equation_font_size
    assert win.current_settings().text_size == 22


def test_search_filters_rows_and_categories(win):
    win._search.setText("margin")
    assert not win._rows_by_key["pdf_margin_mm"].label.isHidden()
    assert win._rows_by_key["text_size"].label.isHidden()
    export_item = win._categories.item(CATEGORIES.index("Export"))
    editor_item = win._categories.item(CATEGORIES.index("Editor"))
    assert not export_item.isHidden() and editor_item.isHidden()
    win._search.setText("")
    assert not win._rows_by_key["text_size"].label.isHidden() and not editor_item.isHidden()


def test_custom_themes_add_and_remove(win):
    got = collect(win)
    from app.settings import DEFAULT_PRESETS
    win._custom_presets["mine"] = {**DEFAULT_PRESETS["dark"], "name": "Mine", "accent_color": "#00ff88"}
    win._commit_presets(select="mine")
    win._flush()
    assert "mine" in win._tiles and got[-1]["appearance_mode"] == "mine"
    assert "mine" in got[-1]["custom_presets"]
    win._custom_presets.pop("mine")
    win._pick_theme("system")
    win._commit_presets()
    win._flush()
    assert "mine" not in win._tiles and got[-1]["custom_presets"] == {}


def test_unavailable_saved_choice_is_kept_not_dropped(win):
    win._load_all(dataclasses.replace(Settings(), background_style="mica"))
    assert win._rows_by_key["background_style"].get() == "mica"


def test_old_shortcut_name_is_migrated(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"shortcut_previous_note": "Ctrl+Alt+K"}), encoding="utf-8")
    m = SettingsManager(p)
    assert m.load().shortcut_toggle_window == "Ctrl+Alt+K"
    p.write_text(json.dumps({"shortcut_previous_note": "Ctrl+Alt+K", "shortcut_toggle_window": "Ctrl+Alt+J"}),
                 encoding="utf-8")
    assert SettingsManager(p).load().shortcut_toggle_window == "Ctrl+Alt+J"
