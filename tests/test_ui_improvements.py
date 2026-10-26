"""Backdrop shortcut and per-style opacity, note search shortcut, text cursor across
hide / show, SVG icons, and the equation editor's bottom bar and shortcuts."""
from __future__ import annotations

import dataclasses
import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QKeySequence, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QToolButton, QPushButton

from app.settings import Settings
from app.settings_schema import fields_for, shortcut_conflicts
from equations import renderer, resources
from tests.equation_fakes import FakeRaTeXBridge
from ui import icons
from ui.appearance import Appearance
from ui.equation_dialog import EquationDialog
from ui.main_window import MainWindow


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


@pytest.fixture
def window():
    w = MainWindow(Settings(window_width=420, window_height=320))
    w.show()
    QApplication.processEvents()
    yield w
    w.close()


# ---- per-style opacity -------------------------------------------------------------------
def test_each_style_keeps_its_own_opacity():
    base = Settings(window_opacity=0.9, acrylic_opacity=0.3)
    solid = Appearance.from_settings(dataclasses.replace(base, background_style="solid"), True)
    acrylic = Appearance.from_settings(dataclasses.replace(base, background_style="acrylic"), True)
    assert solid.window_opacity == 0.9 and acrylic.window_opacity == 0.3
    assert solid.backdrop_config().opacity == 0.9 and acrylic.backdrop_config().opacity == 0.3


def test_acrylic_opacity_is_clamped_and_saved(tmp_path):
    from app.settings import SettingsManager
    assert Settings(acrylic_opacity=7.0).clamped().acrylic_opacity == 1.0
    assert Settings(acrylic_opacity=-1.0).clamped().acrylic_opacity == 0.05
    mgr = SettingsManager(tmp_path / "s.json")
    mgr.save(Settings(window_opacity=0.8, acrylic_opacity=0.25))
    loaded = SettingsManager(tmp_path / "s.json").load()
    assert (loaded.window_opacity, loaded.acrylic_opacity) == (0.8, 0.25)


def test_old_settings_file_without_the_new_keys_still_loads(tmp_path):
    import json
    from app.settings import SettingsManager
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"window_opacity": 0.7, "background_style": "acrylic"}), encoding="utf-8")
    s = SettingsManager(path).load()
    assert s.window_opacity == 0.7 and s.acrylic_opacity == Settings().acrylic_opacity
    assert s.shortcut_toggle_backdrop == "Ctrl+Shift+B"


def test_toggle_backdrop_switches_and_changes_only_the_style(monkeypatch):
    from app.application import QuickNotesApp
    from utils import win_backdrop
    monkeypatch.setattr(win_backdrop, "supported_styles", lambda *a, **k: ["solid", "acrylic", "mica"])
    applied, synced = [], []
    fake = SimpleNamespace(
        settings=Settings(background_style="solid"),
        apply_setting_changes=lambda ch: (applied.append(ch), setattr(fake, "settings", dataclasses.replace(fake.settings, **ch))),
        _settings_window=SimpleNamespace(apply_external=synced.append),
    )
    QuickNotesApp.toggle_backdrop_style(fake)
    QuickNotesApp.toggle_backdrop_style(fake)
    fake.settings = dataclasses.replace(fake.settings, background_style="mica")
    QuickNotesApp.toggle_backdrop_style(fake)
    assert applied == [{"background_style": "acrylic"}, {"background_style": "solid"}, {"background_style": "acrylic"}]
    assert synced == applied


def test_toggle_backdrop_is_ignored_where_acrylic_is_unsupported(monkeypatch):
    from app.application import QuickNotesApp
    from utils import win_backdrop
    monkeypatch.setattr(win_backdrop, "supported_styles", lambda *a, **k: ["solid"])
    applied = []
    fake = SimpleNamespace(settings=Settings(), apply_setting_changes=applied.append, _settings_window=None)
    QuickNotesApp.toggle_backdrop_style(fake)
    assert applied == []


