"""PDF export for Quick Notes.

    from pdfexport import export_notes_to_pdf, PdfExportOptions

Layout is done by Typst; equations are RaTeX's own vector PDFs placed as
images (see ``exporter.py`` for the pipeline). Nothing here knows about the
UI -- ``app/application.py`` wires it to the note list.
"""
from .compiler import PdfExportError, TypstUnavailableError, is_available
from .exporter import (
    PdfExportResult,
    export_notes_to_pdf,
    export_notes_to_pdf_bytes,
    safe_filename,
)
from .options import PAPER_LABELS, PAPER_SIZES_MM, PdfExportOptions

__all__ = [
    "PAPER_LABELS",
    "PAPER_SIZES_MM",
    "PdfExportError",
    "PdfExportOptions",
    "PdfExportResult",
    "TypstUnavailableError",
    "export_notes_to_pdf",
    "export_notes_to_pdf_bytes",
    "is_available",
    "safe_filename",
]
