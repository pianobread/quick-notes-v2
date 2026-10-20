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
import math
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QKeyEvent, QPainter,
                           QPen, QInputMethodEvent)
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem, QScrollBar, QSizePolicy,
                               QWidget)

from .. import renderer
from . import catalog, favorites as favorites_mod, matrix as matrix_mod
from .icons import entry_icon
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


def _mark_popup(widget) -> None:
    """Pop-up surface (ui/popup_surface.py); the equation package also runs without the UI."""
    try:
        from ui.popup_surface import mark_popup
    except Exception:  # noqa: BLE001
        return
    mark_popup(widget)


class _CompletionPopup(QListWidget):
    """The list that opens under the caret while a ``\\command`` is being typed.

    A tool-tip style window never takes focus, so typing keeps going into the
    editor; the editor drives the selection with Up/Down and accepts with Tab/Enter.
    """
    clicked_row = Signal(int)

    def __init__(self, owner: QWidget):
        super().__init__(owner)
        self.setWindowFlags(Qt.ToolTip | Qt.FramelessWindowHint)
        self.setObjectName("popupList")             # styled by ui/theme.py
        _mark_popup(self)                            # Acrylic or opaque, never black
        self.setFocusPolicy(Qt.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setIconSize(QSize(38, 24))
        self.setUniformItemSizes(True)
        self.itemClicked.connect(lambda it: self.clicked_row.emit(self.row(it)))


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

        self._text_color = QColor(self.palette().color(self.foregroundRole()))
        self._caret_color = QColor(self._text_color)
        self._selection_color = QColor(80, 140, 230, 90)
        self._placeholder_color = QColor(self._text_color)
        self._placeholder_color.setAlpha(110)
        self._background: Optional[QColor] = None
        self._border_color = QColor(128, 128, 128, 120)
        self._accent_color = QColor(80, 140, 230)
        self._font_pt = float(font_point_size)
        self._favorite_ids: List[str] = favorites_mod.ids(favorites_mod.default())
        self._popup: Optional[_CompletionPopup] = None
        self._popup_key: tuple = ()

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

    def set_frame_colors(self, background, border, accent) -> None:
        """Fill and outline like the app's text fields (``accent`` outlines it while focused)."""
        self._background = QColor(background)
        self._border_color = QColor(border)
        self._accent_color = QColor(accent)
        self.update()

    def set_favorites(self, items) -> None:
        """The user's favourites (list of ``{"id"|"sep"}``): they head the ``\\`` list."""
        self._favorite_ids = favorites_mod.ids(favorites_mod.normalize(items))

    # -- inserting things from lists / menus
    def insert_entry(self, entry: "catalog.Entry") -> bool:
        ok = self._model.insert_snippet(entry.latex, entry.caret)
        self.setFocus(Qt.OtherFocusReason)
        return ok

    def insert_matrix(self, env: str, rows: int, cols: int) -> bool:
        src, at = matrix_mod.template(env, rows, cols)
        ok = self._model.insert_snippet(src, at)
        self.setFocus(Qt.OtherFocusReason)
        return ok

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
        w = vec.width * s
        doc = self._model.doc
        if doc is not None:       # the caret is placed from the layout: never let it fall outside
            w = max(w, doc.width * self.em_px() + 2 * _REFERENCE_PADDING * s)
        return w, vec.height * s

    def _draw_origin(self) -> QPointF:
        w, h = self._content_size()
        y = max(_MARGIN, (self.height() - h) / 2.0)
        return QPointF(_MARGIN - self._scroll_x, y)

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
        self._reposition_popup()

    def _ensure_caret_visible(self) -> None:
        r = self.caret_rect_px()
        if r is None or not self._hbar.isVisible():
            return
        edge = self.width() - _MARGIN - 2
        if r.right() > edge:
            self._hbar.setValue(self._hbar.value() + int(math.ceil(r.right() - edge)))
        elif r.left() < _MARGIN:
            self._hbar.setValue(self._hbar.value() - int(math.ceil(_MARGIN - r.left())))

    def _reposition_popup(self) -> None:
        pop = self._popup
        if pop is not None and pop.isVisible():
            rect = self.completion_rect()
            if rect is not None:
                pop.move(self.mapToGlobal(QPoint(int(rect.left()), int(rect.top()))))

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
        self._update_scroll_range()
        self._ensure_caret_visible()
        self.update()
        self._refresh_popup()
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
        if e.reason() != Qt.PopupFocusReason:
            self._hide_popup()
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
    def completion_entries(self) -> List["catalog.Entry"]:
        """What the ``\\`` list shows: favourites first, narrowed by what was typed."""
        if self._completion_dismissed:
            return []
        prefix = self._model.pending_prefix()
        if prefix is None:
            return []
        return catalog.search(prefix, self._favorite_ids, limit=40, substring=False)

    def completion_candidates(self) -> List[Tuple[str, str]]:
        return [(e.command or e.latex.lstrip("\\"), e.label) for e in self.completion_entries()]

    def completion_rect(self) -> Optional[QRectF]:
        r = self.caret_rect_px()
        entries = self.completion_entries()
        if not entries or r is None:
            return None
        rows = min(len(entries), 9)
        return QRectF(max(2.0, r.left()), r.bottom() + 4, 280.0, rows * 30.0 + 4)

    def _refresh_popup(self) -> None:
        entries = self.completion_entries()
        if not entries or not self.hasFocus() or self.caret_rect_px() is None:
            self._hide_popup()
            return
        key = tuple(e.id for e in entries)
        if self._popup is None:
            self._popup = _CompletionPopup(self)
            self._popup.clicked_row.connect(self._accept_row)
        pop = self._popup
        if key != self._popup_key:
            self._popup_key = key
            pop.clear()
            dpr = self.devicePixelRatioF()
            for e in entries:
                text = f"{e.command and chr(92) + e.command or e.latex}    {e.label}"
                item = QListWidgetItem(entry_icon(e, self._text_color, QSize(38, 24), dpr), text)
                item.setSizeHint(QSize(260, 30))
                pop.addItem(item)
            self._completion_index = 0
        self._completion_index = max(0, min(self._completion_index, len(entries) - 1))
        pop.setCurrentRow(self._completion_index)
        rect = self.completion_rect()
        pop.resize(int(rect.width()), int(rect.height()))
        pop.move(self.mapToGlobal(QPoint(int(rect.left()), int(rect.top()))))
        if not pop.isVisible():
            pop.show()

    def _hide_popup(self) -> None:
        self._popup_key = ()
        if self._popup is not None and self._popup.isVisible():
            self._popup.hide()

    def _accept_row(self, row: int) -> None:
        entries = self.completion_entries()
        if 0 <= row < len(entries):
            self._hide_popup()
            self.insert_entry(entries[row])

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
        if e.type() == e.Type.KeyPress and e.key() in (Qt.Key_Tab, Qt.Key_Backtab) and (
                self.completion_entries() or self._model.matrix_context() is not None):
            self.keyPressEvent(e)
            return True
        return super().event(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        m = self._model
        key, mods = e.key(), e.modifiers()
        shift = bool(mods & Qt.ShiftModifier)
        ctrl = bool(mods & (Qt.ControlModifier | Qt.MetaModifier))
        cands = self.completion_entries()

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
            elif key in (Qt.Key_Return, Qt.Key_Enter):
                self.editingFinished.emit()             # Ctrl+Enter: done
            else:
                e.ignore()
            return

        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            self._navigate(key, shift)
        elif key in (Qt.Key_Up, Qt.Key_Down):
            if cands:
                n = len(cands)
                self._completion_index = (self._completion_index + (1 if key == Qt.Key_Down else -1)) % n
                if self._popup is not None:
                    self._popup.setCurrentRow(self._completion_index)
            elif not m.move_vertical(-1 if key == Qt.Key_Up else 1, shift):
                e.ignore()
        elif key == Qt.Key_Backspace:
            m.backspace()
        elif key == Qt.Key_Delete:
            m.delete()
        elif key in (Qt.Key_Return, Qt.Key_Enter):
            if cands:
                self._accept_row(self._completion_index)
            else:
                m.newline()                             # Enter: a new line (Ctrl+Enter finishes)
        elif key == Qt.Key_Tab and cands:
            self._accept_row(self._completion_index)
        elif key in (Qt.Key_Tab, Qt.Key_Backtab):
            if not m.matrix_tab(-1 if (key == Qt.Key_Backtab or shift) else 1):
                e.ignore()
                return
        elif key == Qt.Key_Escape:
            if cands:
                self._completion_dismissed = True
                self._hide_popup()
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
            from equations.latex_detect import extract_latex
            txt = extract_latex(txt) or txt        # $..$, \\[..\\], \\begin{equation} ... are stripped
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
