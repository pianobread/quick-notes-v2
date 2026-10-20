"""Pop-up surfaces: menus, drop-down lists and autocomplete lists.

Every pop-up (a ``QMenu``, the list a ``QComboBox`` opens, the autocomplete lists of the
equation editors) is its own top-level window. Left alone, such a window is opaque and
paints only inside its rounded border, so the corners come out black on Windows, and a
list with a transparent fill is black all over.

They are not part of the window backdrop and do **not** follow the window-opacity setting.
Each one is either

* **blurred** (Windows Acrylic) with a small see-through: a translucent window, the Acrylic
  tint (``POPUP_TINT_ALPHA``) and a partly transparent fill from the stylesheet, or
* **opaque** wherever Acrylic is unavailable (other systems, or the call failed).

The stylesheet (``ui/theme.py``) picks the fill from the dynamic property ``popupBlur``.

One application-wide event filter does it all, so ``QMenu``\\ s created anywhere (including
``createStandardContextMenu``) are covered without wiring. Own pop-up widgets call
``mark_popup`` once.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QPainterPath, QRegion
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from ui.theme import POPUP_TINT_ALPHA, to_qcolor
from utils import win_backdrop

logger = logging.getLogger(__name__)

POPUP_RADIUS = 8
_PREPARED = "_popupPrepared"
_MARK = "quickNotesPopup"


def blur_available() -> bool:
    """Whether pop-ups can be blurred (Acrylic) on this system."""
    return win_backdrop.is_windows() and "acrylic" in win_backdrop.supported_styles()


def is_popup_window(w: QObject) -> bool:
    if not isinstance(w, QWidget) or not w.isWindow():
        return False
    if isinstance(w, QMenu) or bool(w.property(_MARK)):
        return True
    return w.metaObject().className() == "QComboBoxPrivateContainer"


def _is_styled(w: QWidget) -> bool:
    """Only pop-ups that use the app stylesheet are touched: an unstyled one (the tray
    menu before it is themed) keeps its native look."""
    node: Optional[QWidget] = w
    while node is not None:
        if node.styleSheet():
            return True
        node = node.parentWidget()
    app = QApplication.instance()
    return bool(app is not None and app.styleSheet())


def mark_popup(widget: QWidget) -> None:
    """Make ``widget`` (a top-level list/frame used as a pop-up) a pop-up surface."""
    widget.setProperty(_MARK, True)
    install()
    if _is_styled(widget):
        prepare(widget)


def _set_blur(w: QWidget, on: bool) -> None:
    if bool(w.property("popupBlur")) == on and w.property("popupBlur") is not None:
        return
    w.setProperty("popupBlur", on)
    st = w.style()
    st.unpolish(w)
    st.polish(w)
    # the combo's list view is a child of the container and is styled through it
    for child in w.findChildren(QWidget):
        st.unpolish(child)
        st.polish(child)
    w.update()


def prepare(w: QWidget) -> None:
    """Before the window is created: translucent, frameless, no rectangular Windows shadow."""
    if bool(w.property(_PREPARED)):
        return
    w.setProperty(_PREPARED, True)
    w.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    w.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    w.setProperty("popupBlur", blur_available())


def _tint():
    from ui.appearance import appearance_manager      # late: appearance imports ui.theme
    theme = appearance_manager().current.theme
    c = to_qcolor(str(theme.get("secondary_background", "#2d2d2d")))
    if not c.isValid():
        c = to_qcolor("#2d2d2d")
    bg = to_qcolor(str(theme.get("background_color", "#1e1e1e")))
    dark = (not bg.isValid()) or bg.lightness() < 128
    return c, dark


def _round_mask(w: QWidget) -> None:
    if w.width() <= 0 or w.height() <= 0:
        return
    path = QPainterPath()
    path.addRoundedRect(QRectF(w.rect()), POPUP_RADIUS, POPUP_RADIUS)
    w.setMask(QRegion(path.toFillPolygon().toPolygon()))


def apply_blur(w: QWidget) -> bool:
    """(Re)apply Acrylic to a shown pop-up. Falls back to an opaque pop-up on failure."""
    if not bool(w.property("popupBlur")):
        return False
    try:
        hwnd = int(w.winId())
    except Exception:  # noqa: BLE001
        hwnd = 0
    ok = False
    if hwnd:
        c, dark = _tint()
        result = win_backdrop.apply(hwnd, "acrylic", dark=dark,
                                    tint_rgba=(c.red(), c.green(), c.blue(), POPUP_TINT_ALPHA))
        ok = result.ok
        if not ok:
            logger.info("Pop-up Acrylic failed, using an opaque pop-up: %s", result)
    logger.info("Pop-up %s (%s): blur=%s, %s", type(w).__name__, w.objectName() or "-", ok,
                "applied" if ok else "not applied")
    if ok:
        _round_mask(w)
    else:
        w.clearMask()
        _set_blur(w, False)
    return ok


class _PopupFilter(QObject):
    def eventFilter(self, obj, event):  # noqa: N802
        t = event.type()
        if t == QEvent.Type.Polish:
            if is_popup_window(obj) and _is_styled(obj):
                prepare(obj)
        elif t == QEvent.Type.Show:
            if is_popup_window(obj) and bool(obj.property(_PREPARED)):
                apply_blur(obj)
        elif t == QEvent.Type.Resize:
            if (isinstance(obj, QWidget) and obj.isVisible() and bool(obj.property(_PREPARED))
                    and bool(obj.property("popupBlur")) and is_popup_window(obj)):
                _round_mask(obj)
        return False


_filter: Optional[_PopupFilter] = None


def install() -> None:
    """Install the application-wide filter (once)."""
    global _filter
    app = QApplication.instance()
    if app is None:
        return
    if _filter is None or _filter.parent() is not app:
        _filter = _PopupFilter(app)
        app.installEventFilter(_filter)
