"""Paints every inline image in the note editor -- both pictures and
rendered equations -- crisply.

Why this exists
---------------
``QTextEdit`` draws inline images with its built-in handler, which paints
with no smoothing. Any image that is not drawn at exactly one source pixel
per screen pixel (every equation, every resized picture, anything on a
scaled/High-DPI display) therefore comes out pixelated, and a downscaled
picture also looks heavier than it should.

This handler replaces the built-in one for the editor's document:

* **Equations** (``equation://`` images) are painted straight from RaTeX's
  vector output at the size they should have right now. They are sharp at
  any size or screen scale, and a size is just a number, so an equation can
  be sized like text (see ``em_points``/``format_for_em`` below).
* **Pictures** are kept at full resolution and painted with smoothing; when
  they are shown smaller than their pixels, a properly area-averaged copy
  at the exact screen size is cached and painted 1:1.

The document's HTML is unchanged: ``<img src=... width=... height=...>``
still round-trips exactly as before, so existing notes keep working.
"""
from __future__ import annotations

import hashlib
import logging
from collections import OrderedDict
from typing import Optional
from urllib.parse import unquote_to_bytes

from PySide6.QtCore import QByteArray, QObject, QRectF, QSize, QSizeF, Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QTextCharFormat,
    QTextDocument,
    QTextFormat,
    QTextImageFormat,
    QPyTextObject,
)

from equations.model import decode_equation_uri
from equations.resources import (
    POINTS_TO_PIXELS,
    REFERENCE_EM,
    VectorEquation,
    equation_vector,
)

logger = logging.getLogger(__name__)

_MIN_EM_POINTS = 6.0
_MAX_EM_POINTS = 200.0


def is_equation_name(name: str) -> bool:
    return bool(name) and name.startswith("equation://")


