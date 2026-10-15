"""Matrix (``\\begin{pmatrix} ... \\end{pmatrix}``) editing on the LaTeX source.

Qt-free.  The visual editor finds the matrix through the layout structure; the
operations here work on the *source*: they cut the environment body into rows
and cells (``&`` and ``\\\\`` at brace/environment depth 0), change the grid and
write the body back in a tidy form, returning the new text and where the caret
should land.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

#: (environment, label) offered to the user, in menu order
MATRIX_KINDS = [
    ("pmatrix", "Parentheses  ( )"),
    ("bmatrix", "Brackets  [ ]"),
    ("Bmatrix", "Braces  { }"),
    ("vmatrix", "Bars  | |"),
    ("Vmatrix", "Double bars  ‖ ‖"),
    ("matrix", "No delimiters"),
    ("cases", "Cases  {"),
]
MATRIX_ENVS = {name for name, _ in MATRIX_KINDS}

_BEGIN_RE = re.compile(r"\\begin\{([A-Za-z]+\*?)\}\s*$")


@dataclass
class MatrixSource:
    env: str
    begin: int          # start of ``\begin{env}``
    body: Tuple[int, int]
    end: int            # just after ``\end{env}``
    rows: List[List[Tuple[int, int]]]   # source range of each cell (raw, untrimmed)

    @property
    def nrows(self) -> int:
        return len(self.rows)

    @property
    def ncols(self) -> int:
        return max((len(r) for r in self.rows), default=0)


def split_cells(text: str, start: int, end: int) -> List[List[Tuple[int, int]]]:
    """Rows of cell ranges of the body ``text[start:end]``."""
    rows: List[List[Tuple[int, int]]] = [[]]
    depth = env = 0
    cell = start
    i = start
    while i < end:
        c = text[i]
        if c == "\\":
            if text.startswith("\\\\", i):
                if depth == 0 and env == 0:
                    rows[-1].append((cell, i))
                    rows.append([])
                    cell = i + 2
                i += 2
                continue
            m = re.match(r"\\(begin|end)\b", text[i:end])
            if m:
                env += 1 if m.group(1) == "begin" else -1
                i += m.end()
                continue
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == "&" and depth == 0 and env == 0:
            rows[-1].append((cell, i))
            cell = i + 1
        i += 1
    rows[-1].append((cell, end))
    return rows


def parse(text: str, body_start: int, body_end: int) -> Optional[MatrixSource]:
    """The matrix whose body is ``text[body_start:body_end]``."""
    m = _BEGIN_RE.search(text[:body_start])
    if m is None or m.group(1) not in MATRIX_ENVS:
        return None
    env = m.group(1)
    tail = re.match(r"\s*\\end\{" + re.escape(env) + r"\}", text[body_end:])
    if tail is None:
        return None
    return MatrixSource(env=env, begin=m.start(), body=(body_start, body_end),
                        end=body_end + tail.end(), rows=split_cells(text, body_start, body_end))


def cell_texts(text: str, mx: MatrixSource) -> List[List[str]]:
    return [[text[a:b].strip() for a, b in row] for row in mx.rows]


def _build(env: str, grid: List[List[str]], at: Tuple[int, int]) -> Tuple[str, int]:
    """``(source, caret)`` for a grid; the caret is placed at the start of cell ``at``."""
    head = "\\begin{" + env + "}"
    out, caret = head, len(head)
    for r, row in enumerate(grid):
        if r:
            out += "\\\\"
        for c, cell in enumerate(row):
            if c:
                out += "&"
            if (r, c) == at:
                caret = len(out)
            out += cell
    out += "\\end{" + env + "}"
    return out, caret


def _pad(grid: List[List[str]]) -> List[List[str]]:
    n = max((len(r) for r in grid), default=0)
    return [r + [""] * (n - len(r)) for r in grid]


def template(env: str, rows: int, cols: int) -> Tuple[str, int]:
    """A fresh empty ``rows x cols`` matrix and the caret offset inside its first cell."""
    rows, cols = max(1, rows), max(1, cols)
    return _build(env, [[""] * cols for _ in range(rows)], (0, 0))


def _apply(text: str, mx: MatrixSource, grid: List[List[str]], at: Tuple[int, int]) -> Tuple[str, int]:
    src, caret = _build(mx.env, _pad(grid), at)
    return text[:mx.begin] + src + text[mx.end:], mx.begin + caret


def add_row(text: str, mx: MatrixSource, row: int, after: bool = True, col: int = 0) -> Tuple[str, int]:
    grid = _pad(cell_texts(text, mx))
    at = row + 1 if after else row
    grid.insert(at, [""] * mx.ncols)
    return _apply(text, mx, grid, (at, min(col, mx.ncols - 1)))


def add_col(text: str, mx: MatrixSource, col: int, after: bool = True, row: int = 0) -> Tuple[str, int]:
    grid = _pad(cell_texts(text, mx))
    at = col + 1 if after else col
    for r in grid:
        r.insert(at, "")
    return _apply(text, mx, grid, (min(row, len(grid) - 1), at))


def del_row(text: str, mx: MatrixSource, row: int, col: int = 0) -> Optional[Tuple[str, int]]:
    grid = _pad(cell_texts(text, mx))
    if len(grid) <= 1:
        return None
    del grid[row]
    return _apply(text, mx, grid, (min(row, len(grid) - 1), min(col, len(grid[0]) - 1)))


def del_col(text: str, mx: MatrixSource, col: int, row: int = 0) -> Optional[Tuple[str, int]]:
    grid = _pad(cell_texts(text, mx))
    if not grid or len(grid[0]) <= 1:
        return None
    for r in grid:
        del r[col]
    return _apply(text, mx, grid, (min(row, len(grid) - 1), min(col, len(grid[0]) - 1)))


def set_env(text: str, mx: MatrixSource, env: str) -> Tuple[str, int]:
    """Switch the delimiters; the caret offset shift is returned as the second item
    (the part before the body moved by ``len(new) - len(old)``)."""
    old_b, old_e = "\\begin{" + mx.env + "}", "\\end{" + mx.env + "}"
    new_b, new_e = "\\begin{" + env + "}", "\\end{" + env + "}"
    body = text[mx.begin + len(old_b):mx.end - len(old_e)]
    return text[:mx.begin] + new_b + body + new_e + text[mx.end:], len(new_b) - len(old_b)
