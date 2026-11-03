"""Turn stored equation LaTeX into something Qt can display
(implementation plan sections 7, 8, 12).

This is the one module that knows about both the ``equations`` renderer
*and* about Qt. It rasterizes RaTeX's SVG output into a ``QImage`` sized
from the SVG's own intrinsic dimensions -- so an equation is never forced
into an arbitrary fixed-size rectangle and resizing stays proportional --
tints it to the requested foreground colour, and caches the result so
redisplaying an unchanged equation is free.

A render failure never raises out into the editor as a crash: pass
through ``render_error_placeholder`` instead so a bad LaTeX edit shows a
small, clearly-marked placeholder and the original source stays
recoverable/editable.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from . import renderer
from .cache import EquationCache, make_cache_key
from .model import decode_equation_uri
from .renderer import EquationRenderError

logger = logging.getLogger(__name__)

# Dialog previews. Each QImage is rendered at the screen's pixel density, so
# its size grows with display scale (about 65 KB at 100%, 265 KB at 200%);
# bound it by bytes, not just by count. The dialog also empties it on close.
_IMAGE_CACHE_MAX_BYTES = 32 * 1024 * 1024
_image_cache: "EquationCache[QImage]" = EquationCache(
    max_entries=512, max_bytes=_IMAGE_CACHE_MAX_BYTES, cost=lambda image: image.sizeInBytes()
)

_FILL_RE = re.compile(r'fill="(?!none")[^"]*"', re.IGNORECASE)
_STROKE_RE = re.compile(r'stroke="(?!none")[^"]*"', re.IGNORECASE)


def _recolor_svg(svg: str, color: QColor) -> str:
    """Re-tint every filled/stroked shape in the SVG to ``color``.

    RaTeX draws glyphs as filled paths (``fill=... stroke="none"``) and
    draws fraction bars / radical overlines as rects or stroked lines. Only
    paint attributes that are *already* set (and not ``none``) are
    rewritten, so a glyph is never given an outline of its own -- forcing a
    stroke onto every path (as an earlier version did through an injected
    ``stroke: ... !important`` rule) fattens all the glyphs and makes
    equations look bold and blobby.
    """
    hex_color = color.name(QColor.NameFormat.HexRgb)
    svg = _FILL_RE.sub(f'fill="{hex_color}"', svg)
    svg = _STROKE_RE.sub(f'stroke="{hex_color}"', svg)
    return svg


# Equations are laid out once at this em size and then scaled to whatever
# size the text asks for, so one cached SVG serves every size. It is large
# so that the padding below (and rounding in the SVG) stay negligible.
REFERENCE_EM = 100.0
_REFERENCE_PADDING = 2.0
REFERENCE_PADDING = _REFERENCE_PADDING  # public alias (PDF export sizes equations the same way)

# Equation sizes are expressed in points, exactly like text sizes.
POINTS_TO_PIXELS = 96.0 / 72.0


@dataclass(frozen=True)
class VectorEquation:
    """A parsed, tinted equation ready to be painted at any size.

    ``width``/``height`` are the equation's size, in logical pixels, when
    its font size is ``REFERENCE_EM`` pixels. Scale them by
    ``em_px / REFERENCE_EM`` for any other size.
    """

    renderer: QSvgRenderer
    width: float
    height: float
    #: Estimated memory held by the parsed SVG, used to bound the cache.
    cost: int = 0


# A parsed QSvgRenderer holds a DOM several times larger than the SVG text; this
# multiplier is an estimate (the measured cache held ~80 MB at 512 entries).
_VECTOR_COST_FACTOR = 8
_VECTOR_CACHE_MAX_BYTES = 64 * 1024 * 1024
_vector_cache: "EquationCache[Optional[VectorEquation]]" = EquationCache(
    max_entries=512,
    max_bytes=_VECTOR_CACHE_MAX_BYTES,
    cost=lambda vector: vector.cost if vector is not None else 0,
)


class _FailedKeys:
    """Keys of equations the engine could not render (see ``equation_vector``).

    Bounded (oldest forgotten first) so a long session of broken input cannot
    grow it without limit. Forgetting a key only means one more render attempt.
    """

    def __init__(self, max_entries: int = 4096):
        self._cache: "EquationCache[bool]" = EquationCache(max_entries=max_entries)

    def add(self, key: str) -> None:
        self._cache.set(key, True)

    def __contains__(self, key: str) -> bool:
        return self._cache.get(key) is not None

    def __len__(self) -> int:
        return len(self._cache)

    def clear(self) -> None:
        self._cache.clear()


_failed_keys = _FailedKeys()


def equation_vector(latex: str, color: QColor) -> Optional[VectorEquation]:
    """Return ``latex`` as a resolution-independent drawing, or None if it
    can't be rendered (empty, bad syntax, engine unavailable).

    Unlike a bitmap this stays perfectly sharp at any text size or screen
    scale, which is what lets an equation behave like text. Failures are
    cached too, so a broken equation does not re-enter the engine (and
    re-log a warning) on every repaint.
    """
    latex = (latex or "").strip()
    if not latex:
        return None
    if not color.isValid():
        color = QColor("#ffffff")

    key = make_cache_key("equation-vector", latex, color.name())
    if key in _failed_keys:
        return None
    cached = _vector_cache.get(key)
    if cached is not None:
        return cached

    try:
        result = renderer.render_svg(
            latex, font_size=REFERENCE_EM, padding=_REFERENCE_PADDING
        )
    except EquationRenderError:
        _failed_keys.add(key)
        logger.warning("Could not render equation %r; showing placeholder", latex)
        return None

    svg_renderer = QSvgRenderer(QByteArray(_recolor_svg(result.svg, color).encode("utf-8")))
    width, height = result.width, result.height
    if not svg_renderer.isValid() or width <= 0 or height <= 0:
        _failed_keys.add(key)
        logger.warning("RaTeX produced an unusable SVG for %r", latex)
        return None

    vector = VectorEquation(
        svg_renderer, float(width), float(height), cost=len(result.svg) * _VECTOR_COST_FACTOR
    )
    _vector_cache.set(key, vector)
    return vector


# -- export ---------------------------------------------------------------------------------

#: Breathing room around an exported equation, in em, so nothing touches the edge of the file.
EXPORT_PADDING_EM = 0.1

_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)
_SIZE_ATTR_RE = {name: re.compile(rf'(\s{name}=")[^"]*(")', re.IGNORECASE) for name in ("width", "height")}


@dataclass(frozen=True)
class EquationSvg:
    """A standalone SVG of one equation and its size in logical pixels."""

    svg: str
    width: float
    height: float


def equation_svg(latex: str, *, foreground: str = "#000000", font_size: float = 16.0) -> EquationSvg:
    """``latex`` as a standalone SVG file for export, drawn for a font size of ``font_size`` points.

    The shapes are laid out once at ``REFERENCE_EM`` (so the engine's rounding is negligible) and the
    file's ``width``/``height`` are then set in plain pixels at the requested size; the ``viewBox``
    keeps it a true vector, so it scales to anything. Raises EquationRenderError like any render.
    """
    latex = (latex or "").strip()
    if not latex:
        raise EquationRenderError("Empty equation.")
    color = QColor(foreground)
    if not color.isValid():
        color = QColor("#000000")

    result = renderer.render_svg(latex, font_size=REFERENCE_EM, padding=EXPORT_PADDING_EM * REFERENCE_EM)
    if result.width <= 0 or result.height <= 0:
        raise EquationRenderError("RaTeX produced an SVG with no size.")
    scale = max(1.0, float(font_size)) * POINTS_TO_PIXELS / REFERENCE_EM
    width, height = result.width * scale, result.height * scale

    def with_size(match: "re.Match[str]") -> str:
        tag = match.group(0)
        for name, value in (("width", width), ("height", height)):
            tag = _SIZE_ATTR_RE[name].sub(lambda m, v=value: f"{m.group(1)}{v:.3f}{m.group(2)}", tag, count=1)
        return tag

    svg = _SVG_TAG_RE.sub(with_size, _recolor_svg(result.svg, color), count=1)
    return EquationSvg(svg=svg, width=width, height=height)


def render_equation_image(
    latex: str,
    *,
    foreground: str = "#ffffff",
    font_size: float = 16.0,
    dpi: int = 288,
    padding: float = 4.0,
    quiet: bool = False,
) -> Optional[QImage]:
    """Render ``latex`` into a transparent QImage sized from its own
    intrinsic SVG dimensions, ready to embed in a QTextDocument as an
    ImageResource.

    Returns None only if ``latex`` is empty. Raises EquationRenderError if
    RaTeX can't render it (bad syntax, engine unavailable, ...) -- callers
    should catch that and fall back to ``render_error_placeholder``.

    ``font_size`` is the equation size in points (matches the
    ``equation_font_size`` setting and the unit text sizes use); ``dpi``
    controls how much sharper the backing raster is than that logical size
    (``dpi / 96`` becomes the image's device pixel ratio), exactly like a
    High-DPI screenshot.

    ``quiet`` demotes a render failure's log line to DEBUG (live previews).

    The note editor itself no longer uses this -- it paints equations as
    vectors (``equation_vector``) -- but the equation dialogs' previews do.
    """
    latex = (latex or "").strip()
    if not latex:
        return None

    color = QColor(foreground)
    if not color.isValid():
        color = QColor("#ffffff")

    device_pixel_ratio = max(1.0, dpi / 96.0)
    cache_key = make_cache_key("equation-image", latex, color.name(), font_size, dpi, padding)
    cached = _image_cache.get(cache_key)
    if cached is not None:
        return cached

    em_px = max(1.0, float(font_size)) * POINTS_TO_PIXELS
    result = renderer.render_svg(latex, font_size=em_px, padding=padding, quiet=quiet)
    colored_svg = _recolor_svg(result.svg, color)

    svg_renderer = QSvgRenderer(QByteArray(colored_svg.encode("utf-8")))
    if not svg_renderer.isValid():
        raise EquationRenderError("RaTeX produced an SVG that Qt could not parse.")

    # Size from the SVG's viewBox (1 unit == 1 logical pixel). Qt's own
    # defaultSize() would read RaTeX's "pt" width/height as 1.25 px each.
    logical_size = QSize(max(1, round(result.width)), max(1, round(result.height)))
    if result.width <= 0 or result.height <= 0:
        logical_size = svg_renderer.defaultSize()

    pixel_w = max(1, round(logical_size.width() * device_pixel_ratio))
    pixel_h = max(1, round(logical_size.height() * device_pixel_ratio))

    image = QImage(pixel_w, pixel_h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    svg_renderer.render(painter, QRectF(0, 0, pixel_w, pixel_h))
    painter.end()
    image.setDevicePixelRatio(device_pixel_ratio)

    _image_cache.set(cache_key, image)
    return image


def render_error_placeholder(
    *, foreground: str = "#ffffff", font_size: float = 16.0, dpi: int = 288
) -> QImage:
    """A small, clearly-marked placeholder for an equation that failed to
    render, so a malformed LaTeX edit never crashes the note editor
    (implementation plan section 12)."""
    device_pixel_ratio = max(1.0, dpi / 96.0)
    logical_h = max(18, int(font_size * 1.6))
    logical_w = max(90, int(logical_h * 3.6))
    pixel_w = int(logical_w * device_pixel_ratio)
    pixel_h = int(logical_h * device_pixel_ratio)

    image = QImage(pixel_w, pixel_h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.scale(device_pixel_ratio, device_pixel_ratio)
    pen_color = QColor("#e05252")
    painter.setPen(pen_color)
    painter.setBrush(QColor(224, 82, 82, 40))
    rect = QRectF(1, 1, logical_w - 2, logical_h - 2)
    painter.drawRoundedRect(rect, 4, 4)
    font = painter.font()
    font.setPointSizeF(max(8.0, font_size * 0.5))
    painter.setFont(font)
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "\u26a0 equation error")
    painter.end()

    image.setDevicePixelRatio(device_pixel_ratio)
    return image


def render_resource_image(
    resource_name: str,
    *,
    foreground: str = "#ffffff",
    font_size: float = 16.0,
    dpi: int = 288,
) -> Optional[QImage]:
    """Decode an ``equation://`` resource name and render it, falling back
    to a placeholder (never raising) if the LaTeX fails to render.

    Returns None only if ``resource_name`` isn't a recognizable equation
    resource at all.
    """
    resource = decode_equation_uri(resource_name)
    if resource is None:
        return None

    try:
        return render_equation_image(
            resource.latex, foreground=foreground, font_size=font_size, dpi=dpi
        )
    except EquationRenderError:
        logger.warning("Could not render equation %r; showing placeholder", resource.latex)
        return render_error_placeholder(foreground=foreground, font_size=font_size, dpi=dpi)


def clear_preview_cache() -> None:
    """Drop the dialog-preview images (the equation dialog calls this on close)."""
    _image_cache.clear()


def clear_cache() -> None:
    """Drop every cached rendering (e.g. useful for tests)."""
    _image_cache.clear()
    _vector_cache.clear()
    _failed_keys.clear()
