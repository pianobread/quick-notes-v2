"""``WysiwygEquationEditor`` -- the Qt face of :class:`model.EditorModel`.

The equation is painted from the *same* cached vector pipeline the rest of the
app uses (:func:`equations.resources.equation_vector`), scaled by
``em_px / REFERENCE_EM`` so it is sharp at every size and tinted to the text
colour.  Everything interactive (caret, selection, placeholders, completion
list) is drawn on top from the box tree in the model.

Coordinates: the vector is laid out at ``REFERENCE_EM`` pixels with
``_REFERENCE_PADDING`` padding, so an em coordinate ``e`` of the layout tree
lands at ``origin + (e * REFERENCE_EM + padding) * s`` where
``s = em_px / REFERENCE_EM`` -- i.e. at ``origin + padding*s + e*em_px``.
The size used for the mapping is the SVG *viewBox* size
(``VectorEquation.width/height``), never Qt's ``defaultSize()`` which is in pt.
"""
from __future__ import annotations

import logging
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QKeyEvent, QPainter,
                           QPen, QInputMethodEvent)
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import renderer
from ..resources import POINTS_TO_PIXELS, REFERENCE_EM, VectorEquation, _REFERENCE_PADDING, equation_vector
from .model import EditorModel

logger = logging.getLogger(__name__)

LayoutProvider = Callable[[str], object]

_MARGIN = 6.0
_MIN_HEIGHT = 36.0


def default_layout_provider(latex: str):
    """Real engine: JSON box tree at the reference size used by ``equation_vector``."""
    return renderer.render_layout(latex, display_mode=True,
                                  font_size=REFERENCE_EM, padding=_REFERENCE_PADDING)


