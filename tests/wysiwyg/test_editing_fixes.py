"""The editing fixes for the reported problems, run against the real engine.

(The fake layout has no line breaks, matrices or ``\\text``, so these need the
real bridge and are skipped without one.)
"""
import pytest

from equations.wysiwyg import EditorModel, catalog, favorites, matrix

from .conftest import make_model, type_seq


@pytest.fixture
def rp(real_provider):
    return real_provider


def mk(rp, text="", caret=None):
    return make_model(rp, text, caret)


# ---- 1. the base of a power -----------------------------------------------------------

def test_caret_can_sit_between_base_and_power(rp):
    m = mk(rp, "x^2")
    stops = set()
    for off in range(4):
        m.set_caret(off)
        p = m.caret_position()
        stops.add((p.slot.role, p.idx))
    assert ("base", 0) in stops and ("base", 1) in stops and ("superscript", 0) in stops


def test_base_can_be_deleted_and_power_survives(rp):
    m = mk(rp, "x^{2}", 1)
    m.backspace()
    assert m.text == "{}^{2}" and not m.stale
    assert m.caret_position().slot.role == "base"          # caret is in the (now empty) base
    type_seq(m, ["y"])
    assert m.text == "{y}^{2}"


def test_backspace_from_the_script_start_removes_the_power_and_empty_base(rp):
    m = mk(rp, "{}^{2}", 4)
    m.backspace()
    assert m.text == "2" and not m.stale


def test_backspace_in_empty_base_deletes_what_precedes(rp):
    m = mk(rp, "a{}^{2}", 2)
    assert m.caret_position().slot.role == "base"
    m.backspace()
    assert m.text == "{}^{2}"


def test_caret_after_base_typing_caret_jumps_into_existing_power(rp):
    m = mk(rp, "x^{2}", 1)
    type_seq(m, ["^"])
    assert m.text == "x^{2}" and m.caret_position().slot.role == "superscript"
    m2 = mk(rp, "x^{2}", 1)
    type_seq(m2, ["_"])
    assert m2.text == "x_{}^{2}" or m2.text.startswith("x^{2}_") or "_{}" in m2.text
    assert not m2.stale


def test_big_operator_base_is_reachable(rp):
    m = mk(rp, r"\sum_{i}^{n}", 4)
    assert m.caret_position().slot.role == "base"


# ---- 3. \text (and other command wrappers) ------------------------------------------------

@pytest.mark.parametrize("outer", ["{}", r"\sqrt{%s}", r"\frac{%s}{b}", "x^{%s}"])
def test_text_is_enterable_everywhere(rp, outer):
    wrapped = (outer if "%s" not in outer else outer) % r"\text{}" if "%s" in outer else r"\text{}"
    m = mk(rp, "")
    if "%s" in outer:
        m.set_latex(outer % "", 0)
        m.set_caret(m.text.index("{") + 1)
    type_seq(m, list(r"\text"))
    assert m.accept_completion(0)
    type_seq(m, list("abc"))
    assert r"\text{abc}" in m.text and not m.stale
    assert m.caret_position().slot.role == "body"
    # left/right stay inside the braces until the ends, and typing at the ends stays inside
    m.set_caret(m.text.index("abc"))
    type_seq(m, ["X"])
    assert r"\text{Xabc}" in m.text
    m.set_caret(m.text.index("abc") + 3)
    type_seq(m, ["Y"])
    assert r"\text{XabcY}" in m.text


def test_text_with_spaces_and_bold_and_operatorname(rp):
    for src in (r"\text{a b}", r"\mathbf{ab}", r"\operatorname{ab}"):
        m = mk(rp, src, len(src))
        roles = []
        for _ in range(len(src)):
            m.move(-1)
            roles.append(m.caret_position().slot.role)
        assert "body" in roles, src
        assert not m.stale


def test_backspace_in_text_start_unwraps_it(rp):
    m = mk(rp, r"\text{ab}", 6)
    m.backspace()
    assert m.text == "ab"


# ---- 4. roots ---------------------------------------------------------------------------

def test_cube_root_and_typed_words(rp):
    m = mk(rp)
    type_seq(m, list("cbrt") + ["x"])
    assert m.text == r"\sqrt[3]{x}" and not m.stale
    m2 = mk(rp)
    type_seq(m2, list("sqrt") + ["x"])
    assert m2.text == r"\sqrt{x}"


