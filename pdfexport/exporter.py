"""Notes -> PDF: build a Typst project, compile it, return/write the PDF.

Pipeline (the same one the original prototype proved, now automated)::

    note HTML --QTextDocument--> Typst markup  (qt_to_typst)
    equation LaTeX --RaTeX--> vector PDF --> placed as an image  (assets)
    Typst compiles markup + assets --> PDF  (compiler)
"""
from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

from models.note import Note
from storage.asset_inline import inline_asset_uris

from .assets import AssetStore
from .compiler import PdfExportError, compile_to_pdf
from .options import PdfExportOptions
from .qt_to_typst import (
    MONO_FALLBACK,
    SANS_FALLBACK,
    NoteConverter,
)
from .typst_text import font_list, pt, string_literal

logger = logging.getLogger(__name__)


@dataclass
class PdfExportResult:
    pdf_bytes: bytes
    # Human-readable problems that did not stop the export (e.g. equations
    # that fell back to showing their LaTeX source).
    warnings: List[str] = field(default_factory=list)


def safe_filename(name: str, fallback: str = "note") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .") or fallback
    return cleaned[:60]


def _preamble(options: PdfExportOptions, title: str) -> str:
    margin = f"{options.margin_mm:g}mm"
    size = pt(options.font_size)
    footer = "none"
    if options.page_numbers:
        footer = (
            "context align(center, text(size: 8.5pt, fill: luma(120))["
            "#counter(page).display() / #counter(page).final().first()])"
        )
    fonts = font_list([options.base_font, *SANS_FALLBACK])
    return f"""#set document(title: {string_literal(title)})
#set page(paper: "{options.paper}", margin: {margin}, footer: {footer})
#set text(font: {fonts}, size: {size}, lang: {string_literal(options.language)}, fill: black, fallback: true)
#set par(leading: 0.6em, spacing: 0.5em, justify: false)
#set block(spacing: 0.5em)
#set table(inset: 5pt)
#show link: set text(fill: rgb("#1a5fb4"))
#show link: underline
#show heading: set text(size: {size}, weight: "regular")
#show heading: it => it.body
"""


def build_typst_source(
    notes: Sequence[Note],
    options: PdfExportOptions,
    assets: AssetStore,
    warnings: List[str],
    *,
    title: Optional[str] = None,
    asset_reader=None,
) -> str:
    """The complete ``main.typ`` for one PDF holding ``notes`` in order.

    ``asset_reader(hash) -> bytes`` resolves ``asset://`` pictures (the asset
    store's verified read); without it such a picture is left unresolved."""
    options = options.clamped()
    combined = len(notes) > 1
    doc_title = title or (notes[0].display_name if len(notes) == 1 else "Quick Notes")
    converter = NoteConverter(options, assets)

    out = [_preamble(options, doc_title)]
    for index, note in enumerate(notes):
        if index:
            out.append("#pagebreak()\n")
        if combined:
            # An (invisible) top-level heading gives each note a PDF bookmark.
            out.append(
                "#place(hide(heading(level: 1)"
                f"[{'#' + string_literal(note.display_name) + ';'}]))\n"
            )
        converted = converter.convert(
            inline_asset_uris(note.content_html, asset_reader), heading_offset=1 if combined else 0
        )
        out.append(converted.markup)
        for warning in converted.warnings:
            if warning not in warnings:
                warnings.append(warning)
    return "".join(out)


def export_notes_to_pdf_bytes(
    notes: Sequence[Note],
    options: Optional[PdfExportOptions] = None,
    *,
    title: Optional[str] = None,
    asset_reader=None,
) -> PdfExportResult:
    """Render ``notes`` into a single PDF (each note starts on a new page)."""
    if not notes:
        raise PdfExportError("There are no notes to export.")
    options = (options or PdfExportOptions()).clamped()

    assets = AssetStore()
    warnings: List[str] = []
    source = build_typst_source(notes, options, assets, warnings, title=title, asset_reader=asset_reader)

    with tempfile.TemporaryDirectory(prefix="quicknotes-pdf-") as tmp:
        project = Path(tmp)
        (project / "main.typ").write_text(source, encoding="utf-8")
        for rel_path, data in assets.files.items():
            target = project / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        pdf = compile_to_pdf(project)

    if assets.failed_equations:
        warnings.insert(
            0,
            f"{len(assets.failed_equations)} equation(s) could not be rendered and "
            "appear as LaTeX source instead.",
        )
    return PdfExportResult(pdf_bytes=pdf, warnings=warnings)


def export_notes_to_pdf(
    notes: Sequence[Note],
    path: Path,
    options: Optional[PdfExportOptions] = None,
    *,
    title: Optional[str] = None,
    asset_reader=None,
) -> PdfExportResult:
    """Like :func:`export_notes_to_pdf_bytes` but writes the file (atomically,
    so a failed export never leaves a half-written PDF behind)."""
    result = export_notes_to_pdf_bytes(notes, options, title=title, asset_reader=asset_reader)
    path = Path(path)
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        tmp_path.write_bytes(result.pdf_bytes)
        tmp_path.replace(path)
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        raise PdfExportError(f"Could not write {path.name}: {exc}") from exc
    return result
