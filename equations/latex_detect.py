r"""Find LaTeX math in plain text (pasted text, selected text) and write it back out.

``split_math(text)`` cuts a string into ``Segment`` pieces: plain ``text`` and math
(``inline`` or ``display``) with the delimiters stripped. Each math piece carries a
confidence:

``certain``    ``$$..$$``  ``\[..\]``  ``\(..\)``  ``\begin{equation|align|...}``,
               fenced blocks tagged latex/tex/math, ``$..$`` that does not look like money
``likely``     ``[\ .. \]`` (``\[ .. \]`` after a chat app ate the backslashes) and a line
               that is only ``[ latex ]``
``heuristic``  a whole line made of LaTeX commands or ``x^{2}``-style scripts

Nothing here renders anything: callers pass a ``validator`` (does RaTeX accept this?) and
a piece that fails it stays plain text, so a wrong guess costs nothing.

``wrap_latex`` is the reverse direction, used when copying: how an equation is written
into plain text (``$..$``, ``\(..\)``, bare, fenced).
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from typing import Callable, List, Optional

from equations.latex_commands import COMMON_COMMANDS, OTHER_COMMANDS

MAX_DETECT_CHARS = 200_000

TEXT, INLINE, DISPLAY = "text", "inline", "display"
CERTAIN, LIKELY, HEURISTIC = "certain", "likely", "heuristic"
CONFIDENCE_ORDER = {CERTAIN: 3, LIKELY: 2, HEURISTIC: 1}


@dataclass(frozen=True)
class Segment:
    kind: str                    # "text" | "inline" | "display"
    text: str                    # text: the characters; math: the bare LaTeX
    confidence: str = CERTAIN    # math only
    raw: str = ""                # math only: the source text with its delimiters

    @property
    def is_math(self) -> bool:
        return self.kind != TEXT


_ENVIRONMENTS = "equation|align|gather|multline|eqnarray|flalign|displaymath|math"

_PATTERN = re.compile(
    r"(?P<fence>```[ \t]*(?:latex|tex|math)[ \t]*\r?\n(?P<fence_body>.*?)\r?\n?```)"
    r"|(?P<dd>\$\$(?P<dd_body>.+?)\$\$)"
    r"|(?P<br>\\\[(?P<br_body>.+?)\\\])"
    r"|(?P<env>\\begin\{(?P<env_name>" + _ENVIRONMENTS + r")(?P<env_star>\*?)\}(?P<env_body>.+?)"
    r"\\end\{(?P=env_name)(?P=env_star)\})"
    r"|(?P<pa>\\\((?P<pa_body>.+?)\\\))"
    r"|(?P<odd>\[\\[ \t]+(?P<odd_body>.+?)[ \t]+\\\])"
    r"|(?P<bline>^[ \t]*\[[ \t]*(?P<bline_body>[^\[\]\n]+?)[ \t]*\][ \t]*$)"
    r"|(?P<d>(?<![\\$])\$(?![\s$])(?P<d_body>[^$\n]+?)(?<![\s\\])\$(?![\d$]))",
    re.DOTALL | re.MULTILINE,
)

_NUMERIC_BODY = re.compile(r"[\d.,\s]+")
_ALL_COMMANDS = {c for c in COMMON_COMMANDS} | {c for c in OTHER_COMMANDS}
_COMMAND_RE = re.compile(r"\\([A-Za-z]+)")
_SCRIPT_RE = re.compile(r"[A-Za-z0-9)\]}]\s*[\^_]\s*(?:\{[^{}]+\}|[A-Za-z0-9])")
_WORD_RE = re.compile(r"[A-Za-z]{4,}")
_STRIP_IN_ENV = re.compile(r"\\(?:label\{[^{}]*\}|nonumber|notag)")


def _known_commands(text: str) -> List[str]:
    return [m.group(0) for m in _COMMAND_RE.finditer(text) if m.group(0) in _ALL_COMMANDS]


def _looks_like_latex(text: str) -> bool:
    """A bracketed line such as ``[ x^2 ]`` is only math if it has math in it ("[1]" is not)."""
    return bool(_known_commands(text)) or bool(_SCRIPT_RE.search(text)) or bool(
        re.search(r"\\[A-Za-z]+\s*\{", text))


def _braces_balanced(text: str) -> bool:
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _line_is_math(line: str) -> bool:
    """Heuristic: the whole line is LaTeX, not a sentence that mentions some."""
    s = line.strip()
    if len(s) < 3 or not _braces_balanced(s):
        return False
    without_commands = re.sub(r"\\text\{[^{}]*\}|\\mathrm\{[^{}]*\}", " ", s)
    without_commands = _COMMAND_RE.sub(" ", without_commands)
    if len(_WORD_RE.findall(without_commands)) > 0 and not _known_commands(s):
        return False
    if len(_WORD_RE.findall(without_commands)) > 1:
        return False                      # prose with a command in it
    if _known_commands(s):
        return True
    return bool(_SCRIPT_RE.search(s)) and not re.search(r"[.!?]\s*$", s) and "  " not in s


def _normalise_environment(name: str, star: str, body: str) -> str:
    body = _STRIP_IN_ENV.sub("", body).strip()
    if name in ("align", "eqnarray", "flalign"):
        return f"\\begin{{aligned}}{body}\\end{{aligned}}"
    if name in ("gather", "multline"):
        return f"\\begin{{gathered}}{body}\\end{{gathered}}"
    return body


def _segment_from_match(m: "re.Match[str]") -> Optional[Segment]:
    raw = m.group(0)
    if m.group("fence") is not None:
        return Segment(DISPLAY, m.group("fence_body").strip(), CERTAIN, raw)
    if m.group("dd") is not None:
        return Segment(DISPLAY, m.group("dd_body").strip(), CERTAIN, raw)
    if m.group("br") is not None:
        return Segment(DISPLAY, m.group("br_body").strip(), CERTAIN, raw)
    if m.group("env") is not None:
        body = _normalise_environment(m.group("env_name"), m.group("env_star"), m.group("env_body"))
        return Segment(DISPLAY, body, CERTAIN, raw)
    if m.group("pa") is not None:
        return Segment(INLINE, m.group("pa_body").strip(), CERTAIN, raw)
    if m.group("odd") is not None:
        return Segment(DISPLAY, m.group("odd_body").strip(), LIKELY, raw)
    if m.group("bline") is not None:
        body = m.group("bline_body").strip()
        if not _looks_like_latex(body):
            return None
        stripped = raw.strip()
        return Segment(DISPLAY, body, LIKELY, stripped)
    body = m.group("d_body")
    if _NUMERIC_BODY.fullmatch(body):
        return None
    return Segment(INLINE, body.strip(), CERTAIN, raw)


def _heuristic_split(text: str) -> List[Segment]:
    """Find whole lines of LaTeX inside plain text."""
    out: List[Segment] = []
    pending: List[str] = []

    def flush() -> None:
        if pending:
            out.append(Segment(TEXT, "".join(pending)))
            pending.clear()

    for line in text.splitlines(keepends=True):
        if _line_is_math(line):
            flush()
            out.append(Segment(DISPLAY, line.strip(), HEURISTIC, line.strip()))
            tail = line[len(line.rstrip("\r\n")):]
            if tail:
                out.append(Segment(TEXT, tail))
        else:
            pending.append(line)
    flush()
    return out


def _merge_text(segments: List[Segment]) -> List[Segment]:
    merged: List[Segment] = []
    for seg in segments:
        if seg.kind == TEXT and not seg.text:
            continue
        if seg.kind == TEXT and merged and merged[-1].kind == TEXT:
            merged[-1] = Segment(TEXT, merged[-1].text + seg.text)
        else:
            merged.append(seg)
    return merged


def split_math(
    text: str,
    validator: Optional[Callable[[str], bool]] = None,
    *,
    heuristic: bool = True,
) -> List[Segment]:
    """Cut ``text`` into text and math segments (see the module docstring).

    ``validator(latex) -> bool`` is asked about every math piece; one it rejects goes
    back to being plain text (its original characters). ``heuristic=False`` skips the
    whole-line guesses.
    """
    text = text or ""
    if not text or len(text) > MAX_DETECT_CHARS:
        return [Segment(TEXT, text)] if text else []

    pieces: List[Segment] = []
    pos = 0
    for m in _PATTERN.finditer(text):
        seg = _segment_from_match(m)
        if seg is None:
            continue
        start, end = m.start(), m.end()
        if m.group("bline") is not None:      # keep the surrounding indentation as text
            whole = m.group(0)
            start += len(whole) - len(whole.lstrip())
            end -= len(whole) - len(whole.rstrip())
        if start > pos:
            before = text[pos:start]
            pieces.extend(_heuristic_split(before) if heuristic else [Segment(TEXT, before)])
        pieces.append(seg)
        pos = end
    if pos < len(text):
        rest = text[pos:]
        pieces.extend(_heuristic_split(rest) if heuristic else [Segment(TEXT, rest)])

    if validator is not None:
        checked: List[Segment] = []
        for seg in pieces:
            if seg.is_math and not (seg.text and validator(seg.text)):
                checked.append(Segment(TEXT, seg.raw or seg.text))
            else:
                checked.append(seg)
        pieces = checked
    return _merge_text(pieces)


def math_segments(segments: List[Segment], min_confidence: str = HEURISTIC) -> List[Segment]:
    need = CONFIDENCE_ORDER[min_confidence]
    return [s for s in segments if s.is_math and CONFIDENCE_ORDER[s.confidence] >= need]


def extract_latex(text: str, validator: Optional[Callable[[str], bool]] = None) -> Optional[str]:
    """The bare LaTeX when ``text`` is one single equation (with or without delimiters),
    else None. Used to clean up a paste into an equation field and to convert a selection."""
    stripped = (text or "").strip()
    if not stripped:
        return None
    segments = [s for s in split_math(stripped, validator) if not (s.kind == TEXT and not s.text.strip())]
    if len(segments) == 1 and segments[0].is_math:
        return segments[0].text
    return None


def make_renderer_validator() -> Callable[[str], bool]:
    """A validator that asks RaTeX (cached per LaTeX string)."""
    from equations import renderer

    @functools.lru_cache(maxsize=2048)
    def check(latex: str) -> bool:
        try:
            renderer.render_svg(latex, quiet=True)
            return True
        except Exception:  # noqa: BLE001 - any failure means "not renderable"
            return False

    return check


# ---- writing equations into plain text (copy) --------------------------------------------

COPY_FORMATS = ("dollar", "paren", "bare", "fenced")


def wrap_latex(latex: str, display: bool, style: str = "dollar") -> str:
    """``latex`` as plain text. ``display`` is True for an equation alone on its line."""
    latex = (latex or "").strip()
    if style == "bare":
        return latex
    if style == "fenced":
        return f"```latex\n{latex}\n```" if display else f"`{latex}`"
    if style == "paren":
        return f"\\[{latex}\\]" if display else f"\\({latex}\\)"
    return f"$${latex}$$" if display else f"${latex}$"
