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
import re
from collections import OrderedDict
from typing import Optional
from urllib.parse import unquote_to_bytes

from PySide6.QtCore import QByteArray, QObject, QPointF, QRectF, QSize, QSizeF, Qt, QUrl, Signal
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextImageFormat,
    QPyTextObject,
)

from equations.model import decode_equation_uri
from storage.refs import ASSET_PREFIX, COMPONENT_PREFIX, extract_asset_hashes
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


def is_component_name(name: str) -> bool:
    """A diagram made by a web editor (``component://v<n>/<manifest hash>``)."""
    return bool(name) and name.startswith("component://")


#: The editor draws diagrams with pure black; recolour that one colour to the note's colour so a
#: diagram stays readable on a dark theme. Hetero-atom colours (red O, blue N, ...) are kept.
_SVG_BLACK_RE = re.compile(rb"rgb\(\s*0(?:\.0*)?%\s*,\s*0(?:\.0*)?%\s*,\s*0(?:\.0*)?%\s*\)|#000000\b|\"black\"")


def tint_svg(data: bytes, color: QColor) -> bytes:
    """``data`` (an SVG) with every pure black replaced by ``color``."""
    css = f"rgb({color.red()},{color.green()},{color.blue()})".encode("ascii")
    return _SVG_BLACK_RE.sub(lambda m: b'"' + css + b'"' if m.group(0) == b'"black"' else css, data)

from webhost.chemistry import DEFAULT_MAX_WIDTH as COMPONENT_DEFAULT_MAX_WIDTH  # noqa: E402
from webhost.chemistry import DEFAULT_SCALE as COMPONENT_DEFAULT_SCALE  # noqa: E402


#: Breathing room kept around every equation inside the slot the text reserves for it, as a
#: fraction of the equation's own font size (em).  The slot is what Qt highlights when an
#: equation is selected and what the live-editing outline is drawn around, so without this both
#: hugged the formula.  Resting and live equations use the same margin: entering one never moves it.
EQUATION_MARGIN_X_EM = 0.30
EQUATION_MARGIN_Y_EM = 0.18


def equation_margin(em_px: float) -> tuple:
    """``(horizontal, vertical)`` margin in px around an equation whose font size is ``em_px``."""
    return EQUATION_MARGIN_X_EM * em_px, EQUATION_MARGIN_Y_EM * em_px


