"""Invalid LaTeX must never raise and must keep the last good render."""
import pytest

from equations.wysiwyg import EditorModel
from equations.wysiwyg.fake_layout import FakeLayout

from .conftest import make_model, type_seq


def test_invalid_initial_text_does_not_raise(provider):
    m = EditorModel(provider, r"\frac{a")
    assert m.latex() == r"\frac{a"
    assert m.error and not m.has_layout
    assert m.caret_rect() is None
    assert m.hit_test(0.5, 0.5) == len(m.text)


def test_typing_invalid_command_keeps_last_good_render(provider):
    m = make_model(provider, "x")
    # a command still being typed is shown as text (see the pending tests below);
    # once something follows it the LaTeX really is invalid
    type_seq(m, ["\\", "b", "a", "d", "+"])
    assert m.text == "x\\bad+"
    assert m.stale and m.error
    assert m.doc is not None                      # last good layout retained
    assert m.caret_rect() is not None             # caret still drawable


def test_recovers_when_text_becomes_valid(provider):
    m = make_model(provider, "x")
    type_seq(m, list("\\alph") + ["+"])           # \alph+ is not valid
    assert m.stale
    type_seq(m, ["<BS>", "a"])                     # \alpha
    assert not m.stale and m.error is None and not m.pending
    assert m.render_text == r"x\alpha"


def test_edits_while_stale_degrade_to_plain_text(provider):
    m = make_model(provider, "x")
    type_seq(m, ["\\", "q", "+"])
    assert m.stale
    type_seq(m, ["/"])                             # no structure available
    assert m.text == "x\\q+/"
    for _ in range(4):                             # a half-typed command may go in one step
        if m.text == "x":
            break
        m.backspace()
    assert m.text == "x" and not m.stale


def test_navigation_while_stale_does_not_raise(provider):
    m = make_model(provider, "ab")
    type_seq(m, ["\\", "z"])
    for _ in range(5):
        m.move(-1)
    m.move(1, extend=True)
    m.click(0.3, 0.3)
    assert 0 <= m.caret <= len(m.text)
    assert isinstance(m.selection_rects(), list)


def test_provider_exceptions_of_any_type_are_contained():
    class Boom:
        calls = 0

        def __call__(self, latex):
            Boom.calls += 1
            if latex != "":
                raise MemoryError("engine blew up")
            return FakeLayout()(latex)

    m = EditorModel(Boom(), "")
    m.insert_text("a")
    assert m.text == "a" and m.error and not m.has_layout   # no good layout ever existed


def test_garbage_json_is_contained():
    m = EditorModel(lambda t: "not json at all", "a")
    assert m.error and m.latex() == "a"


def test_undo_through_invalid_state(provider):
    m = make_model(provider, "x")
    type_seq(m, ["\\", "b", "a", "d"])
    while m.undo():
        pass
    assert m.text == "x" and not m.stale


def test_command_being_typed_is_visible_not_an_error(real_provider):
    """A lone backslash / half-typed name is drawn as text instead of failing."""
    m = make_model(real_provider, "")
    type_seq(m, ["\\"])
    assert not m.stale and m.error is None and m.pending and not m.is_valid
    assert m.has_layout and "textbackslash" in m.render_text
    type_seq(m, list("alp"))
    assert m.pending and m.caret_rect() is not None
    type_seq(m, ["<TAB>"] if False else [])
    assert m.accept_completion(0)
    assert m.text == r"\alpha" and not m.pending and m.is_valid


def test_command_being_typed_replaced_by_snippet(real_provider):
    m = make_model(real_provider, "x+")
    type_seq(m, list("\\fr"))
    assert m.pending
    assert m.insert_snippet(r"\frac{}{}", len(r"\frac{"))
    assert m.text == r"x+\frac{}{}" and m.caret == len(r"x+\frac{")
