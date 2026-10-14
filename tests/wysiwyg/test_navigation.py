"""Hit-testing, selection and arrow navigation (fake layout, deterministic)."""
import pytest

from equations.wysiwyg import EditorModel
from equations.wysiwyg.fake_layout import FakeLayout

from .conftest import make_model


def M(latex, caret=None):
    return make_model(FakeLayout(), latex, caret)


def center(rect):
    return (rect[0] + rect[1]) / 2, (rect[2] + rect[3]) / 2


def test_caret_rect_inside_document():
    m = M("ab")
    x0, x1, top, bottom = m.caret_rect()
    assert x0 == x1 and bottom > top
    assert 0 <= x0 <= m.doc.width + 1e-6


def test_hit_test_far_left_and_right():
    m = M("abc")
    y = m.caret_rect()[2] + 0.2
    assert m.hit_test(-5, y) == 0
    assert m.hit_test(m.doc.width + 5, y) == 3


def test_click_places_caret_between_glyphs():
    m = M("abcd")
    g = [n for n in m.doc.root.walk() if n.kind == "glyph"]
    boundary = g[1].right  # between b and c
    m.click(boundary + 0.001, g[1].y + g[1].h / 2)
    assert m.caret == 2


def test_click_in_numerator_and_denominator():
    m = M(r"\frac{a}{b}")
    num = next(n for n in m.doc.root.walk() if n.role == "numerator")
    den = next(n for n in m.doc.root.walk() if n.role == "denominator")
    m.click(num.x + 0.001, num.y + num.h / 2)
    assert m.caret == 6                          # start of {a}
    m.click(den.right - 0.001, den.y + den.h / 2)
    assert m.caret == 10                         # end of {b} content


def test_arrow_right_walks_through_fraction():
    m = M(r"\frac{a}{b}", caret=0)
    seen = [m.caret]
    for _ in range(12):
        m.move(1)
        if m.caret == seen[-1]:
            break
        seen.append(m.caret)
    assert seen[0] == 0 and seen[-1] == len(m.text)
    assert 6 in seen and 10 in seen              # entered numerator and denominator
    assert seen == sorted(seen)                  # strictly forward


def test_arrow_left_is_reverse_of_right():
    m = M("x^2+y", caret=0)
    fwd = [0]
    while True:
        m.move(1)
        if m.caret == fwd[-1]:
            break
        fwd.append(m.caret)
    back = [m.caret]
    while True:
        m.move(-1)
        if m.caret == back[-1]:
            break
        back.append(m.caret)
    assert back == fwd[::-1]


def test_vertical_move_fraction():
    m = M(r"\frac{a}{b}", caret=6)               # in numerator
    assert m.move_vertical(1) is True
    assert m.caret >= 9                          # now in the denominator
    assert m.move_vertical(-1) is True
    assert 6 <= m.caret <= 7


def test_home_end_stay_in_slot():
    m = M(r"\frac{ab}{c}", caret=7)
    m.home()
    assert m.caret == 6
    m.end()
    assert m.caret == 8


def test_selection_expands_to_whole_structure():
    m = M(r"a\frac{b}{c}d", caret=0)
    m.set_caret(1)
    m.anchor = 1
    m.set_caret(8, extend=True)                  # lands inside the fraction
    lo, hi = m.selected_range()
    assert lo <= 1 and hi >= len(r"a\frac{b}{c}")


def test_selection_rects_nonempty_and_in_em():
    m = M("abc", caret=0)
    m.set_caret(2, extend=True)
    rects = m.selection_rects()
    assert rects and all(r[1] > r[0] and r[3] > r[2] for r in rects)


def test_move_collapses_selection():
    m = M("abc", caret=0)
    m.set_caret(3, extend=True)
    m.move(-1)
    assert not m.has_selection() and m.caret == 0


def test_select_all_and_selected_text():
    m = M("ab")
    m.select_all()
    assert m.selected_text() == "ab"


def test_double_click_selects_innermost_item_under_pointer():
    m = M(r"a\frac{b}{c}")
    num = next(n for n in m.doc.root.walk() if n.role == "numerator")
    m.word_select(num.x + num.w / 2, num.y + num.h / 2)
    assert m.selected_text() == "b"


def test_vertical_up_from_top_slot_does_not_jump_to_row():
    m = M(r"\frac{a}{b}", caret=6)
    assert m.move_vertical(-1) is False and m.caret == 6


def test_vertical_down_from_row_enters_fraction():
    m = M(r"\frac{a}{b}", caret=0)
    assert m.move_vertical(1) is True and m.caret in (6, 7, 9, 10)


def test_placeholders_for_empty_slots():
    m = M(r"\frac{}{}")
    assert len(m.placeholders()) == 2
    assert m.caret_rect() is not None


def test_empty_equation_has_caret():
    m = M("")
    assert m.caret_rect() is not None and m.has_layout
