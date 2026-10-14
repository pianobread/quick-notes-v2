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

from . import editing, symbols
from .editing import Edit, Move
from .layout import LayoutDoc, parse_layout, remap_ranges
from .structure import Position, Selection, Structure, build_structure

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
        if not text.strip():
            render = PLACEHOLDER
            inserts = [0]
            raw_doc = self._layout(render)
        else:
            raw_doc = self._layout(text)
            probe = build_structure(raw_doc, text)
            inserts = sorted({s.content[0] for s in probe.slots
                              if not s.items and s.placeholder is None}
                             | _empty_cell_offsets(text, probe))
            if not inserts:
                return text, raw_doc, probe
            pieces, last = [], 0
            for p in inserts:
                pieces.append(text[last:p])
                pieces.append(PLACEHOLDER)
                last = p
            pieces.append(text[last:])
            render = "".join(pieces)
            raw_doc = self._layout(render)
        n = len(PLACEHOLDER)

        def back(r: int) -> int:
            shift = 0
            for p in inserts:
                start = p + shift
                if r <= start:
                    break
                if r < start + n:
                    return p
                shift += n
            return r - shift

        doc = remap_ranges(raw_doc, back, text)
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
        self.set_caret(st.locate(self.caret).slot.content[0], extend)

    def end(self, extend: bool = False) -> None:
        st = self._fresh()
        if st is None:
            self.set_caret(len(self.text), extend)
            return
        self.set_caret(st.locate(self.caret).slot.content[1], extend)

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
            res = editing.type_char(self.text, self.caret, ch, self._fresh())
            kind = "type" if ch.isalnum() else "typebreak"
            changed = self._apply(res, kind) or changed
        return changed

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
