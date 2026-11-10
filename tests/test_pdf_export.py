"""PDF export: rich text -> Typst markup -> PDF (pdfexport/)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import base64
from datetime import datetime

import pytest
from PySide6.QtWidgets import QApplication

from equations import renderer
from equations.model import encode_equation_uri
from models.note import Note
from pdfexport import PdfExportOptions, compiler, export_notes_to_pdf_bytes
from pdfexport.assets import AssetStore, pdf_page_size
from pdfexport.exporter import build_typst_source
from pdfexport.qt_to_typst import is_rtl_text, list_marker
from pdfexport.typst_text import font_list, pt, string_literal
from tests.equation_fakes import FakeRaTeXBridge

needs_typst = pytest.mark.skipif(not compiler.is_available(), reason="Typst is not installed")


def make_pdf(width: float, height: float) -> bytes:
    """A tiny but valid one-page PDF (a filled rectangle)."""
    content = f"0 0 {width / 2:.2f} {height / 2:.2f} re f".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] /Contents 4 0 R >>".encode(),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


class PdfFakeBridge(FakeRaTeXBridge):
    """The shared fake, but returning a PDF that Typst can really import."""

    def render_pdf(self, latex, *, display_mode=True, font_size=40.0, padding=10.0):
        if "\\badcommand" in latex:
            raise RuntimeError("parse error")
        svg = self.render_svg(latex, font_size=font_size, padding=padding).decode()
        import re

        w, h = (float(x) for x in re.search(r'width="([\d.]+)" height="([\d.]+)"', svg).groups())
        return make_pdf(w, h)


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(PdfFakeBridge)
    yield
    renderer.set_bridge_factory(None)


def note(html: str, text: str = "Note") -> Note:
    now = datetime.now()
    return Note(1, f"<html><body style=\" font-family:'Segoe UI'; font-size:13pt;\">{html}</body></html>", text, now, now)


def source_for(*notes: Note, options=None):
    assets, warnings = AssetStore(), []
    src = build_typst_source(list(notes), options or PdfExportOptions(), assets, warnings)
    return src, assets, warnings


# -- pure helpers -------------------------------------------------------------------


def test_string_literal_escapes_everything_typst_could_misread():
    assert string_literal('a "q" \\ b') == '"a \\"q\\" \\\\ b"'
    assert string_literal("x\ny") == '"x\\ny"'
    assert string_literal("\x00ok") == '"ok"'


def test_lengths_and_font_lists():
    assert pt(12.0) == "12pt" and pt(12.3456) == "12.346pt"
    assert font_list(["A", "a", "B"]) == '("A", "B",)'


def test_rtl_detection_and_list_markers():
    assert is_rtl_text("مرحبا") and not is_rtl_text("hello مرحبا") and not is_rtl_text("123")
    from PySide6.QtGui import QTextListFormat

    fmt = QTextListFormat()
    fmt.setStyle(QTextListFormat.Style.ListLowerRoman)
    assert list_marker(fmt, 4) == "iv."
    fmt.setStyle(QTextListFormat.Style.ListUpperAlpha)
    assert list_marker(fmt, 28) == "AB."


def test_pdf_page_size_reads_mediabox():
    assert pdf_page_size(make_pdf(120.5, 40)) == (120.5, 40.0)
    assert pdf_page_size(b"%PDF-1.4 nothing") is None


# -- conversion -------------------------------------------------------------------------


def test_special_characters_stay_literal():
    src, _, _ = source_for(note("<p>*bold?* #set $x$ _a_ @ref // comment</p>"))
    assert '#"*bold?* #set $x$ _a_ @ref // comment";' in src


def test_character_formatting_maps_to_typst():
    src, _, _ = source_for(
        note(
            '<p><b>b</b><i>i</i><span style="text-decoration: underline;">u</span>'
            '<s>s</s><sup>2</sup><a href="https://example.com">l</a></p>'
        )
    )
    assert "weight: 700" in src and 'style: "italic"' in src
    assert "#underline[" in src and "#strike[" in src and "#super[" in src
    assert '#link("https://example.com")' in src


def test_equation_becomes_one_shared_vector_asset():
    uri = encode_equation_uri(r"\frac{a}{b}")
    src, assets, warnings = source_for(note(f'<p>x <img src="{uri}"> y <img src="{uri}"></p>'))
    assert src.count('image("assets/eq-1.pdf"') == 2
    assert list(assets.files) == ["assets/eq-1.pdf"]
    assert assets.files["assets/eq-1.pdf"].startswith(b"%PDF")
    assert warnings == []


def test_unrenderable_equation_falls_back_to_source_with_warning():
    uri = encode_equation_uri(r"\badcommand")
    src, assets, warnings = source_for(note(f'<p><img src="{uri}"></p>'))
    assert "badcommand" in src and not assets.files
    assert assets.failed_equations and any("could not be rendered" in w for w in warnings)


def test_explicit_equation_size_is_used():
    uri = encode_equation_uri("x")
    src, _, _ = source_for(note(f'<p><img src="{uri}" width="96" height="48"></p>'), options=PdfExportOptions(font_size=13))
    assert "width: 72pt, height: 36pt" in src  # 96px * .75, scale 13/13


def test_picture_is_embedded_and_unsupported_formats_reencoded():
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage

    image = QImage(20, 10, QImage.Format.Format_RGB32)
    image.fill(0x336699)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "BMP")
    uri = "data:image/bmp;base64," + base64.b64encode(bytes(buf.data())).decode()
    src, assets, _ = source_for(note(f'<p><img src="{uri}" width="40" height="20"></p>'))
    (path,) = assets.files
    assert path.endswith(".png") and assets.files[path].startswith(b"\x89PNG")
    assert f'image("{path}"' in src


def test_headings_lists_checkboxes_and_alignment():
    src, _, _ = source_for(
        note(
            '<p><span style=" font-size:20pt; font-weight:700;">Big</span></p>'
            "<p>☐ todo</p><p>☑ done</p>"
            "<ul><li>one</li></ul><ol><li>first</li></ol>"
            '<p align="center">mid</p>'
        )
    )
    assert "#heading(level: 1)" in src
    assert "todo" in src and "☐" not in src and "☑" not in src
    assert '"•"' in src and '"1."' in src
    assert "set align(center)" in src


def test_rtl_paragraph_gets_rtl_direction():
    src, _, _ = source_for(note("<p>مرحبا بالعالم</p><p>hello</p>"))
    assert src.count("set text(dir: rtl)") == 1


def test_text_is_scaled_to_pdf_font_size():
    src, _, _ = source_for(note('<p>plain <span style=" font-size:26pt;">big</span></p>'), options=PdfExportOptions(font_size=11))
    assert "size: 22pt" in src  # 26 * 11/13


def test_light_text_colour_from_dark_theme_is_dropped():
    src, _, _ = source_for(note('<p><span style="color:#f0f0f0;">pale</span><span style="color:#aa0000;">red</span></p>'))
    assert "#f0f0f0" not in src and 'fill: rgb("#aa0000")' in src


# -- end to end -----------------------------------------------------------------------------


@needs_typst
def test_exports_a_real_pdf_with_text_and_bookmarks():
    pypdf = pytest.importorskip("pypdf")
    import io

    uri = encode_equation_uri(r"\frac{a}{b}")
    n = note(
        '<p><span style=" font-size:20pt; font-weight:700;">Title here</span></p>'
        f'<p>Hello world <img src="{uri}"> tail</p><table border="1"><tr><td>c1</td><td>c2</td></tr></table>'
    )
    result = export_notes_to_pdf_bytes([n])
    assert result.pdf_bytes.startswith(b"%PDF") and result.warnings == []
    reader = pypdf.PdfReader(io.BytesIO(result.pdf_bytes))
    text = reader.pages[0].extract_text()
    assert "Hello world" in text and "tail" in text and "c1" in text
    assert [o.title for o in reader.outline] == ["Title here"]


def _text_positions(pdf_bytes: bytes):
    """``{text: (x, font size)}`` for each text run on page 1, read back from the PDF itself."""
    pypdf = pytest.importorskip("pypdf")
    import io

    found = {}

    def visit(text, cm, tm, font_dict, font_size):
        if text.strip():
            x = tm[4] * cm[0] + cm[4]
            size = font_size * abs(tm[3] * cm[3])
            found.setdefault(text.strip(), (x, size))

    pypdf.PdfReader(io.BytesIO(pdf_bytes)).pages[0].extract_text(visitor_text=visit)
    return found


@needs_typst
def test_alignment_really_moves_text_in_the_pdf():
    """A paragraph is as wide as the text column, so centre / right / justify have room to act.
    (Checking the markup alone missed this: a width-less block shrinks to its text.)"""
    options = PdfExportOptions(paper="A4", margin_mm=20)
    html = (
        "<p>leftpara</p>"
        '<p align="center">centerpara</p>'
        '<p align="right">rightpara</p>'
        '<ul><li style="text-align:center;">centeritem</li></ul>'
        '<table border="1"><tr><td align="right">cellright</td><td>cellleft</td></tr></table>'
    )
    pdf = export_notes_to_pdf_bytes([note(html)], options).pdf_bytes
    pos = _text_positions(pdf)
    page_w = 595.28
    left_edge = 20 / 25.4 * 72
    right_edge = page_w - left_edge
    x = {k: v[0] for k, v in pos.items()}
    assert abs(x["leftpara"] - left_edge) < 2
    assert x["centerpara"] > left_edge + 100                      # moved off the left edge
    assert abs((x["centerpara"] + 30) - page_w / 2) < 40          # roughly centred
    assert x["rightpara"] > page_w / 2 + 100                      # pushed right
    assert x["rightpara"] < right_edge
    assert x["centeritem"] > left_edge + 100
    assert x["cellright"] > x["cellleft"] - 400 and x["cellright"] > left_edge + 20


@needs_typst
def test_justified_paragraph_reaches_both_margins():
    options = PdfExportOptions(paper="A4", margin_mm=20)
    words = " ".join(["justify"] * 60)
    pdf = export_notes_to_pdf_bytes([note(f'<p align="justify">{words}</p>')], options).pdf_bytes
    pypdf = pytest.importorskip("pypdf")
    import io

    ends = []

    def visit(text, cm, tm, font_dict, font_size):
        if text.strip():
            ends.append(round(tm[4] * cm[0] + cm[4]))

    pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text(visitor_text=visit)
    # Justified lines start at the margin on every line (the last line is allowed to be short).
    assert ends and min(ends) == ends[0]
    assert "justify" in "".join(pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text())


@needs_typst
def test_bold_and_sizes_survive_into_the_pdf():
    pypdf = pytest.importorskip("pypdf")
    import io

    html = (
        "<p>body</p>"
        '<p><span style=" font-size:9pt;">tiny</span></p>'
        '<p><span style=" font-size:18pt;">large</span></p>'
        '<p><b>boldrun</b> plainrun</p>'
    )
    options = PdfExportOptions(font_size=13)  # same as the note's body size, so the scale is 1
    pdf = export_notes_to_pdf_bytes([note(html)], options).pdf_bytes
    pos = _text_positions(pdf)
    assert abs(pos["tiny"][1] - 9) < 0.5 and abs(pos["large"][1] - 18) < 0.5 and abs(pos["body"][1] - 13) < 0.5
    fonts = {}

    def visit(text, cm, tm, font_dict, font_size):
        if text.strip() and font_dict:
            fonts[text.strip()] = str(font_dict.get("/BaseFont", ""))

    pypdf.PdfReader(io.BytesIO(pdf)).pages[0].extract_text(visitor_text=visit)
    assert "Bold" in fonts["boldrun"] and "Bold" not in fonts["plainrun"]


@needs_typst
def test_combined_export_starts_each_note_on_a_new_page_with_bookmarks():
    pypdf = pytest.importorskip("pypdf")
    import io

    a, b = note("<p>first note</p>", "Alpha"), note("<p>second note</p>", "Beta")
    result = export_notes_to_pdf_bytes([a, b])
    reader = pypdf.PdfReader(io.BytesIO(result.pdf_bytes))
    assert len(reader.pages) == 2
    assert [o.title for o in reader.outline] == ["Alpha", "Beta"]


@needs_typst
def test_empty_selection_and_empty_note():
    from pdfexport import PdfExportError

    with pytest.raises(PdfExportError):
        export_notes_to_pdf_bytes([])
    assert export_notes_to_pdf_bytes([note("")]).pdf_bytes.startswith(b"%PDF")
