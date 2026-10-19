"""Copy / paste of equations in the note editor (ui/equation_clipboard.py)."""
from __future__ import annotations

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from equations import renderer, resources
from equations.model import decode_equation_uri
from tests.equation_fakes import FakeRaTeXBridge
from ui.editor import NoteEditor
from ui.equation_clipboard import QUICK_MIME

OBJ = "￼"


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
    ed.resize(600, 400)
    ed.set_equation_appearance("#202020", 18)
    ed.set_html("")
    ed.show()
    qt_app.processEvents()
    yield ed
    ed.close()


def equations_in(editor):
    out = []
    for tag in re.findall(r"<img[^>]*equation://[^>]*>", editor.to_html()):
        name = re.search(r'src="([^"]+)"', tag).group(1)
        out.append(decode_equation_uri(name.replace("&amp;", "&")).latex)
    return out


def paste(editor, text):
    mime = QMimeData()
    mime.setText(text)
    editor.insertFromMimeData(mime)


def select_all(editor):
    cursor = QTextCursor(editor.document())
    cursor.select(QTextCursor.SelectionType.Document)
    editor.setTextCursor(cursor)


# ---- paste --------------------------------------------------------------------------

def test_pasted_dollars_become_an_equation_and_text_stays(editor):
    paste(editor, "Pythagoras: $a^2+b^2=c^2$ holds.")
    assert equations_in(editor) == ["a^2+b^2=c^2"]
    assert editor.toPlainText() == f"Pythagoras: {OBJ} holds."


def test_paste_is_one_undo_step(editor):
    paste(editor, "x $a$ y $b$ z")
    assert len(equations_in(editor)) == 2
    editor.undo()
    assert editor.toPlainText() == "" and equations_in(editor) == []


def test_display_math_goes_on_its_own_line(editor):
    paste(editor, r"before \[ x^2 \] after")
    assert editor.toPlainText() == f"before \n{OBJ}\n after"


def test_money_and_plain_text_use_the_default_paste(editor):
    paste(editor, "it costs $5 and $6 only")
    assert equations_in(editor) == [] and editor.toPlainText() == "it costs $5 and $6 only"


def test_unrenderable_latex_stays_text(editor):
    paste(editor, r"keep $\badcommand$ as typed")
    assert equations_in(editor) == [] and "$\\badcommand$" in editor.toPlainText()


def test_bare_latex_line_is_offered_not_applied(editor):
    paste(editor, r"\frac{-b \pm \sqrt{b^{2}-4ac}}{2a}")
    assert equations_in(editor) == []                     # heuristic: only through the chip
    assert editor._paste_chip is not None and not editor._paste_chip.isHidden()
    editor._chip_convert_all()
    assert equations_in(editor) == [r"\frac{-b \pm \sqrt{b^{2}-4ac}}{2a}"]


def test_keep_as_text_puts_the_original_back(editor):
    editor.insertPlainText("start ")
    paste(editor, "see $x^2$ here")
    assert equations_in(editor) == ["x^2"]
    editor._chip_keep_as_text()
    assert equations_in(editor) == [] and editor.toPlainText() == "start see $x^2$ here"


def test_ask_mode_pastes_text_then_converts_on_request(editor):
    editor.set_latex_clipboard_prefs("ask", "dollar")
    paste(editor, "see $x^2$ here")
    assert equations_in(editor) == [] and editor.toPlainText() == "see $x^2$ here"
    editor._chip_convert_all()
    assert equations_in(editor) == ["x^2"] and editor.toPlainText() == f"see {OBJ} here"


def test_never_mode_leaves_text_alone(editor):
    editor.set_latex_clipboard_prefs("never", "dollar")
    paste(editor, "see $x^2$ here")
    assert equations_in(editor) == []


def test_paste_replaces_the_selection(editor):
    editor.insertPlainText("AAA")
    select_all(editor)
    paste(editor, "$x$")
    assert editor.toPlainText() == OBJ


