"""``WysiwygEquationEditor`` -- the equation window's editor widget.

A thin Qt host around :class:`canvas.EquationCanvas`, which holds the model and does all the
drawing and input handling (it is shared with the note editor, so the two behave
identically).  This class adds only what a stand-alone widget needs: the frame, the
margins, centring, its own horizontal scroll bar (not a scroll area: ``_scroll_x`` shifts
the draw origin), focus handling and forwarding of Qt events to the canvas.

The equation is painted from the *same* cached vector pipeline the rest of the app uses
(:func:`equations.resources.equation_vector`), scaled by ``em_px / REFERENCE_EM``, so it is
sharp at every size and tinted to the text colour.  See ``canvas.py`` for the coordinate
mapping.
"""
from __future__ import annotations

import logging
import math
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QInputMethodEvent, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QScrollBar, QSizePolicy, QWidget

from . import catalog, matrix as matrix_mod
from .canvas import CompletionPopup, EquationCanvas, LayoutProvider, default_layout_provider  # noqa: F401
from .model import EditorModel
from ..resources import VectorEquation

logger = logging.getLogger(__name__)

_CompletionPopup = CompletionPopup      # old name
_MARGIN = 6.0
_MIN_HEIGHT = 36.0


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
        # A long equation scrolls sideways instead of running off the edge: ``_scroll_x`` shifts
        # everything (drawing, caret, mouse mapping all go through ``_draw_origin``).
        self._scroll_x = 0.0
        self._hbar = QScrollBar(Qt.Horizontal, self)
        self._hbar.setFocusPolicy(Qt.NoFocus)
        self._hbar.valueChanged.connect(self._on_hscroll)
        self._hbar.hide()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_InputMethodEnabled, True)
        self.setCursor(Qt.IBeamCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMouseTracking(False)

        self._background: Optional[QColor] = None
        self._border_color = QColor(128, 128, 128, 120)
        self._accent_color = QColor(80, 140, 230)

        self._canvas = EquationCanvas(self, latex=latex, layout_provider=layout_provider,
                                      font_point_size=font_point_size,
                                      origin_provider=self._draw_origin)
        c = self._canvas
        c.latexChanged.connect(self.latexChanged)
        c.caretMoved.connect(self.caretMoved)
        c.editingFinished.connect(self.editingFinished)
        c.cancelled.connect(self.cancelled)
        c.renderFailed.connect(self.renderFailed)
        c.contentChanged.connect(self._on_content_changed)
        c.repaintRequested.connect(self.update)

    # ----------------------------------------------------------- public API
    @property
    def canvas(self) -> EquationCanvas:
        return self._canvas

    @property
    def model(self) -> EditorModel:
        return self._canvas.model

    def latex(self) -> str:
        return self._canvas.latex()

    def set_latex(self, latex: str) -> None:
        self._canvas.set_latex(latex)

    def set_layout_provider(self, provider: LayoutProvider) -> None:
        self._canvas.set_layout_provider(provider)

    def text_color(self) -> QColor:
        return self._canvas.text_color()

    def set_text_color(self, color) -> None:
        self._canvas.set_text_color(color)

    def set_caret_color(self, color) -> None:
        self._canvas.set_caret_color(color)

    def set_selection_color(self, color) -> None:
        self._canvas.set_selection_color(color)

    def set_placeholder_color(self, color) -> None:
        self._canvas.set_placeholder_color(color)

    def set_background_color(self, color) -> None:
        self._background = QColor(color) if color is not None else None
        self.update()

    def set_frame_colors(self, background, border, accent) -> None:
        """Fill and outline like the app's text fields (``accent`` outlines it while focused)."""
        self._background = QColor(background)
        self._border_color = QColor(border)
        self._accent_color = QColor(accent)
        self.update()

    def set_favorites(self, items) -> None:
        """The user's favourites (list of ``{"id"|"sep"}``): they head the ``\\`` list."""
        self._canvas.set_favorites(items)

    # -- inserting things from lists / menus
    def insert_entry(self, entry: "catalog.Entry") -> bool:
        ok = self._canvas.insert_entry(entry)
        self.setFocus(Qt.OtherFocusReason)
        return ok

    def insert_matrix(self, env: str, rows: int, cols: int) -> bool:
        src, at = matrix_mod.template(env, rows, cols)
        ok = self._canvas.insert_snippet(src, at)
        self.setFocus(Qt.OtherFocusReason)
        return ok

    def font_point_size(self) -> float:
        return self._canvas.font_point_size()

    def set_font_point_size(self, pt: float) -> None:
        self._canvas.set_font_point_size(pt)

    def em_px(self) -> float:
        return self._canvas.em_px()

    def baseline_offset(self) -> float:
        """Distance in px from the widget top to the equation's baseline."""
        return self._canvas.baseline_offset(self.height())

    # ------------------------------------------------------------- geometry
    def _vector(self) -> Optional[VectorEquation]:
        return self._canvas.vector()

    def _scale(self) -> float:
        return self._canvas.scale()

    def _content_size(self) -> Tuple[float, float]:
        return self._canvas.content_size()

    def _draw_origin(self) -> QPointF:
        w, h = self._content_size()
        y = max(_MARGIN, (self.height() - h) / 2.0)
        return QPointF(_MARGIN - self._scroll_x, y)

    def px_from_em(self, x_em: float, y_em: float) -> QPointF:
        return self._canvas.px_from_em(x_em, y_em)

    def em_from_px(self, x: float, y: float) -> Tuple[float, float]:
        return self._canvas.em_from_px(x, y)

    def caret_rect_px(self) -> Optional[QRectF]:
        return self._canvas.caret_rect_px()

    def selection_rects_px(self) -> List[QRectF]:
        return self._canvas.selection_rects_px()

    def placeholder_rects_px(self) -> List[QRectF]:
        return self._canvas.placeholder_rects_px()

    def sizeHint(self) -> QSize:
        w, h = self._content_size()
        return QSize(int(w + 2 * _MARGIN + 8), int(max(_MIN_HEIGHT, h + 2 * _MARGIN)))

    def minimumSizeHint(self) -> QSize:
        return QSize(60, int(_MIN_HEIGHT))

    # ------------------------------------------------------------ scrolling
    def horizontal_scroll_bar(self) -> QScrollBar:
        return self._hbar

    def _update_scroll_range(self) -> None:
        total = self._content_size()[0] + 2 * _MARGIN
        view = max(1, self.width())
        top = max(0, int(math.ceil(total - view)))
        bar = self._hbar
        bar.blockSignals(True)
        bar.setRange(0, top)
        bar.setPageStep(view)
        bar.setSingleStep(32)
        bar.setValue(min(bar.value(), top))
        bar.blockSignals(False)
        self._scroll_x = float(bar.value())
        bar.setGeometry(4, self.height() - 11, max(10, self.width() - 8), 9)
        bar.setVisible(top > 0)
        bar.raise_()

    def _on_hscroll(self, value: int) -> None:
        self._scroll_x = float(value)
        self.update()
        self._canvas.reposition_popup()

    def _ensure_caret_visible(self) -> None:
        r = self.caret_rect_px()
        if r is None or not self._hbar.isVisible():
            return
        edge = self.width() - _MARGIN - 2
        if r.right() > edge:
            self._hbar.setValue(self._hbar.value() + int(math.ceil(r.right() - edge)))
        elif r.left() < _MARGIN:
            self._hbar.setValue(self._hbar.value() - int(math.ceil(_MARGIN - r.left())))

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._update_scroll_range()
        self._ensure_caret_visible()

    def wheelEvent(self, e) -> None:  # noqa: N802
        if self._hbar.isVisible():
            d = e.angleDelta()
            step = d.x() or d.y()
            self._hbar.setValue(self._hbar.value() - int(step / 120 * 60))
            e.accept()
        else:
            super().wheelEvent(e)

    # ------------------------------------------------------- canvas callbacks
    def _on_content_changed(self) -> None:
        self.updateGeometry()
        self._update_scroll_range()
        self._ensure_caret_visible()
        self.update()
        self.setInputMethodHints(Qt.ImhNone)
        QGuiApplication.inputMethod().update(Qt.ImCursorRectangle)

    def focusInEvent(self, e) -> None:  # noqa: N802
        self._canvas.set_focused(True)
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e) -> None:  # noqa: N802
        self._canvas.set_focused(False, keep_popup=e.reason() == Qt.PopupFocusReason)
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
            p.setPen(QPen(self._accent_color if self.hasFocus() else self._border_color, 1))
            p.setBrush(self._background)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        self._canvas.paint(p, QRectF(_MARGIN, 0, self.width() - 2 * _MARGIN, self.height()))
        if self.model.stale:
            self._paint_error_mark(p)
        p.end()

    def _paint_error_mark(self, p: QPainter) -> None:
        pen = QPen(QColor(220, 70, 70))
        pen.setWidthF(2.0)
        p.setPen(pen)
        y = self.height() - 2
        p.drawLine(QPointF(_MARGIN, y), QPointF(self.width() - _MARGIN, y))

    # -- completion list (the canvas owns it; these keep the old public names)
    def completion_entries(self) -> List["catalog.Entry"]:
        return self._canvas.completion_entries()

    def completion_candidates(self) -> List[Tuple[str, str]]:
        return self._canvas.completion_candidates()

    def completion_rect(self) -> Optional[QRectF]:
        return self._canvas.completion_rect()

    @property
    def _popup(self):
        return self._canvas.popup

    def _hide_popup(self) -> None:
        self._canvas.hide_popup()

    # ------------------------------------------------------------------ mouse
    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        self.setFocus(Qt.MouseFocusReason)
        self._canvas.press(e.position().x(), e.position().y(),
                           extend=bool(e.modifiers() & Qt.ShiftModifier))

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if e.buttons() & Qt.LeftButton:
            self._canvas.move_to(e.position().x(), e.position().y())

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        self._canvas.release()
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._canvas.double_click(e.position().x(), e.position().y())

    # --------------------------------------------------------------- keyboard
    def event(self, e) -> bool:
        # Tab is ours while a completion list is open or the caret is in a matrix.
        if e.type() == e.Type.KeyPress and e.key() in (Qt.Key_Tab, Qt.Key_Backtab) and self._canvas.wants_tab():
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        if self._canvas.handle_key(e):
            e.accept()
        else:
            e.ignore()

    # ------------------------------------------------------------ input method
    def inputMethodEvent(self, e: QInputMethodEvent) -> None:  # noqa: N802
        self._canvas.commit_text(e.commitString())
        e.accept()

    def inputMethodQuery(self, query):  # noqa: N802
        if query == Qt.ImCursorRectangle:
            r = self.caret_rect_px()
            return r.toRect() if r is not None else self.rect()
        return super().inputMethodQuery(query)
