"""LayoutDoc parsing: real-engine fixtures and the fake layout."""
import json

import pytest

from equations.wysiwyg import LayoutError, parse_layout
from equations.wysiwyg.fake_layout import FakeLayout
from equations.wysiwyg.layout import remap_ranges

from .conftest import FIXTURES


def real_docs():
    return [json.loads(l) for l in (FIXTURES / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]


@pytest.mark.parametrize("raw", real_docs(), ids=lambda d: d["latex"])
def test_real_fixture_parses_and_is_consistent(raw):
    doc = parse_layout(raw)
    assert doc.latex == raw["latex"]
    n = len(doc.latex)
    assert doc.baseline == pytest.approx(doc.height)
    for node in doc.root.walk():
        for rg in (node.src, node.content):
            if rg is not None:
                assert 0 <= rg[0] <= rg[1] <= n
        for child in node.children:
            assert child.parent is node


def test_real_fixture_has_fraction_slots():
    doc = parse_layout(next(d for d in real_docs() if d["latex"] == r"\frac{a}{b}"))
    frac = next(n for n in doc.root.walk() if n.kind == "fraction")
    roles = {c.role for c in frac.children}
    assert {"numerator", "denominator"} <= roles
    assert frac.bar is not None


def test_real_fixture_phantom_placeholder_is_tagged():
    doc = parse_layout(next(d for d in real_docs() if d["latex"] == r"\frac{\phantom{0}}{\phantom{0}}"))
    phantoms = [n for n in doc.root.walk() if n.node == "phantom"]
    assert len(phantoms) == 2 and all(p.kind == "empty" for p in phantoms)


def test_to_px_matches_svg_frame():
    doc = parse_layout(FakeLayout().layout_json("ab", font_size=40, padding=10))
    assert doc.to_px(0) == 10
    assert doc.svg_size[0] == pytest.approx(doc.width * 40 + 20)


@pytest.mark.parametrize("bad", ["not json", "[]", '{"version": 2}', '{"version": 1}',
                                 '{"version":1,"latex":"","width":0,"height":0,"depth":0,"px_per_em":1,"padding":0,"root":{"kind":"row"}}'])
def test_malformed_layout_raises_layout_error(bad):
    with pytest.raises(LayoutError):
        parse_layout(bad)


def test_inverted_range_rejected():
    raw = FakeLayout()("a")
    raw["root"]["src"] = [3, 1]
    with pytest.raises(LayoutError):
        parse_layout(raw)


def test_accepts_bytes_and_dict():
    fl = FakeLayout()
    assert parse_layout(fl.layout_json("x^2")).latex == "x^2"
    assert parse_layout(fl("x^2")).latex == "x^2"


def test_remap_ranges_shifts_everything():
    doc = parse_layout(FakeLayout()("ab"))
    remap_ranges(doc, lambda o: o + 5, "XXXXXab")
    assert doc.latex == "XXXXXab"
    assert doc.root.src[0] >= 5
