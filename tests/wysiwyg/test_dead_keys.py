"""Backspace and Delete must never be dead keys.

Reported: in ``\\Delta \\;d \\;= \\;\\sqrt{(x_{2}-x_{1})^{2}+(y_{2}-y_{1})^{2}}`` the minus sign could
not be deleted.  The caret right after the ``-`` is also the start of the base ``x`` of ``x_{1}``;
the editor took the second meaning and Backspace "unwrapped" a script that had nothing to unwrap,
rewriting the text to itself.  The same happened before every ``x^2`` / ``a_1`` / ``\\sum_{..}``
and at the edges of matrices, in the old popup editor as well.

``assert_progress`` is the general rule: a key press at any caret stop changes the text or moves
the caret (it may take a second press to step *into* a structure, never more than three).
"""
import pytest

from .conftest import make_model

USERS_FORMULA = r"\Delta \;d \;= \;\sqrt{(x_{2}-x_{1})^{2}+(y_{2}-y_{1})^{2}}"


def stops(model):
    return sorted({p.offset for p in model.structure.positions})


def pressed(model, op):
    before = (model.text, model.caret)
    getattr(model, op)()
    return (model.text, model.caret) != before


def assert_progress(provider, latex):
    """Every caret stop of ``latex`` gets somewhere with Backspace and with Delete."""
    dead = []
    for offset in stops(make_model(provider, latex)):
        for op, edge in (("backspace", 0), ("delete", len(latex))):
            if offset == edge:
                continue
            m = make_model(provider, latex, offset)
            if m.caret != offset:
                continue
            if not (pressed(m, op) or pressed(m, op) or pressed(m, op)):
                dead.append(f"{op} at {offset}: {latex[:offset]}|{latex[offset:]}")
    assert not dead, "dead keys:\n  " + "\n  ".join(dead)


# -- the reported formula ---------------------------------------------------------------------


def test_the_minus_in_the_reported_formula_can_be_deleted_with_backspace(provider):
    first = USERS_FORMULA.index("-")
    second = USERS_FORMULA.rindex("-")
    m = make_model(provider, USERS_FORMULA, first + 1)          # right after the first minus
    m.backspace()
    assert m.text == USERS_FORMULA[:first] + USERS_FORMULA[first + 1:]
    assert m.caret == first and not m.stale
    m = make_model(provider, USERS_FORMULA, second + 1)         # ...and the second one
    m.backspace()
    assert m.text == USERS_FORMULA[:second] + USERS_FORMULA[second + 1:]
    assert m.caret == second and not m.stale


def test_the_minus_in_the_reported_formula_can_be_deleted_with_delete(provider):
    first = USERS_FORMULA.index("-")
    m = make_model(provider, USERS_FORMULA, first)               # right before it
    m.delete()
    assert m.text == USERS_FORMULA[:first] + USERS_FORMULA[first + 1:]
    assert m.caret == first and not m.stale


def test_no_dead_keys_anywhere_in_the_reported_formula(provider):
    assert_progress(provider, USERS_FORMULA)


# -- the general case: the key before a script item --------------------------------------------


@pytest.mark.parametrize("before, op, script", [
    ("a", "-", "x_{1}"),
    ("a", "+", "x^{2}"),
    ("a", "-", "x_1"),
    ("a", "=", "b_{n}"),
    ("2", "", "x^{2}"),                       # nothing but the digit: Backspace takes the 2
    ("a", "+", r"\alpha_{1}"),
    ("(", "", "a_{1}"),
])
def test_backspace_before_a_script_item_deletes_what_precedes_it(provider, before, op, script):
    latex = before + op + script
    caret = len(before + op)
    m = make_model(provider, latex, caret)
    m.backspace()
    if op:
        assert m.text == before + script and m.caret == len(before)
    else:                                       # the last character of ``before`` goes
        assert m.text == before[:-1] + script or m.text == before[:-1] + "{}" + script[1:]
    assert not m.stale


def test_backspace_before_a_sum_with_limits(provider):
    latex = r"a+\sum_{i=0}^{n}i"
    m = make_model(provider, latex, 2)
    m.backspace()
    assert m.text == r"a\sum_{i=0}^{n}i" and m.caret == 1 and not m.stale


