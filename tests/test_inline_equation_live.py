"""The live equation inside the note: painted by the object itself, in the slot the text reserved.

These tests use a real NoteEditor, a real inline-image handler and a real EquationCanvas
(with the fake layout / fake bridge, so they run anywhere).  Step 2 of inline editing: no
keyboard or mouse routing yet -- the canvas is driven directly.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter, QPainterPath, QTextCursor
from PySide6.QtWidgets import QApplication

from equations import renderer, resources
from equations.wysiwyg.canvas import EquationCanvas
from equations.wysiwyg.fake_layout import FakeLayout
from equations.wysiwyg.canvas import default_layout_provider
from tests.equation_fakes import FakeRaTeXBridge
from ui.inline_images import equation_margin
from ui.editor import NoteEditor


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
def real_engine(qt_app):
    """The real RaTeX bridge (set QUICK_NOTES_RATEX_DLL off Windows); skips without it.

    The fake bridge draws every equation at a fixed height unrelated to its layout, so
    anything that compares the drawn picture with the layout (caret height, a taller
    fraction) needs the real one.
    """
    renderer.set_bridge_factory(None)
    resources.clear_cache()
    if not (renderer.is_available() and renderer.layout_available()):
        pytest.skip("real RaTeX bridge with layout support not available")
    yield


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


def eq_position(editor):
    """Index of the first equation object character in the note."""
    text = editor.document().toPlainText()
    return text.index("￼")


def new_canvas(editor, latex, real=False):
    provider = default_layout_provider if real else FakeLayout()
    return EquationCanvas(editor.viewport(), latex=latex, layout_provider=provider)


def go_live(editor, latex, real=False):
    """Insert ``latex`` in 'before <eq> after' and make the equation live; returns (canvas, position)."""
    editor.setPlainText("before ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation(latex, cursor=cursor)
    editor.textCursor().insertText(" after")
    QApplication.processEvents()
    pos = eq_position(editor)
    canvas = new_canvas(editor, latex, real)
    editor._image_handler.set_active(editor.document(), pos, canvas)
    QApplication.processEvents()
    return canvas, pos


def key(k, text=""):
    return QKeyEvent(QEvent.Type.KeyPress, k, Qt.NoModifier, text)


def viewport_image(editor):
    QApplication.processEvents()
    return editor.viewport().grab().toImage()


def without_outline(editor, image):
    """``image`` with the thin accent outline of the live equation (its slot's edge) blanked.

    The outline is the one thing that is *meant* to differ between a resting equation and
    the live one; everything else must be pixel for pixel the same.
    """
    handler = editor._image_handler
    rect = handler.active_rect().translated(-editor.horizontalScrollBar().value(),
                                            -editor.verticalScrollBar().value())
    assert not rect.isEmpty()
    ring = QPainterPath()
    ring.addRect(rect.adjusted(-3, -3, 3, 3))
    inner = QPainterPath()
    inner.addRect(rect.adjusted(3, 3, -3, -3))
    out = QImage(image)
    painter = QPainter(out)
    try:
        painter.fillPath(ring.subtracted(inner), QColor(255, 0, 255))
    finally:
        painter.end()
    return out


def max_pixel_difference(a, b):
    """Largest per-channel difference (0-255) between two same-sized images."""
    assert a.size() == b.size()
    worst = 0
    for y in range(a.height()):
        for x in range(a.width()):
            if a.pixel(x, y) != b.pixel(x, y):
                ca, cb = a.pixelColor(x, y), b.pixelColor(x, y)
                worst = max(worst, abs(ca.red() - cb.red()), abs(ca.green() - cb.green()),
                            abs(ca.blue() - cb.blue()), abs(ca.alpha() - cb.alpha()))
    return worst


def cursor_x_after_equation(editor, pos):
    c = QTextCursor(editor.document())
    c.setPosition(pos + 1)
    return editor.cursorRect(c).x()


LATEXES = [r"\frac{a}{b}", "x^2", r"\sqrt{x+1}", "abc", r"\alpha+\beta"]


@pytest.mark.parametrize("latex", LATEXES)
def test_going_live_changes_nothing_you_can_see(editor, latex):
    editor.setPlainText("before ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation(latex, cursor=cursor)
    editor.textCursor().insertText(" after")
    QApplication.processEvents()
    pos = eq_position(editor)
    resting_x = cursor_x_after_equation(editor, pos)
    resting = viewport_image(editor)

    canvas = new_canvas(editor, latex)         # unfocused: no caret yet
    editor._image_handler.set_active(editor.document(), pos, canvas)
    live = viewport_image(editor)

    assert cursor_x_after_equation(editor, pos) == resting_x     # same width: no jump in the text
    assert without_outline(editor, live) == without_outline(editor, resting)   # same pixels


def test_the_painted_rectangle_is_the_reserved_slot(editor):
    canvas, pos = go_live(editor, r"\frac{a}{b}")
    viewport_image(editor)
    handler = editor._image_handler
    rect = handler.active_rect()
    w, h = canvas.content_size()
    assert not rect.isEmpty()
    mx, my = equation_margin(canvas.em_px())        # the slot is the picture plus its breathing room
    assert (rect.width(), rect.height()) == pytest.approx((w + 2 * mx, h + 2 * my), abs=0.05)   # Qt rounds object sizes a hair


def test_editing_resizes_the_slot_and_the_text_follows(editor):
    canvas, pos = go_live(editor, "a")
    before_x = cursor_x_after_equation(editor, pos)
    rect_before = editor._image_handler.active_rect()

    for ch in "+b+c+d":                         # the equation grows
        assert canvas.handle_key(key(Qt.Key_A, ch))
    viewport_image(editor)

    rect = editor._image_handler.active_rect()
    assert rect.width() > rect_before.width()
    assert cursor_x_after_equation(editor, pos) > before_x
    w, h = canvas.content_size()
    mx, my = equation_margin(canvas.em_px())        # the slot is the picture plus its breathing room
    assert (rect.width(), rect.height()) == pytest.approx((w + 2 * mx, h + 2 * my), abs=0.05)   # Qt rounds object sizes a hair
    assert rect.left() == pytest.approx(rect_before.left(), abs=0.01)   # the left edge stays put


def test_a_fraction_makes_the_slot_taller(editor, real_engine):
    canvas, pos = go_live(editor, "a", real=True)
    h0 = editor._image_handler.active_rect().height()
    canvas.handle_key(key(Qt.Key_Slash, "/"))
    canvas.handle_key(key(Qt.Key_B, "b"))
    viewport_image(editor)
    assert editor._image_handler.active_rect().height() > h0


def test_the_caret_is_drawn_where_the_repaint_region_covers_it(editor, real_engine):
    canvas, pos = go_live(editor, "ab", real=True)
    unfocused = viewport_image(editor)
    canvas.set_focused(True)
    canvas._caret_on = True
    focused = viewport_image(editor)
    assert focused != unfocused
    handler = editor._image_handler
    dirty = handler.active_dirty_rect()
    slot = handler.active_rect()
    assert dirty.contains(slot)                      # the region is at least the slot
    offset_x, offset_y = editor.horizontalScrollBar().value(), editor.verticalScrollBar().value()
    changed = [(x, y) for y in range(focused.height()) for x in range(focused.width())
               if focused.pixel(x, y) != unfocused.pixel(x, y)]
    assert changed
    for x, y in changed:        # nothing outside what a blink repaints (the editor adds 2 px for the pen)
        assert dirty.left() - 2 <= x + offset_x <= dirty.right() + 2
        assert dirty.top() - 2 <= y + offset_y <= dirty.bottom() + 2


def test_blink_repaints_only_the_equation(editor):
    canvas, pos = go_live(editor, "ab")
    viewport_image(editor)
    seen = []
    editor._image_handler.activeRepaint.connect(seen.append)
    canvas.set_focused(True)
    canvas._toggle_caret()
    assert seen and seen[-1] == editor._image_handler.active_dirty_rect()
    assert seen[-1].contains(editor._image_handler.active_rect())


def test_clearing_restores_the_resting_equation(editor):
    canvas, pos = go_live(editor, "a")
    for ch in "+b+c":
        canvas.handle_key(key(Qt.Key_A, ch))
    viewport_image(editor)
    handler = editor._image_handler
    seen = []
    handler.activeRepaint.connect(seen.append)
    handler.clear_active()
    QApplication.processEvents()
    assert handler.active_canvas() is None and handler.active_position() is None
    assert seen                                           # the area is repainted
    # the stored equation was not touched (the live text is only written back when editing ends)
    resting_w = handler._equation_size(editor._image_handler.equation_format_at(editor.document(), pos)).width()
    c = QTextCursor(editor.document())
    c.setPosition(pos)
    c.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
    assert "equation://" in c.charFormat().toImageFormat().name()
    assert resting_w > 0
    # editing the canvas now no longer touches the note
    canvas.handle_key(key(Qt.Key_A, "z"))
    viewport_image(editor)
    assert handler.active_rect().isEmpty()


def test_the_live_position_follows_edits_before_it(editor):
    canvas, pos = go_live(editor, "a")
    handler = editor._image_handler
    c = QTextCursor(editor.document())
    c.setPosition(0)
    c.insertText("hello ")
    QApplication.processEvents()
    assert handler.active_position() == pos + len("hello ")
    assert eq_position(editor) == handler.active_position()
    viewport_image(editor)
    assert not handler.active_rect().isEmpty()
    # still the live one: typing still resizes it
    w0 = handler.active_rect().width()
    for ch in "+b+c":
        canvas.handle_key(key(Qt.Key_A, ch))
    viewport_image(editor)
    assert handler.active_rect().width() > w0


def test_only_one_equation_is_live(editor):
    editor.setPlainText("")
    for latex in ("a", "b", "c"):
        c = editor.textCursor()
        c.movePosition(QTextCursor.MoveOperation.End)
        editor.insert_equation(latex, cursor=c)
        editor.textCursor().insertText(" ")
    QApplication.processEvents()
    text = editor.document().toPlainText()
    positions = [i for i, ch in enumerate(text) if ch == "￼"]
    handler = editor._image_handler
    first, second = new_canvas(editor, "a"), new_canvas(editor, "b")
    handler.set_active(editor.document(), positions[0], first)
    handler.set_active(editor.document(), positions[1], second)
    assert handler.active_canvas() is second
    assert handler.active_position() == positions[1]
    # the first canvas is released: editing it no longer reflows the note
    first.handle_key(key(Qt.Key_A, "x"))
    viewport_image(editor)
    assert handler.active_canvas() is second


def test_a_non_equation_position_is_refused(editor):
    editor.setPlainText("just text")
    with pytest.raises(ValueError):
        editor._image_handler.set_active(editor.document(), 2, new_canvas(editor, "a"))


def test_it_stays_aligned_when_the_note_is_scrolled(editor, qt_app):
    editor.setPlainText("\n".join(f"line {i}" for i in range(60)) + "\nbefore ")
    c = editor.textCursor()
    c.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation(r"\frac{a}{b}", cursor=c)
    editor.textCursor().insertText(" after")
    QApplication.processEvents()
    pos = eq_position(editor)
    resting = None
    editor.verticalScrollBar().setValue(editor.verticalScrollBar().maximum())
    QApplication.processEvents()
    assert editor.verticalScrollBar().value() > 0
    resting = viewport_image(editor)

    canvas = new_canvas(editor, r"\frac{a}{b}")
    editor._image_handler.set_active(editor.document(), pos, canvas)
    live = viewport_image(editor)
    assert without_outline(editor, live) == without_outline(editor, resting)   # same pixels, scrolled

    rect = editor._image_handler.active_rect()
    top_in_viewport = rect.top() - editor.verticalScrollBar().value()
    assert 0 <= top_in_viewport < editor.viewport().height()


REAL_LATEXES = LATEXES + [r"\begin{pmatrix}a&b\\c&d\end{pmatrix}", r"\sum_{i=0}^{n} i^2",
                          r"\int_0^1 x\,dx", r"\frac{\frac{a}{b}}{c}"]


@pytest.mark.parametrize("latex", REAL_LATEXES)
def test_going_live_changes_nothing_you_can_see_real_engine(editor, real_engine, latex):
    editor.setPlainText("before ")
    cursor = editor.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    editor.insert_equation(latex, cursor=cursor)
    editor.textCursor().insertText(" after")
    QApplication.processEvents()
    pos = eq_position(editor)
    resting_x = cursor_x_after_equation(editor, pos)
    resting = viewport_image(editor)

    canvas = new_canvas(editor, latex, real=True)
    editor._image_handler.set_active(editor.document(), pos, canvas)
    live = viewport_image(editor)

    assert cursor_x_after_equation(editor, pos) == resting_x
    # Qt rounds the slot to 1/64 px while the canvas draws at the exact size, so a few edge
    # pixels differ by a level or two; anything visible would be far larger than this.
    assert max_pixel_difference(without_outline(editor, live), without_outline(editor, resting)) <= 8
