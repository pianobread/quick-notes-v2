"""Qt-free state of the structural equation editor.

``EditorModel`` owns the LaTeX text, the caret/selection (raw source offsets),
the undo history and the *last good* layout.  It talks to the layout engine
only through a ``layout_provider(latex) -> json`` callable, so tests drive it
with :class:`fake_layout.FakeLayout` or with canned JSON, and the widget plugs
in ``renderer.render_layout``.

Rendering text vs. model text
-----------------------------
Empty slots (``\\frac{}{}``) would collapse to nothing, leaving nothing to
click.  The model therefore lays out a *render text* in which every empty slot
holds ``\\phantom{0}``; all source ranges are mapped back to model offsets
(:func:`layout.remap_ranges`) so everything above this class only ever sees
offsets into the real text.

Invalid LaTeX never raises: the layout is kept from the last good state,
``stale`` is set and edits degrade to plain text editing until the text is
valid again.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple, Union

from . import catalog, editing, matrix, symbols
from .editing import Edit, Move
from .layout import LayoutDoc, parse_layout, remap_ranges
from .structure import Position, Selection, Structure, build_structure, scan_line_breaks

logger = logging.getLogger(__name__)

PLACEHOLDER = "\\phantom{0}"
HISTORY_LIMIT = 200

LayoutProvider = Callable[[str], Union[str, bytes, dict]]
Rect = Tuple[float, float, float, float]


def translate_offset(new: str, old: str, offset: int) -> int:
    """Map an offset in ``new`` to the corresponding offset in ``old``.

    Uses the common prefix/suffix of the two strings; an offset inside the
    changed region is clamped into the changed region of ``old``.
    """
    p = 0
    limit = min(len(new), len(old))
    while p < limit and new[p] == old[p]:
        p += 1
    s = 0
    while s < limit - p and new[len(new) - 1 - s] == old[len(old) - 1 - s]:
        s += 1
    if offset <= p:
        return offset
    if offset >= len(new) - s:
        return max(0, len(old) - (len(new) - offset))
    return p + min(offset - p, max(0, len(old) - s - p))


def _empty_cell_offsets(text: str, st: Structure) -> set:
    """Offsets of empty matrix cells, found in the *source*.

    The engine can omit cells entirely (for instance a last row that ends in an
    empty cell), so they never show up as slots to put a placeholder into. The
    separators ``&`` and ``\\\\`` are scanned at brace depth 0 of each array body.
    """
    out = set()

    def visit(slot) -> None:
        for it in slot.items:
            if it.struct == "array":
                _scan_array(text, it.start, it.end, out)
            for sub in it.slots:
                visit(sub)

    visit(st.root)
    return out


def _empty_line_offsets(text: str) -> set:
    """Start offsets of empty lines (``a\\\\\\\\b``, a trailing ``\\\\``): the engine drops them."""
    breaks = scan_line_breaks(text, 0, len(text))
    if not breaks:
        return set()
    starts = [0] + [b[1] for b in breaks]
    ends = [b[0] for b in breaks] + [len(text)]
    return {a for a, b in zip(starts, ends) if not text[a:b].strip()}


def _apply_edits(text: str, edits: List[Tuple[int, int, str]]) -> str:
    pieces, last = [], 0
    for a, b, repl in edits:
        pieces.append(text[last:a])
        pieces.append(repl)
        last = b
    pieces.append(text[last:])
    return "".join(pieces)


def _make_back(edits: List[Tuple[int, int, str]]):
    """Map an offset of the render text back to the model text (monotonic)."""
    def back(r: int) -> int:
        shift = 0
        for a, b, repl in edits:
            start = a + shift
            if r <= start:
                break
            if r < start + len(repl):
                return a
            shift += len(repl) - (b - a)
        return r - shift
    return back


def _scan_array(text: str, start: int, end: int, out: set) -> None:
    depth, cell_start, i = 0, start, start
    while i <= end:
        sep = 0
        if i == end:
            sep = 0
        elif text[i] == "\\":
            if text.startswith("\\\\", i) and depth == 0:
                sep = 2
            elif i + 1 < end:
                i += 2                          # some other control sequence / escape
                continue
        elif text[i] in "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        elif text[i] == "&" and depth == 0:
            sep = 1
        if i == end or sep:
            if not text[cell_start:i].strip():
                out.add(cell_start)
            cell_start = i + sep
            i += max(sep, 1)
            continue
        i += 1


@dataclass
class _Snapshot:
    text: str
    caret: int
    anchor: int
    kind: str


class EditorModel:
    def __init__(self, layout_provider: LayoutProvider, latex: str = ""):
        self._provider = layout_provider
        self.text = ""
        self.caret = 0
        self.anchor = 0
        self.listeners: List[Callable[[], None]] = []
        self.error: Optional[str] = None
        self.stale = False
        self.pending = False           # a command still being typed is shown as plain text
        # last good state
        self.doc: Optional[LayoutDoc] = None
        self.structure: Optional[Structure] = None
        self.render_text = ""          # what the good layout was computed for
        self.good_text = ""            # model text the good layout belongs to
        self._undo: List[_Snapshot] = []
        self._redo: List[_Snapshot] = []
        self._after: Tuple[str, int] = ("", 0)
        self.set_latex(latex)

    # ------------------------------------------------------------------ layout
    def _layout(self, text: str) -> LayoutDoc:
        return parse_layout(self._provider(text))

    def _compute(self, text: str) -> Tuple[str, LayoutDoc, Structure]:
        self.pending = False
        try:
            return self._compute_edits(text, [])
        except Exception:  # noqa: BLE001 - maybe a command that is still being typed
            sub = self._pending_edit(text)
            if sub is None:
                raise
            result = self._compute_edits(text, [sub])
            self.pending = True
            return result

    def _pending_edit(self, text: str) -> Optional[Tuple[int, int, str]]:
        """``\\alp|`` is not valid LaTeX yet; show it as visible text instead of failing."""
        pend = editing.pending_command(text, self.caret)
        if pend is None:
            return None
        name, start = pend
        repl = "\\text{\\textbackslash " + name + "}" if name else "\\text{\\textbackslash}"
        return (start, start + 1 + len(name), repl)

    def _compute_edits(self, text: str, pre: List[Tuple[int, int, str]]) -> Tuple[str, LayoutDoc, Structure]:
        if not text.strip():
            render = PLACEHOLDER
            edits = [(0, 0, PLACEHOLDER)]
            raw_doc = self._layout(render)
        else:
            raw_doc = self._layout(_apply_edits(text, pre))
            if pre:
                raw_doc = remap_ranges(raw_doc, _make_back(pre), text)
            probe = build_structure(raw_doc, text)
            inserts = sorted({s.content[0] for s in probe.slots
                              if not s.items and s.placeholder is None}
                             | _empty_cell_offsets(text, probe)
                             | _empty_line_offsets(text))
            edits = sorted(pre + [(p, p, PLACEHOLDER) for p in inserts], key=lambda e: (e[0], e[1]))
            if not inserts and not pre:
                return text, raw_doc, probe
            render = _apply_edits(text, edits)
            raw_doc = self._layout(render)
        doc = remap_ranges(raw_doc, _make_back(edits), text)
        return render, doc, build_structure(doc, text)

    def _relayout(self) -> None:
        try:
            render, doc, st = self._compute(self.text)
        except Exception as exc:  # noqa: BLE001 - never crash on bad LaTeX
            self.error = str(exc) or exc.__class__.__name__
            self.stale = self.doc is not None
            logger.debug("layout failed for %r: %s", self.text, self.error)
            return
        self.error = None
        self.stale = False
        self.render_text, self.doc, self.structure = render, doc, st
        self.good_text = self.text

    def _fresh(self) -> Optional[Structure]:
        return None if self.stale else self.structure

    def refresh(self) -> None:
        """Lay the current text out again (e.g. after the engine changed)."""
        self._relayout()
        self._notify()

    # ------------------------------------------------------------------ state
    def _notify(self) -> None:
        for cb in list(self.listeners):
            try:
                cb()
            except Exception:  # noqa: BLE001
                logger.exception("editor listener failed")

    def latex(self) -> str:
        return self.text

    def set_latex(self, latex: str, caret: Optional[int] = None) -> None:
        latex = latex or ""
        self.text = latex
        self.caret = len(latex) if caret is None else max(0, min(caret, len(latex)))
        self.anchor = self.caret
        self._undo.clear()
        self._redo.clear()
        self.doc = self.structure = None
        self.stale = False
        self.render_text = self.good_text = ""
        self._relayout()
        self._notify()

    @property
    def has_layout(self) -> bool:
        return self.doc is not None

    @property
    def is_valid(self) -> bool:
        """The text is non-empty, renders, and is not a half-typed command."""
        return bool(self.text.strip()) and not self.stale and self.error is None and not self.pending

    # ------------------------------------------------------------- selection
    def _model_caret(self) -> int:
        return self.caret

    def selected_range(self) -> Optional[Tuple[int, int]]:
        """Effective selected source range (expanded to whole items)."""
        if self.caret == self.anchor:
            return None
        st = self._fresh()
        if st is not None:
            sel = st.selection(self.anchor, self.caret)
            if sel is not None:
                return sel.start, sel.end
            return None
        return min(self.anchor, self.caret), max(self.anchor, self.caret)

    def selection(self) -> Optional[Selection]:
        st = self._fresh()
        if st is None or self.caret == self.anchor:
            return None
        return st.selection(self.anchor, self.caret)

    def selected_text(self) -> str:
        r = self.selected_range()
        return self.text[r[0]:r[1]] if r else ""

    def has_selection(self) -> bool:
        return self.selected_range() is not None

    def select_all(self) -> None:
        self.anchor, self.caret = 0, len(self.text)
        self._notify()

    def selection_rects(self) -> List[Rect]:
        """Selection rectangles in em ``(x0, x1, top, bottom)``."""
        if self.stale or self.structure is None:
            return []
        sel = self.selection()
        return self.structure.selection_rects(sel) if sel else []

    def _view_offset(self) -> int:
        if self.stale:
            return translate_offset(self.text, self.good_text, self.caret)
        return self.caret

    def caret_position(self) -> Optional[Position]:
        if self.structure is None:
            return None
        return self.structure.locate(self._view_offset())

    def caret_rect(self) -> Optional[Rect]:
        """Caret as ``(x, x, top, bottom)`` in em (zero width)."""
        p = self.caret_position()
        return None if p is None else (p.x, p.x, p.top, p.bottom)

    def placeholders(self) -> List[Rect]:
        if self.structure is None:
            return []
        out = []
        for s in self.structure.slots:
            if s.placeholder is not None and not s.items:
                n = s.placeholder
                out.append((n.x, n.right, n.y, n.bottom))
        return out

    # ------------------------------------------------------------- navigation
    def set_caret(self, offset: int, extend: bool = False) -> None:
        offset = max(0, min(offset, len(self.text)))
        self.caret = offset
        if not extend:
            self.anchor = offset
        self._notify()

    def hit_test(self, x_em: float, y_em: float) -> int:
        """Source offset nearest to a point in em."""
        if self.structure is None:
            return len(self.text)
        off = self.structure.hit_test(x_em, y_em).offset
        if self.stale:
            off = translate_offset(self.good_text, self.text, off)
        return max(0, min(off, len(self.text)))

    def click(self, x_em: float, y_em: float, extend: bool = False) -> None:
        self.set_caret(self.hit_test(x_em, y_em), extend)

    def word_select(self, x_em: float, y_em: float) -> None:
        """Double click: select the item under the point."""
        off = self.hit_test(x_em, y_em)
        st = self._fresh()
        if st is None:
            return
        pos = st.locate(off)
        slot = pos.slot
        if slot.items:
            i = min(pos.idx, len(slot.items) - 1)
            it = slot.items[i]
            if pos.idx >= len(slot.items) and i > 0:
                it = slot.items[i - 1]
            self.anchor, self.caret = it.start, it.end
        self._notify()

    def move(self, direction: int, extend: bool = False) -> None:
        """Left (-1) / right (+1) through the structure."""
        if not extend and self.caret != self.anchor:
            r = self.selected_range() or (self.caret, self.caret)
            self.set_caret(r[0] if direction < 0 else r[1])
            return
        st = self._fresh()
        if st is None:
            self.set_caret(self.caret + direction, extend)
            return
        pos = st.locate(self.caret)
        self.set_caret(st.step(pos, direction).offset, extend)

    def move_vertical(self, direction: int, extend: bool = False) -> bool:
        st = self._fresh()
        if st is None:
            return False
        target = st.vertical(st.locate(self.caret), direction)
        if target is None:
            return False
        self.set_caret(target.offset, extend)
        return True

    def home(self, extend: bool = False) -> None:
        st = self._fresh()
        if st is None:
            self.set_caret(0, extend)
            return
        pos = st.locate(self.caret)
        start = st.line_start(pos)
        self.set_caret(start.offset if start is not None else pos.slot.content[0], extend)

    def end(self, extend: bool = False) -> None:
        st = self._fresh()
        if st is None:
            self.set_caret(len(self.text), extend)
            return
        pos = st.locate(self.caret)
        last = st.line_end(pos)
        self.set_caret(last.offset if last is not None else pos.slot.content[1], extend)

    # --------------------------------------------------------------- history
    def _push(self, kind: str) -> None:
        """Record the state before an edit; runs of plain typing share one step."""
        coalesce = (kind == "type" and self._undo and self._undo[-1].kind == "type"
                    and self._after == (self.text, self.caret))
        if not coalesce:
            self._undo.append(_Snapshot(self.text, self.caret, self.anchor, kind))
            if len(self._undo) > HISTORY_LIMIT:
                del self._undo[0]
        self._redo.clear()

    def _restore(self, snap: _Snapshot) -> None:
        self.text, self.caret, self.anchor = snap.text, snap.caret, snap.anchor
        self._relayout()
        self._notify()

    def undo(self) -> bool:
        if not self._undo:
            return False
        snap = self._undo.pop()
        self._redo.append(_Snapshot(self.text, self.caret, self.anchor, snap.kind))
        self._restore(snap)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        snap = self._redo.pop()
        self._undo.append(_Snapshot(self.text, self.caret, self.anchor, snap.kind))
        self._restore(snap)
        return True

    # --------------------------------------------------------------- editing
    def _apply(self, res, kind: str) -> bool:
        if res is None:
            return False
        if isinstance(res, Move):
            self.set_caret(res.caret)
            return True
        assert isinstance(res, Edit)
        self._push(kind)
        self.text = res.text
        self.caret = self.anchor = max(0, min(res.caret, len(res.text)))
        self._after = (self.text, self.caret)
        self._relayout()
        self._notify()
        return True

    def delete_selection(self) -> bool:
        r = self.selected_range()
        if r is None:
            self.anchor = self.caret
            return False
        return self._apply(editing.delete_range(self.text, *r), "delete")

    def insert_text(self, s: str, typed: bool = True) -> bool:
        """Insert text at the caret.

        ``typed=True`` applies the typing rules (``/``, ``^``, spaces, command
        completion); pasted text (``typed=False``) is inserted verbatim.
        """
        if not s:
            return False
        changed = False
        s = s.replace("\r\n", "\n").replace("\n", " ")
        r = self.selected_range()
        if r is not None:
            if typed and s == "/":
                return self._apply(editing.wrap_numerator(self.text, *r), "type")
            self.delete_selection()
            changed = True
        if not typed:
            return self._apply(editing.insert_plain(self.text, self.caret, s), "paste") or changed
        for ch in s:
            if ch == " " and self._complete_template():
                changed = True
                continue
            res = editing.type_char(self.text, self.caret, ch, self._fresh())
            kind = "type" if ch.isalnum() else "typebreak"
            changed = self._apply(res, kind) or changed
        return changed

    def _complete_template(self) -> bool:
        """Space after ``\\name`` where ``name`` is one of the user's templates (the built-in
        commands are completed by :func:`editing.type_char`)."""
        pend = editing.pending_command(self.text, self.caret)
        if pend is None or not pend[0] or symbols.is_valid_command(pend[0]) or symbols.completions(pend[0], 1):
            return False
        entry = next(iter(catalog.search(pend[0], (), limit=1, substring=False)), None)
        return entry is not None and self.insert_snippet(entry.latex, entry.caret)

    def backspace(self) -> bool:
        if self.has_selection():
            return self.delete_selection()
        return self._apply(editing.backspace(self.text, self.caret, self._fresh()), "delete")

    def delete(self) -> bool:
        if self.has_selection():
            return self.delete_selection()
        return self._apply(editing.delete_forward(self.text, self.caret, self._fresh()), "delete")

    # ------------------------------------------------------------ completion
    def pending_command(self) -> Optional[Tuple[str, int]]:
        if self.caret != self.anchor:
            return None
        return editing.pending_command(self.text, self.caret)

    def completion_candidates(self, limit: int = 8) -> List[Tuple[str, str]]:
        pend = self.pending_command()
        if pend is None or not pend[0]:
            return []
        return symbols.completions(pend[0], limit)

    def accept_completion(self, index: int = 0) -> bool:
        cands = self.completion_candidates()
        if not cands or not (0 <= index < len(cands)):
            return False
        return self._apply(editing.complete_command(self.text, self.caret, cands[index][0]), "type")

    # ------------------------------------------------------------ pending command
    def pending_prefix(self) -> Optional[str]:
        """Name typed after a lone backslash (``""`` for just ``\\``), None when not typing one."""
        pend = self.pending_command()
        return None if pend is None else pend[0]

    # ----------------------------------------------------------------- snippets
    def insert_snippet(self, latex: str, caret_in: Optional[int] = None) -> bool:
        """Insert a ready-made piece of LaTeX at the caret (a symbol, ``\\frac{}{}`` ...).

        ``caret_in`` is where the caret goes, as an offset into ``latex`` (default: the
        end).  A command still being typed (``\\alp``) is replaced; a selection is either
        replaced or -- when the snippet starts with an empty ``{}`` slot -- moved into it.
        """
        if not latex:
            return False
        text, caret = self.text, self.caret
        r = self.selected_range()
        selected = ""
        if r is not None:
            selected = text[r[0]:r[1]]
            text, caret = text[:r[0]] + text[r[1]:], r[0]
        else:
            pend = editing.pending_command(text, caret)
            if pend is not None:
                text, caret = text[:pend[1]] + text[caret:], pend[1]
        inner = len(latex) if caret_in is None else caret_in
        if selected and caret_in is not None and latex[caret_in:caret_in + 1] == "}":
            latex = latex[:caret_in] + selected + latex[caret_in:]
            inner = caret_in + len(selected)
            if latex[inner:inner + 2] == "}{":
                inner += 2
        tail = text[caret:]
        if caret_in is None and latex[-1:].isalpha() and tail[:1].isalnum():
            latex += " "
            inner = len(latex)
        new = text[:caret] + latex + tail
        return self._apply(Edit(new, caret + inner), "snippet")

    # ----------------------------------------------------------------- new lines
    def newline(self) -> bool:
        """Enter: a new matrix row inside a matrix, otherwise a new line."""
        if self.has_selection():
            self.delete_selection()
        if self.matrix_context() is not None:
            return self.matrix_enter()
        return self._apply(editing.make_newline(self.text, self.caret, self._fresh()), "newline")

    # ------------------------------------------------------------------ matrices
    def _innermost(self, struct: str):
        """Deepest slot owned by a ``struct`` item that contains the caret.

        Looked up by source offset, not through :meth:`caret_position`: where a nested
        slot ends exactly where its parent's does, the caret stop belongs to the parent.
        """
        st = self._fresh()
        if st is None:
            return None
        best = None
        for slot in st.slots:
            o = slot.owner
            if o is not None and o.struct == struct and slot.content[0] <= self.caret <= slot.content[1]:
                if best is None or slot.depth > best.depth or (slot.depth == best.depth and slot.order > best.order):
                    best = slot
        return best

    def matrix_context(self):
        """The matrix around the caret as a :class:`MatrixContext`, or None."""
        slot = self._innermost("array")
        if slot is None:
            return None
        owner = slot.owner
        mx = matrix.parse(self.text, owner.start, owner.end)
        if mx is None:
            return None
        at = slot.content[0]
        for r, row in enumerate(mx.rows):
            for c, (a, b) in enumerate(row):
                if a <= at <= b:
                    return MatrixContext(mx, r, c, owner)
        return None

    def _cell_caret(self, ctx: "MatrixContext", row: int, col: int) -> int:
        a, b = ctx.source.rows[row][col]
        for slot in ctx.owner.slots:
            if a <= slot.content[0] <= b:
                return slot.content[0]
        return a

    def matrix_enter(self) -> bool:
        ctx = self.matrix_context()
        if ctx is None:
            return False
        if ctx.row + 1 < ctx.source.nrows and ctx.col < len(ctx.source.rows[ctx.row + 1]):
            self.set_caret(self._cell_caret(ctx, ctx.row + 1, ctx.col))
            return True
        return self.matrix_op("add_row_below", keep_col=True)

    def matrix_tab(self, direction: int) -> bool:
        """Tab / Shift+Tab: next / previous cell (Tab in the last cell adds a row)."""
        ctx = self.matrix_context()
        if ctx is None:
            return False
        cells = [(r, c) for r, row in enumerate(ctx.source.rows) for c in range(len(row))]
        i = cells.index((ctx.row, ctx.col)) + (1 if direction > 0 else -1)
        if i < 0:
            return False
        if i >= len(cells):
            return self.matrix_op("add_row_below")
        r, c = cells[i]
        self.set_caret(self._cell_caret(ctx, r, c))
        return True

    def matrix_op(self, op: str, env: Optional[str] = None, keep_col: bool = False) -> bool:
        """Edit the matrix around the caret: ``add_row_below|above``, ``add_col_right|left``,
        ``del_row``, ``del_col``, ``set_env``."""
        ctx = self.matrix_context()
        if ctx is None:
            return False
        mx, r, c = ctx.source, ctx.row, ctx.col
        t = self.text
        if op == "add_row_below":
            new, caret = matrix.add_row(t, mx, r, after=True, col=c if keep_col else 0)
        elif op == "add_row_above":
            new, caret = matrix.add_row(t, mx, r, after=False, col=c if keep_col else 0)
        elif op == "add_col_right":
            new, caret = matrix.add_col(t, mx, c, after=True, row=r)
        elif op == "add_col_left":
            new, caret = matrix.add_col(t, mx, c, after=False, row=r)
        elif op == "del_row":
            res = matrix.del_row(t, mx, r, c)
            if res is None:
                return False
            new, caret = res
        elif op == "del_col":
            res = matrix.del_col(t, mx, c, r)
            if res is None:
                return False
            new, caret = res
        elif op == "set_env" and env in matrix.MATRIX_ENVS and env != mx.env:
            new, shift = matrix.set_env(t, mx, env)
            caret = self.caret + shift if self.caret > mx.begin + len("\\begin{" + mx.env + "}") else self.caret
        else:
            return False
        return self._apply(Edit(new, caret), "matrix")

    # --------------------------------------------------------------------- roots
    def root_context(self):
        """The root (``\\sqrt``) around the caret, as ``(item, has_index)`` or None."""
        slot = self._innermost("radical")
        if slot is None:
            return None
        owner = slot.owner
        return owner, any(x.role == "index" for x in owner.slots)

    def toggle_root_index(self) -> bool:
        ctx = self.root_context()
        st = self._fresh()
        if ctx is None or st is None:
            return False
        owner, has_index = ctx
        res = editing.remove_root_index(st, owner) if has_index else editing.add_root_index(st, owner)
        return self._apply(res, "root")


@dataclass
class MatrixContext:
    source: "matrix.MatrixSource"
    row: int
    col: int
    owner: object

    @property
    def env(self) -> str:
        return self.source.env
