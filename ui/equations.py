"""Equation rendering and equation-source helpers.

The editor stores equations as inline images because QTextEdit has no native
math object.  Each image resource name contains a URL-safe, base64 encoded
copy of the original source.  That makes the source survive HTML
serialization and lets the editor reconstruct the image after reopening a
note and, importantly, edit an existing equation later.

Rendering uses Matplotlib's mathtext engine.  It understands a substantial
LaTeX-like math syntax (including ``\\frac``, roots, sums, Greek letters,
and super/subscripts) without requiring a system LaTeX installation.
"""
from __future__ import annotations

import base64
import logging
import re

from PySide6.QtGui import QColor, QImage

logger = logging.getLogger(__name__)

CHECKBOX_UNCHECKED = "\u2610"  # ☐
CHECKBOX_CHECKED = "\u2611"  # ☑

_EQUATION_URI_RE = re.compile(r"^equation://v1/([A-Za-z0-9_-]+)$")


def normalize_equation_source(source: str) -> str:
    """Normalize common input forms into something mathtext can render.

    Full LaTeX-like input is left alone.  A few friendly forms are accepted
    too, so users don't have to know LaTeX for simple equations:

      a/b          -> \\frac{a}{b}
      (a+b)/(c+d)  -> \\frac{a+b}{c+d}

    The fraction conversion is deliberately conservative: only one complete
    top-level numerator/denominator pair is rewritten, so ordinary text such
    as ``http://...`` is never treated as a fraction.

    Spaces are converted to ``\\ `` (escaped space) because Matplotlib's
    mathtext renderer operates in math mode and silently discards bare spaces
    — just like LaTeX.  Spaces that are already preceded by a backslash are
    left alone so the user can type ``\\quad`` or ``\\ `` directly.
    """
    text = (source or "").strip()
    if not text:
        return ""

    # Strip display-math delimiters when users paste them.  Matplotlib's
    # mathtext parser wants one pair of $ delimiters around the expression.
    if text.startswith("$$") and text.endswith("$$") and len(text) >= 4:
        text = text[2:-2].strip()
    elif text.startswith(r"\[") and text.endswith(r"\]") and len(text) >= 4:
        text = text[2:-2].strip()
    elif text.startswith("$") and text.endswith("$") and len(text) >= 2:
        text = text[1:-1].strip()

    fraction = _top_level_fraction(text)
    if fraction is not None:
        numerator, denominator = fraction
        text = rf"\frac{{{numerator}}}{{{denominator}}}"

    # Convert bare spaces to math-mode escaped spaces so they render visibly.
    # A space is "bare" when it is NOT immediately preceded by a backslash.
    import re as _re
    text = _re.sub(r"(?<!\\) ", r"\\ ", text)

    return text



def _top_level_fraction(text: str) -> tuple[str, str] | None:
    """Return numerator/denominator for a single top-level slash."""
    depth = 0
    slash_index = -1
    for index, char in enumerate(text):
        if char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
            if depth < 0:
                return None
        elif char == "/" and depth == 0:
            if slash_index != -1:  # More than one top-level slash.
                return None
            slash_index = index

    if depth != 0 or slash_index <= 0 or slash_index >= len(text) - 1:
        return None

    numerator = text[:slash_index].strip()
    denominator = text[slash_index + 1 :].strip()
    if not numerator or not denominator:
        return None

    # Only convert a slash that looks like a mathematical expression.
    # This avoids changing URLs and path-like input.
    if any(c in text for c in ":\\") and not any(c in text for c in "^_{}()[]"):
        return None
    return _strip_wrapping_parens(numerator), _strip_wrapping_parens(denominator)


def _strip_wrapping_parens(text: str) -> str:
    """Strip a single pair of parentheses that wraps the whole string.

    ``(a+b)`` -> ``a+b``, but ``(a+b)(c+d)`` is left alone since the
    parentheses there don't wrap the *entire* expression.
    """
    if len(text) < 2 or text[0] != "(" or text[-1] != ")":
        return text
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and index != len(text) - 1:
                return text  # the opening paren closes before the end
    return text[1:-1].strip()


def equation_resource_name(source: str) -> str:
    """Create a stable document resource name containing the source."""
    encoded = base64.urlsafe_b64encode(source.encode("utf-8")).decode("ascii").rstrip("=")
    return f"equation://v1/{encoded}"


def equation_source_from_resource(resource_name: str) -> str | None:
    """Decode an equation source from a resource name, if it is ours."""
    match = _EQUATION_URI_RE.match(resource_name or "")
    if not match:
        return None
    encoded = match.group(1)
    encoded += "=" * (-len(encoded) % 4)
    try:
        return base64.urlsafe_b64decode(encoded).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def font_family_to_fontset(family: str) -> str:
    """Map an editor font family name to the closest Matplotlib mathtext fontset."""
    lower = (family or "").lower()
    if any(k in lower for k in ("georgia", "times", "serif", "palatino", "garamond")):
        return "dejavuserif"
    if any(k in lower for k in ("consolas", "mono", "courier", "inconsolata", "fira")):
        return "stix"
    return "dejavusans"  # default: DejaVu Sans (matches most sans-serif fonts)


def _parse_mathtext(source: str, font_size: float, dpi: int, fontset: str = "dejavusans"):
    """Return Matplotlib's raster result or None on a parser failure."""
    import numpy as np
    from matplotlib import rcParams
    from matplotlib.font_manager import FontProperties
    from matplotlib.mathtext import MathTextParser

    # Set fontset in rcParams before constructing the parser so the chosen
    # glyph family is used for this render.  We restore the original after.
    prev_fontset = rcParams.get("mathtext.fontset", "dejavusans")
    rcParams["mathtext.fontset"] = fontset
    try:
        parser = MathTextParser("agg")
        return parser.parse(
            f"${source}$",
            dpi=dpi,
            prop=FontProperties(size=max(1.0, float(font_size))),
        )
    finally:
        rcParams["mathtext.fontset"] = prev_fontset


def render_equation_image(
    latex_source: str,
    font_size: float = 16,
    dpi: int = 288,
    foreground: str | QColor = "#ffffff",
    fontset: str = "dejavusans",
) -> QImage | None:
    """Render a LaTeX-like expression into a transparent QImage.

    Matplotlib returns an 8-bit coverage mask.  The requested foreground colour
    is explicitly written into RGB and the coverage remains the alpha channel,
    so the equation is readable on both dark and light backgrounds.  Setting
    devicePixelRatio ensures sharp, non-pixelated rendering on standard and
    High-DPI displays.
    """
    source = normalize_equation_source(latex_source)
    if not source:
        return None

    try:
        raster = _parse_mathtext(source, font_size, dpi, fontset)
        coverage = __import__("numpy").asarray(raster.image)
    except Exception:
        logger.exception("Failed to render equation: %r", latex_source)
        return None

    if coverage.ndim != 2 or coverage.size == 0:
        logger.warning("Unexpected equation raster for %r: %r", latex_source, coverage.shape)
        return None

    color = QColor(foreground)
    if not color.isValid():
        color = QColor("#ffffff")

    import numpy as np

    height, width = coverage.shape
    rgba = np.empty((height, width, 4), dtype=np.uint8)
    rgba[..., 0] = color.red()
    rgba[..., 1] = color.green()
    rgba[..., 2] = color.blue()
    rgba[..., 3] = coverage.astype(np.uint8, copy=False)

    image = QImage(
        rgba.tobytes(),
        width,
        height,
        width * 4,
        QImage.Format.Format_RGBA8888,
    ).copy()
    image.setDevicePixelRatio(dpi / 96.0)
    return image