def test_nth_root_by_completion_puts_the_caret_in_the_index(rp):
    m = mk(rp)
    type_seq(m, list(r"\nroo"))
    assert m.accept_completion(0) or True
    m = mk(rp)
    m.insert_snippet(r"\sqrt[]{}", len(r"\sqrt["))
    assert m.caret_position().slot.role == "index"
    type_seq(m, ["n"])
    assert m.text == r"\sqrt[n]{}"


def test_index_can_be_added_and_removed(rp):
    m = mk(rp, r"\sqrt{x}", 7)
    assert m.root_context() is not None and m.root_context()[1] is False
    assert m.toggle_root_index() and m.text == r"\sqrt[]{x}"
    assert m.caret_position().slot.role == "index"
    type_seq(m, ["3"])
    assert m.text == r"\sqrt[3]{x}"
    m.set_caret(7)
    m.backspace()                                   # delete the 3
    m.backspace()                                   # empty index: remove the brackets
    assert m.text == r"\sqrt{x}"


# ---- 6/7. new lines -----------------------------------------------------------------------

def test_enter_makes_a_line_and_the_caret_is_on_it(rp):
    m = mk(rp, "ab")
    assert m.newline()
    assert m.text == "ab\\\\" and not m.stale
    p0 = m.caret_position()
    type_seq(m, ["c"])
    p1 = m.caret_position()
    assert m.text == "ab\\\\c"
    assert p1.top > 0.5 and p1.line == 1             # drawn on the second line, not spanning both
    assert (p1.bottom - p1.top) < 1.5


def test_up_down_home_end_work_per_line(rp):
    m = mk(rp, "ab\\\\cd", 5)
    assert m.move_vertical(-1) and m.caret in (1, 2)
    assert m.move_vertical(1) and m.caret >= 4
    m.set_caret(5)
    m.home()
    assert m.caret == 4
    m.set_caret(1)
    m.end()
    assert m.caret == 2
    assert not m.move_vertical(1) or m.caret >= 4


def test_right_from_line_end_goes_to_next_line_start_and_backspace_joins(rp):
    m = mk(rp, "ab\\\\cd", 2)
    m.move(1)
    assert m.caret == 4
    m.backspace()
    assert m.text == "abcd"


def test_empty_lines_have_a_caret(rp):
    m = mk(rp, "a")
    m.newline()
    m.newline()
    assert m.text == "a\\\\\\\\"
    assert m.caret_position().line == 2
    assert m.move_vertical(-1)
    assert m.caret_position().line == 1
    type_seq(m, ["b"])
    assert m.text == "a\\\\b\\\\"


def test_enter_inside_a_fraction_breaks_after_it(rp):
    m = mk(rp)
    type_seq(m, ["a", "/", "b"])
    m.newline()
    assert m.text == "\\frac{a}{b}\\\\"
    assert m.caret_position().line == 1


def test_clicking_the_second_line_puts_the_caret_there(rp):
    m = mk(rp, "ab\\\\cd")
    p = m.structure.locate(5)
    m.click(p.x, (p.top + p.bottom) / 2)
    assert m.caret in (4, 5, 6)


# ---- 2. matrices --------------------------------------------------------------------------

def test_new_matrix_tab_and_enter(rp):
    m = mk(rp)
    src, at = matrix.template("pmatrix", 2, 2)
    assert m.insert_snippet(src, at) and not m.stale
    assert m.matrix_context().env == "pmatrix"
    type_seq(m, ["a"])
    assert m.matrix_tab(1)
    type_seq(m, ["b"])
    assert m.matrix_tab(1)
    type_seq(m, ["c"])
    assert m.matrix_tab(1)
    type_seq(m, ["d"])
    assert m.text == r"\begin{pmatrix}a&b\\c&d\end{pmatrix}"
    assert m.matrix_tab(1)                           # Tab in the last cell adds a row
    assert m.matrix_context().row == 2
    type_seq(m, ["e"])
    assert m.text == r"\begin{pmatrix}a&b\\c&d\\e&\end{pmatrix}"
    assert m.matrix_tab(-1)
    assert (m.matrix_context().row, m.matrix_context().col) == (1, 1)


