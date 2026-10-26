"""``EquationCanvas`` -- everything the visual equation editor does that is not "being a window".

The canvas owns the :class:`model.EditorModel` and turns it into pixels and input:

* geometry: em <-> pixel mapping, content size, caret / selection / placeholder rectangles;
* painting: selection, the cached tinted vector, empty-slot boxes and the caret;
* input: keys, mouse positions, input-method text, copy / paste;
* the ``\\`` completion list and the caret blink.

It does not own a widget.  A *host* supplies three things: a ``QWidget`` (the parent of
the completion list, and the source of ``mapToGlobal`` / pixel ratio / font), an
*origin provider* (where the top-left of the drawn equation is, in that widget's
coordinates) and calls :meth:`paint`.  Two hosts exist:

* :class:`widget.WysiwygEquationEditor` -- the editor inside the equation window;
* the note editor, which paints the active equation in the slot the text reserved for it.

Because the drawing and the rules live here once, the two can never disagree.

Coordinates: the vector is laid out at ``REFERENCE_EM`` pixels with
``_REFERENCE_PADDING`` padding, so an em coordinate ``e`` of the layout tree lands at
``origin + (e * REFERENCE_EM + padding) * s`` where ``s = em_px / REFERENCE_EM`` -- i.e. at
``origin + padding*s + e*em_px``.  The size used for the mapping is the SVG *viewBox*
size (``VectorEquation.width/height``), never Qt's ``defaultSize()`` which is in pt.
"""
from __future__ import annotations

import logging
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QWidget

from .. import renderer
from ..resources import POINTS_TO_PIXELS, REFERENCE_EM, VectorEquation, _REFERENCE_PADDING, equation_vector
from . import catalog, favorites as favorites_mod
from .icons import entry_icon
from .model import EditorModel

logger = logging.getLogger(__name__)

LayoutProvider = Callable[[str], object]
OriginProvider = Callable[[], QPointF]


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


class CompletionPopup(QListWidget):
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


