"""Math equation rendering and checkbox glyph constants for the editor.

Equations are rendered with matplotlib's mathtext engine, which
understands a useful subset of LaTeX math syntax (fractions,
super/subscripts, greek letters, etc.) without requiring a full LaTeX
installation. This keeps equation support genuinely lightweight while
still relying on a mature, well-tested renderer rather than a bespoke
one (spec section 6).
"""
from __future__ import annotations

import logging

from PySide6.QtGui import QImage

logger = logging.getLogger(__name__)

CHECKBOX_UNCHECKED = "\u2610"  # ☐
CHECKBOX_CHECKED = "\u2611"  # ☑


def render_equation_image(latex_source: str, font_size: int = 16, dpi: int = 220):
    """Render latex_source into a QImage, or return None if it could
    not be parsed.

    Never raises: a malformed equation should simply fail to insert,
    not crash the app (spec section 15).
    """
    text = latex_source.strip()
    if not text:
        return None
    if not (text.startswith("$") and text.endswith("$")):
        text = f"${text}$"

    try:
        # Imported lazily so the (fairly large) matplotlib import cost
        # is only paid the first time a user actually inserts an
        # equation, keeping normal note-taking startup fast.
        from matplotlib.mathtext import MathTextParser

        parser = MathTextParser("bitmap")
        rgba, _depth = parser.to_rgba(text, fontsize=font_size, dpi=dpi, color="black")
    except Exception:
        logger.exception("Failed to render equation: %r", latex_source)
        return None

    height, width, _channels = rgba.shape
    bytes_per_line = width * 4
    image = QImage(
        rgba.tobytes(), width, height, bytes_per_line, QImage.Format.Format_RGBA8888
    ).copy()
    return image
