"""Equations keep a little breathing room inside their slot in the text, so the selection
highlight and the live-editing outline do not hug the formula.  Resting and live equations use
the same margin, so entering one neither moves nor resizes it."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QTextCursor

from equations.resources import POINTS_TO_PIXELS
from tests.test_inline_equation_session import (  # noqa: F401  (fixtures and helpers shared with step 3)
    build, editor, fake_bridge, qt_app)
from ui.inline_images import EQUATION_MARGIN_X_EM, EQUATION_MARGIN_Y_EM, equation_margin


def slot_width(editor, pos):
    a, b = QTextCursor(editor.document()), QTextCursor(editor.document())
    a.setPosition(pos)
    b.setPosition(pos + 1)
    return editor.cursorRect(b).x() - editor.cursorRect(a).x()


def test_the_margin_is_a_fraction_of_the_font_size():
    assert equation_margin(20.0) == pytest.approx((20.0 * EQUATION_MARGIN_X_EM, 20.0 * EQUATION_MARGIN_Y_EM))
    assert equation_margin(40.0) == pytest.approx(tuple(2 * v for v in equation_margin(20.0)))
    assert 0.1 < EQUATION_MARGIN_X_EM < 0.6 and 0.05 < EQUATION_MARGIN_Y_EM < 0.4   # "a bit", not a gap


def test_the_resting_slot_is_the_picture_plus_the_margin_on_every_side(editor):
    pos = build(editor, "a+b")
    handler = editor._image_handler
    fmt = handler.equation_format_at(editor.document(), pos)
    inner = handler._equation_picture_size(fmt)
    slot = handler._equation_size(fmt)
    mx, my = equation_margin(handler.em_points(fmt) * POINTS_TO_PIXELS)
    assert slot.width() == pytest.approx(inner.width() + 2 * mx)
    assert slot.height() == pytest.approx(inner.height() + 2 * my)


def test_entering_an_equation_does_not_move_or_resize_it(editor):
    pos = build(editor, "a+b")
    resting = slot_width(editor, pos)
    editor.begin_equation_edit(pos, caret="start")
    editor.viewport().repaint()
    live = slot_width(editor, pos)
    # The real engine agrees to a rounding hair; the fake one lays its own text out a few px wider
    # (that gap is the same with no margin at all, so it is not what is tested here).
    real = editor._live_layout_provider is None
    assert live == pytest.approx(resting, abs=1.5 if real else 4.0)


def test_the_live_drawing_starts_inside_the_slot_by_the_margin(editor):
    pos = build(editor, "a+b")
    editor.begin_equation_edit(pos, caret="start")
    editor.viewport().repaint()
    handler = editor._image_handler
    canvas = editor.live_equation_canvas()
    slot = handler.active_rect()
    mx, my = equation_margin(canvas.em_px())
    origin = canvas.origin()
    assert origin.x() == pytest.approx(slot.left() + mx)
    assert origin.y() == pytest.approx(slot.top() + my)
    w, h = canvas.content_size()
    assert slot.width() == pytest.approx(w + 2 * mx, abs=0.05)
    assert slot.height() == pytest.approx(h + 2 * my, abs=0.05)


def test_a_bigger_equation_gets_a_bigger_margin(editor):
    pos = build(editor, "a+b")
    handler = editor._image_handler
    cursor = QTextCursor(editor.document())
    cursor.setPosition(pos)
    cursor.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
    small = handler._equation_size(handler.equation_format_at(editor.document(), pos))
    editor._resize_equation(cursor, 8.0)
    big = handler._equation_size(handler.equation_format_at(editor.document(), pos))
    assert big.width() > small.width() and big.height() > small.height()