class EquationCanvas(QObject):
    # Same meaning as on the editor widget, which simply re-emits them.
    latexChanged = Signal(str)
    caretMoved = Signal()
    editingFinished = Signal()
    cancelled = Signal()
    renderFailed = Signal(str)
    #: The model changed (text, caret or layout): the host should re-measure, scroll and repaint.
    #: Emitted synchronously, before the completion list is refreshed.
    contentChanged = Signal()
    #: Only the picture changed (caret blink, colours): the host should repaint.
    repaintRequested = Signal()
    #: An arrow key was pressed with the caret already at the very start (-1) or end (+1):
    #: a host that edits in place takes the caret out of the equation.  Not connected in the window.
    exitRequested = Signal(int)

    def __init__(self, host: QWidget, *, latex: str = "",
                 layout_provider: Optional[LayoutProvider] = None,
                 font_point_size: float = 20.0,
                 origin_provider: Optional[OriginProvider] = None):
        super().__init__(host)
        self._host = host
        self._origin_provider: OriginProvider = origin_provider or (lambda: QPointF(0.0, 0.0))
        self._global_mapper: Optional[Callable[[QPoint], QPoint]] = None

        self._text_color = QColor(host.palette().color(host.foregroundRole()))
        self._caret_color = QColor(self._text_color)
        self._selection_color = QColor(80, 140, 230, 90)
        self._placeholder_color = QColor(self._text_color)
        self._placeholder_color.setAlpha(110)
        self._font_pt = float(font_point_size)
        self._favorite_ids: List[str] = favorites_mod.ids(favorites_mod.default())
        self._popup: Optional[CompletionPopup] = None
        self._popup_key: tuple = ()

        self._provider = layout_provider or default_layout_provider
        self._model = EditorModel(self._provider, latex)
        self._model.listeners.append(self._on_model_changed)
        self._last_text = self._model.text
        self._was_stale = False
        self._focused = False
        self._caret_on = True
        self._completion_index = 0
        self._completion_dismissed = False
        self._dragging = False

        self._blink = QTimer(self)
        self._blink.setInterval(530)
        self._blink.timeout.connect(self._toggle_caret)

    # ------------------------------------------------------------ host wiring
    @property
    def host(self) -> QWidget:
        return self._host

    def set_origin_provider(self, provider: OriginProvider) -> None:
        """``provider()`` -> top-left of the drawn equation, in the host widget's coordinates."""
        self._origin_provider = provider

    def origin(self) -> QPointF:
        return self._origin_provider()

    def set_global_mapper(self, mapper: Optional[Callable[[QPoint], QPoint]]) -> None:
        """How a point in the same coordinates as :meth:`origin` becomes a screen point.

        Defaults to ``host.mapToGlobal``.  A host that paints in other coordinates than its
        widget's (the note editor paints in document coordinates) supplies its own.
        """
        self._global_mapper = mapper

    def _to_global(self, point: QPoint) -> QPoint:
        return self._global_mapper(point) if self._global_mapper else self._host.mapToGlobal(point)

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
        self.repaintRequested.emit()

    def set_caret_color(self, color) -> None:
        self._caret_color = QColor(color)
        self.repaintRequested.emit()

    def set_selection_color(self, color) -> None:
        self._selection_color = QColor(color)
        self.repaintRequested.emit()

    def set_placeholder_color(self, color) -> None:
        self._placeholder_color = QColor(color)
        self.repaintRequested.emit()

    def set_favorites(self, items) -> None:
        """The user's favourites (list of ``{"id"|"sep"}``): they head the ``\\`` list."""
        self._favorite_ids = favorites_mod.ids(favorites_mod.normalize(items))

    # -- inserting things from lists / menus
    def insert_entry(self, entry: "catalog.Entry") -> bool:
        return self._model.insert_snippet(entry.latex, entry.caret)

    def insert_snippet(self, latex: str, caret: Optional[int] = None) -> bool:
        return self._model.insert_snippet(latex, caret)

    def font_point_size(self) -> float:
        return self._font_pt

    def set_font_point_size(self, pt: float) -> None:
        self._font_pt = max(4.0, float(pt))
        self.contentChanged.emit()

    def em_px(self) -> float:
        return self._font_pt * POINTS_TO_PIXELS

    # ---------------------------------------------------------------- focus
    def is_focused(self) -> bool:
        return self._focused

    def set_focused(self, focused: bool, *, keep_popup: bool = False) -> None:
        """The host has (or lost) the keyboard.  Drives the blink, the caret and the list."""
        self._focused = bool(focused)
        if focused:
            self._caret_on = True
            self._blink.start()
        else:
            self._blink.stop()
            self._caret_on = False
            if not keep_popup:
                self._hide_popup()
        self.repaintRequested.emit()

    def _toggle_caret(self) -> None:
        self._caret_on = not self._caret_on
        self.repaintRequested.emit()

    # ------------------------------------------------------------- geometry
    def baseline_offset(self, height: float) -> float:
        """Distance in px from the top of a host of ``height`` to the equation's baseline."""
        doc = self._model.doc
        if doc is None:
            return height / 2.0
        ox, oy = self._em_origin()
        return oy + doc.baseline * self.em_px()

    def vector(self) -> Optional[VectorEquation]:
        if not self._model.has_layout:
            return None
        return equation_vector(self._model.render_text, self._text_color)

    def scale(self) -> float:
        return self.em_px() / REFERENCE_EM

    def content_size(self) -> Tuple[float, float]:
        vec = self.vector()
        s = self.scale()
        if vec is None:
            return 40.0, self.em_px() * 1.3
        w = vec.width * s
        doc = self._model.doc
        if doc is not None:       # the caret is placed from the layout: never let it fall outside
            w = max(w, doc.width * self.em_px() + 2 * _REFERENCE_PADDING * s)
        return w, vec.height * s

    def _em_origin(self) -> Tuple[float, float]:
        o = self.origin()
        pad = _REFERENCE_PADDING * self.scale()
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
        if self._focused:
            self._blink.start()
        self.contentChanged.emit()          # host: re-measure, scroll, repaint
        self._refresh_popup()
        self.caretMoved.emit()

    # --------------------------------------------------------------- painting
    def paint(self, p: QPainter, fallback_rect: QRectF, empty_box: bool = False) -> None:
        """Selection, the equation, empty-slot boxes and the caret, at :meth:`origin`.

        ``fallback_rect`` is where the plain LaTeX text goes when there is no vector
        (the engine is missing or the first render failed).  ``empty_box`` draws a dashed box
        for an equation with nothing in it yet, so a new equation can be seen in the text.
        """
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        vec = self.vector()
        if vec is None and empty_box and not self._model.text:
            self._paint_empty_box(p)
        elif vec is None:
            self._paint_fallback(p, fallback_rect)
        else:
            o = self.origin()
            s = self.scale()
            for r in self.selection_rects_px():
                p.fillRect(r, self._selection_color)
            vec.renderer.render(p, QRectF(o.x(), o.y(), vec.width * s, vec.height * s))
            self._paint_placeholders(p)
        if self._focused and self._caret_on and not self._model.has_selection():
            self._paint_caret(p)

    def _paint_empty_box(self, p: QPainter) -> None:
        w, h = self.content_size()
        o = self.origin()
        pen = QPen(self._placeholder_color)
        pen.setStyle(Qt.DashLine)
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(o.x() + 1, o.y() + 1, w - 2, h - 2), 3, 3)

    def _paint_fallback(self, p: QPainter, rect: QRectF) -> None:
        p.setPen(self._placeholder_color)
        f = QFont(self._host.font())
        f.setPixelSize(max(8, int(self.em_px())))
        p.setFont(f)
        p.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, self._model.text)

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

    def wants_tab(self) -> bool:
        """Tab belongs to the editor while a completion list is open or the caret is in a matrix."""
        return bool(self.completion_entries() or self._model.matrix_context() is not None)

    def reposition_popup(self) -> None:
        pop = self._popup
        if pop is not None and pop.isVisible():
            rect = self.completion_rect()
            if rect is not None:
                pop.move(self._to_global(QPoint(int(rect.left()), int(rect.top()))))

    def _refresh_popup(self) -> None:
        entries = self.completion_entries()
        if not entries or not self._focused or self.caret_rect_px() is None:
            self._hide_popup()
            return
        key = tuple(e.id for e in entries)
        if self._popup is None:
            self._popup = CompletionPopup(self._host)
            self._popup.clicked_row.connect(self._accept_row)
        pop = self._popup
        if key != self._popup_key:
            self._popup_key = key
            pop.clear()
            dpr = self._host.devicePixelRatioF()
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
        pop.move(self._to_global(QPoint(int(rect.left()), int(rect.top()))))
        if not pop.isVisible():
            pop.show()

    def _hide_popup(self) -> None:
        self._popup_key = ()
        if self._popup is not None and self._popup.isVisible():
            self._popup.hide()

    def hide_popup(self) -> None:
        self._hide_popup()

    @property
    def popup(self) -> Optional[CompletionPopup]:
        return self._popup

    def _accept_row(self, row: int) -> None:
        entries = self.completion_entries()
        if 0 <= row < len(entries):
            self._hide_popup()
            self.insert_entry(entries[row])

    # ------------------------------------------------------------------ mouse
    # Positions are in the host widget's coordinates (the same ones as ``origin``).
    def press(self, x: float, y: float, extend: bool = False) -> None:
        ex, ey = self.em_from_px(x, y)
        self._dragging = True
        self._model.click(ex, ey, extend=extend)

    def move_to(self, x: float, y: float) -> None:
        if self._dragging:
            ex, ey = self.em_from_px(x, y)
            self._model.click(ex, ey, extend=True)

    def release(self) -> None:
        self._dragging = False

    def is_dragging(self) -> bool:
        return self._dragging

    def double_click(self, x: float, y: float) -> None:
        ex, ey = self.em_from_px(x, y)
        self._model.word_select(ex, ey)

    # --------------------------------------------------------------- keyboard
    def handle_key(self, e: QKeyEvent) -> bool:
        """Apply a key press.  False means "not mine": the host should ignore the event."""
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
                self.copy()
            elif key == Qt.Key_X:
                self.copy()
                m.delete_selection()
            elif key == Qt.Key_V:
                self.paste()
            elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
                self._navigate(key, shift)
            elif key in (Qt.Key_Return, Qt.Key_Enter):
                self.editingFinished.emit()             # Ctrl+Enter: done
            else:
                return False
            return True

        if key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            self._navigate(key, shift)
        elif key in (Qt.Key_Up, Qt.Key_Down):
            if cands:
                n = len(cands)
                self._completion_index = (self._completion_index + (1 if key == Qt.Key_Down else -1)) % n
                if self._popup is not None:
                    self._popup.setCurrentRow(self._completion_index)
            elif not m.move_vertical(-1 if key == Qt.Key_Up else 1, shift):
                return False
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
                return False
        elif key == Qt.Key_Escape:
            if cands:
                self._completion_dismissed = True
                self._hide_popup()
                self.repaintRequested.emit()
            else:
                self.cancelled.emit()
        else:
            txt = e.text()
            if txt and txt.isprintable():
                m.insert_text(txt, typed=True)
            else:
                return False
        return True

    def _navigate(self, key, shift: bool) -> None:
        m = self._model
        if key in (Qt.Key_Left, Qt.Key_Right):
            direction = -1 if key == Qt.Key_Left else 1
            before = (m.caret, m.selected_range())
            m.move(direction, shift)
            if not shift and before == (m.caret, m.selected_range()):
                self.exitRequested.emit(direction)       # nowhere left to go inside
        elif key == Qt.Key_Home:
            m.home(shift)
        else:
            m.end(shift)

    def copy(self) -> None:
        txt = self._model.selected_text()
        if txt:
            QGuiApplication.clipboard().setText(txt)

    def paste(self) -> None:
        txt = QGuiApplication.clipboard().text()
        if txt:
            from equations.latex_detect import extract_latex
            txt = extract_latex(txt) or txt        # $..$, \\[..\\], \\begin{equation} ... are stripped
            self._model.insert_text(txt, typed=False)

    # ------------------------------------------------------------ input method
    def commit_text(self, text: str) -> None:
        if text:
            self._model.insert_text(text, typed=True)
