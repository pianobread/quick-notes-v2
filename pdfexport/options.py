"""User-facing knobs for PDF export."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Tuple

# name -> (width_mm, height_mm). The keys are Typst paper names, so they are
# passed straight through to ``#set page(paper: ...)``.
PAPER_SIZES_MM: Dict[str, Tuple[float, float]] = {
    "a4": (210.0, 297.0),
    "a5": (148.0, 210.0),
    "us-letter": (215.9, 279.4),
    "us-legal": (215.9, 355.6),
}

PAPER_LABELS: Dict[str, str] = {
    "a4": "A4",
    "a5": "A5",
    "us-letter": "US Letter",
    "us-legal": "US Legal",
}

MM_TO_PT = 72.0 / 25.4

MIN_MARGIN_MM = 5.0
MAX_MARGIN_MM = 50.0
MIN_FONT_SIZE = 7.0
MAX_FONT_SIZE = 24.0


@dataclass(frozen=True)
class PdfExportOptions:
    """Everything that shapes the exported document.

    Sizes are in typographic points. ``font_size`` is what plain (unsized)
    note text becomes in the PDF; every other size in the note -- headings,
    A+/A- resized text, equations, pictures -- is scaled by the same factor
    (``font_size / the note's own body size``) so proportions on the page match
    what the editor shows.
    """

    paper: str = "a4"
    margin_mm: float = 20.0
    font_size: float = 11.0
    base_font: str = "Segoe UI"
    # The editor's *default* equation size (Settings > Equation font size),
    # for equations the user never resized individually.
    equation_font_size: float = 16.0
    # Used only when a note's HTML doesn't say what its body size was.
    editor_text_size: float = 13.0
    page_numbers: bool = True
    language: str = "en"

    def clamped(self) -> "PdfExportOptions":
        paper = self.paper if self.paper in PAPER_SIZES_MM else "a4"
        return PdfExportOptions(
            paper=paper,
            margin_mm=min(max(float(self.margin_mm), MIN_MARGIN_MM), MAX_MARGIN_MM),
            font_size=min(max(float(self.font_size), MIN_FONT_SIZE), MAX_FONT_SIZE),
            base_font=(self.base_font or "Segoe UI").strip() or "Segoe UI",
            equation_font_size=max(1.0, float(self.equation_font_size)),
            editor_text_size=max(1.0, float(self.editor_text_size)),
            page_numbers=bool(self.page_numbers),
            language=(self.language or "en").strip() or "en",
        )

    @classmethod
    def from_settings(cls, settings: Any) -> "PdfExportOptions":
        """Build options from ``app.settings.Settings`` (duck-typed so this
        package never has to import the application layer)."""
        return cls(
            paper=getattr(settings, "pdf_paper", "a4"),
            margin_mm=getattr(settings, "pdf_margin_mm", 20.0),
            font_size=getattr(settings, "pdf_font_size", 11.0),
            base_font=getattr(settings, "editor_font", "Segoe UI"),
            equation_font_size=getattr(settings, "equation_font_size", 16.0),
            editor_text_size=getattr(settings, "text_size", 13.0),
            page_numbers=getattr(settings, "pdf_page_numbers", True),
        ).clamped()

    # -- derived geometry ---------------------------------------------------

    @property
    def text_width_pt(self) -> float:
        width_mm, _ = PAPER_SIZES_MM[self.paper]
        return (width_mm - 2 * self.margin_mm) * MM_TO_PT

    @property
    def text_height_pt(self) -> float:
        _, height_mm = PAPER_SIZES_MM[self.paper]
        return (height_mm - 2 * self.margin_mm) * MM_TO_PT
