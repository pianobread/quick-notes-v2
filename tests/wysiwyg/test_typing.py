"""Typing rules and structural Backspace/Delete.

Every test runs twice: against ``FakeLayout`` and (if the bridge is built)
against the real RaTeX engine.
"""
import pytest

from .conftest import make_model, type_seq


def run(provider, seq, start="", caret=None):
    return type_seq(make_model(provider, start, caret), seq)


CASES = [
    # id,                tokens,                          expected text
    ("plain",            list("abc"),                      "abc"),
    ("fraction",         ["a", "/", "b"],                  r"\frac{a}{b}"),
    ("fraction-empty",   ["/"],                            r"\frac{}{}"),
    ("fraction-operand", list("12+x") + ["/", "y"],        r"12+\frac{x}{y}"),
    ("superscript",      ["x", "^", "2"],                  "x^{2}"),
    ("subscript",        ["x", "_", "i"],                  "x_{i}"),
    ("script-exit",      ["x", "^", "2", "<R>", "+", "1"], "x^{2}+1"),
    ("sup-then-sub",     ["x", "^", "2", "<R>", "_", "i"], "x^{2}_{i}"),
    ("sqrt",             list("sqrt"),                     r"\sqrt{}"),
    ("sqrt-content",     list("sqrt") + ["x"],             r"\sqrt{x}"),
    ("alpha",            list("\\alpha"),                  r"\alpha"),
    ("one-space",        ["a", " ", "b"],                  r"a\;b"),
    ("two-spaces",       ["a", " ", " ", "b"],             r"a\;\;b"),
    ("three-spaces",     ["a", " ", " ", " ", "b"],        r"a\;\;\;b"),
    ("space-after-command", list("\\alpha") + [" ", "x"],   r"\alpha x"),
    ("brace-open",       ["{"],                            r"\{"),
    ("brace-pair",       ["{", "x", "}"],                  r"\{x\}"),
    ("brace-after-backslash", ["\\", "{"],                  r"\{"),
    ("brace-after-frac", list("\\frac") + ["{", "a"],       r"\frac{a}{}"),
]


def test_space_inside_text_is_a_plain_space(real_provider):      # the fake layout has no text mode
    m = make_model(real_provider, r"\text{ab}", 7)               # caret between a and b
    type_seq(m, [" "])
    assert m.text == r"\text{a b}" and not m.stale


def test_brace_after_script_operator_opens_a_group(provider):
    m = make_model(provider, "x^", 2)
    type_seq(m, ["{", "2"])
    assert m.text == "x^{2}" and not m.stale


def test_brace_after_a_catalog_command_completes_its_slots(real_provider):   # fake: no \binom
    m = type_seq(make_model(real_provider), list("\\binom") + ["{", "n"])
    assert m.text == r"\binom{n}{}" and not m.stale


def test_pasted_braces_stay_verbatim(provider):
    m = make_model(provider)
    m.insert_text("{x}", typed=False)
    assert m.text == "{x}"


@pytest.mark.parametrize("name,seq,expected", CASES, ids=[c[0] for c in CASES])
def test_typing(provider, name, seq, expected):
    m = run(provider, seq)
    assert m.text == expected
    assert not m.stale, m.error


def test_alpha_completion_menu(provider):
    m = run(provider, list("\\alph"))
    names = [c[0] for c in m.completion_candidates()]
    assert "alpha" in names
    assert m.accept_completion(names.index("alpha"))
    assert m.text == r"\alpha"


def test_no_completion_after_plain_text(provider):
    assert run(provider, list("abc")).completion_candidates() == []


def test_caret_lands_in_new_numerator_slot(provider):
    m = run(provider, ["/"])
    assert m.text == r"\frac{}{}" and m.caret == 6          # inside the first braces
    m.insert_text("a")
    assert m.text == r"\frac{a}{}"


def test_selection_then_slash_wraps_numerator(provider):
    m = run(provider, list("ab"))
    m.set_caret(0)
    m.set_caret(2, extend=True)
    m.insert_text("/")
    assert m.text == r"\frac{ab}{}"


def test_typing_over_selection_replaces(provider):
    m = run(provider, list("abc"))
    m.set_caret(1)
    m.set_caret(2, extend=True)
    m.insert_text("X")
    assert m.text == "aXc"


