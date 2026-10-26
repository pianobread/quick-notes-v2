"""Horizontal scroll bars that show only when the pointer is near them.

A horizontal bar (the theme tiles in Settings, wide content in the editor) is a permanent
strip of clutter. Here its handle is invisible until the pointer comes *near the bar itself*
(within ``NEAR_PX`` of it) or the bar is used, and fades out again a moment after the pointer
moves away.  Being somewhere else over the scroll area (reading the note, typing) does not show it.

One application-wide filter finds every horizontal ``QScrollBar`` when it is first styled.
The look of each state comes from the stylesheet (``QScrollBar[reveal=...]``, ui/theme.py).
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QScrollBar, QWidget

HIDE_DELAY_MS = 450
FADE_MS = 140
NEAR_PX = 36          # how close (in pixels, all around the bar) the pointer must come to reveal it


def _pointer_position() -> QPoint:
    """Where the pointer is on screen (a function of its own so tests can move it)."""
    return QCursor.pos()


class _Revealer(QObject):
    _state = ""          # class default: an event can arrive before __init__ has finished

    def __init__(self, bar: QScrollBar, area: Optional[QWidget]):
        super().__init__(bar)
        bar._reveal_ref = self      # keep the Python object alive as long as the bar
        self._bar = bar
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        # lambdas, not bound methods: PySide cannot always resolve a QObject method as a slot
        # ("Slot '_Revealer::' not found" when the bar was scrolled)
        self._timer.timeout.connect(lambda: self._step())
        self._state = ""
        self._set("on" if self._near() else "off")
        watched = [bar]
        if area is not None:
            watched.append(area)
            if isinstance(area, QAbstractScrollArea):
                watched.append(area.viewport())
        for w in watched:
            w.setAttribute(Qt.WidgetAttribute.WA_Hover, True)   # hover events without pressing a button
            w.installEventFilter(self)
        bar.valueChanged.connect(lambda _value: self._poke())   # scrolling shows it briefly

    @property
    def state(self) -> str:
        return self._state

    def _set(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        b = self._bar
        b.setProperty("reveal", state)
        st = b.style()
        st.unpolish(b)
        st.polish(b)
        b.update()

    def _poke(self, *_a) -> None:
        self._set("on")
        self._timer.start(HIDE_DELAY_MS)

    def _near(self) -> bool:
        """The pointer is on or close to the bar (and the bar is there at all)."""
        bar = self._bar
        if not bar.isVisible():
            return False
        zone = QRect(bar.mapToGlobal(QPoint(0, 0)), bar.size()).adjusted(-NEAR_PX, -NEAR_PX, NEAR_PX, NEAR_PX)
        return zone.contains(_pointer_position())

    def _check(self) -> None:
        """Show the bar when the pointer is near it; start the fade-out when it is not."""
        if self._bar.isSliderDown() or self._near():
            self._timer.stop()
            self._set("on")
        elif self._state == "on" and not self._timer.isActive():
            self._timer.start(HIDE_DELAY_MS)

    def _step(self) -> None:
        if self._bar.isSliderDown() or self._near():
            self._timer.start(HIDE_DELAY_MS)
        elif self._state == "on":
            self._set("dim")
            self._timer.start(FADE_MS)
        else:
            self._set("off")

    def eventFilter(self, obj, event):  # noqa: N802
        t = event.type()
        if not hasattr(self, "_timer"):
            return False
        if t in (QEvent.Type.Enter, QEvent.Type.HoverEnter, QEvent.Type.MouseMove, QEvent.Type.HoverMove,
                 QEvent.Type.Leave, QEvent.Type.HoverLeave):
            self._check()
        return False


def _owner(bar: QScrollBar) -> Optional[QAbstractScrollArea]:
    node: Optional[QWidget] = bar.parentWidget()
    while node is not None and not isinstance(node, QAbstractScrollArea):
        node = node.parentWidget()
    return node


class _ScrollFilter(QObject):
    def eventFilter(self, obj, event):  # noqa: N802
        if (event.type() == QEvent.Type.Polish and isinstance(obj, QScrollBar)
                and obj.orientation() == Qt.Orientation.Horizontal
                and obj.findChild(_Revealer) is None):
            # a bar inside a plain widget (the visual equation editor) reveals with that widget
            _Revealer(obj, _owner(obj) or obj.parentWidget())
        return False


_filter: Optional[_ScrollFilter] = None


def install() -> None:
    global _filter
    app = QApplication.instance()
    if app is None:
        return
    if _filter is None or _filter.parent() is not app:
        _filter = _ScrollFilter(app)
        app.installEventFilter(_filter)
