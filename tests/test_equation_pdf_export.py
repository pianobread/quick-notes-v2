import pytest

from equations import renderer
from equations.pdf_export import EquationPdfObject, render_equation_pdf_object
from tests.equation_fakes import FakeRaTeXBridge


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    yield
    renderer.set_bridge_factory(None)


def test_render_equation_pdf_object_returns_bytes_and_dimensions():
    result = render_equation_pdf_object(r"\frac{a}{b}")
    assert isinstance(result, EquationPdfObject)
    assert result.pdf_bytes.startswith(b"%PDF")
    assert result.width > 0
    assert result.height > 0
    assert result.latex == r"\frac{a}{b}"
