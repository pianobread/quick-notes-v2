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
    good_doc = m.doc
    type_seq(m, ["\\", "b", "a", "d"])
    assert m.text == "x\\bad"
    assert m.stale and m.error
    assert m.doc is good_doc                      # last good layout retained
    assert m.render_text == "x"
    assert m.caret_rect() is not None             # caret still drawable


def test_recovers_when_text_becomes_valid(provider):
    m = make_model(provider, "x")
    type_seq(m, list("\\alph"))                    # \alph is not a command
    assert m.stale
    type_seq(m, ["a"])                             # \alpha
    assert not m.stale and m.error is None
    assert m.render_text == r"x\alpha"


def test_edits_while_stale_degrade_to_plain_text(provider):
    m = make_model(provider, "x")
    type_seq(m, ["\\", "q"])
    assert m.stale
    type_seq(m, ["/"])                             # no structure available
    assert m.text == "x\\q/"
    type_seq(m, ["<BS>", "<BS>", "<BS>"])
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
