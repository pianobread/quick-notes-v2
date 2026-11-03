"""Getting a picture out of a note: *Save as* SVG / PNG, and sharp images for the clipboard.

Equations and chemistry diagrams are both vector pictures. The editor mixins describe one as an
:class:`ExportPicture` (its SVG plus the size it has in the note) and this module does the rest, so
both go through the same code and look the same:

* :func:`save_picture`   asks where, then writes an ``.svg`` (the SVG as it is) or a ``.png``.
* :func:`render_image`   rasterises a picture at a size that stays sharp when it is pasted into
  Word, a chat or a slide (see :func:`export_scale`); used by the clipboard as well.
* :func:`png_bytes`      PNG bytes of any ``QImage`` (clipboard HTML, the ``.png`` file).

Pictures are exported black on a transparent background (or white, on request) whatever the note's
theme is, because that is what the other program needs.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFileDialog, QWidget

from ui import message_box

logger = logging.getLogger(__name__)

#: A raster export gets about this many pixels along its longer side (so a one-line equation is
#: not a 100 px thumbnail), never less than ``MIN_SCALE`` times its size in the note and never
#: more than ``MAX_SCALE`` times, nor more than ``MAX_SIDE`` pixels along any side.
TARGET_SIDE = 1600
MIN_SCALE = 3.0
MAX_SCALE = 16.0
MAX_SIDE = 8192

#: Pixels per metre at 96 dpi; scaled by the export scale so Word and friends place the picture
#: at the size it has in the note instead of at its pixel size.
_DOTS_PER_METRE_96 = 96 / 0.0254

SVG_FILTER = "SVG, scalable vector (*.svg)"
PNG_FILTER = "PNG, transparent background (*.png)"
PNG_WHITE_FILTER = "PNG, white background (*.png)"
_FILTERS = (SVG_FILTER, PNG_FILTER, PNG_WHITE_FILTER)

_last_folder = ""


@dataclass(frozen=True)
class ExportPicture:
    """A picture ready to leave the note: a standalone SVG and its size in the note, in px."""

    svg: bytes
    width: float
    height: float


def export_scale(width: float, height: float) -> float:
    """How many pixels per note pixel a raster export uses for a picture of this size."""
    longest = max(width, height, 1.0)
    scale = min(MAX_SCALE, max(MIN_SCALE, TARGET_SIDE / longest))
    return min(scale, MAX_SIDE / longest)


def render_image(picture: ExportPicture, background: Optional[QColor] = None,
                 scale: Optional[float] = None) -> Optional[QImage]:
    """``picture`` as an image on ``background`` (transparent when None). None if it cannot be drawn.

    The image carries its scale as device pixel ratio and as dots per metre, so programs that
    honour either show it at its size in the note."""
    renderer = QSvgRenderer(QByteArray(picture.svg))
    if not renderer.isValid() or picture.width <= 0 or picture.height <= 0:
        return None
    scale = scale or export_scale(picture.width, picture.height)
    pixel_w = max(1, round(picture.width * scale))
    pixel_h = max(1, round(picture.height * scale))
    image = QImage(pixel_w, pixel_h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(background if background is not None else Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter, QRectF(0, 0, pixel_w, pixel_h))
    painter.end()
    image.setDevicePixelRatio(scale)
    dots = round(_DOTS_PER_METRE_96 * scale)
    image.setDotsPerMeterX(dots)
    image.setDotsPerMeterY(dots)
    return image


def png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def _file_name_with(path: Path, suffix: str) -> Path:
    return path if path.suffix.lower() == suffix else path.with_name(path.name + suffix)


def ask_export_path(parent: Optional[QWidget], title: str, base_name: str) -> Optional[tuple]:
    """The save dialog. Returns ``(path, kind)`` with kind ``"svg"``, ``"png"`` or ``"png-white"``,
    or None if the person cancelled. The kind follows a typed extension, else the chosen filter."""
    global _last_folder
    start = str(Path(_last_folder) / base_name) if _last_folder else base_name
    chosen_path, chosen_filter = QFileDialog.getSaveFileName(parent, title, start, ";;".join(_FILTERS))
    if not chosen_path:
        return None
    path = Path(chosen_path)
    _last_folder = str(path.parent)
    suffix = path.suffix.lower()
    if suffix == ".svg" or (suffix != ".png" and chosen_filter == SVG_FILTER):
        return _file_name_with(path, ".svg"), "svg"
    kind = "png-white" if chosen_filter == PNG_WHITE_FILTER else "png"
    return _file_name_with(path, ".png"), kind


def write_picture(picture: ExportPicture, path: Path, kind: str) -> None:
    """Write ``picture`` to ``path``; raises ``OSError`` or ``ValueError`` on failure."""
    if kind == "svg":
        path.write_bytes(picture.svg)
        return
    background = QColor("white") if kind == "png-white" else None
    image = render_image(picture, background)
    if image is None:
        raise ValueError("the picture could not be drawn")
    if not image.save(str(path), "PNG"):
        raise OSError(f"could not write {path.name}")


def save_picture(parent: Optional[QWidget], title: str, base_name: str, picture: ExportPicture) -> Optional[Path]:
    """Ask where, write the file, tell the person if that failed. The path written, or None."""
    choice = ask_export_path(parent, title, base_name)
    if choice is None:
        return None
    path, kind = choice
    try:
        write_picture(picture, path, kind)
    except (OSError, ValueError) as exc:
        logger.warning("Could not export %s: %s", path, exc)
        message_box.warning(parent, "Quick Notes", f"Could not save {path.name}: {exc}")
        return None
    return path
