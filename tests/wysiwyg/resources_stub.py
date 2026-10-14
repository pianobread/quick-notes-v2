"""Stand-in for ``equations/resources.py`` when the host app's module is absent.

The widget imports ``POINTS_TO_PIXELS, REFERENCE_EM, VectorEquation,
_REFERENCE_PADDING, equation_vector`` from it. The stand-in builds the vector
from ``equations.renderer.render_svg`` and sizes it from the **viewBox** (never
the SVG's ``pt`` width/height). It is only for tests and CI sandboxes; the real
app uses its own, cached ``equation_vector``.
"""
from __future__ import annotations

import re
import sys
import types


def install() -> str:
    try:
        import equations.resources  # noqa: F401
        return "real"
    except ImportError:
        pass
    from PySide6.QtCore import QByteArray
    from PySide6.QtSvg import QSvgRenderer
    from equations import renderer
    import equations

    mod = types.ModuleType("equations.resources")
    mod.REFERENCE_EM = 40.0
    mod._REFERENCE_PADDING = 10.0
    mod.POINTS_TO_PIXELS = 96.0 / 72.0

    class VectorEquation:
        def __init__(self, rend, w, h):
            self.renderer, self.width, self.height = rend, w, h

    def equation_vector(latex, color):
        res = renderer.render_svg(latex, font_size=mod.REFERENCE_EM, padding=mod._REFERENCE_PADDING)
        svg = res.svg
        m = re.search(r'viewBox="[\d.\-]+ [\d.\-]+ ([\d.]+) ([\d.]+)"', svg)
        w, h = float(m.group(1)), float(m.group(2))
        return VectorEquation(QSvgRenderer(QByteArray(svg.encode("utf-8"))), w, h)

    mod.VectorEquation, mod.equation_vector = VectorEquation, equation_vector
    sys.modules["equations.resources"] = mod
    equations.resources = mod
    return "stub"