def test_backdrop_shortcut_emits_and_follows_the_setting(window):
    got = []
    window.toggle_backdrop_requested.connect(lambda: got.append(1))
    assert window._backdrop_shortcut.key() == QKeySequence("Ctrl+Shift+B")
    window._backdrop_shortcut.activated.emit()
    assert got == [1]
    window.apply_settings(Settings(shortcut_toggle_backdrop="Ctrl+Alt+J", window_width=420, window_height=320))
    assert window._backdrop_shortcut.key() == QKeySequence("Ctrl+Alt+J")
    window.apply_settings(Settings(shortcut_toggle_backdrop="", window_width=420, window_height=320))
    assert window._backdrop_shortcut.key().isEmpty()


def test_settings_window_follows_a_change_made_elsewhere():
    from ui.settings_window import SettingsWindow
    win = SettingsWindow(Settings())
    sent = []
    win.settings_changed.connect(sent.append)
    win.apply_external({"background_style": "acrylic"})
    assert win._rows_by_key["background_style"].get() == "acrylic"
    win._flush()
    assert sent == []                                    # not echoed back as a user edit
    assert "acrylic_opacity" in win._rows_by_key and "window_opacity" in win._rows_by_key


# ---- shortcuts in the schema ------------------------------------------------------------------
def test_new_shortcuts_are_in_settings_and_do_not_clash_by_default():
    keys = {f.key for f in fields_for("Shortcuts")}
    assert {"shortcut_toggle_backdrop", "shortcut_search_notes", "shortcut_equation_mode",
            "shortcut_equation_symbols"} <= keys
    assert shortcut_conflicts(dataclasses.asdict(Settings())) == {}


# ---- search notes shortcut ----------------------------------------------------------------------
def test_search_shortcut_opens_the_list_and_toggles_back_to_the_note(window):
    assert not window.note_list.isVisible()
    assert window._search_shortcut.key() == QKeySequence("Ctrl+K")
    window._search_shortcut.activated.emit()
    QApplication.processEvents()
    assert window.note_list.isVisible()
    assert window.note_list._search_box.hasFocus() or window.note_list._search_box.isVisible()
    window.note_list._search_box.setText("abc")
    window.note_list.focus_search()
    assert window.note_list._search_box.selectedText() == "abc"       # typing replaces the old search
    if window.note_list.search_has_focus():
        window.toggle_note_search()
        assert window.editor.hasFocus()


# ---- the text cursor survives hide / show --------------------------------------------------------
def test_cursor_and_selection_stay_put_when_the_window_is_hidden_and_shown(window):
    window.editor.setPlainText("first line\nsecond line\nthird line")
    cursor = window.editor.textCursor()
    cursor.setPosition(14)
    window.editor.setTextCursor(cursor)
    window.hide()
    window.show_and_focus()
    assert window.editor.textCursor().position() == 14
    cursor = window.editor.textCursor()
    cursor.setPosition(3)
    cursor.setPosition(9, QTextCursor.MoveMode.KeepAnchor)
    window.editor.setTextCursor(cursor)
    window.hide()
    window.show_and_focus()
    tc = window.editor.textCursor()
    assert (tc.anchor(), tc.position()) == (3, 9)


def test_loading_a_note_still_puts_the_cursor_at_its_end(window):
    window.load_note_html("<p>hello world</p>")
    assert window.editor.textCursor().position() == len("hello world")


# ---- SVG icons ---------------------------------------------------------------------------------
SQUARE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect x="2" y="2" width="20" height="20" fill="currentColor"/></svg>'


@pytest.fixture
def icon_dir(tmp_path, monkeypatch):
    (tmp_path / "bold.svg").write_text(SQUARE, encoding="utf-8")
    (tmp_path / "broken.svg").write_text("<svg><oops", encoding="utf-8")
    monkeypatch.setenv(icons.ICON_DIR_ENV, str(tmp_path))
    icons._cache.clear()
    return tmp_path


