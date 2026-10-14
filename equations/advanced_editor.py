"""Advanced equation editor support (implementation plan sections 6, 15).

The visual editor itself is :mod:`equations.wysiwyg` (hosted by
``ui.advanced_equation_dialog``); it needs Qt widgets, so it lives apart from
this module. What stays here needs no live widget: the advanced -> basic
conversion check (section 15).

Whatever the advanced editor does, the only thing that crosses back into the
rest of Quick Notes is a LaTeX string.
"""
from __future__ import annotations

from typing import Optional

from .latex import is_representable_as_basic


def try_convert_to_basic(latex: str) -> Optional[str]:
    """Attempt the advanced -> basic conversion from implementation plan
    section 15.

    LaTeX is the single canonical representation, so "converting" never
    rewrites the string -- it only decides whether it is safe to reopen in
    the basic editor. Returns ``latex`` unchanged if so, or None if the
    equation should stay an advanced equation rather than risk destroying
    its structure.
    """
    if is_representable_as_basic(latex):
        return latex
    return None