def test_backspace_before_a_script_item_at_the_start_of_a_fraction_slot_still_unwraps(provider):
    """Nothing precedes the script item inside the numerator: that is the 'unwrap' case, as before."""
    m = make_model(provider, r"\frac{x_{1}}{b}", 6)          # the start of the numerator
    m.backspace()
    assert "frac" not in m.text and m.text.startswith("x_{1}") and not m.stale


def test_backspace_inside_the_script_still_unwraps_it(provider):
    m = make_model(provider, "x^{2}", 3)                         # at the start of the exponent
    m.backspace()
    assert m.text == "x2" and not m.stale


def test_backspace_after_a_script_item_still_steps_into_it(provider):
    m = make_model(provider, "x_{2}-y", 5)                       # right after the subscript's brace
    m.backspace()
    assert m.text == "x_{2}-y" and m.caret == 4                  # inside the subscript, at its end


# -- the rest of the corpus ---------------------------------------------------------------------

PLAIN = [
    "a-x_{1}", "a+x^{2}", "a-x_1", "a=b_{n}", "2x^{2}+3x-1", r"\sum_{i=0}^{n} a_{i}",
    r"a+\sum_{i=0}^{n}i", r"\frac{a-x_{1}}{b_{2}}", "x_{1}^{2}", "x^{2}_{1}-y",
    r"\int_{0}^{1} f(x)\,dx", r"a-\frac{1}{2}", "e^{-x^{2}}", r"\sqrt{x_{1}-y_{2}}",
    r"\sqrt[3]{a_{1}+b}", r"a-\sqrt{b}", "-x_{1}", r"\alpha_{1}-\beta_{2}",
    r"(a_{1}-b_{1})(c_{2}+d_{2})", r"\left( a-x_{1} \right)", "a^{2}-b^{2}=(a-b)(a+b)",
    "x_{n+1}-x_{n}", r"\prod_{k=1}^{n} (a_{k}-1)", "x_{1}x_{2}x_{3}",
    r"\sqrt{\sqrt{x_{1}}-1}", "A_{ij}-B^{T}", r"\lim_{n\to\infty}-a_{n}",
]


@pytest.mark.parametrize("latex", PLAIN)
def test_no_dead_keys(provider, latex):
    assert_progress(provider, latex)


# -- accents and matrices (the fake layout has none) ----------------------------------------------------------

REAL_ONLY = [                      # the fake layout cannot parse these
    r"\vec{v}-\hat{u}", r"\begin{pmatrix}a&b\\c&d\end{pmatrix}",
    r"\begin{bmatrix}x_{1}&-y_{1}\\0&1\end{bmatrix}",
    r"\begin{cases} x_{1} & a \\ b-y_{2} & c \end{cases}",
]


@pytest.mark.parametrize("latex", REAL_ONLY)
def test_no_dead_keys_with_accents_and_matrices(real_provider, latex):
    assert_progress(real_provider, latex)


def test_backspace_at_the_start_of_a_matrix_steps_out_in_front_of_it(real_provider):
    latex = r"x+\begin{pmatrix}a&b\\c&d\end{pmatrix}"
    start = latex.index("a&b")
    m = make_model(real_provider, latex, start)
    m.backspace()
    assert m.text == latex and m.caret == 2                      # in front of the whole matrix
    m.backspace()
    assert m.text == "x" + latex[2:]                             # now it is the plus that goes


def test_delete_at_the_end_of_a_matrix_steps_out_behind_it(real_provider):
    latex = r"\begin{pmatrix}a&b\\c&d\end{pmatrix}+y"
    end = latex.index(r"\end")
    m = make_model(real_provider, latex, end)
    m.delete()
    assert m.text == latex and m.caret == latex.index("+")       # behind the whole matrix
    m.delete()
    assert m.text == latex.replace("+", "")


def test_delete_between_matrix_cells_moves_to_the_next_cell(real_provider):
    latex = r"\begin{cases} x_{1} & a \\ b & c \end{cases}"
    m = make_model(real_provider, latex, latex.index("&"))
    before = m.caret
    m.delete()
    assert m.text == latex and m.caret > before