def _centre_pixel(icon):
    from PySide6.QtGui import QIcon
    pm = icon.pixmap(QSize(16, 16), QIcon.Mode.Normal)
    img = pm.toImage()
    return QColor(img.pixelColor(img.width() // 2, img.height() // 2))


def test_icon_is_tinted_with_the_requested_colour(icon_dir):
    red = _centre_pixel(icons.load_icon("bold", "#ff0000"))
    blue = _centre_pixel(icons.load_icon("bold", "#0000ff"))
    assert (red.red(), red.green(), red.blue(), red.alpha()) == (255, 0, 0, 255)
    assert (blue.red(), blue.green(), blue.blue()) == (0, 0, 255)


def test_missing_or_broken_icons_fall_back_to_the_text(icon_dir):
    assert icons.load_icon("nope", "#fff") is None and not icons.has_icon("nope")
    assert icons.load_icon("broken", "#fff") is None
    assert icons.icon_path("../etc/passwd") is None
    b = QToolButton()
    b.setText("B")
    assert icons.set_icon(b, "nope", "#fff", fallback="B") is False and b.text() == "B" and b.icon().isNull()
    assert icons.set_icon(b, "bold", "#fff", fallback="B") is True and b.text() == "" and not b.icon().isNull()


def test_retint_changes_the_colour_and_keeps_buttons_without_icons_alone(icon_dir):
    b = QToolButton()
    icons.set_icon(b, "bold", "#ff0000", fallback="B")
    icons.retint(b, "#00ff00")
    from PySide6.QtGui import QIcon
    px = b.icon().pixmap(QSize(16, 16)).toImage().pixelColor(8, 8)
    assert (px.red(), px.green(), px.blue()) == (0, 255, 0)
    plain = QToolButton()
    plain.setText("X")
    assert icons.retint(plain, "#fff") is False and plain.text() == "X"


def test_drawn_icons_reach_the_toolbar_and_title_bar(icon_dir, window):
    (icon_dir / "hide.svg").write_text(SQUARE, encoding="utf-8")
    window._apply_icons("#ffffff")
    assert not window._hide_button.icon().isNull() and window._hide_button.text() == ""
    assert window._settings_button.text() == "⚙"          # no settings.svg: keeps its glyph
    assert not window.toolbar._btn_bold.icon().isNull() and window.toolbar._btn_italic.text() == "I"


def test_a_theme_change_recolours_the_icons(icon_dir, window):
    window._apply_icons("#ff0000")
    window._apply_icons("#0000ff")
    px = window.toolbar._btn_bold.icon().pixmap(QSize(16, 16)).toImage().pixelColor(8, 8)
    assert px.blue() == 255 and px.red() == 0


# ---- equation editor: bottom bar and shortcuts ----------------------------------------------------
def visual_dialog(**kw):
    d = EquationDialog(initial_text=kw.pop("initial_text", ""), **kw)
    d.show()
    QApplication.processEvents()
    return d


@pytest.fixture
def real_engine(monkeypatch):
    """The real RaTeX engine (the fake one cannot lay out matrices or roots)."""
    from pathlib import Path
    lib = os.environ.get("QUICK_NOTES_RATEX_DLL") or str(
        Path(__file__).resolve().parents[1] / "dev_tools" / "lib" / "libquick_notes_ratex_bridge.so")
    if not Path(lib).exists():
        pytest.skip("no real RaTeX bridge for this platform")
    monkeypatch.setenv("QUICK_NOTES_RATEX_DLL", lib)
    renderer.set_bridge_factory(None)
    resources.clear_cache()
    if not renderer.layout_available():
        pytest.skip("the bridge has no layout export")
    yield


def test_matrix_and_root_tools_live_in_the_bottom_bar_and_nothing_moves(real_engine):
    d = visual_dialog(initial_text="x+1")
    ed = d.editor
    assert d._bar.isAncestorOf(d._context) and not ed.isAncestorOf(d._context)
    assert not d._context.isVisible()
    plain = (ed.geometry(), ed.size(), d._bar.height())
    ed.insert_matrix("pmatrix", 2, 2)
    d._refresh_state()
    QApplication.processEvents()
    assert d._context.isVisible() and d._context._matrix_bar.isVisible()
    assert (ed.geometry(), ed.size(), d._bar.height()) == plain       # the editor did not move or resize
    ed.set_latex("x")
    d._refresh_state()
    QApplication.processEvents()
    assert not d._context.isVisible()
    assert (ed.geometry(), ed.size(), d._bar.height()) == plain


def test_matrix_buttons_in_the_bar_edit_the_matrix(real_engine):
    d = visual_dialog()
    d.editor.insert_matrix("pmatrix", 2, 2)
    d._refresh_state()
    before = d.editor.latex()
    for b in d._context._matrix_bar.findChildren(QToolButton):
        if b.toolTip().startswith("Add a row"):
            b.click()
    assert d.editor.latex() != before and d.editor.latex().count("\\\\") == 2
    d._context._env_combo.setCurrentIndex(d._context._env_combo.findData("bmatrix"))
    d._context._env_combo.activated.emit(d._context._env_combo.currentIndex())
    assert "bmatrix" in d.editor.latex()


def test_root_button_is_in_the_bar_and_toggles_the_index(real_engine):
    d = visual_dialog(initial_text=r"\sqrt{x}")
    ed = d.editor
    ed.model.set_caret(len(r"\sqrt{") )
    d._refresh_state()
    QApplication.processEvents()
    assert d._context._root_btn.isVisible() and d._bar.isAncestorOf(d._context._root_btn)
    assert d._context._root_btn.text() == "+ Index"
    plain = (ed.geometry(), d._bar.height())
    d._context._root_btn.click()
    QApplication.processEvents()
    assert d._context._root_btn.text() == "\u2212 Index" and "[" in d.editor.latex()
    assert (ed.geometry(), d._bar.height()) == plain
    d._context._root_btn.click()
    assert d._context._root_btn.text() == "+ Index" and "[" not in d.editor.latex()


def test_status_replaces_nothing_it_just_shows_the_error():
    d = visual_dialog(mode="text")
    assert d._status.text() == ""
    d.text_field.setText(r"\badcommand")
    d._update_preview()
    assert d._status.text()
    d.text_field.setText("x")
    d._update_preview()
    assert d._status.text() == ""
    assert not hasattr(d, "_hint")                                       # the "?" button holds the key list


def test_help_menu_lists_the_keys_for_each_mode():
    d = visual_dialog()
    assert "Tab" in d._help_label.text()
    d.set_mode("text")
    assert "LaTeX" in d._help_label.text()


def test_mode_shortcut_toggles_visual_and_latex_and_carries_the_equation():
    d = visual_dialog()
    assert d._mode_shortcut.key() == QKeySequence("Ctrl+Shift+L")
    QTest.keyClicks(d.editor, "a/b")
    d._mode_shortcut.activated.emit()
    assert d.mode == "text" and d.text_field.text()
    d._mode_shortcut.activated.emit()
    assert d.mode == "visual" and d.editor.latex()


def test_symbols_shortcut_shows_and_hides_the_list():
    seen = []
    d = visual_dialog(prefs_changed=seen.append)
    assert d.palette.isVisible()
    d._symbols_shortcut.activated.emit()
    assert not d.palette.isVisible() and {"palette_open": False} in seen
    d._symbols_shortcut.activated.emit()
    assert d.palette.isVisible()


def test_shortcut_keys_come_from_settings_and_can_change_while_open():
    d = visual_dialog(shortcut_mode="Ctrl+Alt+M", shortcut_symbols="")
    assert d._mode_shortcut.key() == QKeySequence("Ctrl+Alt+M") and d._symbols_shortcut.key().isEmpty()
    assert "Ctrl+Alt+M" in d._btn_text.toolTip()
    d.set_shortcuts("Ctrl+Shift+T", "Ctrl+Shift+Y")
    assert d._mode_shortcut.key() == QKeySequence("Ctrl+Shift+T")
    assert "Ctrl+Shift+Y" in d._palette_btn.toolTip()


def test_the_note_editor_hands_the_keys_to_the_dialog_it_opens(window):
    window.apply_settings(Settings(shortcut_equation_mode="Ctrl+Alt+M", window_width=420, window_height=320))
    window.editor.open_equation_dialog()
    d = window.editor.equation_dialog
    assert d is not None and d._mode_shortcut.key() == QKeySequence("Ctrl+Alt+M")
    window.apply_settings(Settings(shortcut_equation_mode="Ctrl+Alt+N", window_width=420, window_height=320))
    assert d._mode_shortcut.key() == QKeySequence("Ctrl+Alt+N")
    d.reject()


def test_dialog_is_not_narrower_than_its_bottom_bar():
    d = visual_dialog()
    d.resize(300, 300)
    QApplication.processEvents()
    assert d.width() >= 540
    assert d._buttons.button(QDialogButtonBox.StandardButton.Ok).isVisible()
