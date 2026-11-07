"""SVG icons for buttons: drawn by hand, drop-in, tinted with the theme.

An icon is one ``resources/icons/<name>.svg`` file. Draw it on a 24 x 24 canvas and use
``currentColor`` for every stroke and fill; the app replaces that with the theme's text
colour (or the colour the caller passes), so one drawing works in every theme and follows
Settings live. See ``resources/icons/README.md`` for the list of names the app asks for.

A button asks for its icon with ``set_icon(button, "bold", color, fallback="B")``. When the
file does not exist (not drawn yet), the button keeps its text, so a missing icon never leaves
a blank button and an icon can be added at any time without touching the code.

Rendering uses ``QSvgRenderer`` into a pixmap at the screen's device-pixel ratio (sharp at
125 % / 150 % scaling) and is cached per (file time, colour, size, ratio).
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton

logger = logging.getLogger(__name__)

ICON_DIR_ENV = "QUICK_NOTES_ICON_DIR"        # tests / trying a set of icons without copying them
DEFAULT_SIZE = 24          # the drawing's own canvas: 1 drawing unit = 1 device pixel at 100 %
DISABLED_ALPHA = 0.38

_cache: Dict[Tuple, QPixmap] = {}
_CACHE_LIMIT = 400


def icon_dir() -> Path:
    override = os.environ.get(ICON_DIR_ENV)
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "resources" / "icons"


def icon_path(name: str) -> Optional[Path]:
    """The ``<name>.svg`` file, or None when it has not been drawn."""
    if not re.fullmatch(r"[a-z0-9_\-]+", name or ""):
        return None
    path = icon_dir() / f"{name}.svg"
    return path if path.is_file() else None


def has_icon(name: str) -> bool:
    return icon_path(name) is not None


def available_icons() -> list:
    try:
        return sorted(p.stem for p in icon_dir().glob("*.svg"))
    except OSError:
        return []


def _crisp_stroke(text: str, scale: float) -> str:
    """Make the drawing's stroke a whole number of device pixels (1.75 units would be soft on
    most screens). ``scale`` = device pixels per drawing unit."""
    match = re.search(r'stroke-width="([0-9.]+)"', text)
    if not match or scale <= 0:
        return text
    pixels = max(1, int(round(float(match.group(1)) * scale)))
    return text[:match.start()] + f'stroke-width="{pixels / scale:.4f}"' + text[match.end():]


def _tinted_svg(path: Path, color: str, scale: float = 1.0) -> Optional[bytes]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        logger.warning("Could not read icon %s", path)
        return None
    c = QColor(color)
    hex_color = c.name() if c.isValid() else "#ffffff"
    text = _crisp_stroke(text, scale)
    return re.sub(r"currentColor", hex_color, text, flags=re.IGNORECASE).encode("utf-8")


def _device_ratio() -> float:
    screen = QGuiApplication.primaryScreen()
    return float(screen.devicePixelRatio()) if screen is not None else 1.0


def _render(data: bytes, size: int, ratio: float, alpha: float) -> Optional[QPixmap]:
    renderer = QSvgRenderer(QByteArray(data))
    if not renderer.isValid():
        return None
    side = max(1, int(round(size * ratio)))
    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(alpha)
    renderer.render(painter, QRectF(0, 0, side, side))
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def load_icon(name: str, color: str, size: int = DEFAULT_SIZE, ratio: Optional[float] = None) -> Optional[QIcon]:
    """The icon tinted with ``color`` (normal and dimmed disabled state), or None if there is
    no such file or it is not a valid SVG."""
    path = icon_path(name)
    if path is None:
        return None
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    ratio = ratio or _device_ratio()
    icon = QIcon()
    for mode, alpha in ((QIcon.Mode.Normal, 1.0), (QIcon.Mode.Disabled, DISABLED_ALPHA)):
        key = (str(path), stamp, QColor(color).name(), size, ratio, alpha)
        pixmap = _cache.get(key)
        if pixmap is None:
            data = _tinted_svg(path, color, size * ratio / 24.0)
            pixmap = _render(data, size, ratio, alpha) if data is not None else None
            if pixmap is None:
                logger.warning("Icon %s is not a valid SVG; using the text instead", path.name)
                return None
            if len(_cache) >= _CACHE_LIMIT:
                _cache.clear()
            _cache[key] = pixmap
        icon.addPixmap(pixmap, mode)
    return icon


def set_icon(button: QAbstractButton, name: str, color: str, fallback: Optional[str] = None,
             size: int = DEFAULT_SIZE, keep_text: bool = False, gap: int = 0) -> bool:
    """Give ``button`` the icon ``name`` in ``color`` and clear its text. Without the file the
    button shows ``fallback`` (when given) and keeps working. Returns True when an icon is shown.

    The name is remembered on the button so ``retint`` can recolour it when the theme changes."""
    button.setProperty("qnIconName", name)
    button.setProperty("qnIconFallback", fallback if fallback is not None else button.text())
    button.setProperty("qnIconPx", size)
    # keep_text: an icon *beside* the label (the note list's buttons) rather than replacing it.
    button.setProperty("qnIconKeepText", bool(keep_text))
    # gap: extra empty pixels after the icon, i.e. the distance between icon and label.
    button.setProperty("qnIconGap", max(0, int(gap)))
    if keep_text and not button.property("qnIconFallback"):
        button.setProperty("qnIconFallback", button.text())
    return _apply(button, color)


def retint(button: QAbstractButton, color: str, keep_text: bool = False) -> bool:
    """Recolour a button that was given an icon with ``set_icon`` (after a theme change)."""
    if not button.property("qnIconName"):
        return False
    return _apply(button, color)


def _pad_right(icon: QIcon, size: int, gap: int) -> QIcon:
    """The same icon on a canvas ``gap`` pixels wider, glyph at the left: a button draws icon
    and text side by side, so the empty strip becomes the space between them."""
    padded = QIcon()
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Disabled):
        source = icon.pixmap(QSize(size, size), mode)
        ratio = source.devicePixelRatio() or 1.0
        canvas = QPixmap(int(round((size + gap) * ratio)), int(round(size * ratio)))
        canvas.fill(Qt.GlobalColor.transparent)
        canvas.setDevicePixelRatio(ratio)
        painter = QPainter(canvas)
        painter.drawPixmap(0, 0, source)
        painter.end()
        padded.addPixmap(canvas, mode)
    return padded


def _apply(button: QAbstractButton, color: str) -> bool:
    name = str(button.property("qnIconName"))
    size = int(button.property("qnIconPx") or DEFAULT_SIZE)
    icon = load_icon(name, color, size, float(button.devicePixelRatioF()))   # this window's screen
    if icon is None:
        button.setIcon(QIcon())
        button.setText(str(button.property("qnIconFallback") or ""))
        return False
    gap = int(button.property("qnIconGap") or 0)
    if gap:
        icon = _pad_right(icon, size, gap)
    button.setIcon(icon)
    button.setIconSize(QSize(size + gap, size))
    if not button.property("qnIconKeepText"):
        button.setText("")
    return True