class WysiwygEquationEditor(QWidget):
    latexChanged = Signal(str)
    caretMoved = Signal()
    editingFinished = Signal()
    cancelled = Signal()
    renderFailed = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None, *, latex: str = "",
                 layout_provider: Optional[LayoutProvider] = None,
                 font_point_size: float = 20.0):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_InputMethodEnabled, True)
        self.setCursor(Qt.IBeamCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMouseTracking(False)

        self._text_color = QColor(self.palette().color(self.foregroundRole()))
        self._caret_color = QColor(self._text_color)
        self._selection_color = QColor(80, 140, 230, 90)
        self._placeholder_color = QColor(self._text_color)
        self._placeholder_color.setAlpha(110)
        self._background: Optional[QColor] = None
        self._font_pt = float(font_point_size)

        self._provider = layout_provider or default_layout_provider
        self._model = EditorModel(self._provider, latex)
        self._model.listeners.append(self._on_model_changed)
        self._last_text = self._model.text
        self._was_stale = False
        self._caret_on = True
        self._completion_index = 0
        self._completion_dismissed = False
        self._dragging = False

        self._blink = QTimer(self)
        self._blink.setInterval(530)
        self._blink.timeout.connect(self._toggle_caret)

    # ----------------------------------------------------------- public API
    @property
    def model(self) -> EditorModel:
        return self._model

    def latex(self) -> str:
        return self._model.latex()

    def set_latex(self, latex: str) -> None:
        self._model.set_latex(latex)

    def set_layout_provider(self, provider: LayoutProvider) -> None:
        self._provider = provider
        self._model._provider = provider
        self._model.refresh()

    def text_color(self) -> QColor:
        return QColor(self._text_color)

    def set_text_color(self, color) -> None:
        self._text_color = QColor(color)
        self.update()

    def set_caret_color(self, color) -> None:
        self._caret_color = QColor(color)
        self.update()

    def set_selection_color(self, color) -> None:
        self._selection_color = QColor(color)
        self.update()

    def set_placeholder_color(self, color) -> None:
        self._placeholder_color = QColor(color)
        self.update()

    def set_background_color(self, color) -> None:
        self._background = QColor(color) if color is not None else None
        self.update()

    def font_point_size(self) -> float:
        return self._font_pt

    def set_font_point_size(self, pt: float) -> None:
        self._font_pt = max(4.0, float(pt))
        self.updateGeometry()
        self.update()

    def em_px(self) -> float:
        return self._font_pt * POINTS_TO_PIXELS

    def baseline_offset(self) -> float:
        """Distance in px from the widget top to the equation's baseline."""
        doc = self._model.doc
        if doc is None:
            return self.height() / 2.0
        ox, oy = self._em_origin()
        return oy + doc.baseline * self.em_px()

    # ------------------------------------------------------------- geometry
    def _vector(self) -> Optional[VectorEquation]:
        if not self._model.has_layout:
            return None
        return equation_vector(self._model.render_text, self._text_color)

    def _scale(self) -> float:
        return self.em_px() / REFERENCE_EM

    def _content_size(self) -> Tuple[float, float]:
        vec = self._vector()
        s = self._scale()
        if vec is None:
            return 40.0, self.em_px() * 1.3
        return vec.width * s, vec.height * s

    def _draw_origin(self) -> QPointF:
        w, h = self._content_size()
        y = max(_MARGIN, (self.height() - h) / 2.0)
        return QPointF(_MARGIN, y)

    def _em_origin(self) -> Tuple[float, float]:
        o = self._draw_origin()
        pad = _REFERENCE_PADDING * self._scale()
        return o.x() + pad, o.y() + pad

    def px_from_em(self, x_em: float, y_em: float) -> QPointF:
        ox, oy = self._em_origin()
        k = self.em_px()
        return QPointF(ox + x_em * k, oy + y_em * k)

    def em_from_px(self, x: float, y: float) -> Tuple[float, float]:
        ox, oy = self._em_origin()
        k = self.em_px()
        return (x - ox) / k, (y - oy) / k

    def _rect_px(self, r: Tuple[float, float, float, float]) -> QRectF:
        a = self.px_from_em(r[0], r[2])
        b = self.px_from_em(r[1], r[3])
        return QRectF(a, b).normalized()

    def caret_rect_px(self) -> Optional[QRectF]:
        r = self._model.caret_rect()
        return None if r is None else self._rect_px(r)

    def selection_rects_px(self) -> List[QRectF]:
        return [self._rect_px(r) for r in self._model.selection_rects()]

    def placeholder_rects_px(self) -> List[QRectF]:
        return [self._rect_px(r) for r in self._model.placeholders()]

    def sizeHint(self) -> QSize:
        w, h = self._content_size()
        return QSize(int(w + 2 * _MARGIN + 8), int(max(_MIN_HEIGHT, h + 2 * _MARGIN)))

    def minimumSizeHint(self) -> QSize:
        return QSize(60, int(_MIN_HEIGHT))

    # ------------------------------------------------------- model callbacks
    def _on_model_changed(self) -> None:
        m = self._model
        if m.stale and not self._was_stale and m.error:
            self.renderFailed.emit(m.error)
        self._was_stale = m.stale
        self._completion_index = 0
        if m.text != self._last_text:
            self._last_text = m.text
            self._completion_dismissed = False
            self.latexChanged.emit(m.text)
        self._caret_on = True
        if self.hasFocus():
            self._blink.start()
        self.updateGeometry()
        self.update()
        self.caretMoved.emit()
        self.setInputMethodHints(Qt.ImhNone)
        QGuiApplication.inputMethod().update(Qt.ImCursorRectangle)

    def _toggle_caret(self) -> None:
        self._caret_on = not self._caret_on
        self.update()

    def focusInEvent(self, e) -> None:  # noqa: N802
        self._caret_on = True
        self._blink.start()
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e) -> None:  # noqa: N802
        self._blink.stop()
        self._caret_on = False
        super().focusOutEvent(e)
        self.update()
        if e.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):
            self.editingFinished.emit()

    # --------------------------------------------------------------- painting
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if self._background is not None:
            p.fillRect(self.rect(), self._background)
        vec = self._vector()
        if vec is None:
            self._paint_fallback(p)
        else:
            o = self._draw_origin()
            s = self._scale()
            for r in self.selection_rects_px():
                p.fillRect(r, self._selection_color)
            vec.renderer.render(p, QRectF(o.x(), o.y(), vec.width * s, vec.height * s))
            self._paint_placeholders(p)
        if self.hasFocus() and self._caret_on and not self._model.has_selection():
            self._paint_caret(p)
        self._paint_completions(p)
        if self._model.stale:
            self._paint_error_mark(p)
        p.end()

    def _paint_fallback(self, p: QPainter) -> None:
        p.setPen(self._placeholder_color)
        f = QFont(self.font())
        f.setPixelSize(max(8, int(self.em_px())))
        p.setFont(f)
        p.drawText(QRectF(_MARGIN, 0, self.width() - 2 * _MARGIN, self.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._model.text)

    def _paint_placeholders(self, p: QPainter) -> None:
        pen = QPen(self._placeholder_color)
        pen.setStyle(Qt.DashLine)
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for r in self.placeholder_rects_px():
            p.drawRoundedRect(r.adjusted(-1, 1, 1, -1), 2, 2)

    def _paint_caret(self, p: QPainter) -> None:
        r = self.caret_rect_px()
        if r is None:
            return
        pen = QPen(self._caret_color)
        pen.setWidthF(1.5)
        pen.setCosmetic(True)
        p.setPen(pen)
        x = r.left()
        p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))

    def _paint_error_mark(self, p: QPainter) -> None:
        pen = QPen(QColor(220, 70, 70))
        pen.setWidthF(2.0)
        p.setPen(pen)
        y = self.height() - 2
        p.drawLine(QPointF(_MARGIN, y), QPointF(self.width() - _MARGIN, y))

    # -- completion list --------------------------------------------------
    def completion_candidates(self) -> List[Tuple[str, str]]:
        if self._completion_dismissed:
            return []
        return self._model.completion_candidates()

    def completion_rect(self) -> Optional[QRectF]:
        cands = self.completion_candidates()
        r = self.caret_rect_px()
        if not cands or r is None:
            return None
        row = max(20.0, QFontMetricsF(self.font()).height() + 6)
        w, h = 170.0, row * len(cands) + 4
        x = min(max(2.0, r.left()), max(2.0, self.width() - w - 2))
        y = r.bottom() + 4
        if y + h > self.height() and r.top() - h - 4 >= 0:
            y = r.top() - h - 4
        return QRectF(x, y, w, h)

    def _paint_completions(self, p: QPainter) -> None:
        box = self.completion_rect()
        if box is None:
            return
        cands = self.completion_candidates()
        pal = self.palette()
        p.setPen(QPen(pal.mid().color()))
        p.setBrush(pal.base().color())
        p.drawRoundedRect(box, 4, 4)
        row = (box.height() - 4) / len(cands)
        p.setFont(self.font())
        for i, (name, preview) in enumerate(cands):
            rr = QRectF(box.left() + 2, box.top() + 2 + i * row, box.width() - 4, row)
            if i == self._completion_index:
                p.fillRect(rr, pal.highlight().color())
                p.setPen(pal.highlightedText().color())
            else:
                p.setPen(pal.text().color())
            p.drawText(rr.adjusted(6, 0, -6, 0), Qt.AlignVCenter | Qt.AlignLeft, "\\" + name)
            p.drawText(rr.adjusted(6, 0, -8, 0), Qt.AlignVCenter | Qt.AlignRight, preview)

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        self.setFocus(Qt.MouseFocusReason)
        x, y = self.em_from_px(e.position().x(), e.position().y())
        self._dragging = True
        self._model.click(x, y, extend=bool(e.modifiers() & Qt.ShiftModifier))

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._dragging and (e.buttons() & Qt.LeftButton):
            x, y = self.em_from_px(e.position().x(), e.position().y())
            self._model.click(x, y, extend=True)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        self._dragging = False
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            x, y = self.em_from_px(e.position().x(), e.position().y())
            self._model.word_select(x, y)

    # --------------------------------------------------------------- keyboard
    def event(self, e) -> bool:
        # Tab is ours while a completion list is open.
        if e.type() == e.Type.KeyPress and e.key() == Qt.Key_Tab and self.completion_candidates():
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        m = self._model
        key, mods = e.key(), e.modifiers()
        shift = bool(mods & Qt.ShiftModifier)
        ctrl = bool(mods & (Qt.ControlModifier | Qt.MetaModifier))
        cands = self.completion_candidates()

        if ctrl:
            if key == Qt.Key_A:
                m.select_all()
            elif key == Qt.Key_Z:
                (m.redo if shift else m.undo)()
            elif key == Qt.Key_Y:
                m.redo()
            elif key == Qt.Key_C:
                self._copy()
            elif key == Qt.Key_X:
                self._copy()
                m.delete_selection()
            elif key == Qt.Key_V:
                self._paste()
            elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
                self._navigate(key, shift)
            else:
                e.ignore()
            return

        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            self._navigate(key, shift)
        elif key in (Qt.Key_Up, Qt.Key_Down):
            if cands:
                n = len(cands)
                self._completion_index = (self._completion_index + (1 if key == Qt.Key_Down else -1)) % n
                self.update()
            elif not m.move_vertical(-1 if key == Qt.Key_Up else 1, shift):
                e.ignore()
        elif key == Qt.Key_Backspace:
            m.backspace()
        elif key == Qt.Key_Delete:
            m.delete()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            if cands:
                m.accept_completion(self._completion_index)
            else:
                self.editingFinished.emit()
        elif key == Qt.Key_Tab and cands:
            m.accept_completion(self._completion_index)
        elif key == Qt.Key_Escape:
            if cands:
                self._completion_dismissed = True
                self.update()
            else:
                self.cancelled.emit()
        else:
            txt = e.text()
            if txt and txt.isprintable():
                m.insert_text(txt, typed=True)
            else:
                e.ignore()
                return
        e.accept()

    def _navigate(self, key, shift: bool) -> None:
        m = self._model
        if key == Qt.Key_Left:
            m.move(-1, shift)
        elif key == Qt.Key_Right:
            m.move(1, shift)
        elif key == Qt.Key_Home:
            m.home(shift)
        else:
            m.end(shift)

    def _copy(self) -> None:
        txt = self._model.selected_text()
        if txt:
            QGuiApplication.clipboard().setText(txt)

    def _paste(self) -> None:
        txt = QGuiApplication.clipboard().text()
        if txt:
            self._model.insert_text(txt, typed=False)

    # ------------------------------------------------------------ input method
    def inputMethodEvent(self, e: QInputMethodEvent) -> None:  # noqa: N802
        if e.commitString():
            self._model.insert_text(e.commitString(), typed=True)
        e.accept()

    def inputMethodQuery(self, query):  # noqa: N802
        if query == Qt.ImCursorRectangle:
            r = self.caret_rect_px()
            return r.toRect() if r is not None else self.rect()
        return super().inputMethodQuery(query)
