"""Builds ``classify.BlockInfo`` from Qt text blocks (the app's builder; ``classify/markup.py``
is the other one, and a parity test keeps them in agreement)."""
from __future__ import annotations

from typing import List, Tuple

from PySide6.QtGui import QFont, QTextBlock, QTextDocument

from classify.text import CHECKBOX_CHARS, OBJECT_CHAR, clean_text
from classify.types import BlockInfo

# NoteEditor.set_heading uses these absolute point sizes for levels 1..3.
_HEADING_SIZES = ((20.0, 1), (16.0, 2), (14.0, 3))


def _heading_level(size: float, base: float) -> int:
    if size <= base + 0.5:
        return 0
    for threshold, level in _HEADING_SIZES:
        if size >= threshold - 0.5:
            return level
    return 0


def _scan_fragments(block: QTextBlock) -> Tuple[int, int, float]:
    """(visible chars, bold visible chars, largest point size among visible text)."""
    visible = bold = 0
    size = 0.0
    it = block.begin()
    while not it.atEnd():
        frag = it.fragment()
        if frag.isValid():
            fmt = frag.charFormat()
            is_bold = fmt.fontWeight() >= int(QFont.Weight.DemiBold)
            frag_size = fmt.fontPointSize()
            for ch in frag.text():
                if ch == OBJECT_CHAR or ch in CHECKBOX_CHARS or ch.isspace():
                    continue
                visible += 1
                if is_bold:
                    bold += 1
                if frag_size > size:
                    size = frag_size
        it += 1
    return visible, bold, size


def block_info(block: QTextBlock, base_size: float) -> BlockInfo:
    """Position fields are filled in by :func:`blocks_from_document`."""
    raw = block.text()
    text = clean_text(raw)
    visible, bold, size = _scan_fragments(block)
    checkbox = raw.lstrip().startswith(tuple(CHECKBOX_CHARS))
    fraction = bold / visible if visible else 0.0
    heading = _heading_level(size, base_size) if fraction >= 0.95 else 0
    return BlockInfo(
        text=text,
        heading=heading,
        bold_fraction=fraction,
        bold_any=bold > 0,
        list_item=checkbox or block.textList() is not None,
        checkbox=checkbox,
    )


def blocks_from_document(document: QTextDocument) -> List[Tuple[QTextBlock, BlockInfo]]:
    """Every block with classifiable text, with ``pos`` / ``n_in_note`` filled in.
    Blocks with no text left after cleaning (blank lines, a lone equation) are skipped."""
    base = float(document.defaultFont().pointSize() or 11)
    found: List[Tuple[QTextBlock, BlockInfo]] = []
    block = document.begin()
    while block.isValid():
        info = block_info(block, base)
        if info.text:
            found.append((block, info))
        block = block.next()
    n = len(found)
    from dataclasses import replace
    return [(b, replace(info, pos=i, n_in_note=n)) for i, (b, info) in enumerate(found)]
