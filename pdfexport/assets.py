"""Files that travel alongside the generated Typst source.

The generated document refers to equations and pictures by relative path
(``assets/eq-1.pdf``); this module owns that namespace so an equation that
appears ten times in a note (or in ten notes of a combined export) is
rendered and embedded exactly once.
"""
from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from equations.pdf_export import render_equation_pdf_object
from equations.renderer import EquationRenderError
from equations.resources import REFERENCE_EM
from equations.resources import REFERENCE_PADDING

logger = logging.getLogger(__name__)

ASSET_DIR = "assets"

_MEDIABOX_RE = re.compile(
    rb"/MediaBox\s*\[\s*(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s+(-?[0-9.]+)\s*\]"
)


@dataclass(frozen=True)
class EquationAsset:
    """A rendered equation: where its PDF lives and how big it is when the
    font size is ``REFERENCE_EM`` (scale linearly for any other size)."""

    path: str
    width: float
    height: float


def pdf_page_size(pdf_bytes: bytes) -> Optional[Tuple[float, float]]:
    """Width/height of a PDF's first page from its MediaBox, or None if it
    can't be read cheaply (e.g. the page tree is in a compressed object
    stream). RaTeX writes plain objects, so this normally succeeds."""
    match = _MEDIABOX_RE.search(pdf_bytes[:200_000])
    if not match:
        return None
    try:
        x0, y0, x1, y1 = (float(g) for g in match.groups())
    except ValueError:
        return None
    width, height = abs(x1 - x0), abs(y1 - y0)
    if width <= 0 or height <= 0:
        return None
    return width, height


class AssetStore:
    """Collects the equation PDFs and pictures for one export run."""

    def __init__(self) -> None:
        self.files: Dict[str, bytes] = {}
        self._equations: Dict[str, Optional[EquationAsset]] = {}
        self._pictures: Dict[str, str] = {}
        self.failed_equations: list[str] = []

    # -- equations ---------------------------------------------------------

    def equation(self, latex: str) -> Optional[EquationAsset]:
        """Render ``latex`` once through RaTeX; None if it can't be rendered
        (the caller then falls back to showing the LaTeX source)."""
        latex = (latex or "").strip()
        if not latex:
            return None
        if latex in self._equations:
            return self._equations[latex]

        asset: Optional[EquationAsset] = None
        try:
            obj = render_equation_pdf_object(
                latex, font_size=REFERENCE_EM, padding=REFERENCE_PADDING
            )
            width, height = obj.width, obj.height
            page = pdf_page_size(obj.pdf_bytes)
            if page is not None:
                # The PDF is what gets drawn, so trust its own proportions;
                # keep the SVG-derived size as the scale reference since that
                # is what the editor sizes equations from.
                if width <= 0 or height <= 0:
                    width, height = page
                elif abs((page[0] / page[1]) - (width / height)) > 0.02 * (width / height):
                    width = height * page[0] / page[1]
            if width > 0 and height > 0:
                path = f"{ASSET_DIR}/eq-{len(self._equations) + 1}.pdf"
                self.files[path] = obj.pdf_bytes
                asset = EquationAsset(path=path, width=float(width), height=float(height))
        except EquationRenderError:
            logger.warning("PDF export: equation %r could not be rendered", latex)
        except Exception:  # noqa: BLE001 - one bad equation must not abort the export
            logger.exception("PDF export: unexpected failure rendering %r", latex)

        if asset is None:
            self.failed_equations.append(latex)
        self._equations[latex] = asset
        return asset

    # -- pictures ----------------------------------------------------------

    def picture(self, data: bytes, extension: str) -> str:
        """Store picture bytes (deduplicated by content) and return its path."""
        digest = hashlib.sha1(data).hexdigest()
        key = f"{digest}.{extension}"
        path = self._pictures.get(key)
        if path is None:
            path = f"{ASSET_DIR}/img-{len(self._pictures) + 1}.{extension}"
            self._pictures[key] = path
            self.files[path] = data
        return path
