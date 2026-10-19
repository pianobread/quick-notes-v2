"""Basic-syntax -> LaTeX conversion (implementation plan section 5).

The basic equation editor's whole job is to provide a convenient,
forgiving syntax and convert it into real LaTeX -- it never renders
mathematics itself. The resulting LaTeX is handed to RaTeX exactly like
everything else the advanced (visual) editor produces.

Friendly forms understood in addition to plain LaTeX::

    x^2, x_1          already valid LaTeX -- passed through unchanged
    a/b               -> \\frac{a}{b}          (one top-level fraction)
    (a+b)/(c+d)       -> \\frac{a+b}{c+d}
    sqrt(x)           -> \\sqrt{x}
    sqrt[3](x)        -> \\sqrt[3]{x}

Extra spaces are kept, not swallowed: of a run of N spaces the first is just
a separator and each of the other N-1 becomes a visible ``\\;`` space.

Anything that doesn't match one of these friendly forms -- including full
LaTeX commands such as ``\\theta`` -- is left completely untouched, so the
basic editor never prevents someone from typing real LaTeX.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

# Constructs that only really make sense coming out of the advanced
# (visual) editor. Used by `is_representable_as_basic` (plan section 15)
# to decide whether an advanced equation could safely be reopened in the
# basic editor without risking mangling its structure.
_ADVANCED_ONLY_RE = re.compile(
    r"\\begin\{|\\end\{|\\sum|\\prod|\\coprod|\\int|\\oint|\\lim|\\binom|"
    r"\\overrightarrow|\\overleftarrow|\\vec|\\hat|\\widehat|\\left|\\right|"
    r"\\substack|\\underset|\\overset|\\xrightarrow|\\xleftarrow"
)


def basic_syntax_to_latex(text: str) -> str:
    """Convert simplified basic-editor syntax into LaTeX."""
    text = (text or "").strip()
    if not text:
        return ""

    text = _strip_math_delimiters(text)
    text = _convert_sqrt_calls(text)
    text = _convert_top_level_fraction(text)
    text = _preserve_extra_spaces(text.strip())
    return text.strip()


# One typed space is only a separator (LaTeX math mode ignores it, and after
# a command such as ``\alpha`` it just ends the command name). Every
# additional space in a run is real spacing the person asked for, so it is
# turned into ``\;`` (a visible space, ~0.28em) instead of being thrown away.
_EXTRA_SPACES_RE = re.compile(r" {2,}")


def _preserve_extra_spaces(text: str) -> str:
    return _EXTRA_SPACES_RE.sub(lambda m: " " + r"\;" * (len(m.group(0)) - 1), text)


def _strip_math_delimiters(text: str) -> str:
    """Strip a single pair of display-math delimiters, if present.

    Users sometimes paste ``$...$``, ``$$...$$`` or ``\\[...\\]`` around an
    equation out of habit; RaTeX (like the basic and advanced editors)
    expects bare math content, so these are stripped rather than rejected.
    """
    if text.startswith("$$") and text.endswith("$$") and len(text) >= 4:
        return text[2:-2].strip()
    if text.startswith(r"\[") and text.endswith(r"\]") and len(text) >= 4:
        return text[2:-2].strip()
    if text.startswith(r"\(") and text.endswith(r"\)") and len(text) >= 4:
        return text[2:-2].strip()
    if text.startswith("$") and text.endswith("$") and len(text) >= 2:
        return text[1:-1].strip()
    return text


def _convert_sqrt_calls(text: str) -> str:
    """Rewrite bare ``sqrt(x)`` / ``sqrt[n](x)`` calls into ``\\sqrt{x}`` /
    ``\\sqrt[n]{x}``.

    Only a bare, lowercase ``sqrt(`` is rewritten -- ``\\sqrt`` (already
    real LaTeX, with a leading backslash) is left completely alone.
    """
    out = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith("sqrt", i) and (i == 0 or text[i - 1] != "\\"):
            j = i + 4
            index_part = ""
            if j < n and text[j] == "[":
                close = text.find("]", j)
                if close != -1:
                    index_part = text[j + 1 : close]
                    j = close + 1
            if j < n and text[j] == "(":
                body, end = _read_balanced(text, j, "(", ")")
                if body is not None:
                    if index_part:
                        out.append(f"\\sqrt[{index_part}]{{{body}}}")
                    else:
                        out.append(f"\\sqrt{{{body}}}")
                    i = end
                    continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _read_balanced(
    text: str, open_index: int, open_ch: str, close_ch: str
) -> Tuple[Optional[str], int]:
    """Return (contents, index-after-close) for a balanced bracket pair
    starting at ``open_index`` (which must point at ``open_ch``)."""
    depth = 0
    for idx in range(open_index, len(text)):
        if text[idx] == open_ch:
            depth += 1
        elif text[idx] == close_ch:
            depth -= 1
            if depth == 0:
                return text[open_index + 1 : idx], idx + 1
    return None, len(text)


def _convert_top_level_fraction(text: str) -> str:
    fraction = _top_level_fraction(text)
    if fraction is None:
        return text
    numerator, denominator = fraction
    numerator = _strip_wrapping_parens(numerator)
    denominator = _strip_wrapping_parens(denominator)
    return rf"\frac{{{numerator}}}{{{denominator}}}"


def _strip_wrapping_parens(text: str) -> str:
    """Strip a single redundant pair of parentheses wrapping the whole
    expression, e.g. "(a+b)" -> "a+b", but leave "(a+b)(c+d)" alone."""
    if not (text.startswith("(") and text.endswith(")")):
        return text
    depth = 0
    for index, char in enumerate(text):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0 and index != len(text) - 1:
                return text  # the opening paren closes before the end
    return text[1:-1]


def _top_level_fraction(text: str) -> Optional[Tuple[str, str]]:
    """Return (numerator, denominator) for a single top-level ``/`` split,
    or None if there isn't exactly one (so ``a/b/c`` and URL-ish text are
    left alone)."""
    depth = 0
    slash_index = -1
    for index, char in enumerate(text):
        if char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
            if depth < 0:
                return None
        elif char == "/" and depth == 0:
            if slash_index != -1:  # more than one top-level slash
                return None
            slash_index = index

    if depth != 0 or slash_index <= 0 or slash_index >= len(text) - 1:
        return None

    numerator = text[:slash_index].strip()
    denominator = text[slash_index + 1 :].strip()
    if not numerator or not denominator:
        return None

    # Only convert a slash that looks like a mathematical expression, so
    # things like "http://..." are never mistaken for a fraction.
    if any(c in text for c in ":\\") and not any(c in text for c in "^_{}()[]"):
        return None
    return numerator, denominator


def is_representable_as_basic(latex: str) -> bool:
    """Heuristic used by the basic <-> advanced conversion (plan section 15).

    Returns True only when ``latex`` looks simple enough that it could
    plausibly have come out of the basic editor (no environments,
    matrices, big operators, vectors, and so on). This is deliberately
    conservative: when unsure, the answer is "no" and the equation stays
    an advanced equation rather than risk destroying its structure.
    """
    if not latex or not latex.strip():
        return True
    return _ADVANCED_ONLY_RE.search(latex) is None