def test_plain_paste_never_converts(editor, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    class Clip:
        def text(self):
            return "$x^2$"

    monkeypatch.setattr(QGuiApplication, "clipboard", staticmethod(lambda: Clip()))
    editor.paste_plain_text()
    assert editor.toPlainText() == "$x^2$" and equations_in(editor) == []


def test_convert_selected_text(editor):
    editor.insertPlainText(r"so $\alpha+\beta$ and \(\gamma\)")
    select_all(editor)
    assert editor.selection_has_math_text()
    assert editor.convert_selection_to_equations()
    assert equations_in(editor) == [r"\alpha+\beta", r"\gamma"]


# ---- copy ---------------------------------------------------------------------------

def test_copy_writes_latex_in_plain_text(editor):
    editor.insertPlainText("a ")
    editor.insert_equation(r"\frac{x}{y}")
    editor.insertPlainText(" b")
    select_all(editor)
    mime = editor.createMimeDataFromSelection()
    assert mime.text() == r"a $\frac{x}{y}$ b"
    assert OBJ not in mime.text()


def test_copy_html_has_pictures_with_the_latex_as_alt_text(editor):
    editor.insert_equation("x^2")
    select_all(editor)
    mime = editor.createMimeDataFromSelection()
    html = mime.html()
    assert "data:image/png;base64," in html and 'alt="x^2"' in html and "equation://" not in html
    assert mime.hasFormat(QUICK_MIME) and b"equation://" in bytes(mime.data(QUICK_MIME))


def test_copy_of_one_equation_also_offers_an_image(editor):
    editor.insert_equation("x^2")
    select_all(editor)
    assert editor.createMimeDataFromSelection().hasImage()
    editor.insertPlainText(" and text")
    select_all(editor)
    assert not editor.createMimeDataFromSelection().hasImage()


def test_alone_on_a_line_uses_display_wrapping(editor):
    editor.insertPlainText("intro\n")
    editor.insert_equation("x^2")
    select_all(editor)
    assert editor.createMimeDataFromSelection().text() == "intro\n$$x^2$$"


def test_copy_format_setting(editor):
    editor.insertPlainText("a ")
    editor.insert_equation("x")
    select_all(editor)
    editor.set_latex_clipboard_prefs("auto", "paren")
    assert editor.createMimeDataFromSelection().text() == r"a \(x\)"
    editor.set_latex_clipboard_prefs("auto", "bare")
    assert editor.createMimeDataFromSelection().text() == "a x"


def test_copy_without_equations_is_untouched(editor):
    editor.insertPlainText("just words")
    select_all(editor)
    mime = editor.createMimeDataFromSelection()
    assert mime.text() == "just words" and not mime.hasFormat(QUICK_MIME)


def test_copy_then_paste_back_keeps_the_equation_lossless(editor):
    editor.insertPlainText("keep ")
    editor.insert_equation(r"\sqrt{2}", editor="basic")
    select_all(editor)
    mime = editor.createMimeDataFromSelection()
    editor.set_html("")
    editor.insertFromMimeData(mime)
    assert equations_in(editor) == [r"\sqrt{2}"] and editor.toPlainText() == f"keep {OBJ}"


def test_copy_equation_as_actions(editor, monkeypatch):
    from PySide6.QtGui import QGuiApplication

    class Clip:
        def __init__(self):
            self.value = None

        def setText(self, text):
            self.value = ("text", text)

        def setImage(self, image):
            self.value = ("image", image.isNull())

    clip = Clip()
    monkeypatch.setattr(QGuiApplication, "clipboard", staticmethod(lambda: clip))
    editor.insert_equation("x^2")
    select_all(editor)
    cursor = editor.textCursor()
    editor.copy_equation_as(cursor, "latex")
    assert clip.value == ("text", "x^2")
    editor.copy_equation_as(cursor, "markdown")
    assert clip.value == ("text", "$$x^2$$")      # alone on its line: display math
    editor.copy_equation_as(cursor, "image")
    assert clip.value == ("image", False)


def test_dialog_opens_prefilled_from_selected_latex_text(editor):
    editor.insertPlainText("$$x^2$$")
    select_all(editor)
    editor.open_equation_dialog()
    d = editor.equation_dialog
    assert d.editor.latex() == "x^2"
    d.accept()
    QApplication.processEvents()
    assert equations_in(editor) == ["x^2"] and editor.toPlainText() == OBJ
