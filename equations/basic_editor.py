"""Basic equation editor logic (implementation plan section 5).

Pure conversion/validation, no Qt in sight. ``ui.equation_dialog`` is the
actual dialog widget; this module is what it calls. Its pipeline mirrors
the plan exactly::

    basic syntax -> LaTeX conversion -> RaTeX -> SVG

so improvements to the renderer automatically benefit both the basic and
the advanced equation editors.
"""
from __future__ import annotations

from . import renderer
from .latex import basic_syntax_to_latex
from .renderer import EquationRenderError

__all__ = ["convert", "validate", "EquationRenderError"]


def convert(basic_text: str) -> str:
    """Convert basic-editor syntax into LaTeX. Does not render anything."""
    return basic_syntax_to_latex(basic_text)


def validate(latex: str) -> bool:
    """Return True if ``latex`` currently renders without error."""
    if not latex or not latex.strip():
        return False
    try:
        renderer.render_svg(latex)
        return True
    except EquationRenderError:
        return False
