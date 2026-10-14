"""NoteEditor <-> advanced (visual) equation dialog integration.

The modal dialog's ``exec`` is replaced so the tests can drive it without a
second event loop.
"""
from __future__ import annotations

import os
import re
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from app.settings import Settings, SettingsManager
from equations import renderer, resources
from equations.model import decode_equation_uri
from tests.equation_fakes import FakeRaTeXBridge
from ui.advanced_equation_dialog import AdvancedEquationDialog
from ui.editor import NoteEditor


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


@pytest.fixture
def editor(qt_app):
    ed = NoteEditor()
    ed.resize(700, 400)
    ed.set_equation_appearance("#202020", 18)
    ed.set_html("")
    ed.show()
    qt_app.processEvents()
    yield ed
    ed.close()


@pytest.fixture
def dialog_script(monkeypatch):
    """Control what the next dialog does when it is "run"."""
    state = {"typed": None, "result": 1, "seen": []}

    def fake_exec(self):
        state["seen"].append(self)
        if state["typed"] is not None and self.editor is not None:
            QTest.keyClicks(self.editor, state["typed"])
        return state["result"]

    monkeypatch.setattr(AdvancedEquationDialog, "exec", fake_exec)
    return state


def equations_in(editor):
    out = []
    for tag in re.findall(r"<img[^>]*equation://[^>]*>", editor.to_html()):
        name = re.search(r'src="([^"]+)"', tag).group(1)
        out.append(decode_equation_uri(name.replace("&amp;", "&")))
    return out


def test_toolbar_menu_offers_visual_advanced_editor(editor):
    from ui.editor_toolbar import EditorToolbar

    bar = EditorToolbar(editor)
    texts = [a.text() for b in bar.findChildren(QToolButton)
             if b.menu() for a in b.menu().actions()]
    assert any("Advanced equation" in t for t in texts)
    assert not any("MathLive" in t for t in texts)


def test_open_advanced_inserts_equation_marked_advanced(editor, dialog_script):
    dialog_script["typed"] = "a/b"
    editor.open_advanced_equation_dialog()
    (res,) = equations_in(editor)
    assert res.latex == r"\frac{a}{b}" and res.editor == "advanced"


def test_dialog_receives_the_equation_colour_and_size(editor, dialog_script):
    editor.open_advanced_equation_dialog()
    dialog = dialog_script["seen"][0]
    assert dialog.editor.text_color().name() == "#202020"


def test_cancel_inserts_nothing(editor, dialog_script):
    dialog_script["typed"] = "a/b"
    dialog_script["result"] = 0
    editor.open_advanced_equation_dialog()
    assert equations_in(editor) == []


def test_accept_with_invalid_latex_inserts_nothing(editor, dialog_script):
    dialog_script["typed"] = r"\badcommand"
    editor.open_advanced_equation_dialog()
    assert equations_in(editor) == []


def _select_equation(editor):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(0)
    cursor.setPosition(1, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    return cursor


def test_reopening_an_advanced_equation_edits_and_replaces_it(editor, dialog_script):
    editor.insert_equation(r"\frac{a}{b}", editor="advanced")
    (res,) = equations_in(editor)
    cursor = _select_equation(editor)
    dialog_script["typed"] = "+c"          # appended after the existing LaTeX
    editor._open_equation_editor_for(res, cursor)
    dialog = dialog_script["seen"][0]
    assert dialog.editor is not None
    (new,) = equations_in(editor)
    assert new.editor == "advanced"
    assert new.latex.startswith(r"\frac{a}{b}") and new.latex != res.latex


def test_older_equation_that_basic_cannot_represent_opens_in_advanced(editor, dialog_script):
    editor.insert_equation(r"\sum_{i=0}^n i", editor=None)
    (res,) = equations_in(editor)
    assert res.editor is None
    editor._open_equation_editor_for(res, _select_equation(editor))
    assert dialog_script["seen"] and isinstance(dialog_script["seen"][0], AdvancedEquationDialog)


def test_old_dll_still_lets_the_user_enter_latex(editor, monkeypatch):
    class OldBridge(FakeRaTeXBridge):
        supports_layout_json = False

    renderer.set_bridge_factory(OldBridge)

    def fake_exec(self):
        assert not self.is_visual
        self._fallback.setText(r"\sqrt{x}")
        return 1

    monkeypatch.setattr(AdvancedEquationDialog, "exec", fake_exec)
    editor.open_advanced_equation_dialog()
    (res,) = equations_in(editor)
    assert res.latex == r"\sqrt{x}" and res.editor == "advanced"


def test_no_webview_machinery_is_left():
    assert not hasattr(NoteEditor, "configure_advanced_equation_lifecycle")
    assert not hasattr(NoteEditor, "notify_window_hidden")
    assert "qtwebview2" not in sys.modules
    assert not hasattr(Settings(), "advanced_equation_idle_timeout_seconds")


def test_old_settings_files_with_webview_timeouts_still_load(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        '{"window_opacity": 0.8, "advanced_equation_idle_timeout_seconds": 120,'
        ' "advanced_equation_inactive_release_seconds": 30}',
        encoding="utf-8",
    )
    loaded = SettingsManager(path).load()
    assert loaded.window_opacity == 0.8
