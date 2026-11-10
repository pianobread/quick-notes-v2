"""Walk a note's rich text and write it out as Typst markup.

Why walk the ``QTextDocument`` instead of parsing the saved HTML? The HTML is
Qt's own dialect, and Qt already knows how to read it: after ``setHtml`` every
paragraph, list, run of formatting, table and inline image is a structured
object with resolved properties (weights, sizes, alignment, list numbering...).
Reading those is far less fragile than re-parsing the HTML, and it is exactly
the model the editor itself displays.

Equations (``equation://`` images) are drawn from RaTeX's *vector PDF* output
and placed as images, so they stay perfectly sharp at any zoom; pictures keep
their stored resolution.
"""
from __future__ import annotations

import base64
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QUrl
from PySide6.QtGui import (
    QColor,
    QImage,
    QTextBlock,
    QTextCharFormat,
    QTextDocument,
    QTextFrame,
    QTextImageFormat,
    QTextLength,
    QTextListFormat,
    QTextTable,
)

from equations.model import decode_equation_uri
from equations.resources import REFERENCE_EM

from .assets import AssetStore
from .options import PdfExportOptions
from .typst_text import em, font_list, pt, rgb, string_literal

logger = logging.getLogger(__name__)

# Qt logical pixels (96 dpi) -> typographic points.
PX_TO_PT = 72.0 / 96.0
# One Qt "indent" step, in logical pixels (QTextDocument's default indentWidth).
_INDENT_PX = 40.0
_OBJECT_REPLACEMENT = "￼"
_LINE_SEPARATOR = " "

_CHECKBOXES = {"☐": "unchecked", "☑": "checked", "☒": "checked"}

# The sizes the editor's Heading 1/2/3 buttons apply (ui/editor.py::set_heading).
_HEADING_SIZES = {20.0: 1, 16.0: 2, 14.0: 3}

_BODY_SIZE_RE = re.compile(r"<body[^>]*font-size:\s*([0-9.]+)pt", re.IGNORECASE)

_MONO_NAMES = {
    "consolas", "courier new", "courier", "cascadia code", "cascadia mono",
    "lucida console", "monospace", "dejavu sans mono", "menlo", "monaco",
    "source code pro", "fira code", "jetbrains mono",
}
_SERIF_NAMES = {
    "georgia", "times new roman", "times", "cambria", "garamond", "palatino linotype",
    "book antiqua", "serif", "libertinus serif", "constantia", "baskerville",
}

SANS_FALLBACK = ("Segoe UI", "Arial", "Tahoma", "Helvetica", "DejaVu Sans", "Liberation Sans")
SERIF_FALLBACK = ("Georgia", "Times New Roman", "Libertinus Serif", "DejaVu Serif")
MONO_FALLBACK = ("Consolas", "Cascadia Mono", "Courier New", "DejaVu Sans Mono")

# Typst image formats we can hand over untouched; anything else is re-encoded.
_NATIVE_IMAGE_EXTENSIONS = ("png", "jpg", "gif", "webp", "svg")

_LINK_COLOR = "#1a5fb4"
_CODE_BACKGROUND = (128, 128, 128, 60)  # the editor's inline-code tint


@dataclass
class ConvertedNote:
    markup: str
    # How many equations/pictures could not be shown (reported to the user).
    warnings: List[str] = field(default_factory=list)


def _font_category(family: str) -> str:
    name = family.strip().lower()
    if name in _MONO_NAMES or "mono" in name or "code" in name:
        return "mono"
    if name in _SERIF_NAMES:
        return "serif"
    return "sans"


def font_stack(family: str, base_font: str) -> List[str]:
    """``family`` followed by sensible fallbacks, so a font that isn't
    installed degrades to something similar instead of Typst's default."""
    category = _font_category(family)
    fallback = {"mono": MONO_FALLBACK, "serif": SERIF_FALLBACK}.get(category, SANS_FALLBACK)
    stack = [family] if family else []
    if category == "sans" and base_font:
        stack.append(base_font)
    stack.extend(fallback)
    return stack


