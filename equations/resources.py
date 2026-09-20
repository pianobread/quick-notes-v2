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
from typing import Optional

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

from . import renderer
from .cache import EquationCache, make_cache_key
from .model import decode_equation_uri
from .renderer import EquationRenderError

logger = logging.getLogger(__name__)

_image_cache: "EquationCache[QImage]" = EquationCache(max_entries=512)

_FILL_RE = re.compile(r'fill="(?!none")[^"]*"', re.IGNORECASE)
_STROKE_RE = re.compile(r'stroke="(?!none")[^"]*"', re.IGNORECASE)
_SVG_OPEN_TAG_RE = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)


def _recolor_svg(svg: str, color: QColor) -> str:
    """Force every filled/stroked shape in the SVG to ``color``.

    RaTeX renders monochrome math glyphs, so it is safe to override colour
    uniformly. This rewrites explicit fill/stroke attributes *and* injects
    a `!important` style rule, covering renderers that use either
    mechanism -- more robust than guessing exactly which attribute RaTeX's
    SVG backend used, without needing to change the (proven) native bridge.
    """
    hex_color = color.name(QColor.NameFormat.HexRgb)
    svg = _FILL_RE.sub(f'fill="{hex_color}"', svg)
    svg = _STROKE_RE.sub(f'stroke="{hex_color}"', svg)

    style_rule = (
        "<style>svg,path,use,rect,circle,ellipse,polygon,polyline,line,text"
        f"{{fill:{hex_color} !important;stroke:{hex_color} !important;}}</style>"
    )
    match = _SVG_OPEN_TAG_RE.search(svg)
    if match:
        insert_at = match.end()
        svg = svg[:insert_at] + style_rule + svg[insert_at:]
    return svg


def render_equation_image(
    latex: str,
    *,
    foreground: str = "#ffffff",
    font_size: float = 16.0,
    dpi: int = 288,
    padding: float = 4.0,
) -> Optional[QImage]:
    """Render ``latex`` into a transparent QImage sized from its own
    intrinsic SVG dimensions, ready to embed in a QTextDocument as an
    ImageResource.

    Returns None only if ``latex`` is empty. Raises EquationRenderError if
    RaTeX can't render it (bad syntax, engine unavailable, ...) -- callers
    should catch that and fall back to ``render_error_placeholder``.

    ``font_size`` is the desired on-screen equation size (matches the
    ``equation_font_size`` setting); ``dpi`` controls how much sharper the
    backing raster is than that logical size (``dpi / 96`` becomes the
    image's device pixel ratio), exactly like a High-DPI screenshot.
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

    result = renderer.render_svg(latex, font_size=max(1.0, float(font_size)), padding=padding)
    colored_svg = _recolor_svg(result.svg, color)

    svg_renderer = QSvgRenderer(QByteArray(colored_svg.encode("utf-8")))
    if not svg_renderer.isValid():
        raise EquationRenderError("RaTeX produced an SVG that Qt could not parse.")

    logical_size = svg_renderer.defaultSize()
    if logical_size.width() <= 0 or logical_size.height() <= 0:
        # Fall back to the dimensions RaTeX reported directly if Qt
        # couldn't infer a size from the SVG itself.
        logical_size = QSize(max(1, round(result.width)), max(1, round(result.height)))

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


def clear_cache() -> None:
    """Drop every cached rendering (e.g. useful for tests)."""
    _image_cache.clear()
