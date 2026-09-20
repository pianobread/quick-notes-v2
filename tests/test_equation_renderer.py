import pytest

from equations import renderer
from equations.renderer import EquationRenderError
from tests.equation_fakes import FakeRaTeXBridge, UnavailableFakeBridge


@pytest.fixture(autouse=True)
def fake_bridge():
    """Point the renderer at the fake bridge for every test in this module,
    and make sure no test leaks its bridge override into another module."""
    renderer.set_bridge_factory(FakeRaTeXBridge)
    yield
    renderer.set_bridge_factory(None)


def test_render_svg_returns_svg_and_parses_dimensions():
    result = renderer.render_svg(r"\frac{a}{b}", font_size=40.0, padding=10.0)
    assert "<svg" in result.svg
    assert result.width > 0
    assert result.height > 0


def test_render_svg_empty_latex_raises():
    with pytest.raises(EquationRenderError):
        renderer.render_svg("")
    with pytest.raises(EquationRenderError):
        renderer.render_svg("   ")


def test_render_svg_bad_latex_raises_equation_render_error():
    with pytest.raises(EquationRenderError):
        renderer.render_svg(r"\badcommand{x}")


def test_render_pdf_returns_bytes():
    pdf_bytes = renderer.render_pdf(r"\frac{a}{b}")
    assert pdf_bytes.startswith(b"%PDF")


def test_render_pdf_bad_latex_raises():
    with pytest.raises(EquationRenderError):
        renderer.render_pdf(r"\badcommand{x}")


def test_is_available_true_with_working_bridge():
    assert renderer.is_available() is True


def test_is_available_false_when_bridge_unavailable():
    renderer.set_bridge_factory(UnavailableFakeBridge)
    assert renderer.is_available() is False


def test_render_svg_raises_clear_error_when_bridge_unavailable():
    renderer.set_bridge_factory(UnavailableFakeBridge)
    with pytest.raises(EquationRenderError):
        renderer.render_svg("x^2")


def test_larger_font_size_produces_larger_dimensions():
    small = renderer.render_svg("x^2", font_size=10.0)
    large = renderer.render_svg("x^2", font_size=80.0)
    assert large.width > small.width
    assert large.height > small.height
