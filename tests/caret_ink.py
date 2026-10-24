"""Is the note's own text caret painted?  Answered by looking at the pixels.

The caret is not a property Qt exposes, and the way it fails depends on the display: with a
fractional scale (125 %, 150 %) Qt draws it differently from 100 %.  So the check renders the
editor's viewport at a fractional scale and looks for a tall, thin dark line at the text cursor.
"""
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter
from PySide6.QtTest import QTest


def _render(editor, scale: float) -> QImage:
    viewport = editor.viewport()
    image = QImage(int(viewport.width() * scale) + 1, int(viewport.height() * scale) + 1,
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("white"))
    painter = QPainter(image)
    try:
        painter.scale(scale, scale)
        viewport.render(painter, QPoint())
    finally:
        painter.end()
    return image


def _caret_ink(editor, scale: float) -> bool:
    caret: QRect = editor.cursorRect()
    image = _render(editor, scale)
    left, right = round(caret.left() * scale) - 2, round(caret.left() * scale) + 2
    # the caret is as tall as the text, not as the (maybe taller) line it sits on
    need = int(QFontMetrics(editor.font()).height() * scale * 0.6)
    for x in range(max(left, 0), min(right, image.width() - 1) + 1):
        run = best = 0
        for y in range(max(int(caret.top() * scale), 0), min(int(caret.bottom() * scale) + 1, image.height())):
            if QColor(image.pixel(x, y)).lightness() < 110:
                run += 1
                best = max(best, run)
            else:
                run = 0
        if best >= need:
            return True
    return False


def text_caret_painted(editor, scale: float = 1.5) -> bool:
    """Right now, does the note paint its own caret?  (The equation's own caret is switched off
    for the look, so it cannot be mistaken for it.)"""
    canvas = editor.live_equation_canvas()
    if canvas is not None:
        canvas.set_focused(False)
    try:
        return _caret_ink(editor, scale)
    finally:
        if canvas is not None:
            canvas.set_focused(editor.hasFocus())


def text_caret_comes_back(editor, scale: float = 1.5, wait_ms: int = 1400) -> bool:
    """Is the note's caret painted within a second or so?  (It blinks, so one look can land on
    the 'off' half; this looks every 120 ms.)"""
    waited = 0
    while waited <= wait_ms:
        if _caret_ink(editor, scale):
            return True
        QTest.qWait(120)
        waited += 120
    return False
