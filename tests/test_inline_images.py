"""Equations and pictures in the note editor: sharp, text-like, resizable."""
import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication

from equations import renderer, resources
from equations.model import encode_equation_uri
from tests.equation_fakes import FakeRaTeXBridge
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
    ed.set_equation_appearance("#202020", 16)
    ed.set_html("")
    ed.show()
    qt_app.processEvents()
    yield ed
    ed.close()


def _equation_imgs(html):
    return re.findall(r"<img[^>]*equation://[^>]*>", html)


def _select_char(editor, position):
    cursor = QTextCursor(editor.document())
    cursor.setPosition(position)
    cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
    editor.setTextCursor(cursor)
    return cursor


# -- colouring never adds an outline --------------------------------------------


def test_recolor_does_not_add_a_stroke_to_glyphs():
    svg = '<svg viewBox="0 0 10 10"><path d="M0 0" fill="rgb(0,0,0)" stroke="none"/></svg>'
    out = resources._recolor_svg(svg, QColor("#ff0000"))
    assert 'fill="#ff0000"' in out
    assert 'stroke="none"' in out
    assert "<style" not in out and "!important" not in out


def test_recolor_still_tints_stroked_lines():
    svg = '<svg><line stroke="rgb(0,0,0)" stroke-width="2"/></svg>'
    assert 'stroke="#00ff00"' in resources._recolor_svg(svg, QColor("#00ff00"))


# -- vector equations ------------------------------------------------------------


def test_equation_vector_size_comes_from_the_viewbox_and_is_cached():
    first = resources.equation_vector("x^2", QColor("#fff"))
    assert first is not None and first.width > 0 and first.height > 0
    assert resources.equation_vector("x^2", QColor("#fff")) is first


def test_equation_vector_returns_none_for_bad_latex_without_raising():
    assert resources.equation_vector(r"\badcommand{x}", QColor("#fff")) is None
    assert resources.equation_vector("", QColor("#fff")) is None


# -- the editor paints through our handler ---------------------------------------


def test_editor_replaces_the_builtin_image_handler(editor):
    handler = editor.document().documentLayout().handlerForObject(
        QTextFormat.ObjectTypes.ImageObject
    )
    assert handler is not None


def test_inserted_equation_is_centered_and_text_after_it_is_plain(editor):
    editor.insert_equation("a/b", editor="basic")
    html = editor.to_html()
    (img,) = _equation_imgs(html)
    assert "vertical-align: middle" in img
    assert "width=" not in img  # follows the Settings default until resized

    editor.textCursor().insertText("tail")
    tail_fmt = editor.document().find("tail").charFormat()
    assert not tail_fmt.isImageFormat()
    assert tail_fmt.verticalAlignment() != tail_fmt.VerticalAlignment.AlignMiddle


def test_default_size_from_settings_applies_to_unresized_equations(editor):
    editor.insert_equation("x^2")
    handler = editor._image_handler
    fmt = editor.document().find("￼").charFormat().toImageFormat()
    small = handler.intrinsicSize(editor.document(), 0, fmt)
    editor.set_equation_appearance("#202020", 32)
    big = handler.intrinsicSize(editor.document(), 0, fmt)
    assert big.height() == pytest.approx(small.height() * 2, rel=0.01)


def test_resizing_an_equation_like_text_persists_in_the_html(editor):
    editor.insert_equation("x^2")
    _select_char(editor, 0)
    editor.increase_font_size()
    editor.increase_font_size()  # 16pt -> 20pt
    (img,) = _equation_imgs(editor.to_html())
    assert "width=" in img and "height=" in img

    # reload the note: the explicit size survives
    reloaded = NoteEditor()
    reloaded.set_equation_appearance("#202020", 16)
    reloaded.set_html(editor.to_html())
    fmt = reloaded.document().find("￼").charFormat().toImageFormat()
    assert reloaded._image_handler.em_points(fmt) == pytest.approx(20.0, abs=0.1)
    reloaded.close()


def test_resizing_back_to_the_default_size_clears_the_explicit_size(editor):
    editor.insert_equation("x^2")
    cursor = _select_char(editor, 0)
    editor.increase_font_size()
    editor.decrease_font_size()
    assert "width=" not in _equation_imgs(editor.to_html())[0]
    assert cursor.hasSelection()


def test_resizing_next_to_an_equation_without_a_selection(editor):
    editor.insert_equation("x^2")  # caret ends up right after it
    editor.increase_font_size()
    assert "width=" in _equation_imgs(editor.to_html())[0]


