"""The symbol list of the equation editor.

``FlowList`` is a wrapping grid of symbol cells with full-width, named section
headers ("separators").  Two of them make up the ``SymbolPalette``:

* **Favorites** -- the user's own list.  Drag symbols into it from the big list,
  drag cells to re-order them, double-click a section header to rename it, use
  the right-click menu (or Delete) to remove things and "+ Section" to add a
  separator you can type a name into.
* **All symbols** -- the whole catalogue by category, with a search box.  Cells
  can be dragged from here into the favorites.

Clicking a cell asks the editor to insert it (``insertRequested``).
"""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea, QSplitter,
    QToolButton, QToolTip, QVBoxLayout, QWidget,
)

from equations.wysiwyg import catalog, favorites
from equations.wysiwyg.icons import draw_entry

MIME = "application/x-quicknotes-symbol"
CELL_W, CELL_H, GAP, PAD, HEADER_H = 40, 34, 2, 4, 24


class FlowList(QWidget):
    activated = Signal(object)       # catalog.Entry
    changed = Signal()               # the (editable) list was modified
    entryMenuRequested = Signal(object, QPoint)   # (catalog.Entry, global position) on right-click

    def __init__(self, items: List[Dict[str, str]], editable: bool, parent=None):
        super().__init__(parent)
        self._items = list(items)
        self._editable = editable
        self._rects: List[QRect] = []
        self._hover = -1
        self._press: Optional[QPoint] = None
        self._press_index = -1
        self._drop_at = -1
        self._editor: Optional[QLineEdit] = None
        self._fg = QColor("#dddddd")
        self._bg = QColor("#1e1e1e")
        self._accent = QColor("#4c9ffe")
        self._hover_bg = QColor(255, 255, 255, 30)
        self.setMouseTracking(True)
        self.setAcceptDrops(editable)
        self.setFocusPolicy(Qt.StrongFocus if editable else Qt.NoFocus)
        self._relayout()

    # ---- data ---------------------------------------------------------------
    def items(self) -> List[Dict[str, str]]:
        return [dict(i) for i in self._items]

    def set_items(self, items: List[Dict[str, str]]) -> None:
        self._items = list(items)
        self._hover = -1
        self._relayout()
        self.update()

    def set_colors(self, fg, bg, accent, hover) -> None:
        self._fg, self._bg, self._accent, self._hover_bg = QColor(fg), QColor(bg), QColor(accent), QColor(hover)
        self.update()

    def _entry(self, index: int):
        if 0 <= index < len(self._items) and "id" in self._items[index]:
            return catalog.get(self._items[index]["id"])
        return None

    # ---- layout -------------------------------------------------------------
    def _compute(self, width: int):
        rects, x, y, row_open = [], PAD, PAD, False
        usable = max(width - PAD, CELL_W + PAD)
        for item in self._items:
            if "sep" in item:
                if row_open:
                    y += CELL_H + GAP
                    row_open = False
                x = PAD
                rects.append(QRect(PAD, y, usable - PAD, HEADER_H))
                y += HEADER_H + GAP
                continue
            if x + CELL_W > usable and row_open:
                x, y = PAD, y + CELL_H + GAP
            rects.append(QRect(x, y, CELL_W, CELL_H))
            x += CELL_W + GAP
            row_open = True
        if row_open:
            y += CELL_H + GAP
        return rects, y + PAD

    def _relayout(self) -> None:
        self._rects, height = self._compute(max(self.width(), 200))
        self.setMinimumHeight(height)

    def resizeEvent(self, e) -> None:  # noqa: N802
        self._relayout()
        super().resizeEvent(e)

    def sizeHint(self) -> QSize:
        return QSize(220, self._compute(220)[1])

    def _index_at(self, pos: QPoint) -> int:
        for i, r in enumerate(self._rects):
            if r.contains(pos):
                return i
        return -1

    def _drop_index(self, pos: QPoint) -> int:
        """Item index a drop at ``pos`` should go *before* (len == at the end)."""
        best, best_d = len(self._items), None
        for i, r in enumerate(self._rects):
            if r.contains(pos):
                after = (pos.x() > r.center().x()) if "id" in self._items[i] else (pos.y() > r.center().y())
                return i + 1 if after else i
            cx, cy = r.center().x(), r.center().y()
            d = (cx - pos.x()) ** 2 + ((cy - pos.y()) * 2) ** 2
            if best_d is None or d < best_d:
                best_d, best = d, (i + 1 if (pos.y() > r.bottom() or (pos.y() >= r.top() and pos.x() > cx)) else i)
        return best

    # ---- painting -----------------------------------------------------------
    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        clip = e.rect()
        for i, (item, r) in enumerate(zip(self._items, self._rects)):
            if not r.intersects(clip):
                continue
            if "sep" in item:
                self._paint_header(p, r, item["sep"])
                continue
            if i == self._hover:
                p.setPen(Qt.NoPen)
                p.setBrush(self._hover_bg)
                p.drawRoundedRect(r, 5, 5)
            entry = catalog.get(item["id"])
            if entry is not None:
                draw_entry(p, QRectF(r), entry, self._fg)
        if self._drop_at >= 0:
            self._paint_drop(p)
        if self._editable and not self._items:
            p.setPen(self._fg)
            p.drawText(self.rect().adjusted(8, 8, -8, -8), Qt.AlignTop | Qt.TextWordWrap,
                       "Drag symbols here from the list below.")
        p.end()

    def _paint_header(self, p: QPainter, r: QRect, text: str) -> None:
        f = QFont(self.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        c = QColor(self._fg)
        c.setAlpha(170)
        p.setPen(c)
        label = text or ("(unnamed)" if self._editable else "")
        p.drawText(r.adjusted(2, 0, 0, -2), Qt.AlignLeft | Qt.AlignBottom, label)
        w = QFontMetrics(f).horizontalAdvance(label) + 10
        line = QColor(self._fg)
        line.setAlpha(50)
        p.setPen(QPen(line, 1))
        y = r.bottom() - 6
        p.drawLine(r.left() + w, y, r.right(), y)

    def _paint_drop(self, p: QPainter) -> None:
        i = self._drop_at
        p.setPen(QPen(self._accent, 2))
        if i < len(self._rects) and "id" in self._items[i]:
            r = self._rects[i]
            p.drawLine(r.left() - 1, r.top() + 2, r.left() - 1, r.bottom() - 2)
        elif i > 0 and i - 1 < len(self._rects) and "id" in self._items[i - 1]:
            r = self._rects[i - 1]
            p.drawLine(r.right() + 1, r.top() + 2, r.right() + 1, r.bottom() - 2)
        else:
            r = self._rects[i] if i < len(self._rects) else (self._rects[-1] if self._rects else QRect(PAD, PAD, 1, 1))
            y = r.top() - 1 if i < len(self._rects) else r.bottom() + 1
            p.drawLine(PAD, y, self.width() - PAD, y)

    # ---- mouse --------------------------------------------------------------
    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        pos = e.position().toPoint()
        if self._press is not None and (e.buttons() & Qt.LeftButton) and \
                (pos - self._press).manhattanLength() > 8 and self._press_index >= 0:
            self._start_drag(self._press_index)
            self._press = None
            return
        i = self._index_at(pos)
        if i != self._hover:
            self._hover = i if "id" in (self._items[i] if i >= 0 else {}) else -1
            self.update()

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._hover = -1
        self.update()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
            self._press_index = self._index_at(self._press)
            self.setFocus(Qt.MouseFocusReason)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self._press is not None:
            entry = self._entry(self._press_index)
            if entry is not None and self._index_at(e.position().toPoint()) == self._press_index:
                self.activated.emit(entry)
        self._press = None

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        i = self._index_at(e.position().toPoint())
        if self._editable and 0 <= i < len(self._items) and "sep" in self._items[i]:
            self.rename(i)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if self._editable and e.key() == Qt.Key_Delete and self._hover >= 0:
            self.remove(self._hover)
            return
        super().keyPressEvent(e)

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.ToolTip:
            entry = self._entry(self._index_at(e.pos()))
            if entry is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(e.globalPos(), f"{entry.label}\n{entry.id}", self)
            return True
        return super().event(e)

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        if not self._editable:
            entry = self._entry(self._index_at(e.pos()))
            if entry is not None:
                self.entryMenuRequested.emit(entry, e.globalPos())
            return
        i = self._index_at(e.pos())
        menu = QMenu(self)
        if i >= 0 and "sep" in self._items[i]:
            menu.addAction("Rename section", lambda: self.rename(i))
            menu.addAction("Remove section", lambda: self.remove(i))
        elif i >= 0:
            menu.addAction("Remove from favorites", lambda: self.remove(i))
        at = i if i >= 0 else len(self._items)
        menu.addAction("Add section here", lambda: self.add_separator(at))
        menu.exec(e.globalPos())

    # ---- editing ------------------------------------------------------------
    def _commit(self, items: List[Dict[str, str]]) -> None:
        self.set_items(items)
        self.changed.emit()

    def remove(self, index: int) -> None:
        if 0 <= index < len(self._items):
            self._commit(favorites.remove(self._items, index))

    def add_separator(self, index: Optional[int] = None) -> None:
        at = len(self._items) if index is None else index
        self._commit(favorites.insert(self._items, at, {"sep": "New section"}))
        self.rename(at)

    def rename(self, index: int) -> None:
        if self._editor is not None:
            self._editor.deleteLater()
        r = self._rects[index]
        ed = QLineEdit(self._items[index]["sep"], self)
        ed.setGeometry(r.adjusted(0, 0, 0, 0))
        ed.selectAll()

        def done() -> None:
            if self._editor is not ed:
                return
            self._editor = None
            text = ed.text().strip()
            ed.deleteLater()
            if 0 <= index < len(self._items) and "sep" in self._items[index]:
                items = self.items()
                items[index] = {"sep": text[:60]}
                self._commit(items)

        ed.editingFinished.connect(done)
        ed.show()
        ed.setFocus()
        self._editor = ed

    # ---- drag and drop --------------------------------------------------------
    def _start_drag(self, index: int) -> None:
        item = self._items[index]
        mime = QMimeData()
        payload = dict(item)
        if self._editable:
            payload["from"] = index
        mime.setData(MIME, json.dumps(payload).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        r = self._rects[index]
        pm = QPixmap(r.size() * self.devicePixelRatioF())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        pm.fill(Qt.transparent)
        if "id" in item:
            q = QPainter(pm)
            q.setRenderHint(QPainter.Antialiasing, True)
            entry = catalog.get(item["id"])
            if entry is not None:
                draw_entry(q, QRectF(0, 0, r.width(), r.height()), entry, self._fg)
            q.end()
        drag.setPixmap(pm)
        drag.setHotSpot(QPoint(r.width() // 2, r.height() // 2))
        drag.exec(Qt.MoveAction | Qt.CopyAction, Qt.CopyAction)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            self._drop_at = self._drop_index(e.position().toPoint())
            e.acceptProposedAction()
            self.update()

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        self._drop_at = -1
        self.update()

    def dropEvent(self, e) -> None:  # noqa: N802
        self._drop_at = -1
        if not e.mimeData().hasFormat(MIME):
            return
        try:
            payload = json.loads(bytes(e.mimeData().data(MIME)).decode("utf-8"))
        except ValueError:
            return
        dst = self._drop_index(e.position().toPoint())
        if isinstance(payload.get("from"), int) and e.source() is self:
            self._commit(favorites.move(self._items, payload["from"], dst))
        elif "id" in payload and catalog.get(payload["id"]) is not None:
            self._commit(favorites.insert(self._items, dst, {"id": payload["id"]}))
        elif "sep" in payload:
            self._commit(favorites.insert(self._items, dst, {"sep": payload["sep"]}))
        e.acceptProposedAction()


def catalog_items(query: str = "", favorite_ids=()) -> List[Dict[str, str]]:
    """Items for the 'all symbols' list: by category, or a flat result list for a query."""
    if query.strip():
        found = catalog.search(query, favorite_ids, limit=120)
        return [{"id": e.id} for e in found] if found else []
    out: List[Dict[str, str]] = []
    for cat, entries in catalog.by_category():
        out.append({"sep": cat})
        out += [{"id": e.id} for e in entries]
    return out


class _SectionHeader(QWidget):
    """A clickable section title with a chevron; extra buttons sit on its right."""

    toggled = Signal(bool)            # True = collapsed

    def __init__(self, title: str, collapsed: bool, extras=(), parent=None):
        super().__init__(parent)
        self._title = title
        self._collapsed = bool(collapsed)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self._button = QToolButton()
        self._button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self._button.setAutoRaise(True)
        self._button.setCursor(Qt.PointingHandCursor)
        self._button.setStyleSheet("QToolButton { font-weight: bold; padding: 2px 4px; }")
        self._button.clicked.connect(self._flip)
        row.addWidget(self._button)
        row.addStretch(1)
        self._extras = list(extras)
        for w in self._extras:
            row.addWidget(w)
        self._refresh()

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool, notify: bool = False) -> None:
        if bool(collapsed) == self._collapsed:
            return
        self._collapsed = bool(collapsed)
        self._refresh()
        if notify:
            self.toggled.emit(self._collapsed)

    def _flip(self) -> None:
        self.set_collapsed(not self._collapsed, notify=True)

    def _refresh(self) -> None:
        self._button.setText(("\u25b8 " if self._collapsed else "\u25be ") + self._title)
        self._button.setToolTip(("Show " if self._collapsed else "Hide ") + self._title.lower())
        for w in self._extras:
            w.setVisible(not self._collapsed)


class SymbolPalette(QWidget):
    insertRequested = Signal(object)     # catalog.Entry
    favoritesChanged = Signal(list)
    templatesChanged = Signal(list)       # the user's templates: [{"name", "latex", "alias"}]
    sectionCollapsed = Signal(str, bool)   # ("fav" | "all", collapsed)

    def __init__(self, favorite_items=None, parent=None, fav_collapsed: bool = False,
                 all_collapsed: bool = False, templates=None):
        super().__init__(parent)
        self.setMinimumWidth(190)
        # The catalogue must know the templates before the favourites are validated against it.
        self._templates: List[Dict[str, str]] = catalog.set_user_templates(templates)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        self._add_sep = QPushButton("+ Section")
        self._add_sep.setToolTip("Add a named separator to the favorites; double-click it to rename")
        self._add_sep.clicked.connect(lambda: self._fav.add_separator())
        reset = QPushButton("Reset")
        reset.setToolTip("Restore the default favorites")
        reset.clicked.connect(self._reset)

        self._split = QSplitter(Qt.Vertical)
        self._split.setChildrenCollapsible(False)

        # ---- favorites section
        self._fav = FlowList(favorites.normalize(favorite_items), editable=True)
        self._fav_scroll = self._scroll(self._fav)
        self._fav_header = _SectionHeader("Favorites", fav_collapsed, extras=(self._add_sep, reset))
        self._fav_pane = QWidget()
        fl = QVBoxLayout(self._fav_pane)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(4)
        fl.addWidget(self._fav_header)
        fl.addWidget(self._fav_scroll, 1)
        self._split.addWidget(self._fav_pane)

        # ---- all symbols section
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search symbols...")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._refilter)
        self._all = FlowList(catalog_items(), editable=False)
        self._all_scroll = self._scroll(self._all)
        add_tpl = QPushButton("+ Template")
        add_tpl.setToolTip("Save your own piece of LaTeX; it shows up here and in the \\ list")
        add_tpl.clicked.connect(self.add_template)
        self._all_header = _SectionHeader("All symbols (drag into favorites)", all_collapsed, extras=(add_tpl,))
        self._all_pane = QWidget()
        al = QVBoxLayout(self._all_pane)
        al.setContentsMargins(0, 4, 0, 0)
        al.setSpacing(4)
        al.addWidget(self._all_header)
        al.addWidget(self._search)
        al.addWidget(self._all_scroll, 1)
        self._split.addWidget(self._all_pane)
        self._split.setStretchFactor(0, 2)
        self._split.setStretchFactor(1, 3)
        lay.addWidget(self._split, 1)
        self._bottom_spacer = lay.addStretch(0)

        for fl_ in (self._fav, self._all):
            fl_.activated.connect(self.insertRequested)
            fl_.entryMenuRequested.connect(self._entry_menu)
        self._fav.changed.connect(lambda: self.favoritesChanged.emit(self._fav.items()))
        self._fav_header.toggled.connect(lambda c: self._on_section("fav", c))
        self._all_header.toggled.connect(lambda c: self._on_section("all", c))
        self._search_shown = True
        self._apply_collapsed()

    # ---- collapsing -----------------------------------------------------------------
    def is_collapsed(self, which: str) -> bool:
        return (self._fav_header if which == "fav" else self._all_header).collapsed

    def set_collapsed(self, which: str, collapsed: bool) -> None:
        (self._fav_header if which == "fav" else self._all_header).set_collapsed(collapsed, notify=True)

    def _on_section(self, which: str, collapsed: bool) -> None:
        self._apply_collapsed()
        self.sectionCollapsed.emit(which, collapsed)

    def _apply_collapsed(self) -> None:
        """A collapsed section shows only its header; the other one takes the room."""
        unlimited = 16777215
        header_h = max(self._fav_header.sizeHint().height(), 24) + 2
        for header, pane, body in (
            (self._fav_header, self._fav_pane, (self._fav_scroll,)),
            (self._all_header, self._all_pane, (self._search, self._all_scroll)),
        ):
            for w in body:
                w.setVisible(not header.collapsed and (w is not self._search or self._search_shown))
            pane.setMaximumHeight(header_h + 6 if header.collapsed else unlimited)
        both = self._fav_header.collapsed and self._all_header.collapsed
        self._split.setMaximumHeight(2 * (header_h + 6) + self._split.handleWidth() if both else unlimited)

    @staticmethod
    def _scroll(widget: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QScrollArea.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setWidget(widget)
        return sa

    def set_search_visible(self, visible: bool) -> None:
        """Hide the search box for hosts that never take the keyboard (the in-place side panel);
        they narrow the list with :meth:`set_filter` instead."""
        self._search_shown = bool(visible)
        self._apply_collapsed()

    def set_filter(self, text: str) -> None:
        """Narrow the 'all symbols' list to ``text`` (empty: show everything)."""
        self._search.setText(text)

    def favorite_items(self) -> List[Dict[str, str]]:
        return self._fav.items()

    def set_favorites(self, items) -> None:
        self._fav.set_items(favorites.normalize(items))

    def favorite_flow(self) -> FlowList:
        return self._fav

    def all_flow(self) -> FlowList:
        return self._all

    def set_colors(self, fg, bg, accent, hover) -> None:
        for fl in (self._fav, self._all):
            fl.set_colors(fg, bg, accent, hover)

    # ---- the user's templates -----------------------------------------------------------
    def templates(self) -> List[Dict[str, str]]:
        return [dict(t) for t in self._templates]

    def set_templates(self, items, notify: bool = False) -> None:
        """Make ``items`` the user's templates everywhere (``\\`` list, this list, favourites)."""
        self._templates = catalog.set_user_templates(items)
        fav = self._fav.items()
        kept = favorites.normalize(fav)             # a deleted template leaves the favourites too
        if kept != fav:
            self._fav.set_items(kept)
            self.favoritesChanged.emit(kept)
        else:
            self._fav.update()
        self._refilter(self._search.text())
        if notify:
            self.templatesChanged.emit(self.templates())

    def _item_for(self, entry) -> Optional[Dict[str, str]]:
        for t in self._templates:
            if catalog.template_entry(t).id == entry.id:
                return t
        return None

    def add_template(self, initial: Optional[Dict[str, str]] = None) -> None:
        from ui.equation_template_dialog import TemplateDialog
        dlg = TemplateDialog(self, initial if isinstance(initial, dict) else None)
        if dlg.exec() and dlg.result_item() is not None:
            self.set_templates(self._templates + [dlg.result_item()], notify=True)

    def _edit_template(self, item: Dict[str, str]) -> None:
        from ui.equation_template_dialog import TemplateDialog
        dlg = TemplateDialog(self, item)
        if dlg.exec() and dlg.result_item() is not None:
            self.set_templates([dlg.result_item() if t is item else t for t in self._templates], notify=True)

    def _entry_menu(self, entry, pos) -> None:
        item = self._item_for(entry)
        if item is None:
            return
        menu = QMenu(self)
        menu.addAction("Edit template...", lambda: self._edit_template(item))
        menu.addAction("Delete template", lambda: self.set_templates(
            [t for t in self._templates if t is not item], notify=True))
        menu.exec(pos)

    def _refilter(self, text: str) -> None:
        self._all.set_items(catalog_items(text, favorites.ids(self._fav.items())))

    def _reset(self) -> None:
        self._fav.set_items(favorites.default())
        self.favoritesChanged.emit(self._fav.items())
