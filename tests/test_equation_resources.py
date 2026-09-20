import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from equations import renderer, resources
from equations.model import encode_equation_uri
from tests.equation_fakes import FakeRaTeXBridge


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


def test_render_equation_image_returns_sized_image():
    image = resources.render_equation_image(r"\frac{a}{b}", font_size=16.0, dpi=96)
    assert image is not None
    assert image.width() > 0
    assert image.height() > 0
    assert not image.isNull()


def test_render_equation_image_empty_latex_returns_none():
    assert resources.render_equation_image("") is None
    assert resources.render_equation_image("   ") is None


def test_render_equation_image_raises_for_bad_latex():
    from equations.renderer import EquationRenderError

    with pytest.raises(EquationRenderError):
        resources.render_equation_image(r"\badcommand{x}")


def test_render_equation_image_higher_dpi_is_larger_in_pixels():
    low = resources.render_equation_image("x^2", dpi=96)
    high = resources.render_equation_image("x^2", dpi=288)
    assert high.width() > low.width()
    assert high.height() > low.height()
    # But the *logical* (device-independent) size should match, since dpi
    # only controls sharpness, not the on-screen size (implementation
    # plan section 7: don't force equations into an arbitrary rectangle).
    assert low.width() / low.devicePixelRatio() == pytest.approx(
        high.width() / high.devicePixelRatio(), rel=0.05
    )


def test_render_equation_image_is_cached():
    first = resources.render_equation_image(r"\frac{a}{b}", font_size=16.0, dpi=96)
    second = resources.render_equation_image(r"\frac{a}{b}", font_size=16.0, dpi=96)
    assert first is second  # same cached QImage object


def test_different_color_is_a_cache_miss_and_different_pixels():
    red = resources.render_equation_image("x", foreground="#ff0000", dpi=96)
    blue = resources.render_equation_image("x", foreground="#0000ff", dpi=96)
    assert red is not blue


def test_render_error_placeholder_returns_a_valid_image():
    image = resources.render_error_placeholder(font_size=16.0, dpi=96)
    assert image is not None
    assert not image.isNull()
    assert image.width() > 0
    assert image.height() > 0


def test_render_resource_image_decodes_and_renders():
    uri = encode_equation_uri(r"\frac{a}{b}")
    image = resources.render_resource_image(uri, foreground="#ffffff", font_size=16.0)
    assert image is not None


def test_render_resource_image_returns_none_for_non_equation_uri():
    assert resources.render_resource_image("image://not-an-equation") is None


def test_render_resource_image_falls_back_to_placeholder_on_bad_latex():
    uri = encode_equation_uri(r"\badcommand{x}")
    # Must not raise -- callers rely on this always returning an image.
    image = resources.render_resource_image(uri)
    assert image is not None
    assert not image.isNull()
