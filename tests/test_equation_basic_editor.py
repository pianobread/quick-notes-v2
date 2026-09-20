import pytest

from equations import renderer
from equations.basic_editor import convert, validate
from tests.equation_fakes import FakeRaTeXBridge


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    yield
    renderer.set_bridge_factory(None)


def test_convert_delegates_to_basic_syntax_to_latex():
    assert convert("a/b") == r"\frac{a}{b}"
    assert convert(r"\theta") == r"\theta"


def test_validate_true_for_renderable_latex():
    assert validate(r"\frac{a}{b}") is True


def test_validate_false_for_empty_input():
    assert validate("") is False
    assert validate("   ") is False


def test_validate_false_for_unrenderable_latex():
    assert validate(r"\badcommand{x}") is False