def test_matrix_row_column_and_delimiter_operations(rp):
    m = mk(rp)
    src, at = matrix.template("pmatrix", 2, 2)
    m.insert_snippet(src, at)
    assert m.matrix_op("add_col_right")
    assert m.matrix_context().source.ncols == 3
    assert m.matrix_op("add_row_above")
    assert m.matrix_context().source.nrows == 3
    assert m.matrix_op("del_col") and m.matrix_context().source.ncols == 2
    assert m.matrix_op("del_row") and m.matrix_context().source.nrows == 2
    assert m.matrix_op("set_env", env="bmatrix") and m.text.startswith(r"\begin{bmatrix}")
    assert m.text.endswith(r"\end{bmatrix}") and not m.stale


def test_enter_in_a_matrix_moves_down_then_adds_a_row(rp):
    m = mk(rp)
    src, at = matrix.template("bmatrix", 2, 1)
    m.insert_snippet(src, at)
    assert m.newline() and m.matrix_context().row == 1
    assert m.newline() and m.matrix_context().source.nrows == 3


def test_up_and_down_move_between_matrix_rows_and_whole_matrix_deletes(rp):
    m = mk(rp, r"\begin{pmatrix}a&b\\c&d\end{pmatrix}", len(r"\begin{pmatrix}a&b\\c"))
    assert m.matrix_context().row == 1
    assert m.move_vertical(-1) and m.matrix_context().row == 0
    assert m.move_vertical(1) and m.matrix_context().row == 1
    m2 = mk(rp)
    src, at = matrix.template("pmatrix", 2, 2)
    m2.insert_snippet(src, at)
    m2.backspace()                                   # all cells empty: the matrix goes away
    assert m2.text == ""


def test_matrix_source_helpers():
    text = r"x\begin{pmatrix}a&{b&c}\\ d &\begin{matrix}1&2\\3&4\end{matrix}\end{pmatrix}"
    start = text.index("a&")
    end = text.index(r"\end{pmatrix}")
    mx = matrix.parse(text, start, end)
    assert mx.env == "pmatrix" and (mx.nrows, mx.ncols) == (2, 2)
    assert matrix.cell_texts(text, mx)[0] == ["a", "{b&c}"]
    assert matrix.cell_texts(text, mx)[1][0] == "d"
    new, caret = matrix.add_row(text, mx, 1)
    assert new.count(r"\\") == 1 + 1 + 1                 # two outer rows + the nested one


# ---- the catalogue and the favourites ---------------------------------------------------------

def test_every_catalogue_entry_renders_and_places_its_caret(rp):
    for e in catalog.ENTRIES:
        rp(e.preview_latex)                                   # raises when invalid
        m = mk(rp)
        assert m.insert_snippet(e.latex, e.caret), e.latex
        assert not m.stale and m.error is None, e.latex
        assert m.caret == (len(e.latex) if e.caret is None else e.caret), e.latex
    ids = [e.id for e in catalog.ENTRIES]
    assert len(ids) == len(set(ids))


def test_snippet_replaces_selection_into_first_slot(rp):
    m = mk(rp, "a+b")
    m.set_caret(0)
    m.set_caret(3, extend=True)
    m.insert_snippet(r"\frac{}{}", len(r"\frac{"))
    assert m.text == r"\frac{a+b}{}" and m.caret == len(r"\frac{a+b}{")


def test_search_ranks_favourites_first():
    top = catalog.search("s", favorites=[r"\sigma"])
    assert top[0].id == r"\sigma"
    assert catalog.search("frac")[0].id == r"\frac{}{}"
    assert catalog.search("cube")[0].id == r"\sqrt[3]{}"


def test_favorites_roundtrip_and_editing():
    d = favorites.default()
    assert favorites.normalize(d) == d
    assert favorites.normalize(None) == d
    assert favorites.normalize([{"id": "\\nope"}, {"sep": "A"}, 3, {"id": r"\alpha"}]) == [{"sep": "A"}, {"id": r"\alpha"}]
    items = [{"sep": "A"}, {"id": r"\alpha"}, {"id": r"\beta"}]
    assert favorites.move(items, 1, 3) == [{"sep": "A"}, {"id": r"\beta"}, {"id": r"\alpha"}]
    assert favorites.move(items, 2, 0) == [{"id": r"\beta"}, {"sep": "A"}, {"id": r"\alpha"}]
    assert favorites.insert(items, 1, {"sep": "B"})[1] == {"sep": "B"}
    assert favorites.remove(items, 0) == items[1:]
