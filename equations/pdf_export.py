"""Infrastructure for the *future* PDF export of equations
(implementation plan sections 9, 10).

The full PDF export system is explicitly out of scope for now -- this
module intentionally does NOT implement document pagination or PDF page
composition. It only provides the one building block a future PDF
exporter will need: vector PDF bytes for a single equation plus its
dimensions, produced by the exact same RaTeX engine used for on-screen
rendering (so on-screen and exported equations are guaranteed to match).

When the PDF exporter is eventually built, implementation plan section 10
describes the intended integration:

    1. Retrieve the equation's stored LaTeX (``equations.model``).
    2. Ask the RaTeX bridge for PDF output (this module).
    3. Determine the resulting equation dimensions (this module).
    4. Place the resulting vector content at the appropriate position in
       the final PDF (future work -- not implemented here).
    5. Continue laying out the surrounding note content normally (future
       work -- not implemented here).

Nothing here depends on Qt, so it can be exercised/tested independently
of the note editor.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import renderer


@dataclass(frozen=True)
class EquationPdfObject:
    """Everything a future PDF exporter needs to place one equation."""

    latex: str
    pdf_bytes: bytes
    width: float
    height: float


def render_equation_pdf_object(
    latex: str,
    *,
    font_size: float = 40.0,
    padding: float = 10.0,
    display_mode: bool = True,
) -> EquationPdfObject:
    """Render ``latex`` to a vector PDF object plus its dimensions.

    Requests an SVG render with the same parameters purely to read off the
    equation's dimensions (the SVG and PDF backends share the same layout
    engine and parameters, so the box size is identical) -- this avoids
    needing a PDF parser dependency just to answer "how big is this
    equation".
    """
    pdf_bytes = renderer.render_pdf(
        latex, display_mode=display_mode, font_size=font_size, padding=padding
    )
    svg_result = renderer.render_svg(
        latex, display_mode=display_mode, font_size=font_size, padding=padding
    )
    return EquationPdfObject(
        latex=latex,
        pdf_bytes=pdf_bytes,
        width=svg_result.width,
        height=svg_result.height,
    )