class InlineImageHandler(QPyTextObject):
    """Replacement for Qt's built-in inline image handler (see module doc).

    Based on ``QPyTextObject`` -- PySide's ready-made QObject +
    QTextObjectInterface -- because a plain Python subclass of
    ``QTextObjectInterface`` is silently refused by ``registerHandler``.
    """

    _MAX_DECODED = 24  # decoded pictures kept in memory
    _MAX_DECODED_BYTES = 64 * 1024 * 1024  # ...and never more than this much
    _MAX_SCALED = 64  # screen-sized copies kept in memory
    _MAX_SCALED_BYTES = 64 * 1024 * 1024
    #: Pictures wider than this (pixels) are reduced when decoded, whatever way
    #: they got into the note (the editor applies the same limit on insert).
    _MAX_DECODED_WIDTH = 1800

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._foreground = QColor("#ffffff")
        self._default_em_points = 16.0
        self._decoded: "OrderedDict[str, Optional[QImage]]" = OrderedDict()
        self._scaled: "OrderedDict[tuple, QImage]" = OrderedDict()
        self._decoded_bytes = 0
        self._scaled_bytes = 0

    # -- appearance defaults (driven by Settings) -----------------------------

    @property
    def default_em_points(self) -> float:
        return self._default_em_points

    @property
    def foreground(self) -> QColor:
        return QColor(self._foreground)

    def set_defaults(self, foreground: str, em_points: float) -> bool:
        """Set the equation colour and default size (points). Returns True
        if anything changed, i.e. the document needs laying out again."""
        color = QColor(foreground)
        changed = False
        if color.isValid() and color != self._foreground:
            self._foreground = color
            changed = True
        try:
            em = min(max(float(em_points), _MIN_EM_POINTS), _MAX_EM_POINTS)
        except (TypeError, ValueError):
            em = self._default_em_points
        if em != self._default_em_points:
            self._default_em_points = em
            changed = True
        return changed

    # -- equation sizing helpers (used by the editor) -----------------------

    def vector_for(self, fmt: QTextImageFormat) -> Optional[VectorEquation]:
        resource = decode_equation_uri(fmt.name())
        if resource is None:
            return None
        return equation_vector(resource.latex, self._foreground)

    def has_explicit_size(self, fmt: QTextImageFormat) -> bool:
        return fmt.width() > 0 and fmt.height() > 0

    def em_points(self, fmt: QTextImageFormat) -> float:
        """The equation's current font size in points -- what ``A+``/``A-``
        step up and down, and what the Settings default sets."""
        if self.has_explicit_size(fmt):
            vector = self.vector_for(fmt)
            if vector is not None:
                return (fmt.height() / vector.height) * REFERENCE_EM / POINTS_TO_PIXELS
        return self._default_em_points

    def format_for_em(self, fmt: QTextImageFormat, em_points: float) -> QTextImageFormat:
        """Copy of ``fmt`` sized for ``em_points``. A size equal to the
        Settings default is stored as "no explicit size", so those
        equations keep following the setting."""
        out = QTextImageFormat(fmt)
        em = min(max(float(em_points), _MIN_EM_POINTS), _MAX_EM_POINTS)
        vector = self.vector_for(fmt)
        if vector is None or abs(em - self._default_em_points) < 0.05:
            out.setWidth(0)
            out.setHeight(0)
            out.clearProperty(QTextFormat.ImageWidth)
            out.clearProperty(QTextFormat.ImageHeight)
            return out
        scale = em * POINTS_TO_PIXELS / REFERENCE_EM
        out.setWidth(vector.width * scale)
        out.setHeight(vector.height * scale)
        return out

    # -- QTextObjectInterface -------------------------------------------------

    def intrinsicSize(self, doc: QTextDocument, pos: int, fmt: QTextFormat) -> QSizeF:
        image_fmt = QTextImageFormat(fmt.toCharFormat())
        name = image_fmt.name()
        if is_equation_name(name):
            return self._equation_size(image_fmt)
        return self._picture_size(doc, image_fmt)

    def drawObject(
        self, painter: QPainter, rect: QRectF, doc: QTextDocument, pos: int, fmt: QTextFormat
    ) -> None:
        image_fmt = QTextImageFormat(fmt.toCharFormat())
        name = image_fmt.name()
        if is_equation_name(name):
            self._draw_equation(painter, rect, image_fmt)
        else:
            self._draw_picture(painter, rect, doc, image_fmt)

    # -- equations ------------------------------------------------------------

    def _equation_size(self, fmt: QTextImageFormat) -> QSizeF:
        vector = self.vector_for(fmt)
        if vector is None:
            return self._placeholder_size()
        if self.has_explicit_size(fmt):
            return QSizeF(fmt.width(), fmt.height())
        scale = self._default_em_points * POINTS_TO_PIXELS / REFERENCE_EM
        return QSizeF(vector.width * scale, vector.height * scale)

    def _placeholder_size(self) -> QSizeF:
        height = max(18.0, self._default_em_points * POINTS_TO_PIXELS * 1.4)
        return QSizeF(max(90.0, height * 3.6), height)

    def _draw_equation(self, painter: QPainter, rect: QRectF, fmt: QTextImageFormat) -> None:
        vector = self.vector_for(fmt)
        painter.save()
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        if vector is None:
            self._draw_error_placeholder(painter, rect)
        else:
            vector.renderer.render(painter, rect)
        painter.restore()

    def _draw_error_placeholder(self, painter: QPainter, rect: QRectF) -> None:
        red = QColor("#e05252")
        painter.setPen(QPen(red))
        painter.setBrush(QColor(224, 82, 82, 40))
        box = rect.adjusted(1, 1, -1, -1)
        painter.drawRoundedRect(box, 4, 4)
        font = QFont(painter.font())
        font.setPixelSize(max(9, int(rect.height() * 0.45)))
        painter.setFont(font)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "⚠ equation error")

    # -- pictures -------------------------------------------------------------

    @staticmethod
    def _cache_key(name: str) -> str:
        """A short, collision-resistant stand-in for a (possibly megabytes-long)
        data: URI, so the cache holds a 32-character key instead of the URI.

        Every character of the name is hashed, so two different pictures can
        never share a key (an earlier version sampled a few slices and could
        confuse two same-length pictures that matched at the sampled spots).
        """
        if len(name) <= 512:
            return name
        digest = hashlib.blake2b(name.encode("utf-8", "surrogatepass"), digest_size=16)
        return f"{len(name)}:{digest.hexdigest()}"

    def _load_picture(self, doc: QTextDocument, name: str) -> Optional[QImage]:
        key = self._cache_key(name)
        if key in self._decoded:
            self._decoded.move_to_end(key)
            return self._decoded[key]

        image = self._decode_picture(doc, name)
        if image is not None and image.width() > self._MAX_DECODED_WIDTH:
            image = self._limit_width(image)
        self._decoded[key] = image
        self._decoded_bytes += self._image_bytes(image)
        self._evict(self._decoded, self._MAX_DECODED, self._MAX_DECODED_BYTES, "_decoded_bytes")
        return image

    @staticmethod
    def _image_bytes(image: Optional[QImage]) -> int:
        return int(image.sizeInBytes()) if image is not None else 0

    def _evict(self, cache: "OrderedDict", max_entries: int, max_bytes: int, counter: str) -> None:
        """Drop oldest entries until under both limits; the newest always stays."""
        while len(cache) > 1 and (len(cache) > max_entries or getattr(self, counter) > max_bytes):
            _, old = cache.popitem(last=False)
            setattr(self, counter, getattr(self, counter) - self._image_bytes(old))

    @classmethod
    def _limit_width(cls, image: QImage) -> QImage:
        """Shrink a very wide picture, keeping its on-screen (device-independent)
        size: the pixel ratio is raised by the same factor the pixels are cut."""
        original = image.deviceIndependentSize()
        reduced = image.scaledToWidth(
            cls._MAX_DECODED_WIDTH, Qt.TransformationMode.SmoothTransformation
        )
        if original.width() > 0:
            reduced.setDevicePixelRatio(reduced.width() / original.width())
        return reduced

    @staticmethod
    def _decode_picture(doc: QTextDocument, name: str) -> Optional[QImage]:
        image: Optional[QImage] = None
        try:
            if name.startswith("data:"):
                header, _, payload = name.partition(",")
                if ";base64" in header:
                    data = QByteArray.fromBase64(payload.encode("ascii", "ignore"))
                else:
                    data = QByteArray(unquote_to_bytes(payload))
                image = QImage.fromData(data)
            else:
                resource = doc.resource(QTextDocument.ResourceType.ImageResource, QUrl(name))
                if isinstance(resource, QImage):
                    image = resource
                elif isinstance(resource, QPixmap):
                    image = resource.toImage()
                elif isinstance(resource, (bytes, bytearray, QByteArray)):
                    image = QImage.fromData(QByteArray(bytes(resource)))
                if image is None or image.isNull():
                    url = QUrl(name)
                    path = url.toLocalFile() if url.isLocalFile() else name
                    image = QImage(path)
        except Exception:  # noqa: BLE001 - a bad image must never break painting
            logger.exception("Could not decode inline image %.60s", name)
            return None
        return None if image is None or image.isNull() else image

    def _picture_size(self, doc: QTextDocument, fmt: QTextImageFormat) -> QSizeF:
        width, height = fmt.width(), fmt.height()
        image = self._load_picture(doc, fmt.name())
        if image is None:
            return QSizeF(width if width > 0 else 48.0, height if height > 0 else 48.0)

        natural = image.deviceIndependentSize()
        if width > 0 and height > 0:
            return QSizeF(width, height)
        if width > 0:
            return QSizeF(width, width * natural.height() / max(natural.width(), 1.0))
        if height > 0:
            return QSizeF(height * natural.width() / max(natural.height(), 1.0), height)
        return QSizeF(natural)

    def _draw_picture(
        self, painter: QPainter, rect: QRectF, doc: QTextDocument, fmt: QTextImageFormat
    ) -> None:
        image = self._load_picture(doc, fmt.name())
        if image is None:
            painter.save()
            pen = QPen(QColor(128, 128, 128))
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
            painter.restore()
            return

        dpr = max(1.0, painter.device().devicePixelRatioF())
        target = QSize(max(1, round(rect.width() * dpr)), max(1, round(rect.height() * dpr)))

        painter.save()
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        if image.width() > target.width() or image.height() > target.height():
            # Shown smaller than its pixels: Qt's smooth *drawing* only
            # interpolates between neighbouring pixels, which aliases badly
            # on a big reduction. A properly averaged copy at the exact
            # device size looks right and is then painted 1:1.
            scaled = self._scaled_copy(fmt.name(), image, target, dpr)
            painter.drawImage(rect.topLeft(), scaled)
        else:
            painter.drawImage(rect, image)
        painter.restore()

    def _scaled_copy(self, name: str, image: QImage, target: QSize, dpr: float) -> QImage:
        key = (self._cache_key(name), target.width(), target.height())
        cached = self._scaled.get(key)
        if cached is not None:
            self._scaled.move_to_end(key)
            return cached
        scaled = image.scaled(
            target,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        self._scaled[key] = scaled
        self._scaled_bytes += self._image_bytes(scaled)
        self._evict(self._scaled, self._MAX_SCALED, self._MAX_SCALED_BYTES, "_scaled_bytes")
        return scaled