def is_rtl_text(text: str) -> bool:
    """True if the first strongly-directional character is right-to-left."""
    for ch in text:
        bidi = unicodedata.bidirectional(ch)
        if bidi in ("R", "AL"):
            return True
        if bidi == "L":
            return False
    return False


def _roman(number: int, upper: bool) -> str:
    numerals = [
        (1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
        (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
    ]
    out, n = "", max(1, number)
    for value, symbol in numerals:
        while n >= value:
            out += symbol
            n -= value
    return out.upper() if upper else out


def _alpha(number: int, upper: bool) -> str:
    n, out = max(1, number), ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(ord("a") + rem) + out
    return out.upper() if upper else out


def list_marker(fmt: QTextListFormat, number: int) -> str:
    """The marker text for item ``number`` (1-based) of a list."""
    style = fmt.style()
    S = QTextListFormat.Style
    if style == S.ListDisc:
        return "•"
    if style == S.ListCircle:
        return "◦"
    if style == S.ListSquare:
        return "▪"
    if style == S.ListDecimal:
        body = str(number)
    elif style == S.ListLowerAlpha:
        body = _alpha(number, False)
    elif style == S.ListUpperAlpha:
        body = _alpha(number, True)
    elif style == S.ListLowerRoman:
        body = _roman(number, False)
    elif style == S.ListUpperRoman:
        body = _roman(number, True)
    else:
        return "•"
    # Qt's HTML import leaves the suffix empty although the editor draws "1.".
    suffix = fmt.numberSuffix() or "."
    return f"{fmt.numberPrefix()}{body}{suffix}"


def _flatten_over_white(color: QColor) -> QColor:
    """Composite a translucent colour onto white paper."""
    alpha = color.alphaF()
    if alpha >= 0.999:
        return color
    r = color.redF() * alpha + (1 - alpha)
    g = color.greenF() * alpha + (1 - alpha)
    b = color.blueF() * alpha + (1 - alpha)
    return QColor.fromRgbF(r, g, b)


def _luma(color: QColor) -> float:
    return 0.299 * color.redF() + 0.587 * color.greenF() + 0.114 * color.blueF()


def _sniff_image_extension(data: bytes) -> Optional[str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    head = data[:512].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:2048].lower()):
        return "svg"
    return None


def _decode_data_uri(name: str) -> Optional[bytes]:
    if not name.startswith("data:"):
        return None
    header, _, payload = name.partition(",")
    try:
        if ";base64" in header:
            return base64.b64decode(payload + "=" * (-len(payload) % 4))
        from urllib.parse import unquote_to_bytes

        return unquote_to_bytes(payload)
    except (ValueError, TypeError):
        return None


class NoteConverter:
    """Converts one note's HTML into Typst markup (a sequence of ``#block``s)."""

    def __init__(self, options: PdfExportOptions, assets: AssetStore):
        self._options = options
        self._assets = assets
        self._warnings: List[str] = []
        # Per-note state, set by ``convert``.
        self._doc: Optional[QTextDocument] = None
        self._scale = 1.0
        self._heading_offset = 0

    # -- entry point ----------------------------------------------------------

    def convert(self, content_html: str, *, heading_offset: int = 0) -> ConvertedNote:
        self._warnings = []
        self._heading_offset = heading_offset

        doc = QTextDocument()
        doc.setHtml(content_html or "")
        self._doc = doc

        base = self._note_body_size(doc, content_html or "")
        self._scale = self._options.font_size / base

        parts = list(self._convert_frame(doc.rootFrame()))
        return ConvertedNote(markup="".join(parts), warnings=list(self._warnings))

    # -- note-level measurements -----------------------------------------------

    def _note_body_size(self, doc: QTextDocument, content_html: str) -> float:
        """The editor's body text size when the note was saved. Qt writes it
        into ``<body style="font-size:..pt">``; fall back to the most common
        run size, then to the current setting."""
        match = _BODY_SIZE_RE.search(content_html)
        if match:
            try:
                size = float(match.group(1))
                if size > 0:
                    return size
            except ValueError:
                pass

        weights: Counter = Counter()
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fragment.isValid() and not fmt.isImageFormat() and fmt.fontPointSize() > 0:
                    weights[round(fmt.fontPointSize(), 1)] += len(fragment.text())
                it += 1
            block = block.next()
        if weights:
            return weights.most_common(1)[0][0]
        return self._options.editor_text_size

    # -- frames, blocks, tables ----------------------------------------------------

    def _convert_frame(self, frame: QTextFrame) -> Iterator[str]:
        yield from self._convert_iterator(frame.begin())

    def _convert_iterator(self, it) -> Iterator[str]:
        while not it.atEnd():
            child = it.currentFrame()
            if isinstance(child, QTextTable):
                yield self._table(child)
            elif child is not None:
                yield from self._convert_frame(child)
            else:
                block = it.currentBlock()
                if block.isValid():
                    yield self._block(block)
            it += 1

    def _table(self, table: QTextTable) -> str:
        border = table.format().border()
        stroke = "0.5pt + luma(150)" if border > 0 else "none"
        cells: List[str] = []
        for row in range(table.rows()):
            for col in range(table.columns()):
                cell = table.cellAt(row, col)
                if cell.row() != row or cell.column() != col:
                    continue  # covered by a spanning cell
                body = "".join(self._convert_iterator(cell.begin()))
                args = []
                if cell.columnSpan() > 1:
                    args.append(f"colspan: {cell.columnSpan()}")
                if cell.rowSpan() > 1:
                    args.append(f"rowspan: {cell.rowSpan()}")
                cells.append(f"table.cell({', '.join(args)})[\n{body}]")
        if not cells:
            return ""
        columns = max(1, table.columns())
        body = (
            f"#table(columns: {self._table_columns(table, columns)}, stroke: {stroke}, inset: 5pt,\n"
            + ",\n".join(cells)
            + ")"
        )
        share = self._table_width_percent(table)
        if share < 99.9:                       # a table narrower than the text, as in the note
            return f"#block(width: {share:.2f}%)[{body}]\n\n"
        return body + "\n\n"

    @staticmethod
    def _table_columns(table: QTextTable, columns: int) -> str:
        """The columns' shares as Typst ``fr`` units: the percentages recorded in the note, else equal."""
        constraints = table.format().columnWidthConstraints()
        if (len(constraints) == columns
                and all(c.type() == QTextLength.Type.PercentageLength and c.rawValue() > 0 for c in constraints)):
            return "(" + ", ".join(f"{c.rawValue():.3f}fr" for c in constraints) + ",)"
        return f"(1fr,) * {columns}"

    @staticmethod
    def _table_width_percent(table: QTextTable) -> float:
        width = table.format().width()
        if width.type() == QTextLength.Type.PercentageLength and 0 < width.rawValue() < 100:
            return float(width.rawValue())
        return 100.0

    # -- one paragraph / list item / heading -----------------------------------------

    def _block(self, block: QTextBlock) -> str:
        fmt = block.blockFormat()
        info = _scan_block(block)

        rtl = fmt.layoutDirection().name == "RightToLeft" or is_rtl_text(block.text())
        heading = self._heading_level(fmt, info)
        text_list = block.textList()

        inline = self._inline(block, info)

        sets: List[str] = []
        # A block with no width shrinks to its text, so ``set align`` (centre,
        # right) and justification would have nothing to act within. Full width
        # makes the paragraph fill the text column, as it does in the editor.
        args: List[str] = ["width: 100%"]
        if rtl:
            sets.append("set text(dir: rtl)")

        align, justify = self._alignment(fmt, rtl)
        if align:
            sets.append(f"set align({align})")
        if justify:
            sets.append("set par(justify: true)")

        side = "right" if rtl else "left"
        inset_em = 0.0
        # Qt's paragraph margin and indent steps are in logical pixels.
        inset_pt = (fmt.leftMargin() + fmt.indent() * _INDENT_PX) * PX_TO_PT * self._scale

        if text_list is not None:
            lfmt = text_list.format()
            number = text_list.itemNumber(block) + (lfmt.start() if lfmt.start() > 0 else 1)
            marker = list_marker(lfmt, number)
            marker_width = max(1.5, 0.65 * len(marker) + 0.5)
            inset_em = max(0, lfmt.indent() - 1) * 1.6 + 0.2
            sets.append(f"set par(hanging-indent: {em(marker_width)})")
            marker_markup = (
                f"#box(width: {em(marker_width)})[#{string_literal(marker)};]"
            )
            inline = marker_markup + inline
            args += ["above: 0.3em", "below: 0.3em"]
        elif heading:
            args += ["sticky: true", "above: 0.9em", "below: 0.4em"]
        elif info.is_empty:
            args += ["above: 0pt", "below: 0pt"]

        lengths = []
        if inset_em:
            lengths.append(em(inset_em))
        if inset_pt > 0.5:
            lengths.append(pt(inset_pt))
        if lengths:
            args.append(f"inset: ({side}: {' + '.join(lengths)})")

        if heading:
            level = min(6, heading + self._heading_offset)
            inline = f"#heading(level: {level})[{inline}]"

        if info.is_empty and not text_list:
            args.append(f"height: {em(1.1)}")
            body = ""
        else:
            body = inline

        sets_markup = "".join(f"#{s}\n" for s in sets)
        return f"#block({', '.join(args)})[\n{sets_markup}{body}\n]\n"

    def _heading_level(self, fmt, info: "_BlockInfo") -> int:
        level = fmt.headingLevel()
        if 1 <= level <= 6:
            return level
        if info.text_sizes and len(info.text_sizes) == 1 and info.all_bold:
            return _HEADING_SIZES.get(next(iter(info.text_sizes)), 0)
        return 0

    @staticmethod
    def _alignment(fmt, rtl: bool) -> Tuple[Optional[str], bool]:
        flags = fmt.alignment()
        value = int(getattr(flags, "value", flags))
        absolute = bool(value & 0x10)
        if value & 0x4:
            return "center", False
        if value & 0x8:
            return None, True
        if value & 0x2:
            physical = "right" if (absolute or not rtl) else "left"
        elif value & 0x1 and absolute:
            physical = "left"
        else:
            return None, False
        default = "right" if rtl else "left"
        return (None if physical == default else physical), False

    # -- inline content ----------------------------------------------------------------

    def _inline(self, block: QTextBlock, info: "_BlockInfo") -> str:
        parts: List[str] = []
        first_text = True
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            it += 1
            if not fragment.isValid():
                continue
            fmt = fragment.charFormat()

            if fmt.isImageFormat():
                parts.append(self._image(fmt.toImageFormat()))
                first_text = False
                continue

            text = fragment.text()
            if first_text and text:
                head = text[0]
                if head in _CHECKBOXES:
                    parts.append(self._checkbox(_CHECKBOXES[head] == "checked", fmt))
                    text = text[1:]
                    if text.startswith(" "):
                        text = text[1:]
                    parts.append("#h(0.35em);")
                first_text = False

            if not text:
                continue
            body = self._text_runs(text)
            if body:
                parts.append(self._style(fmt, body))
        return "".join(parts)

    @staticmethod
    def _text_runs(text: str) -> str:
        """Literal text, with tabs and soft line breaks turned into layout."""
        out: List[str] = []
        for piece in re.split(r"([\t ￼])", text):
            if not piece or piece == _OBJECT_REPLACEMENT:
                continue
            if piece == "\t":
                out.append("#h(2em);")
            elif piece == _LINE_SEPARATOR:
                out.append("#linebreak();")
            else:
                out.append(f"#{string_literal(piece)};")
        return "".join(out)

    def _style(self, fmt: QTextCharFormat, body: str) -> str:
        """Wrap ``body`` in the Typst for this run's character formatting."""
        options = self._options
        text_args: List[str] = []

        raw_size = fmt.fontPointSize()
        if raw_size > 0:
            size = raw_size * self._scale
            if abs(size - options.font_size) > 0.05:
                text_args.append(f"size: {pt(size)}")

        weight = fmt.fontWeight()
        if weight and weight != 400:
            text_args.append(f"weight: {int(min(max(weight, 100), 900))}")
        if fmt.fontItalic():
            text_args.append('style: "italic"')

        families = fmt.fontFamilies()
        family = ""
        if families:
            family = families[0] if isinstance(families, list) else str(families)
        is_code = bool(family) and _font_category(family) == "mono"
        if family and family.strip().lower() != options.base_font.strip().lower():
            text_args.append(f"font: {font_list(font_stack(family, options.base_font))}")

        is_anchor = fmt.isAnchor() and bool(fmt.anchorHref())
        foreground = fmt.foreground()
        if foreground.style().name == "SolidPattern" and not is_anchor:
            color = foreground.color()
            # Light text meant for a dark editor would vanish on white paper.
            if color.isValid() and _luma(color) < 0.85 and color.alpha() > 0:
                text_args.append(f"fill: {rgb(color.name())}")

        markup = body
        if text_args:
            markup = f"#text({', '.join(text_args)})[{markup}]"

        background = fmt.background()
        if background.style().name == "SolidPattern":
            fill = _flatten_over_white(background.color())
            markup = f"#highlight(fill: {rgb(fill.name())}, radius: 2pt, extent: 1pt)[{markup}]"
        elif is_code:
            r, g, b, a = _CODE_BACKGROUND
            fill = _flatten_over_white(QColor(r, g, b, a))
            markup = f"#highlight(fill: {rgb(fill.name())}, radius: 2pt, extent: 1pt)[{markup}]"

        if fmt.fontStrikeOut():
            markup = f"#strike[{markup}]"
        if fmt.fontUnderline() and not is_anchor:
            markup = f"#underline[{markup}]"

        alignment = fmt.verticalAlignment().name
        if alignment == "AlignSuperScript":
            markup = f"#super[{markup}]"
        elif alignment == "AlignSubScript":
            markup = f"#sub[{markup}]"

        if is_anchor:
            markup = f"#link({string_literal(fmt.anchorHref())})[{markup}]"
        return markup

    # -- checkboxes -------------------------------------------------------------------

    def _checkbox(self, checked: bool, fmt: QTextCharFormat) -> str:
        """A drawn box (not a font glyph, so it never depends on which fonts
        the PDF viewer or Typst can find)."""
        tick = ""
        if checked:
            tick = (
                "#place(line(start: (18%, 52%), end: (42%, 78%), stroke: 1.1pt))"
                "#place(line(start: (42%, 78%), end: (84%, 22%), stroke: 1.1pt))"
            )
        return (
            "#box(width: 0.85em, height: 0.85em, baseline: 0.1em, stroke: 0.7pt, "
            f"radius: 1.5pt)[{tick}];"
        )

    # -- images ---------------------------------------------------------------------------

    def _image(self, fmt: QTextImageFormat) -> str:
        name = fmt.name()
        resource = decode_equation_uri(name)
        if resource is not None:
            return self._equation(resource.latex, fmt)
        return self._picture(name, fmt)

    def _fit(self, width: float, height: float) -> Tuple[float, float]:
        """Shrink (never enlarge) an inline object to fit on the page."""
        if width <= 0 or height <= 0:
            return width, height
        factor = min(
            1.0,
            self._options.text_width_pt / width,
            (self._options.text_height_pt * 0.9) / height,
        )
        return width * factor, height * factor

    def _equation(self, latex: str, fmt: QTextImageFormat) -> str:
        asset = self._assets.equation(latex)
        if asset is None:
            self._warnings.append(f"Equation could not be rendered: {latex}")
            return self._equation_fallback(latex)

        if fmt.width() > 0 and fmt.height() > 0:
            width = fmt.width() * PX_TO_PT * self._scale
            height = fmt.height() * PX_TO_PT * self._scale
        else:
            factor = (self._options.equation_font_size / REFERENCE_EM) * self._scale
            width, height = asset.width * factor, asset.height * factor
        width, height = self._fit(width, height)

        # The editor centres equations on the text line (vertical-align:
        # middle); a box's baseline offset of (half its height - 0.3em) puts
        # the equation's centre at the same height as the middle of the text.
        return (
            f"#box(baseline: 50% - 0.3em, image({string_literal(asset.path)}, "
            f"width: {pt(width)}, height: {pt(height)}));"
        )

    def _equation_fallback(self, latex: str) -> str:
        return (
            "#box(fill: rgb(\"#fdecea\"), inset: (x: 3pt, y: 1pt), radius: 2pt)"
            f"[#text(font: {font_list(MONO_FALLBACK)}, fill: rgb(\"#b42318\"))"
            f"[#{string_literal(latex)};]];"
        )

    def _picture(self, name: str, fmt: QTextImageFormat) -> str:
        data = _decode_data_uri(name)
        if data is None and self._doc is not None:
            data = self._load_resource(name)
        if not data:
            self._warnings.append("A picture could not be read and was left out.")
            return self._missing_picture()

        extension = _sniff_image_extension(data)
        image: Optional[QImage] = None
        if extension is None or extension not in _NATIVE_IMAGE_EXTENSIONS:
            image = QImage.fromData(QByteArray(data))
            if image.isNull():
                self._warnings.append("A picture used an unsupported format and was left out.")
                return self._missing_picture()
            data, extension = _encode_png(image), "png"

        if fmt.width() > 0 and fmt.height() > 0:
            width, height = fmt.width() * PX_TO_PT, fmt.height() * PX_TO_PT
        else:
            if extension == "svg":
                width, height = _svg_size_pt(data)
            else:
                if image is None:
                    image = QImage.fromData(QByteArray(data))
                if image.isNull():
                    width, height = 0.0, 0.0
                else:
                    width, height = image.width() * PX_TO_PT, image.height() * PX_TO_PT
        width, height = self._fit(width * self._scale, height * self._scale)

        path = self._assets.picture(data, extension)
        if width > 0 and height > 0:
            return f"#box(image({string_literal(path)}, width: {pt(width)}, height: {pt(height)}));"
        return f"#box(image({string_literal(path)}, width: {pt(self._options.text_width_pt)}));"

    def _load_resource(self, name: str) -> Optional[bytes]:
        """Pictures referenced by file path rather than embedded."""
        url = QUrl(name)
        path = url.toLocalFile() if url.isLocalFile() else name
        try:
            image = QImage(path)
        except Exception:  # noqa: BLE001
            return None
        if image.isNull():
            return None
        return _encode_png(image)

    @staticmethod
    def _missing_picture() -> str:
        return (
            "#box(stroke: 0.5pt + luma(160), inset: (x: 4pt, y: 2pt), radius: 2pt)"
            "[#text(fill: luma(120))[#\"[picture]\";]];"
        )


def _svg_size_pt(data: bytes) -> Tuple[float, float]:
    """The size a picture without a stated size (a chemistry diagram) takes: its natural size at the
    editor's default scale, no wider than the editor's limit. (0, 0) when it cannot be read."""
    from PySide6.QtSvg import QSvgRenderer

    from webhost.chemistry import DEFAULT_MAX_WIDTH, DEFAULT_SCALE

    renderer = QSvgRenderer(QByteArray(data))
    natural = renderer.defaultSize()
    if not renderer.isValid() or natural.width() <= 0 or natural.height() <= 0:
        return 0.0, 0.0
    scale = min(DEFAULT_SCALE, DEFAULT_MAX_WIDTH / natural.width())
    return natural.width() * scale * PX_TO_PT, natural.height() * scale * PX_TO_PT


def _encode_png(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


@dataclass
class _BlockInfo:
    is_empty: bool
    text_sizes: set
    all_bold: bool


def _scan_block(block: QTextBlock) -> _BlockInfo:
    """What a block contains, for deciding if it is blank or a heading."""
    sizes = set()
    has_content = False
    all_bold = True
    saw_text = False
    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        it += 1
        if not fragment.isValid():
            continue
        fmt = fragment.charFormat()
        if fmt.isImageFormat():
            has_content = True
            continue
        text = fragment.text().replace(_OBJECT_REPLACEMENT, "")
        if not text.strip(" \t" + _LINE_SEPARATOR):
            continue  # whitespace alone neither fills a line nor styles a heading
        has_content = True
        saw_text = True
        if fmt.fontWeight() < 600:
            all_bold = False
        sizes.add(round(fmt.fontPointSize(), 1) if fmt.fontPointSize() > 0 else 0.0)
    return _BlockInfo(
        is_empty=not has_content,
        text_sizes=sizes,
        all_bold=all_bold and saw_text,
    )
