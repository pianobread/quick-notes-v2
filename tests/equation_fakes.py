"""A fake RaTeX bridge used by the equation test suite.

The real bridge (`equations.ratex_bridge.RaTeXBridge`) loads a Windows-only
DLL, so tests inject this fake through `equations.renderer.set_bridge_factory`
instead. It mimics the bridge's `str -> bytes` contract closely enough to
exercise everything above it (dimension parsing, caching, colouring,
error-placeholder fallback, ...) without needing the native library.
"""
from __future__ import annotations


class FakeRaTeXBridge:
    """Deterministic stand-in for the native bridge.

    Any LaTeX containing the literal text "\\badcommand" is treated as a
    parse failure, mirroring how a real malformed-LaTeX error would surface.
    """

    def render_svg(
        self,
        latex: str,
        *,
        display_mode: bool = True,
        font_size: float = 40.0,
        padding: float = 10.0,
    ) -> bytes:
        if "\\badcommand" in latex:
            raise RuntimeError(f"parse error near \\badcommand in {latex!r}")
        width = max(10.0, len(latex) * font_size * 0.6 + padding * 2)
        height = font_size * 1.3 + padding * 2
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}" '
            f'height="{height:.2f}" viewBox="0 0 {width:.2f} {height:.2f}">'
            f'<path fill="#000000" d="M0 0 L{width:.2f} {height:.2f}"/>'
            f"</svg>"
        )
        return svg.encode("utf-8")

    def render_pdf(
        self,
        latex: str,
        *,
        display_mode: bool = True,
        font_size: float = 40.0,
        padding: float = 10.0,
    ) -> bytes:
        if "\\badcommand" in latex:
            raise RuntimeError(f"parse error near \\badcommand in {latex!r}")
        return b"%PDF-1.4 fake-ratex-pdf\n" + latex.encode("utf-8")

    def layout_json(
        self,
        latex: str,
        *,
        display_mode: bool = True,
        font_size: float = 40.0,
        padding: float = 10.0,
    ) -> bytes:
        """Box tree JSON (schema v1) from the pure-Python ``FakeLayout``.

        Same failure contract as the real bridge: malformed LaTeX raises.
        """
        if "\\badcommand" in latex:
            raise RuntimeError(f"parse error near \\badcommand in {latex!r}")
        from equations.wysiwyg.fake_layout import FakeLayout

        return FakeLayout(display_mode).layout_json(
            latex, display_mode=display_mode, font_size=font_size, padding=padding
        )

    supports_layout_json = True


class UnavailableFakeBridge:
    """Simulates the native bridge being unavailable (e.g. non-Windows)."""

    def __init__(self):
        from equations.ratex_bridge import RaTeXUnavailableError

        raise RaTeXUnavailableError("fake: bridge unavailable in this environment")
