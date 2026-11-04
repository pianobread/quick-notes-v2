"""Tests that need the real forked RaTeX bridge (skipped when it isn't built).

Set ``QUICK_NOTES_RATEX_DLL`` to a bridge built for this platform (the
``.so`` on Linux, ``quick_notes_ratex_bridge.dll`` on Windows).
"""
import json

import pytest

from equations.wysiwyg import EditorModel, parse_layout
from equations.wysiwyg.fake_layout import FakeLayout

from .conftest import make_model, type_seq

SAMPLES = [r"\frac{a}{b}", r"x^2_i", r"\sqrt[3]{x+1}", r"\begin{pmatrix}a&b\\c&d\end{pmatrix}",
           r"\sum_{i=0}^n", r"\left( \right)"]


@pytest.mark.parametrize("latex", SAMPLES)
def test_real_layout_parses_and_builds_structure(real_provider, latex):
    m = EditorModel(real_provider, latex)
    assert m.error is None and m.has_layout
    st = m.structure
    offsets = [p.offset for p in st.positions]
    assert offsets == sorted(offsets)                 # caret stops in source order
    assert 0 in offsets and len(latex) in offsets


@pytest.mark.parametrize("latex", SAMPLES)
def test_real_arrow_walk_reaches_end_and_back(real_provider, latex):
    m = make_model(real_provider, latex, 0)
    for _ in range(len(latex) * 2 + 4):
        before = m.caret
        m.move(1)
        if m.caret == before:
            break
    assert m.caret == len(latex)
    for _ in range(len(latex) * 2 + 4):
        before = m.caret
        m.move(-1)
        if m.caret == before:
            break
    assert m.caret == 0


@pytest.mark.parametrize("latex", SAMPLES)
def test_real_backspace_never_corrupts(real_provider, latex):
    m = make_model(real_provider, latex)
    for _ in range(len(latex) + 5):
        m.backspace()
        assert m.text.count("{") == m.text.count("}")
        assert not m.stale, (m.text, m.error)
    assert m.text == ""


def test_real_phantom_placeholders_have_rects(real_provider):
    m = EditorModel(real_provider, r"\frac{}{}")
    rects = m.placeholders()
    assert len(rects) == 2 and all(r[1] > r[0] for r in rects)


def test_real_click_each_glyph_roundtrips(real_provider):
    m = EditorModel(real_provider, "abcd")
    for i, g in enumerate(n for n in m.doc.root.walk() if n.kind == "glyph"):
        m.click(g.x + 0.01, g.y + g.h / 2)
        assert m.caret == i
        m.click(g.right - 0.01, g.y + g.h / 2)
        assert m.caret == i + 1


def test_real_macro_output_is_opaque(real_provider):
    # \Bbb is a macro-like font command; whatever the engine produces, the
    # editor must still give a consistent, navigable model.
    m = EditorModel(real_provider, r"\mathbb{R}+1")
    assert m.error is None
    m.move(1)
    assert 0 <= m.caret <= len(m.text)


# -------------------------------------------------- fake vs real parity
PARITY = [r"a", "x^{2}", "x_{i}", r"\frac{a}{b}", r"\sqrt{x}", r"\sqrt[3]{x}",
          r"a+\frac{b}{c}+d", r"x^{2}_{i}", r"\alpha+\beta", r"\frac{x^{2}}{y}", r"\frac{}{}"]


def _signature(provider, latex):
    m = EditorModel(provider, latex)
    st = m.structure
    return {
        "offsets": [p.offset for p in st.positions],
        "slots": sorted((s.role, s.content) for s in st.slots),
    }


@pytest.mark.parametrize("latex", PARITY)
def test_fake_layout_matches_real_structure(real_provider, latex):
    """The fake layout is only trustworthy if the editor sees the same
    caret stops and slots from it as from the real engine."""
    assert _signature(FakeLayout(), latex) == _signature(real_provider, latex)


@pytest.mark.parametrize("latex", PARITY)
def test_fake_and_real_agree_on_edits(real_provider, latex):
    ops = [["<BS>"], ["x"], ["/"], ["^", "2"], ["<L>", "<DEL>"]]
    for op in ops:
        a = make_model(FakeLayout(), latex)
        b = make_model(real_provider, latex)
        type_seq(a, op)
        type_seq(b, op)
        assert (a.text, a.caret) == (b.text, b.caret), (latex, op)


# -------------------------------------------------- widget with real glyphs
def test_widget_ink_matches_layout_box(real_dll, qapp, resources_stub):
    from PySide6.QtGui import QColor
    from equations import renderer
    from equations.wysiwyg import WysiwygEquationEditor

    renderer.set_bridge_factory(lambda: real_dll)
    try:
        w = WysiwygEquationEditor(latex=r"\frac{a}{b}+x^{2}", font_point_size=24)
        w.set_background_color(QColor("white"))
        w.set_text_color(QColor("black"))
        w.resize(520, 200)
        w.show()
        qapp.processEvents()
        img = w.grab().toImage()
        xs, ys = [], []
        for y in range(img.height()):
            for x in range(img.width()):
                if img.pixelColor(x, y).lightness() < 128:
                    xs.append(x)
                    ys.append(y)
        assert xs, "nothing was drawn"
        doc = w.model.doc
        tl = w.px_from_em(0, 0)
        br = w.px_from_em(doc.width, doc.height + doc.depth)
        tol = 3
        assert min(xs) >= tl.x() - tol and max(xs) <= br.x() + tol
        assert min(ys) >= tl.y() - tol and max(ys) <= br.y() + tol
        # ink should also fill most of the box (guards against a wrong scale)
        assert (max(xs) - min(xs)) > 0.85 * (br.x() - tl.x())
        w.close()
    finally:
        renderer.set_bridge_factory(None)


