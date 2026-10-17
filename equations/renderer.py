"""High level RaTeX rendering API (implementation plan section 3, 19).

This is the only module the rest of Quick Notes should need to turn LaTeX
into pixels or PDF bytes. It hides ctypes, the native bridge, and every
RaTeX/Rust internal completely -- callers only ever see::

    str (LaTeX) -> SvgRenderResult | bytes (PDF)

The rest of Quick Notes should not need to know about Rust, RaTeX
internals, parser internals, layout internals, or C ABI details -- this
module is the abstraction boundary.
"""
from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Callable, Optional, Tuple

logger = logging.getLogger(__name__)

_SVG_TAG_RE = re.compile(r"<svg\b[^>]*>", re.IGNORECASE)
_WIDTH_RE = re.compile(r'width="\s*([0-9]*\.?[0-9]+)(?:px|pt)?\s*"', re.IGNORECASE)
_HEIGHT_RE = re.compile(r'height="\s*([0-9]*\.?[0-9]+)(?:px|pt)?\s*"', re.IGNORECASE)
_VIEWBOX_RE = re.compile(
    r'viewBox="\s*[-0-9.]+\s+[-0-9.]+\s+([0-9]*\.?[0-9]+)\s+([0-9]*\.?[0-9]+)\s*"',
    re.IGNORECASE,
)


class EquationRenderError(RuntimeError):
    """A LaTeX string could not be rendered.

    Raised for both "the bridge itself isn't available" (missing DLL,
    wrong platform) and "this specific LaTeX failed to parse/layout" --
    callers that just want to show a placeholder instead of crashing don't
    need to tell those apart (implementation plan section 12); callers
    that do can inspect ``__cause__``.
    """


@dataclass(frozen=True)
class SvgRenderResult:
    """RaTeX's SVG output plus its intrinsic size, so callers never need
    to force an equation into an arbitrary fixed-size rectangle."""

    svg: str
    width: float
    height: float


_bridge_lock = threading.Lock()
_bridge = None
_bridge_factory: Optional[Callable[[], object]] = None


def set_bridge_factory(factory: Optional[Callable[[], object]]) -> None:
    """Override how the native bridge is constructed.

    Used by tests (and could be used to point at a specific DLL build) --
    normal application code never needs to call this.
    """
    global _bridge_factory, _bridge
    with _bridge_lock:
        _bridge_factory = factory
        _bridge = None  # force re-creation with the new factory


def _get_bridge():
    global _bridge
    with _bridge_lock:
        if _bridge is None:
            if _bridge_factory is not None:
                _bridge = _bridge_factory()
            else:
                from .ratex_bridge import RaTeXBridge

                _bridge = RaTeXBridge()
        return _bridge


def is_available() -> bool:
    """Whether the RaTeX engine is currently usable on this machine."""
    try:
        _get_bridge()
        return True
    except Exception:  # noqa: BLE001 - genuinely means "anything went wrong"
        return False


def layout_available() -> bool:
    """Whether the loaded bridge can produce layout trees (``render_layout``).

    False when the engine is unavailable or the DLL predates the forked build
    (no ``ratex_layout_json`` export); the visual equation editor then falls
    back to a plain LaTeX field.
    """
    try:
        return bool(getattr(_get_bridge(), "supports_layout_json", False))
    except Exception:  # noqa: BLE001 - "anything went wrong" means "not available"
        return False


def _parse_dimensions(svg: str) -> Tuple[float, float]:
    tag_match = _SVG_TAG_RE.search(svg)
    tag = tag_match.group(0) if tag_match else svg

    width_match = _WIDTH_RE.search(tag)
    height_match = _HEIGHT_RE.search(tag)
    if width_match and height_match:
        try:
            return float(width_match.group(1)), float(height_match.group(1))
        except ValueError:
            pass

    viewbox_match = _VIEWBOX_RE.search(tag)
    if viewbox_match:
        try:
            return float(viewbox_match.group(1)), float(viewbox_match.group(2))
        except ValueError:
            pass

    return (0.0, 0.0)


def render_svg(
    latex: str,
    *,
    display_mode: bool = True,
    font_size: float = 40.0,
    padding: float = 10.0,
    quiet: bool = False,
) -> SvgRenderResult:
    """Render ``latex`` to a self-contained, scalable SVG via RaTeX.

    ``quiet`` logs a failure at DEBUG instead of WARNING. Use it for live
    previews, where half-typed LaTeX fails on almost every keystroke and
    would otherwise fill the log file with warnings.
    """
    latex = (latex or "").strip()
    if not latex:
        raise EquationRenderError("Empty equation.")

    try:
        bridge = _get_bridge()
        raw = bridge.render_svg(
            latex, display_mode=display_mode, font_size=font_size, padding=padding
        )
    except Exception as exc:  # noqa: BLE001 - re-raised as our own error type
        logger.log(
            logging.DEBUG if quiet else logging.WARNING,
            "RaTeX SVG render failed for %r: %s", latex, exc,
        )
        raise EquationRenderError(str(exc)) from exc

    svg = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    width, height = _parse_dimensions(svg)
    return SvgRenderResult(svg=svg, width=width, height=height)


def render_layout(
    latex: str,
    *,
    display_mode: bool = True,
    font_size: float = 40.0,
    padding: float = 10.0,
) -> str:
    """The positioned box tree of ``latex`` as a JSON string.

    Same coordinate frame as ``render_svg`` with the same ``font_size`` /
    ``padding`` (``px = em * font_size + padding``), so overlays line up with
    the rendered SVG exactly. Unlike ``render_svg`` an empty string is allowed
    (it yields an empty tree). Raises ``EquationRenderError`` on bad LaTeX or
    when the bridge cannot provide layouts (old DLL).
    """
    latex = latex or ""
    try:
        bridge = _get_bridge()
        raw = bridge.layout_json(
            latex, display_mode=display_mode, font_size=font_size, padding=padding
        )
    except Exception as exc:  # noqa: BLE001 - re-raised as our own error type
        logger.debug("RaTeX layout failed for %r: %s", latex, exc)  # expected while typing
        raise EquationRenderError(str(exc)) from exc
    return raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw


def render_pdf(
    latex: str,
    *,
    display_mode: bool = True,
    font_size: float = 40.0,
    padding: float = 10.0,
) -> bytes:
    """Render ``latex`` to vector PDF bytes via RaTeX (plan section 9).

    Used today only to keep the PDF path exercised/available for the
    future PDF exporter (see ``pdf_export.py``); Quick Notes does not yet
    assemble equations into a full exported document.
    """
    latex = (latex or "").strip()
    if not latex:
        raise EquationRenderError("Empty equation.")

    try:
        bridge = _get_bridge()
        return bridge.render_pdf(
            latex, display_mode=display_mode, font_size=font_size, padding=padding
        )
    except Exception as exc:  # noqa: BLE001 - re-raised as our own error type
        logger.warning("RaTeX PDF render failed for %r: %s", latex, exc)
        raise EquationRenderError(str(exc)) from exc
