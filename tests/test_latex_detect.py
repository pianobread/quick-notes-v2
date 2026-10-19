r"""LaTeX detection in plain text (equations/latex_detect.py)."""
from __future__ import annotations

import pytest

from equations.latex_detect import (
    CERTAIN, DISPLAY, HEURISTIC, INLINE, LIKELY, TEXT, extract_latex, math_segments, split_math, wrap_latex,
)


def kinds(text, **kw):
    return [(s.kind, s.confidence if s.is_math else "", s.text) for s in split_math(text, **kw)]


def test_plain_text_has_no_math():
    assert kinds("just some words, no maths") == [(TEXT, "", "just some words, no maths")]
    assert split_math("") == []


def test_inline_dollars():
    assert kinds("Solve $a^2+b^2=c^2$ now") == [
        (TEXT, "", "Solve "), (INLINE, CERTAIN, "a^2+b^2=c^2"), (TEXT, "", " now")]


@pytest.mark.parametrize("text", ["costs $5 and $6 total", "from $5 to $10.", "a $ b $ c", "$5$", "pay $5-$6"])
def test_money_stays_text(text):
    assert not math_segments(split_math(text))


@pytest.mark.parametrize("text,latex", [
    (r"$$\frac{a}{b}$$", r"\frac{a}{b}"),
    ("$$\nx^2\n$$", "x^2"),
    (r"\[ x^2 + 1 \]", "x^2 + 1"),
    ("```latex\nE=mc^2\n```", "E=mc^2"),
    ("```tex\nE=mc^2\n```", "E=mc^2"),
    (r"\begin{equation}a=b\label{eq1}\end{equation}", "a=b"),
])
def test_display_forms(text, latex):
    (seg,) = split_math(text)
    assert seg.kind == DISPLAY and seg.confidence == CERTAIN and seg.text == latex


def test_parenthesis_inline():
    assert [(s.kind, s.text) for s in split_math(r"\(x\) and \(y\)")] == [
        (INLINE, "x"), (TEXT, " and "), (INLINE, "y")]


def test_align_becomes_aligned():
    (seg,) = split_math(r"\begin{align}a&=b\\c&=d\end{align}")
    assert seg.text == r"\begin{aligned}a&=b\\c&=d\end{aligned}"


def test_bracket_forms_are_likely():
    (seg,) = split_math(r"[\ x^2 + 1 \]")
    assert seg.kind == DISPLAY and seg.confidence == LIKELY and seg.text == "x^2 + 1"
    segs = split_math("[ \\frac{a}{b} ]\nnext")
    assert segs[0].confidence == LIKELY and segs[0].text == r"\frac{a}{b}" and segs[1].text == "\nnext"


def test_plain_brackets_are_not_math():
    assert not math_segments(split_math("see [1] and [note]\n[todo]"))


def test_heuristic_lines():
    (seg,) = split_math(r"\frac{-b \pm \sqrt{b^{2}-4ac}}{2a}")
    assert seg.confidence == HEURISTIC and seg.kind == DISPLAY
    (seg,) = split_math("x^{2}+y^{2}=z^{2}")
    assert seg.confidence == HEURISTIC
    assert not math_segments(split_math(r"Use \frac{a}{b} to divide two numbers"))
    assert not math_segments(split_math("x^{2}+y^{2}=z^{2}"), min_confidence=LIKELY)
    assert not math_segments(split_math(r"\frac{a}{b}", heuristic=False))


def test_validator_demotes_failures_to_the_original_text():
    text = r"fine $x^2$ but $\badcommand$ here"
    segs = split_math(text, validator=lambda latex: "bad" not in latex)
    assert [s.kind for s in segs] == [TEXT, INLINE, TEXT]
    assert segs[2].text == r" but $\badcommand$ here"


def test_extract_latex_single_equation_only():
    assert extract_latex("  $$x^2$$ ") == "x^2"
    assert extract_latex(r"\(a+b\)") == "a+b"
    assert extract_latex("x^2 and $y$") is None
    assert extract_latex("plain") is None
    assert extract_latex("") is None


def test_huge_text_is_not_scanned():
    big = "$x$ " * 100_000
    assert [s.kind for s in split_math(big)] == [TEXT]


@pytest.mark.parametrize("style,display,expected", [
    ("dollar", False, "$x$"), ("dollar", True, "$$x$$"), ("paren", False, r"\(x\)"),
    ("paren", True, r"\[x\]"), ("bare", True, "x"), ("fenced", True, "```latex\nx\n```"),
])
def test_wrap_latex(style, display, expected):
    assert wrap_latex(" x ", display, style) == expected
