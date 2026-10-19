"""Shared window background for Quick Notes' frameless windows.

``BackdropMixin`` is mixed into a ``QWidget`` / ``QDialog`` and gives it:

* the rounded, tinted background and thin border, painted in one place
  (``paint_backdrop`` -- call it from ``paintEvent``);
* the Windows Acrylic / Mica effect (see ``utils/win_backdrop.py`` for why the
  two need different kinds of window), applied when the native window exists
  and again whenever Qt recreates it;
* a plain translucent fallback: if the effect is unsupported or fails, the window
  looks like the ``solid`` style instead of becoming invisible or square.

Window opacity is the *background's* alpha only: text and controls stay crisp
(the old code also called ``setWindowOpacity``, which fades everything and makes
the window "layered", which is what broke the effects).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QRegion

from utils import win_backdrop

logger = logging.getLogger(__name__)


@dataclass
class BackdropConfig:
    style: str = "solid"            # solid | acrylic | mica
    background: str = "#1e1e1e"
    border: str = "#3e3e3e"
    opacity: float = 0.92           # background alpha (solid) / tint alpha (acrylic)
    tint: float = 0.55              # legacy, unused: acrylic now follows opacity
    radius: int = 10
    dark: bool = True


def is_dark(color_hex: str) -> bool:
    c = QColor(color_hex)
    return (not c.isValid()) or c.lightness() < 128


class BackdropMixin:
    """Mix in *before* ``QWidget``/``QDialog``: ``class Foo(BackdropMixin, QWidget)``."""

    def init_backdrop(self) -> None:
        self._bd = BackdropConfig()
        self._bd_effective = "solid"          # what is actually showing
        self._bd_last_result: Optional[win_backdrop.BackdropResult] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    # ---- configuration --------------------------------------------------------------
    @property
    def backdrop_result(self) -> Optional["win_backdrop.BackdropResult"]:
        return self._bd_last_result

    @property
    def effective_backdrop(self) -> str:
        """The style actually in use (``solid`` when the asked-for effect failed)."""
        return self._bd_effective

    def configure_backdrop(self, config: BackdropConfig) -> None:
        self._bd = config
        wanted = config.style if config.style in win_backdrop.supported_styles() else "solid"
        self._bd_effective = wanted
        self._sync_window_kind()
        if self.isVisible():
            self._apply_native_effect()
        self._update_mask()
        self.update()

    def _sync_window_kind(self) -> None:
        """Mica needs a normal window, everything else a translucent one. Changing
        it makes Qt create a new native window, so re-show a visible one."""
        translucent = win_backdrop.needs_translucent_window(self._bd_effective)
        if self.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) == translucent:
            return
        was_visible = self.isVisible()
        if was_visible:
            self.hide()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, translucent)
        if was_visible:
            self.show()

    def _apply_native_effect(self) -> None:
        if not win_backdrop.is_windows():
            return
        try:
            hwnd = int(self.winId())
        except Exception:  # noqa: BLE001
            logger.debug("no native window handle yet", exc_info=True)
            return
        c = QColor(self._bd.background)
        if not c.isValid():
            c = QColor("#1e1e1e")
        # Acrylic's tint alpha is the window opacity, so one slider controls both styles.
        alpha = int(max(0.0, min(1.0, self._bd.opacity)) * 255)
        result = win_backdrop.apply(
            hwnd, self._bd_effective, dark=self._bd.dark,
            tint_rgba=(c.red(), c.green(), c.blue(), alpha),
        )
        self._bd_last_result = result
        logger.info("Window backdrop (%s): %s", type(self).__name__, result)
        if not result.ok and self._bd_effective != "solid":
            # Fall back to the plain translucent look rather than a broken one.
            self._bd_effective = "solid"
            win_backdrop.apply(hwnd, "solid", dark=self._bd.dark)
            # Changing the window kind re-creates it, which must not happen inside showEvent.
            QTimer.singleShot(0, self._sync_window_kind)
        self._update_mask()
        self.update()

    # ---- Qt hooks -------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._apply_native_effect()

    def event(self, e) -> bool:  # noqa: N802
        handled = super().event(e)
        if e.type() == QEvent.Type.WinIdChange and self.isVisible():
            self._apply_native_effect()     # Qt made a new native window: the effect is gone
        return handled

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_mask()

    def _update_mask(self) -> None:
        """Acrylic blurs a rectangle; clip it to the rounded shape. (Mica gets its
        rounded corners from DWM; the other styles are drawn with alpha.)"""
        if self._bd_effective != "acrylic" or self._bd.radius <= 0 or self.width() <= 0:
            self.clearMask()
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self._bd.radius, self._bd.radius)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    # ---- painting -------------------------------------------------------------------
    def paint_backdrop(self) -> None:
        """Paint the background. Call first in ``paintEvent``."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cfg = self._bd
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, cfg.radius, cfg.radius)

        bg = QColor(cfg.background)
        if not bg.isValid():
            bg = QColor("#1e1e1e")
        effective = self._bd_effective
        if effective == "mica":
            # DWM shows the material wherever the window paints pure black.
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.fillRect(self.rect(), QColor(0, 0, 0))
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        elif effective == "acrylic":
            # The blur and the tint come from Windows; paint (almost) nothing, but not
            # alpha 0: fully transparent pixels of a layered window let clicks through.
            bg.setAlpha(1)
            painter.fillPath(path, bg)
        else:
            bg.setAlpha(int(max(0.0, min(1.0, cfg.opacity)) * 255))
            painter.fillPath(path, bg)

        pen = QColor(cfg.border)
        pen.setAlpha(120)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()
