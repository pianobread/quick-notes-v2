"""Tests for ui/advanced_equation_dialog.py (the visual, structural editor).

Most tests use the pure-Python fake bridge (always available); the last block
runs the dialog against the real forked RaTeX bridge when one is built for this
platform (``QUICK_NOTES_RATEX_DLL`` or ``native/ratex_bridge/target/release``)
and is skipped otherwise.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from equations import renderer, resources
from tests.equation_fakes import FakeRaTeXBridge, UnavailableFakeBridge
from ui.advanced_equation_dialog import AdvancedEquationDialog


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


def ok_button(dialog):
    return dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)


def type_into(dialog, text):
    QTest.keyClicks(dialog.editor, text)


def test_uses_visual_editor_when_bridge_supports_layout():
    dialog = AdvancedEquationDialog(initial_latex=r"\frac{a}{b}")
    assert dialog.is_visual and dialog.editor is not None
    assert dialog.equation_text() == r"\frac{a}{b}"
    assert ok_button(dialog).isEnabled()


def test_empty_equation_disables_ok_and_returns_nothing():
    dialog = AdvancedEquationDialog()
    assert dialog.equation_text() == ""
    assert not ok_button(dialog).isEnabled()


def test_typing_builds_structure_and_updates_source_line():
    dialog = AdvancedEquationDialog()
    type_into(dialog, "a/b")
    assert dialog.equation_text() == r"\frac{a}{b}"
    assert dialog._source.text() == r"\frac{a}{b}"
    assert ok_button(dialog).isEnabled()


def test_editing_the_source_line_updates_the_visual_editor():
    dialog = AdvancedEquationDialog()
    dialog._source.setText(r"\sqrt{x}")
    dialog._source.textEdited.emit(r"\sqrt{x}")        # as if the user had typed it
    assert dialog.editor.latex() == r"\sqrt{x}"
    assert dialog.equation_text() == r"\sqrt{x}"


def test_invalid_latex_disables_ok_keeps_last_render_and_recovers():
    dialog = AdvancedEquationDialog(initial_latex="x")
    type_into(dialog, r"\badcommand")
    assert dialog.editor.model.stale
    assert dialog.equation_text() == ""                  # never hands back invalid LaTeX
    assert not ok_button(dialog).isEnabled()
    assert dialog._status.text()
    for _ in range(len(r"\badcommand")):
        QTest.keyClick(dialog.editor, Qt.Key.Key_Backspace)
    assert dialog.equation_text() == "x"
    assert ok_button(dialog).isEnabled() and dialog._status.text() == ""


def test_accept_is_refused_while_invalid():
    dialog = AdvancedEquationDialog(initial_latex="x")
    dialog.show()
    type_into(dialog, r"\badcommand")
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.isVisible()


def test_ok_accepts_valid_equation():
    dialog = AdvancedEquationDialog(initial_latex="x^{2}")
    dialog.show()
    ok_button(dialog).click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.equation_text() == "x^{2}"


def test_enter_in_editor_commits_when_valid():
    dialog = AdvancedEquationDialog(initial_latex="x")
    dialog.show()
    dialog.activateWindow()
    dialog.editor.setFocus()
    QApplication.processEvents()
    if not dialog.editor.hasFocus():
        pytest.skip("this Qt platform does not give the widget focus")
    QTest.keyClick(dialog.editor, Qt.Key.Key_Return)
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_losing_focus_does_not_commit():
    """Clicking Cancel takes focus away from the editor first; that must not
    be mistaken for 'Enter'."""
    dialog = AdvancedEquationDialog(initial_latex="x")
    dialog.show()
    dialog.activateWindow()
    dialog.editor.setFocus()
    QApplication.processEvents()
    dialog.editor.clearFocus()
    QApplication.processEvents()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.isVisible()


def test_escape_cancels():
    dialog = AdvancedEquationDialog(initial_latex="x")
    dialog.show()
    QTest.keyClick(dialog.editor, Qt.Key.Key_Escape)
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_set_initial_latex_reuses_the_dialog():
    dialog = AdvancedEquationDialog(initial_latex="a")
    dialog.set_initial_latex(r"\frac{x}{y}")
    assert dialog.editor.latex() == r"\frac{x}{y}"
    assert dialog._source.text() == r"\frac{x}{y}"


def test_foreground_color_is_applied_to_the_editor():
    dialog = AdvancedEquationDialog(foreground="#ff8800")
    assert dialog.editor.text_color().name() == "#ff8800"


def test_stored_invalid_equation_can_be_opened_but_not_committed_unchanged():
    dialog = AdvancedEquationDialog(initial_latex=r"\frac{a")
    assert dialog.equation_text() == "" and not ok_button(dialog).isEnabled()


# -- old DLL / no engine: plain LaTeX field ------------------------------------

class OldBridge(FakeRaTeXBridge):
    """A bridge built before the fork: SVG works, no layout export."""

    supports_layout_json = False

    def layout_json(self, *args, **kwargs):
        raise RuntimeError("no ratex_layout_json in this DLL")


def test_falls_back_to_plain_latex_field_with_an_old_dll():
    renderer.set_bridge_factory(OldBridge)
    assert not renderer.layout_available()
    dialog = AdvancedEquationDialog(initial_latex=r"\frac{a}{b}")
    assert not dialog.is_visual and dialog.editor is None
    assert dialog._notice is not None and "build_windows.ps1" in dialog._notice.text()
    assert dialog.equation_text() == r"\frac{a}{b}"
    dialog._fallback.setText(r"\sqrt{x}")
    assert dialog.equation_text() == r"\sqrt{x}"
    dialog._fallback.setText("")
    assert dialog.equation_text() == "" and not ok_button(dialog).isEnabled()


def test_falls_back_when_engine_is_unavailable():
    renderer.set_bridge_factory(UnavailableFakeBridge)
    assert not renderer.layout_available()
    dialog = AdvancedEquationDialog(initial_latex="x")
    assert not dialog.is_visual and dialog.equation_text() == "x"


def test_layout_available_true_for_fake_bridge():
    assert renderer.layout_available()


# -- the real engine -------------------------------------------------------------

@pytest.fixture
def real_engine():
    from tests.wysiwyg.conftest import real_library

    path = real_library()
    if path is None:
        pytest.skip("real RaTeX bridge not built (set QUICK_NOTES_RATEX_DLL)")
    from equations.ratex_bridge import RaTeXBridge

    old = os.environ.get("QUICK_NOTES_RATEX_DLL")
    os.environ["QUICK_NOTES_RATEX_DLL"] = str(path)
    try:
        bridge = RaTeXBridge(path)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"real bridge could not be loaded: {exc}")
    finally:
        if old is None:
            os.environ.pop("QUICK_NOTES_RATEX_DLL", None)
        else:
            os.environ["QUICK_NOTES_RATEX_DLL"] = old
    if not bridge.supports_layout_json:
        pytest.skip("bridge has no ratex_layout_json")
    renderer.set_bridge_factory(lambda: bridge)
    resources.clear_cache()
    return bridge


def test_real_engine_dialog_edits_a_fraction_and_renders(real_engine):
    dialog = AdvancedEquationDialog(initial_latex="", foreground="#000000")
    dialog.resize(680, 420)
    dialog.show()
    assert dialog.is_visual
    type_into(dialog, "x^2+a/b")
    assert dialog.equation_text() == r"x^{2+\frac{a}{b}}"       # typing continues inside the script
    img = dialog.grab().toImage()
    assert not img.isNull()
    dark = sum(1 for y in range(0, img.height(), 2) for x in range(0, img.width(), 2)
               if img.pixelColor(x, y).lightness() < 100)
    assert dark > 50                                             # real glyphs were painted


def test_real_engine_matrix_and_invalid_input(real_engine):
    dialog = AdvancedEquationDialog(initial_latex=r"\begin{pmatrix}a&b\\c&d\end{pmatrix}")
    assert dialog.equation_text() == r"\begin{pmatrix}a&b\\c&d\end{pmatrix}"
    type_into(dialog, r"\bad")
    assert dialog.equation_text() == "" and not ok_button(dialog).isEnabled()
