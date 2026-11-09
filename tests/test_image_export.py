"""Saving equations and chemistry diagrams as SVG / PNG, and the sharpness of their clipboard images
(ui/image_export.py, equations/resources.equation_svg, the editor menus)."""
from __future__ import annotations

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtGui import QColor, QGuiApplication, QImage, QTextCursor
from PySide6.QtWidgets import QApplication

from equations import renderer, resources
from tests.equation_fakes import FakeRaTeXBridge
from tests.test_inline_equation_boundaries import make_note
from tests.test_inline_equation_context_menu import menu_at, texts
from ui import image_export
from ui.editor import NoteEditor
from ui.image_export import ExportPicture


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def fake_bridge(qt_app):
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


@pytest.fixture
def editor(qt_app):
    ed = NoteEditor()
    ed.resize(640, 320)
    ed.set_equation_appearance("#202020", 16)
    ed.set_html("")
    ed.show()
    qt_app.processEvents()
    yield ed
    ed.close()


SQUARE = b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="40" viewBox="0 0 100 40"><rect width="100" height="40" fill="#000000"/></svg>'
PICTURE = ExportPicture(SQUARE, 100.0, 40.0)


class Diagrams:
    """The provider the editor draws and copies diagrams from."""

    def preview_svg(self, uri):
        return SQUARE

    def clipboard_text(self, uri):
        return "CCO"


def diagram_note(editor):
    editor.set_component_provider(Diagrams())
    editor.insert_component("component://v1/" + "a" * 64)
    cursor = QTextCursor(editor.document())
    cursor.setPosition(0)
    cursor.setPosition(1, QTextCursor.MoveMode.KeepAnchor)
    return cursor


# -- the shared rendering --------------------------------------------------------------------

def test_export_scale_keeps_small_pictures_sharp_and_big_ones_bounded():
    assert image_export.export_scale(100, 40) == image_export.TARGET_SIDE / 100
    assert image_export.export_scale(1000, 500) == image_export.MIN_SCALE
    assert image_export.export_scale(100000, 10) * 100000 <= image_export.MAX_SIDE
    assert image_export.export_scale(2, 2) == image_export.MAX_SCALE


def test_render_image_is_large_transparent_and_knows_its_size_in_the_note():
    image = image_export.render_image(PICTURE, scale=10)
    assert (image.width(), image.height()) == (1000, 400)
    assert image.devicePixelRatio() == 10
    assert image.dotsPerMeterX() == round(96 / 0.0254 * 10)
    clear = image_export.render_image(ExportPicture(SQUARE.replace(b"#000000", b"none"), 100, 40), scale=2)
    assert clear.pixelColor(5, 5).alpha() == 0
    white = image_export.render_image(ExportPicture(SQUARE.replace(b"#000000", b"none"), 100, 40),
                                      QColor("white"), scale=2)
    assert white.pixelColor(5, 5) == QColor("white")


def test_render_image_refuses_what_it_cannot_draw():
    assert image_export.render_image(ExportPicture(b"not svg", 10, 10)) is None
    assert image_export.render_image(ExportPicture(SQUARE, 0, 10)) is None


# -- the equation as an SVG file -----------------------------------------------------------------

def test_equation_svg_is_standalone_black_and_sized_in_pixels():
    drawn = resources.equation_svg(r"\frac{a}{b}", font_size=18.0)
    root = re.match(r"<svg\b[^>]*>", drawn.svg).group(0)
    assert 'xmlns="http://www.w3.org/2000/svg"' in root and "viewBox=" in root
    assert "pt" not in re.search(r'width="([^"]*)"', root).group(1)
    assert float(re.search(r'\swidth="([^"]*)"', root).group(1)) == pytest.approx(drawn.width, abs=1e-3)
    assert float(re.search(r'\sheight="([^"]*)"', root).group(1)) == pytest.approx(drawn.height, abs=1e-3)
    assert 'fill="#000000"' in drawn.svg


def test_equation_svg_scales_with_the_font_size_and_takes_a_colour():
    small = resources.equation_svg("x^2", font_size=12.0)
    big = resources.equation_svg("x^2", font_size=24.0, foreground="#ff0000")
    assert big.width == pytest.approx(small.width * 2) and big.height == pytest.approx(small.height * 2)
    assert 'fill="#ff0000"' in big.svg


def test_equation_svg_raises_for_bad_or_empty_latex():
    with pytest.raises(resources.EquationRenderError):
        resources.equation_svg(r"\badcommand{x}")
    with pytest.raises(resources.EquationRenderError):
        resources.equation_svg("  ")


# -- writing files ------------------------------------------------------------------------------

def ask_returning(monkeypatch, path, chosen_filter):
    monkeypatch.setattr(image_export.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), chosen_filter))


def test_save_svg_writes_the_svg_as_it_is(monkeypatch, tmp_path):
    ask_returning(monkeypatch, tmp_path / "eq", image_export.SVG_FILTER)
    written = image_export.save_picture(None, "Save", "equation", PICTURE)
    assert written == tmp_path / "eq.svg" and written.read_bytes() == SQUARE