def test_selected_text_and_equation_are_resized_independently(editor):
    editor.textCursor().insertText("hello ")
    editor.insert_equation("x^2")
    editor.selectAll()
    editor.increase_font_size()
    html = editor.to_html()
    assert "width=" in _equation_imgs(html)[0]
    assert "font-size" in html  # the text part grew too


def test_replacing_an_equation_keeps_its_size(editor):
    editor.insert_equation("x^2")
    cursor = _select_char(editor, 0)
    editor.increase_font_size()
    cursor = _select_char(editor, 0)
    editor._replace_equation_at_cursor(cursor, "y^3", editor="basic")
    (img,) = _equation_imgs(editor.to_html())
    assert "width=" in img
    fmt = editor.document().find("￼").charFormat().toImageFormat()
    assert editor._image_handler.em_points(fmt) == pytest.approx(18.0, abs=0.1)


def test_old_equations_get_centered_when_a_note_is_loaded(editor):
    legacy = f'<p>a <img src="{encode_equation_uri("x")}" /> b</p>'
    editor.set_html(legacy)
    fmt = editor.document().find("￼").charFormat()
    assert fmt.verticalAlignment() == fmt.VerticalAlignment.AlignMiddle
    assert not editor.document().isUndoAvailable()  # a load-time fix isn't an undo step


def test_equation_that_fails_to_render_still_has_a_size_and_paints(editor):
    editor.insert_equation(r"\badcommand{x}")
    fmt = editor.document().find("￼").charFormat().toImageFormat()
    size = editor._image_handler.intrinsicSize(editor.document(), 0, fmt)
    assert size.width() > 0 and size.height() > 0
    editor.viewport().repaint()  # placeholder is painted without raising


def test_clicking_either_side_of_an_equation_finds_it(editor, qt_app):
    editor.textCursor().insertText("ab ")
    editor.insert_equation("x^2")
    editor.textCursor().insertText(" cd")
    qt_app.processEvents()
    doc = editor.document()
    position = doc.toPlainText().index("￼")
    before = QTextCursor(doc)
    before.setPosition(position)
    after = QTextCursor(doc)
    after.setPosition(position + 1)
    left, right = editor.cursorRect(before), editor.cursorRect(after)
    middle = left.center()
    middle.setX((left.x() + right.x()) // 2)
    for x in (left.x() + 3, middle.x(), right.x() - 3):
        point = middle
        point.setX(x)
        found = editor._object_cursor_at(point)
        assert found is not None and found.selectionStart() == position
    far = middle
    far.setX(right.x() + 60)
    assert editor._object_cursor_at(far) is None


# -- pictures --------------------------------------------------------------------


def _picture(width, height):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setPen(QColor("black"))
    for x in range(0, width, 4):
        painter.drawLine(x, 0, x, height)
    painter.end()
    return image


def test_picture_keeps_its_pixels_but_is_shown_at_a_sane_size(editor):
    editor._insert_image(_picture(1500, 1000))
    html = editor.to_html()
    assert 'width="600"' in html and 'height="400"' in html
    payload = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", html).group(1)
    stored = QImage.fromData(__import__("base64").b64decode(payload))
    assert stored.width() == 1500  # not shrunk to the 600px display size


def test_very_large_pictures_are_capped(editor):
    editor._insert_image(_picture(3000, 1000))
    payload = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", editor.to_html()).group(1)
    stored = QImage.fromData(__import__("base64").b64decode(payload))
    assert stored.width() == NoteEditor._MAX_STORED_IMAGE_WIDTH


def test_picture_is_painted_smoothly_when_shown_smaller(editor, qt_app):
    """A fine 1px/4px stripe pattern shown at 40% size must come out as
    soft greys (area-averaged), not hard black/white aliasing."""
    editor._insert_image(_picture(1000, 200))
    qt_app.processEvents()
    editor.verticalScrollBar().setValue(0)
    shot = editor.viewport().grab().toImage()
    greys = {QColor(shot.pixel(x, 20)).red() for x in range(0, 300)}
    mid_tones = [g for g in greys if 40 < g < 215]
    assert mid_tones, "expected anti-aliased mid-tones, got hard pixels"


def test_picture_can_be_resized_and_deleted_via_object_cursor(editor):
    editor._insert_image(_picture(800, 400))
    doc = editor.document()
    position = doc.toPlainText().index("￼")
    cursor = _select_char(editor, position)
    editor._set_image_width(cursor, 300)
    assert 'width="300"' in editor.to_html()
    cursor = _select_char(editor, position)
    editor._delete_image(cursor)
    assert "<img" not in editor.to_html()
