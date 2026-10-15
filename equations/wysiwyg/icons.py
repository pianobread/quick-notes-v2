"""Drawing catalogue entries (symbols, structures) with the real RaTeX output."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

from .catalog import Entry
from .. import resources

_TARGET_EM_PX = 17.0      # how big the em is drawn inside a cell, before shrinking to fit


def draw_entry(p: QPainter, rect: QRectF, entry: Entry, color: QColor, em_px: float = _TARGET_EM_PX) -> None:
    """Paint ``entry`` centred in ``rect`` (falls back to its name when RaTeX is unavailable)."""
    vec: Optional[object] = None
    try:
        vec = resources.equation_vector(entry.preview_latex, color)
    except Exception:  # noqa: BLE001 - a broken preview must never break the palette
        vec = None
    if vec is None:
        p.setPen(color)
        f = QFont(p.font())
        f.setPixelSize(max(9, int(rect.height() * 0.4)))
        p.setFont(f)
        p.drawText(rect, Qt.AlignCenter, entry.command or entry.label[:3])
        return
    s = min(em_px / resources.REFERENCE_EM,
            max(rect.width() - 6, 4) / vec.width, max(rect.height() - 4, 4) / vec.height)
    w, h = vec.width * s, vec.height * s
    vec.renderer.render(p, QRectF(rect.center().x() - w / 2, rect.center().y() - h / 2, w, h))


def entry_icon(entry: Entry, color: QColor, size: QSize = QSize(34, 24), dpr: float = 1.0) -> QIcon:
    pm = QPixmap(int(size.width() * dpr), int(size.height() * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    draw_entry(p, QRectF(0, 0, size.width(), size.height()), entry, color)
    p.end()
    return QIcon(pm)