def test_widget_caret_stays_on_glyph_row(real_dll, qapp, resources_stub):
    from equations import renderer
    from equations.wysiwyg import WysiwygEquationEditor

    renderer.set_bridge_factory(lambda: real_dll)
    try:
        w = WysiwygEquationEditor(latex="x^{2}")
        w.resize(300, 120)
        w.show()
        qapp.processEvents()
        r = w.caret_rect_px()
        assert r is not None and 0 < r.height() < w.height()
        w.close()
    finally:
        renderer.set_bridge_factory(None)


# -------------------------------------------------- bridge-level contract
def test_bridge_layout_json_schema(real_dll):
    raw = real_dll.layout_json(r"\frac{a}{b}", display_mode=True, font_size=40.0, padding=10.0)
    data = json.loads(raw)
    assert data["version"] == 1 and data["px_per_em"] == 40.0 and data["padding"] == 10.0
    assert data["length"] == len(r"\frac{a}{b}")


def test_bridge_ranges_are_character_offsets_not_bytes(real_dll):
    latex = "é+x"                                     # 'é' is 2 bytes in UTF-8
    data = json.loads(real_dll.layout_json(latex, display_mode=True, font_size=40.0, padding=10.0))
    assert data["length"] == 3
    doc = parse_layout(data)
    assert all(n.src is None or n.src[1] <= 3 for n in doc.root.walk())


def test_bridge_error_is_raised_not_crashed(real_dll):
    with pytest.raises(Exception):
        real_dll.layout_json(r"\frac{a", display_mode=True, font_size=40.0, padding=10.0)
    # and the bridge is still usable afterwards
    assert real_dll.layout_json("a", display_mode=True, font_size=40.0, padding=10.0)


def test_bridge_svg_function_still_works(real_dll):
    svg = real_dll.render_svg("x^2", display_mode=True, font_size=40.0, padding=10.0)
    assert b"<svg" in svg and b"viewBox" in svg


def test_real_matrix_backspace_reaches_every_cell_and_removes_environment(real_provider):
    """Regression: the engine omits a trailing row that ends in an empty cell,
    which used to make cells unreachable and Backspace wedge on ``&\\\\c&``."""
    m = make_model(real_provider, r"\begin{pmatrix}a&b\\c&d\end{pmatrix}")
    seen = set()
    for _ in range(40):
        seen.add(m.text)
        if not m.text:
            break
        m.backspace()
    assert m.text == "" and not m.stale
    assert r"\begin{pmatrix}&\\&\end{pmatrix}" in seen      # all four cells emptied first


def test_real_empty_matrix_cells_all_get_placeholders(real_provider):
    m = EditorModel(real_provider, r"\begin{pmatrix}&\\&\end{pmatrix}")
    assert len(m.placeholders()) == 4


# ---- macros that used to give the editor wrong or no source information ----

@pytest.mark.parametrize("latex", [
    r"\boxed{xy}", r"\boxed{\frac{a}{b}}", r"\ce{H2O}", r"\ce{SO4^2-}", r"\pu{5 kg}",
    r"\abs{xy}", r"\qty(xy)", r"\qty[x+y]", r"\norm{v}", r"\comm{A}{B}", r"\ev{A}{\psi}",
    r"\mel{a}{A}{b}", r"\dv{f}{x}", r"\dv[2]{f}{x}", r"\pmqty{a&b\\c&d}",
    r"\mqty(a&b\\c&d)", r"\ketbra{a}", r"\braket{a}{b}", r"\boxed{\ket{x}}",
])
def test_real_macro_structure_is_navigable(real_provider, latex):
    m = EditorModel(real_provider, latex)
    assert m.error is None and m.has_layout
    offsets = [p.offset for p in m.structure.positions]
    assert 0 in offsets and len(latex) in offsets
    m = make_model(real_provider, latex, 0)
    for _ in range(len(latex) * 2 + 4):
        before = m.caret
        m.move(1)
        if m.caret == before:
            break
    assert m.caret == len(latex)


def test_real_boxed_has_a_body_slot_around_its_argument(real_provider):
    m = EditorModel(real_provider, r"\boxed{xy}")
    body = [s for s in m.structure.slots if s.role == "body"]
    assert [s.content for s in body] == [(7, 9)]


def test_real_chemistry_has_caret_stops_between_characters(real_provider):
    m = EditorModel(real_provider, r"\ce{H2O}")
    offsets = {p.offset for p in m.structure.positions}
    assert {4, 5, 6, 7} <= offsets


def test_real_physics_delimiters_expose_their_content(real_provider):
    for latex, inner in ((r"\abs{xy}", (5, 7)), (r"\qty(xy)", (5, 7))):
        m = EditorModel(real_provider, latex)
        assert [s.content for s in m.structure.slots if s.role == "inner"] == [inner], latex
    m = EditorModel(real_provider, r"\dv{f}{x}")
    roles = {s.role: s.content for s in m.structure.slots}
    assert roles["numerator"] == (4, 5) and roles["denominator"] == (7, 8)
