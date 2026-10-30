"""Windows that belong to an always-on-top window stay on top too.

The note window is always on top, but a window Qt creates for it (a dialog, a prompt such as
``QInputDialog``, the equation window, ...) does not inherit that hint by itself, and with
PySide 6.12 some of them end up behind the note window. Nothing should have to remember to set
the hint: ``install()`` adds an application wide filter that, before any top level window is
first shown, gives it ``WindowStaysOnTopHint`` when the window it belongs to has it.

Popups, menus and tool tips are left alone (the window system keeps those above their owner).
Windows in other processes (the chemistry editor) get the same information explicitly: see
:func:`is_on_top` and ``WebHostClient.open_editor_async(topmost=...)``.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

_HINT = Qt.WindowType.WindowStaysOnTopHint
_INHERITING = (Qt.WindowType.Window, Qt.WindowType.Dialog, Qt.WindowType.Tool)
_GUARD = "_qnOnTopChecked"


def is_on_top(widget: Optional[QWidget]) -> bool:
    """Whether ``widget``'s window is always on top."""
    return widget is not None and bool(widget.window().windowFlags() & _HINT)


def owner_of(window: QWidget) -> Optional[QWidget]:
    """The window ``window`` belongs to (its parent's window), or None."""
    parent = window.parentWidget()
    return parent.window() if parent is not None else None


def inherit(window: QWidget) -> bool:
    """Give a top level, not yet shown ``window`` the hint when its owner has it. True if it was added."""
    if not window.isWindow() or window.isVisible():
        return False
    if window.windowFlags() & _HINT:
        return False
    if window.windowType() not in _INHERITING:
        return False
    owner = owner_of(window)
    if owner is None or owner is window or not (owner.windowFlags() & _HINT):
        return False
    window.setWindowFlag(_HINT, True)
    return True


class _Filter(QObject):
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Polish and isinstance(obj, QWidget) and obj.isWindow():
            if not obj.property(_GUARD):          # setWindowFlag re-polishes: look once per window
                obj.setProperty(_GUARD, True)
                inherit(obj)
        return False


_filter: Optional[_Filter] = None


def install() -> None:
    global _filter
    app = QApplication.instance()
    if app is None:
        return
    if _filter is None or _filter.parent() is not app:
        _filter = _Filter(app)
        app.installEventFilter(_filter)