def test_save_png_writes_a_large_png_with_the_right_background(monkeypatch, tmp_path):
    clear = ExportPicture(SQUARE.replace(b"#000000", b"none"), 100, 40)
    ask_returning(monkeypatch, tmp_path / "a.png", image_export.PNG_FILTER)
    image = QImage(str(image_export.save_picture(None, "Save", "x", clear)))
    assert image.width() >= image_export.TARGET_SIDE and image.pixelColor(2, 2).alpha() == 0

    ask_returning(monkeypatch, tmp_path / "b", image_export.PNG_WHITE_FILTER)
    path = image_export.save_picture(None, "Save", "x", clear)
    assert path == tmp_path / "b.png" and QImage(str(path)).pixelColor(2, 2) == QColor("white")


def test_a_typed_extension_beats_the_chosen_filter(monkeypatch, tmp_path):
    ask_returning(monkeypatch, tmp_path / "typed.svg", image_export.PNG_FILTER)
    assert image_export.ask_export_path(None, "Save", "x") == (tmp_path / "typed.svg", "svg")
    ask_returning(monkeypatch, tmp_path / "typed.PNG", image_export.SVG_FILTER)
    assert image_export.ask_export_path(None, "Save", "x") == (tmp_path / "typed.PNG", "png")


def test_cancelling_writes_nothing(monkeypatch, tmp_path):
    ask_returning(monkeypatch, "", "")
    assert image_export.save_picture(None, "Save", "x", PICTURE) is None
    assert list(tmp_path.iterdir()) == []


def test_a_failed_write_is_reported_not_raised(monkeypatch, tmp_path):
    shown = []
    monkeypatch.setattr(image_export.message_box, "warning", lambda *a: shown.append(a[2]))
    ask_returning(monkeypatch, tmp_path / "missing" / "x.svg", image_export.SVG_FILTER)
    assert image_export.save_picture(None, "Save", "x", PICTURE) is None
    assert shown and "x.svg" in shown[0]


# -- the editor ----------------------------------------------------------------------------------

def test_the_equation_menu_offers_save_and_saves_what_is_there(editor, monkeypatch, tmp_path):
    first, _second = make_note(editor, "a ", ("eq", "a+b"), " b ", ("eq", "c"), " d")
    menu = menu_at(editor, first)
    assert "Save equation as..." in texts(menu)
    ask_returning(monkeypatch, tmp_path / "out.svg", image_export.SVG_FILTER)
    next(a for a in menu.actions() if a.text() == "Save equation as...").trigger()
    svg = (tmp_path / "out.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg") and 'fill="#000000"' in svg


def test_a_diagram_menu_offers_save_and_saves_the_stored_svg(editor, monkeypatch, tmp_path):
    cursor = diagram_note(editor)
    menu = editor.build_context_menu(editor.cursorRect(cursor).center(),
                                     editor.viewport().mapToGlobal(editor.cursorRect(cursor).center()))
    save = next(a for a in menu.actions() if a.text() == "Save Diagram as...")
    assert save.isEnabled()
    ask_returning(monkeypatch, tmp_path / "d.svg", image_export.SVG_FILTER)
    save.trigger()
    assert (tmp_path / "d.svg").read_bytes() == SQUARE


def test_a_diagram_without_a_picture_cannot_be_saved(editor, monkeypatch):
    editor.set_component_provider(None)
    shown = []
    monkeypatch.setattr("ui.component_support.message_box.warning", lambda *a: shown.append(a[2]))
    editor.save_component_as("component://v1/" + "b" * 64)
    assert shown


def test_copied_equation_images_are_sharp(editor):
    first, = make_note(editor, "a ", ("eq", "a+b"), " b")
    cursor = QTextCursor(editor.document())
    cursor.setPosition(first)
    cursor.setPosition(first + 1, QTextCursor.MoveMode.KeepAnchor)
    editor.copy_equation_as(cursor, "image")
    image = QGuiApplication.clipboard().image()
    assert image.devicePixelRatio() >= image_export.MIN_SCALE      # it used to be 2
    assert image.pixelColor(0, 0) == QColor("white")


def test_copied_diagram_images_are_sharp(editor):
    diagram_note(editor)
    assert editor.copy_component_as("component://v1/" + "a" * 64, "image")
    assert QGuiApplication.clipboard().image().devicePixelRatio() >= image_export.MIN_SCALE


def test_html_copy_keeps_the_note_size_for_the_big_pictures(editor):
    first, = make_note(editor, "a ", ("eq", "a+b"), " b")
    cursor = QTextCursor(editor.document())
    cursor.select(QTextCursor.SelectionType.Document)
    editor.setTextCursor(cursor)
    html = editor.createMimeDataFromSelection().html()
    width = int(re.search(r'<img src="data:image/png;base64,[^"]*"[^>]*?\swidth="(\d+)"', html).group(1))
    assert 20 < width < 400                            # logical px, not the 1600 px of the file