class InlineImageHandler(QPyTextObject):
    """Replacement for Qt's built-in inline image handler (see module doc).

    Based on ``QPyTextObject`` -- PySide's ready-made QObject +
    QTextObjectInterface -- because a plain Python subclass of
    ``QTextObjectInterface`` is silently refused by ``registerHandler``.

    **One equation can be live** (``set_active``): instead of the plain SVG it is drawn by
    an :class:`equations.wysiwyg.canvas.EquationCanvas` -- the same SVG plus caret, selection
    and empty-slot boxes -- in the very slot the text reserved for it, and its size is the
    canvas's size, so the text around it reflows as it is edited.  Nothing else changes: every
    other equation is still just a cached SVG, and nothing is created for them.
    """

    #: The live equation needs repainting (blink, selection): its rectangle in document coordinates.
    activeRepaint = Signal(QRectF)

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
        # the live equation (see set_active)
        self._active_doc: Optional[QTextDocument] = None
        self._active_cursor: Optional[QTextCursor] = None   # sits before the object; Qt keeps it correct
        self._active_canvas = None
        self._active_rect = QRectF()                        # where the object was last painted
        self._accent = QColor("#4c9ffe")                    # the outline drawn around the live equation
        self._component_provider = None                     # preview_svg(uri) -> bytes | None
        self._svgs: "OrderedDict[tuple, Optional[tuple]]" = OrderedDict()   # (uri, colour) -> (renderer, size)

    # -- the live equation ------------------------------------------------------

    def set_active(self, doc: QTextDocument, position: int, canvas) -> None:
        """Make the equation at ``position`` (the index of its object character) live.

        ``canvas`` is an ``EquationCanvas`` already holding that equation's LaTeX.  It is
        sized like the resting equation (the equation's own size, or the Settings default), told
        to draw at the rectangle the text gives the object, and the text is re-laid out whenever
        it changes.  A previous live equation is released first.
        """
        self.clear_active()
        cursor = QTextCursor(doc)
        cursor.setPosition(position)
        # Replacing the object (writing the edit back) inserts at exactly this spot: stay put.
        cursor.setKeepPositionOnInsert(True)
        fmt = self.equation_format_at(doc, position)
        if fmt is None:
            raise ValueError(f"no equation at position {position}")
        self._active_doc, self._active_cursor, self._active_canvas = doc, cursor, canvas
        self._active_rect = QRectF()
        canvas.set_font_point_size(self.em_points(fmt))
        self._style_active(canvas)
        canvas.set_origin_provider(self._active_origin)
        canvas.contentChanged.connect(self._on_active_content)
        canvas.repaintRequested.connect(self._on_active_repaint)
        self._relayout_active()

    def set_accent(self, color) -> None:
        """The colour of the outline that marks the equation being edited."""
        accent = QColor(color)
        if accent.isValid() and accent != self._accent:
            self._accent = accent
            self.activeRepaint.emit(self.active_dirty_rect())

    def _style_active(self, canvas) -> None:
        """The live equation looks like the resting one: the note's equation colour."""
        canvas.set_text_color(self._foreground)
        canvas.set_caret_color(self._foreground)
        placeholder = QColor(self._foreground)
        placeholder.setAlpha(110)
        canvas.set_placeholder_color(placeholder)

    def sync_active_size(self) -> None:
        """The live equation was resized (A+ / A-, Settings): follow its format's size."""
        if self._active_canvas is None or self._active_cursor is None:
            return
        fmt = self.equation_format_at(self._active_doc, self._active_cursor.position())
        if fmt is not None:
            self._active_canvas.set_font_point_size(self.em_points(fmt))

    def clear_active(self) -> None:
        """Back to a plain SVG (the canvas itself is left for its owner to dispose of)."""
        canvas, doc, cursor = self._active_canvas, self._active_doc, self._active_cursor
        if canvas is None:
            return
        old_rect, position = self.active_dirty_rect(), cursor.position()
        for signal, slot in ((canvas.contentChanged, self._on_active_content),
                             (canvas.repaintRequested, self._on_active_repaint)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._active_doc = self._active_cursor = self._active_canvas = None
        self._active_rect = QRectF()
        if doc is not None:
            doc.markContentsDirty(position, 1)           # measure the plain SVG again
        self.activeRepaint.emit(old_rect)

    def active_canvas(self):
        return self._active_canvas

    def active_position(self) -> Optional[int]:
        """Where the live equation's object character is now (it follows edits elsewhere)."""
        return None if self._active_cursor is None else self._active_cursor.position()

    def active_rect(self) -> QRectF:
        """The live equation's rectangle as last painted, in document coordinates (empty until
        painted).  The editor maps mouse positions with it, so what is drawn and what is
        clicked can never disagree."""
        return QRectF(self._active_rect)

    def active_dirty_rect(self) -> QRectF:
        """Everything the live equation paints: its slot plus the caret, selection and empty-slot
        boxes, which can poke out of the slot (the caret spans the whole line height)."""
        rect = QRectF(self._active_rect)
        canvas = self._active_canvas
        if canvas is None or rect.isEmpty():
            return rect
        extra = [canvas.caret_rect_px()] + canvas.selection_rects_px() + canvas.placeholder_rects_px()
        for r in extra:
            if r is not None:
                rect = rect.united(r.adjusted(-2, 0, 2, 0))
        return rect

    def _active_origin(self) -> QPointF:
        """Where the live equation's own drawing starts: inside the slot, past the margin."""
        canvas = self._active_canvas
        mx, my = equation_margin(canvas.em_px()) if canvas is not None else (0.0, 0.0)
        return self._active_rect.topLeft() + QPointF(mx, my)

    def _is_active(self, doc: Optional[QTextDocument], pos: int) -> bool:
        cursor = self._active_cursor
        return (cursor is not None and self._active_canvas is not None
                and (doc is None or doc is self._active_doc) and cursor.position() == pos)

    def _relayout_active(self) -> None:
        if self._active_doc is not None and self._active_cursor is not None:
            self._active_doc.markContentsDirty(self._active_cursor.position(), 1)

    def _on_active_content(self) -> None:
        self._relayout_active()

    def _on_active_repaint(self) -> None:
        if not self._active_rect.isEmpty():
            self.activeRepaint.emit(self.active_dirty_rect())

    @staticmethod
    def equation_format_at(doc: QTextDocument, position: int) -> Optional[QTextImageFormat]:
        """The equation whose object character sits at ``position``, or None.

        Any position is safe to ask about: one past the end of the note (or before its start) is
        simply "no equation" -- Qt would print "setPosition: out of range" for it.
        """
        if position < 0 or position + 1 >= doc.characterCount():   # the last "character" is the end marker
            return None
        if doc.characterAt(position) != "￼":      # only an object character can be an equation
            return None
        # Read the format of exactly this character from its text fragment.  Do NOT ask a
        # one-character ``QTextCursor`` selection for ``charFormat()``: when the selection ends
        # at the start of a paragraph Qt describes the character *after* it, so the paragraph
        # break in front of an equation that starts its line used to be reported as that equation
        # (arrow keys then walked into it one position early and again and again).
        block = doc.findBlock(position)
        fragments = block.begin()
        while not fragments.atEnd():
            fragment = fragments.fragment()
            if fragment.isValid() and fragment.position() <= position < fragment.position() + fragment.length():
                fmt = fragment.charFormat()
                if fmt.isImageFormat() and is_equation_name(fmt.toImageFormat().name()):
                    return fmt.toImageFormat()
                return None
            fragments += 1
        return None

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
        if changed and self._active_canvas is not None:
            self._style_active(self._active_canvas)
            fmt = self.equation_format_at(self._active_doc, self._active_cursor.position())
            if fmt is not None:
                self._active_canvas.set_font_point_size(self.em_points(fmt))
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
            if self._is_active(doc, pos):
                width, height = self._active_canvas.content_size()
                mx, my = equation_margin(self._active_canvas.em_px())
                return QSizeF(width + 2 * mx, height + 2 * my)
            return self._equation_size(image_fmt)
        if is_component_name(name):
            return self._component_size(image_fmt)
        return self._picture_size(doc, image_fmt)

    def drawObject(
        self, painter: QPainter, rect: QRectF, doc: QTextDocument, pos: int, fmt: QTextFormat
    ) -> None:
        image_fmt = QTextImageFormat(fmt.toCharFormat())
        name = image_fmt.name()
        if is_equation_name(name):
            if self._is_active(doc, pos):
                self._draw_active(painter, rect)
            else:
                self._draw_equation(painter, rect, image_fmt)
        elif is_component_name(name):
            self._draw_component(painter, rect, image_fmt)
        else:
            self._draw_picture(painter, rect, doc, image_fmt)

    # -- equations ------------------------------------------------------------

    def _equation_size(self, fmt: QTextImageFormat) -> QSizeF:
        """The slot the text reserves: the picture plus its margin on every side."""
        mx, my = equation_margin(self.em_points(fmt) * POINTS_TO_PIXELS)
        inner = self._equation_picture_size(fmt)
        return QSizeF(inner.width() + 2 * mx, inner.height() + 2 * my)

    def _equation_picture_size(self, fmt: QTextImageFormat) -> QSizeF:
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
        mx, my = equation_margin(self.em_points(fmt) * POINTS_TO_PIXELS)
        rect = rect.adjusted(mx, my, -mx, -my)          # the slot is bigger than the picture
        painter.save()
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        if vector is None:
            self._draw_error_placeholder(painter, rect)
        else:
            vector.renderer.render(painter, rect)
        painter.restore()

    def _draw_active(self, painter: QPainter, rect: QRectF) -> None:
        canvas = self._active_canvas
        self._active_rect = QRectF(rect)      # the canvas draws (and the editor maps clicks) from this
        painter.save()
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        canvas.paint(painter, rect, empty_box=True)
        outline = QColor(self._accent)                # "this one is being edited": a thin accent outline
        outline.setAlpha(150)
        pen = QPen(outline)
        pen.setWidthF(1.2)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), 4.0, 4.0)
        if canvas.model.stale:                # invalid LaTeX while typing: the last good picture stays
            pen = QPen(QColor(220, 70, 70))
            pen.setWidthF(2.0)
            painter.setPen(pen)
            y = rect.bottom() - 1
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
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

    # -- diagrams (component://) ---------------------------------------------

    def set_component_provider(self, provider) -> None:
        """``provider.preview_svg(uri) -> bytes | None``: the diagram's picture from the preview
        cache. It must not block (a missing picture is drawn again in the background and the
        editor is told to repaint with :meth:`clear_component_cache`)."""
        self._component_provider = provider
        self.clear_component_cache()

    def clear_component_cache(self) -> None:
        self._svgs.clear()

    def _component_svg(self, uri: str) -> Optional[tuple]:
        """``(renderer, natural size)`` for a diagram, or None while there is no picture. A miss is not
        cached, so the picture appears as soon as it exists."""
        key = (uri, self._foreground.name())
        if key in self._svgs:
            self._svgs.move_to_end(key)
            return self._svgs[key]
        provider = self._component_provider
        if provider is None:
            return None
        try:
            data = provider.preview_svg(uri)
        except Exception:  # noqa: BLE001 - a broken provider must not break painting
            logger.exception("Could not get the picture of %.80s", uri)
            return None
        if not data:
            return None
        renderer = QSvgRenderer(QByteArray(tint_svg(data, self._foreground)))
        size = renderer.defaultSize()
        entry = (renderer, QSizeF(size)) if renderer.isValid() and size.width() > 0 and size.height() > 0 else None
        if entry is None:
            logger.warning("The picture of %.80s is not a usable SVG", uri)
            return None
        self._svgs[key] = entry
        while len(self._svgs) > 48:
            self._svgs.popitem(last=False)
        return entry

    def _component_size(self, fmt: QTextImageFormat) -> QSizeF:
        width, height = fmt.width(), fmt.height()
        if width > 0 and height > 0:
            return QSizeF(width, height)
        entry = self._component_svg(fmt.name())
        if entry is None:
            return QSizeF(160.0, 96.0)                       # the placeholder box
        natural = entry[1]
        scale = min(COMPONENT_DEFAULT_SCALE, COMPONENT_DEFAULT_MAX_WIDTH / natural.width())
        if width > 0:
            return QSizeF(width, width * natural.height() / natural.width())
        if height > 0:
            return QSizeF(height * natural.width() / natural.height(), height)
        return QSizeF(natural.width() * scale, natural.height() * scale)

    def _draw_component(self, painter: QPainter, rect: QRectF, fmt: QTextImageFormat) -> None:
        entry = self._component_svg(fmt.name())
        painter.save()
        try:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            if entry is None:
                pen = QPen(QColor(128, 128, 128))
                pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                box = rect.adjusted(0.5, 0.5, -0.5, -0.5)
                painter.drawRoundedRect(box, 4, 4)
                font = QFont(painter.font())
                font.setPixelSize(max(9, int(min(rect.height() * 0.2, 14))))
                painter.setFont(font)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "diagram")
            else:
                entry[0].render(painter, rect)
        finally:
            painter.restore()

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

        if name.startswith(ASSET_PREFIX):
            image = self._decode_asset(name)
            if image is None:
                return None          # not cached: the file may come back (restore, off-site fetch)
        else:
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

    def set_asset_reader(self, reader) -> None:
        """``reader(hash) -> bytes`` for ``asset://sha256/<hash>`` pictures (the
        asset store's verified read). Without one, such pictures show the
        placeholder box."""
        self._asset_reader = reader
        self._decoded.clear()
        self._decoded_bytes = 0
        self._scaled.clear()
        self._scaled_bytes = 0

    def _decode_asset(self, name: str) -> Optional[QImage]:
        reader = getattr(self, "_asset_reader", None)
        hashes = extract_asset_hashes(name)
        if reader is None or not hashes:
            return None
        try:
            image = QImage.fromData(QByteArray(reader(next(iter(hashes)))))
        except Exception:  # noqa: BLE001 - missing or damaged file: placeholder, never a crash
            logger.warning("Could not load asset picture %.80s", name, exc_info=True)
            return None
        return None if image.isNull() else image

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