def test_paste_is_verbatim(provider):
    m = make_model(provider, "")
    m.insert_text("a/b^2", typed=False)
    assert m.text == "a/b^2"


def test_newlines_become_spaces(provider):
    m = make_model(provider, "")
    m.insert_text("a\nb")
    assert "\n" not in m.text


# ------------------------------------------------------------------ Backspace
def test_backspace_plain(provider):
    assert run(provider, list("abc") + ["<BS>"]).text == "ab"


def test_backspace_removes_empty_fraction(provider):
    assert run(provider, ["a", "/", "<BS>"]).text == "a"


def test_backspace_in_empty_denominator_unwraps_fraction(provider):
    m = run(provider, ["a", "/", "b", "<BS>", "<BS>"])
    assert m.text in ("ab", "a", r"\frac{a}{}")  # never leaves broken braces
    assert m.text.count("{") == m.text.count("}")


def test_backspace_empty_script_removes_script(provider):
    assert run(provider, ["x", "^", "<BS>"]).text == "x"


def test_backspace_empty_sqrt(provider):
    assert run(provider, list("sqrt") + ["<BS>"]).text == ""


def test_backspace_at_start_is_noop(provider):
    m = make_model(provider, "ab", 0)
    m.backspace()
    assert m.text == "ab" and m.caret == 0


def test_backspace_after_structure_does_not_corrupt(provider):
    m = run(provider, ["a", "/", "b", "<R>", "<BS>"])
    assert m.text.count("{") == m.text.count("}")
    assert not m.stale, m.error


def test_backspace_whole_command(provider):
    assert run(provider, list("\\alpha") + ["<BS>"]).text == ""


# ------------------------------------------------------------------ Delete
def test_delete_plain(provider):
    m = make_model(provider, "abc", 1)
    m.delete()
    assert m.text == "ac"


def test_delete_at_end_is_noop(provider):
    m = run(provider, list("ab"))
    m.delete()
    assert m.text == "ab"


def test_delete_structure_forward(provider):
    m = make_model(provider, r"\frac{a}{b}x", 0)
    m.delete()
    assert not m.stale and m.text.count("{") == m.text.count("}")


@pytest.mark.parametrize("seq", [list("a/b^2_i"), list("sqrt") + list("x/y"), ["x", "^", "<BS>", "/", "<BS>"]])
def test_every_step_keeps_balanced_braces(provider, seq):
    m = make_model(provider, "")
    for tok in seq:
        type_seq(m, [tok])
        assert m.text.count("{") == m.text.count("}"), m.text


# ------------------------------------------------------------------ undo
def test_undo_redo_roundtrip(provider):
    m = run(provider, ["a", "/", "b"])
    final = m.text
    while m.undo():
        pass
    assert m.text == ""
    while m.redo():
        pass
    assert m.text == final


def test_plain_typing_coalesces_into_one_undo_step(provider):
    m = run(provider, list("abc"))
    m.undo()
    assert m.text == ""


# ------------------------------------------- brace-less scripts (loaded LaTeX)
BRACELESS = ["x^2", "x_i", "x^2_i", r"\sqrt3", r"\frac12", "a+b^2+c", r"\sum_i^n"]


@pytest.mark.parametrize("latex", BRACELESS)
def test_backspace_always_makes_progress_and_empties(provider, latex):
    """Regression: Backspace at the end of ``x^2`` used to do nothing forever."""
    m = make_model(provider, latex)
    for _ in range(len(latex) * 3):
        before = m.text
        m.backspace()
        assert m.text.count("{") == m.text.count("}")
        if m.text == "":
            break
        assert m.text != before or m.caret != len(before), (latex, m.text)
    assert m.text == ""


@pytest.mark.parametrize("latex", BRACELESS)
def test_delete_forward_terminates_without_corruption(provider, latex):
    m = make_model(provider, latex, 0)
    for _ in range(len(latex) * 3):
        m.delete()
        assert m.text.count("{") == m.text.count("}")
    assert not m.stale, (latex, m.text, m.error)


def test_deleting_only_script_char_leaves_empty_group(provider):
    m = make_model(provider, "x^2")
    m.backspace()
    assert m.text == "x^{}" and not m.stale
    m.backspace()
    assert m.text == "x"
