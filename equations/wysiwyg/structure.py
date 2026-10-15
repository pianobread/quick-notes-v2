"""Editing structure derived from a :class:`~.layout.LayoutDoc`.

The layout tree describes boxes; the editor needs *places the caret can be*.
This module turns the former into the latter:

* a **Slot** is a sequence of items that can hold a caret: the equation
  itself, a numerator, a radicand, a script, a ``{...}`` group, a matrix
  cell, ``\\left( ... \\right)`` content, a wrapper command's argument;
* an **Item** is one thing inside a slot: an *atom* (a symbol, a command, a
  character of ``\\text``) or a *structure* (fraction, root, scripts, ...)
  that owns further slots;
* a **Position** is a caret stop: ``(slot, index)`` = "before item ``index``"
  of that slot, with a source offset and a caret rectangle (em).

Everything is computed from source ranges and rectangles only, so the
logic is independent of Qt and of the real DLL.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .layout import LayoutDoc, LayoutNode, Range

# kinds that own slots
STRUCT_KINDS = {
    "fraction", "supsub", "oplimits", "radical", "accent", "leftright", "array",
    "framed", "raisebox", "scaled", "angl", "overline", "underline",
}
_BODY_KINDS = {"framed", "raisebox", "scaled", "angl", "overline", "underline"}
# nodes whose children are simply the content of the surrounding slot
_TRANSPARENT_NODES = {None, "ordgroup", "array-cell", "leftright-inner", "styling"}
_LEAF_KINDS = {"glyph", "glyph-run", "kern", "rule", "path", "empty"}

CARET_ASCENT = 0.73   # em, caret extent above/below the baseline of an empty line
CARET_DESCENT = 0.23
PLACEHOLDER_NODE = "phantom"
# commands whose argument is plain text: the editor enters them like a slot
TEXT_WRAPPERS = {"text", "font", "operatorname"}
_WRAPPER_RE = re.compile(r"\\([A-Za-z]+)\*?\s*\{")


def scan_line_breaks(text: str, start: int, end: int) -> List[Tuple[int, int]]:
    """Source ranges of the top-level ``\\\\`` line breaks inside ``text[start:end]``.

    Breaks inside braces or inside a ``\\begin ... \\end`` environment (matrix rows,
    ``aligned``) are not line breaks of the enclosing equation.
    """
    out: List[Tuple[int, int]] = []
    depth, env, i = 0, 0, start
    while i < end:
        c = text[i]
        if c == "\\":
            if text.startswith("\\\\", i):
                if depth == 0 and env == 0:
                    out.append((i, i + 2))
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
        i += 1
    return out


@dataclass(eq=False)
class Line:
    """One line of a slot that contains ``\\\\`` line breaks."""
    top: float
    bottom: float
    left: float
    baseline: float
    placeholder: Optional[LayoutNode] = None


@dataclass(eq=False)
class Slot:
    node: LayoutNode
    content: Range
    role: str
    owner: Optional["Item"] = None
    items: List["Item"] = field(default_factory=list)
    placeholder: Optional[LayoutNode] = None
    order: int = 0
    lines: List["Line"] = field(default_factory=list)   # only for slots holding line breaks

    @property
    def depth(self) -> int:
        d, s = 0, self
        while s.owner is not None:
            d += 1
            s = s.owner.parent
        return d

    def ancestors(self) -> List["Slot"]:
        """This slot, then its parent slot, ... up to the root slot."""
        out, s = [self], self
        while s.owner is not None:
            s = s.owner.parent
            out.append(s)
        return out

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Slot({self.role} {self.content} items={len(self.items)})"


@dataclass(eq=False)
class Item:
    node: LayoutNode
    start: int
    end: int
    parent: Slot
    struct: Optional[str] = None            # None for atoms, else kind / "group" / "wrapper"
    slots: List[Slot] = field(default_factory=list)
    x0: float = 0.0
    x1: float = 0.0
    top: float = 0.0
    bottom: float = 0.0
    is_break: bool = False                  # a ``\\\\`` line break (zero width)
    line: int = 0                           # line index inside a slot with breaks

    @property
    def is_struct(self) -> bool:
        return self.struct is not None

    def __repr__(self) -> str:  # pragma: no cover
        return f"Item({self.struct or 'atom'} {self.start}-{self.end})"


@dataclass(eq=False)
class Position:
    slot: Slot
    idx: int
    offset: int
    x: float
    top: float
    bottom: float
    order: int = 0
    line: int = 0


@dataclass
class Selection:
    slot: Slot
    lo: int
    hi: int
    start: int
    end: int


# --------------------------------------------------------------------------
# building
# --------------------------------------------------------------------------

def _rect_of(n: LayoutNode) -> Tuple[float, float, float, float]:
    return n.x, n.right, n.y, n.bottom


class _Builder:
    def __init__(self, doc: LayoutDoc, text: str):
        self.doc = doc
        self.text = text
        self.slots: List[Slot] = []

    # ---- slots -----------------------------------------------------------
    def make_slot(self, node: LayoutNode, content: Range, role: str,
                  owner: Optional[Item]) -> Slot:
        slot = Slot(node=node, content=content, role=role, owner=owner, order=len(self.slots))
        self.slots.append(slot)
        slot.items = self.items_of(slot)
        return slot

    def items_of(self, slot: Slot) -> List[Item]:
        node = slot.node
        out: List[Item] = []
        if node.kind == "empty" and node.node in (None, "ordgroup", "leftright-inner", "array-cell", "styling"):
            return out                      # an empty group / argument: no items
        if slot.role == "body" and slot.owner is not None and slot.owner.node is node:
            for child in node.children:     # the body of a command wrapper: its content, not itself
                self._flatten(child, slot, out)
            return out
        if self._is_container(node, slot):
            breaks = self._line_breaks(node, slot)
            if breaks is not None:
                return self._line_items(node, slot, breaks)
            for child in node.children:
                self._flatten(child, slot, out)
        else:
            self._flatten(node, slot, out, force_item=True)
        placeholder = [i for i in out if i.node.node == PLACEHOLDER_NODE and i.start == i.end]
        if placeholder:
            slot.placeholder = placeholder[0].node
            out = [i for i in out if i not in placeholder]
        return out

    def _line_breaks(self, node: LayoutNode, slot: Slot) -> Optional[List[Tuple[int, int]]]:
        """Top-level ``\\\\`` breaks of the root slot, when the engine laid them out as lines."""
        if slot.owner is not None or node.kind != "vbox":
            return None
        br = scan_line_breaks(self.text, slot.content[0], slot.content[1])
        if br and len(node.children) == len(br) + 1:
            return br
        return None

    def _line_items(self, node: LayoutNode, slot: Slot, breaks: List[Tuple[int, int]]) -> List[Item]:
        out: List[Item] = []
        for i, child in enumerate(node.children):
            mark = len(out)
            self._flatten(child, slot, out)
            fresh = out[mark:]
            ph = [it for it in fresh if it.node.node == PLACEHOLDER_NODE and it.start == it.end]
            line = Line(top=child.y, bottom=child.bottom, left=child.x, baseline=child.baseline,
                        placeholder=ph[0].node if ph else None)
            slot.lines.append(line)
            out[mark:] = [it for it in fresh if it not in ph]
            for it in out[mark:]:
                it.line = i
            if i < len(breaks):
                out.append(Item(node=node, start=breaks[i][0], end=breaks[i][1], parent=slot,
                                x0=child.right, x1=child.right, top=child.y, bottom=child.bottom,
                                is_break=True, line=i))
        return out

    @staticmethod
    def _is_container(node: LayoutNode, slot: Slot) -> bool:
        if node.kind not in ("row", "vbox", "cell"):
            return False
        return node.node in _TRANSPARENT_NODES or slot.owner is None and slot.role == "root"

    def _flatten(self, node: LayoutNode, slot: Slot, out: List[Item], force_item: bool = False) -> None:
        kind = node.kind
        if kind in ("kern", "empty") and node.src is None:
            return
        if kind == "glyph-run":
            self._glyph_run(node, slot, out)
            return
        if kind in _LEAF_KINDS:
            # zero-width source (an empty group in a matrix cell) holds no text;
            # only the editor's own placeholder keeps its empty range
            if node.src is not None and (node.src[1] > node.src[0] or node.node == PLACEHOLDER_NODE):
                out.append(self._atom(node, slot))
            return
        if kind in ("row", "vbox", "cell") and not force_item:
            if node.src is None or not node.tags or node.derived:
                for c in node.children:
                    self._flatten(c, slot, out)
                return
            # a tagged row: transparent wrapper of this very slot's content?
            if node.node in ("styling", "array-cell", "leftright-inner") or (
                    node.node == "ordgroup" and node.content == slot.content):
                for c in node.children:
                    self._flatten(c, slot, out)
                return
        if node.src is None:
            for c in node.children:
                self._flatten(c, slot, out)
            return
        out.append(self._struct_item(node, slot))

    def _glyph_run(self, node: LayoutNode, slot: Slot, out: List[Item]) -> None:
        wrapper = self._text_wrapper(node, slot)
        if wrapper is not None:
            out.append(wrapper)
            return
        gl = node.glyphs
        if not any(g.src is not None and g.src[1] > g.src[0] for g in gl):
            # no per-glyph source (``\mathbf{ab}``, a pending ``\\alp`` ...): one opaque atom
            if node.src is not None and node.src[1] > node.src[0]:
                out.append(self._atom(node, slot))
            return
        for i, g in enumerate(gl):
            if g.src is None:
                continue
            x0 = g.x
            x1 = gl[i + 1].x if i + 1 < len(gl) else node.right
            it = Item(node=node, start=g.src[0], end=g.src[1], parent=slot,
                      x0=x0, x1=x1, top=node.y, bottom=node.bottom)
            out.append(it)

    def _text_wrapper(self, node: LayoutNode, slot: Slot) -> Optional[Item]:
        """``\\text{..}``, ``\\mathbf{..}``, ``\\operatorname{..}``: a wrapper whose
        braces the caret can be *inside* of (the engine only reports source for
        some of the letters, so the rest are matched up by position)."""
        if node.node not in TEXT_WRAPPERS or node.src is None:
            return None
        a, b = node.src
        src = self.text[a:b]
        m = _WRAPPER_RE.match(src)
        if m is None or not src.endswith("}"):
            return None
        depth = 0
        for k in range(m.end() - 1, len(src)):
            depth += (src[k] == "{") - (src[k] == "}")
            if depth == 0 and k != len(src) - 1:
                return None                 # the first group closes early: not one wrapper
        inner = (a + m.end(), b - 1)
        inner_text = self.text[inner[0]:inner[1]]
        if node.glyphs:
            glyphs = [(g.char, g.x, g.src) for g in node.glyphs]
        else:
            glyphs = [(c.char, c.x, c.src) for c in node.walk() if c is not node and c.kind == "glyph"]
        placeholder = next((c for c in node.walk()
                            if c.node == PLACEHOLDER_NODE and c.src is not None and c.src[0] == c.src[1]), None)
        if placeholder is not None:
            glyphs = []
        if any(g[2] is not None and g[2][1] > g[2][0] for g in glyphs):
            spans = [g[2] if g[2] is not None and g[2][1] > g[2][0] else None for g in glyphs]
        elif glyphs and len(glyphs) == len(inner_text) and not set(inner_text) & set("\\{}"):
            spans = [(inner[0] + i, inner[0] + i + 1) for i in range(len(glyphs))]
        elif glyphs and len(glyphs) == len(inner_text.replace(" ", "")) and not set(inner_text) & set("\\{}"):
            idxs = [i for i, ch in enumerate(inner_text) if ch != " "]     # spaces are not glyphs
            spans = [(inner[0] + i, inner[0] + i + 1) for i in idxs]
        elif not glyphs and not inner_text.strip():
            spans = []
        else:
            return None
        it = Item(node=node, start=a, end=b, parent=slot, struct="wrapper",
                  x0=node.x, x1=node.right, top=node.y, bottom=node.bottom)
        body = Slot(node=node, content=inner, role="body", owner=it, order=len(self.slots))
        self.slots.append(body)
        for i, (g, span) in enumerate(zip(glyphs, spans)):
            if span is None:
                continue
            x1 = glyphs[i + 1][1] if i + 1 < len(glyphs) else node.right
            body.items.append(Item(node=node, start=span[0], end=span[1], parent=body,
                                   x0=g[1], x1=x1, top=node.y, bottom=node.bottom))
        body.placeholder = placeholder
        it.slots = [body]
        return it

    def _atom(self, node: LayoutNode, slot: Slot) -> Item:
        assert node.src is not None
        return Item(node=node, start=node.src[0], end=node.src[1], parent=slot,
                    x0=node.x, x1=node.right, top=node.y, bottom=node.bottom)

    def _struct_item(self, node: LayoutNode, slot: Slot) -> Item:
        assert node.src is not None
        wrapper = self._text_wrapper(node, slot)
        if wrapper is not None:
            return wrapper
        it = Item(node=node, start=node.src[0], end=node.src[1], parent=slot,
                  x0=node.x, x1=node.right, top=node.y, bottom=node.bottom)
        specs = self._slot_specs(node)
        if specs is None:
            it.struct = None
            return it
        it.struct = specs[0]
        for role, box, content in specs[1]:
            it.slots.append(self.make_slot(box, content, role, it))
        it.slots.sort(key=lambda s: (s.content[0], s.order))
        it.slots = [s for s in it.slots]
        if node.kind in ("fraction", "supsub", "oplimits", "radical", "leftright", "array",
                         "accent") or it.slots:
            return it
        it.struct = None
        return it

    def _trim(self, rng: Range) -> Range:
        """``rng`` without the whitespace around a matrix cell's content (an empty
        cell stays at its start, where its placeholder goes)."""
        a, b = rng
        seg = self.text[a:b]
        if not seg.strip():
            return (a, a)
        return (a + len(seg) - len(seg.lstrip()), b - (len(seg) - len(seg.rstrip())))

    def _slot_specs(self, node: LayoutNode):
        kind = node.kind
        kids = node.children

        def content_of(n: LayoutNode) -> Optional[Range]:
            return n.content or n.src

        if kind == "fraction":
            roles = ("numerator", "denominator")
        elif kind == "radical":
            roles = ("index", "radicand")
        elif kind in ("supsub", "oplimits"):
            roles = ("superscript", "subscript", "base")
        elif kind == "accent" or kind in _BODY_KINDS:
            roles = ("base",) if kind == "accent" else ("body",)
        elif kind == "leftright":
            roles = ("inner",)
        elif kind == "array":
            specs = []
            for c in kids:
                cr = content_of(c)
                if c.role == "cell" and cr is not None:
                    specs.append(("cell", c, self._trim(cr)))
            return ("array", specs) if specs else None
        elif kind == "row" and node.node == "ordgroup":
            cr = node.content
            return ("group", [("group", node, cr)]) if cr is not None else None
        elif kind == "row":
            return self._wrapper_specs(node)
        else:
            return None
        specs = []
        for c in kids:
            if c.role in roles:
                cr = content_of(c)
                if cr is None:
                    continue
                if c.role == "base" and c.kind in _LEAF_KINDS and not (
                        kind in ("supsub", "oplimits") and c.src is not None):
                    continue            # a plain symbol as base of an accent: not a slot
                specs.append((c.role, c, cr))
        if kind == "fraction" and len(specs) != 2:
            return None
        return (kind, specs) if specs or kind in ("leftright",) else None

    def _wrapper_specs(self, node: LayoutNode):
        """An unknown command wrapping content (``\\mathbf{..}``, ``\\text{..}``,
        ``\\color{..}{..}``): one synthetic slot over its src-bearing children."""
        lo, hi, have = 10 ** 9, -1, False
        for c in node.walk():
            if c is node:
                continue
            ranges = []
            if c.kind == "glyph-run":
                ranges = [g.src for g in c.glyphs if g.src]
            elif c.src is not None and c.kind in _LEAF_KINDS:
                ranges = [c.src]
            for r in ranges:
                lo, hi, have = min(lo, r[0]), max(hi, r[1]), True
        if not have or node.src is None:
            return None
        if lo <= node.src[0] and hi >= node.src[1]:
            return None
        return ("wrapper", [("body", node, (lo, hi))])


def build_structure(doc: LayoutDoc, text: str) -> "Structure":
    b = _Builder(doc, text)
    root_content = doc.root.content or doc.root.src or (0, len(text))
    root = b.make_slot(doc.root, root_content, "root", None)
    return Structure(doc, text, root, b.slots)


# --------------------------------------------------------------------------
# queries
# --------------------------------------------------------------------------

class Structure:
    def __init__(self, doc: LayoutDoc, text: str, root: Slot, slots: List[Slot]):
        self.doc = doc
        self.text = text
        self.root = root
        self.slots = slots
        self.positions: List[Position] = []
        self._by_key: Dict[Tuple[int, int], Position] = {}
        self._build_positions()

    # ---- positions ---------------------------------------------------------
    def _slot_extent(self, s: Slot) -> Tuple[float, float, float, float]:
        node = s.node
        base = node.baseline
        sc = node.scale or 1.0
        top = base - CARET_ASCENT * sc
        bottom = base + CARET_DESCENT * sc
        left, right = node.x, node.right
        for it in s.items:
            top, bottom = min(top, it.top), max(bottom, it.bottom)
            left, right = min(left, it.x0), max(right, it.x1)
        if s.placeholder is not None:
            p = s.placeholder
            top, bottom = min(top, p.y), max(bottom, p.bottom)
        return left, right, top, bottom

    def _make_line_position(self, s: Slot, idx: int) -> Position:
        """Caret stop of a slot that holds ``\\\\`` line breaks: each line has its own
        stops, the one after a break being the start of the next line."""
        items = s.items
        n = len(items)
        idx = max(0, min(idx, n))
        prev = items[idx - 1] if idx > 0 else None
        nxt = items[idx] if idx < n else None
        if prev is None:
            line = 0
        elif prev.is_break:
            line = prev.line + 1
        else:
            line = prev.line
        line = min(line, len(s.lines) - 1)
        info = s.lines[line]
        before = prev if prev is not None and not prev.is_break and prev.line == line else None
        after = nxt if nxt is not None and not nxt.is_break and nxt.line == line else None
        if before is not None and after is not None:
            x = (before.x1 + after.x0) / 2.0
        elif before is not None:
            x = before.x1
        elif after is not None:
            x = after.x0
        else:
            x = info.placeholder.x if info.placeholder is not None else info.left
        top = info.baseline - CARET_ASCENT
        bottom = info.baseline + CARET_DESCENT
        for it in items:
            if it.line == line and not it.is_break:
                top, bottom = min(top, it.top), max(bottom, it.bottom)
        if info.placeholder is not None:
            top, bottom = min(top, info.placeholder.y), max(bottom, info.placeholder.bottom)
        if idx <= 0:
            offset = s.content[0]
        elif idx >= n:
            offset = s.content[1]
        else:
            offset = items[idx - 1].end
        return Position(slot=s, idx=idx, offset=offset, x=x, top=top, bottom=bottom, line=line)

    def _make_position(self, s: Slot, idx: int) -> Position:
        if s.lines:
            return self._make_line_position(s, idx)
        items = s.items
        n = len(items)
        left, right, top, bottom = self._slot_extent(s)
        if n == 0:
            x = s.placeholder.x if s.placeholder is not None else s.node.x
            offset = s.content[0]
        elif idx <= 0:
            x, offset = items[0].x0, s.content[0]
        elif idx >= n:
            x, offset = items[-1].x1, s.content[1]
        else:
            x = (items[idx - 1].x1 + items[idx].x0) / 2.0
            offset = items[idx - 1].end
        return Position(slot=s, idx=max(0, min(idx, n)), offset=offset, x=x, top=top, bottom=bottom)

    def _build_positions(self) -> None:
        seq: List[Position] = []

        def visit(s: Slot) -> None:
            n = len(s.items)
            if n == 0:
                seq.append(self._make_position(s, 0))
                return
            seq.append(self._make_position(s, 0))
            for i, it in enumerate(s.items):
                for sub in it.slots:
                    visit(sub)
                seq.append(self._make_position(s, i + 1))

        visit(self.root)
        # drop earlier duplicates of the same offset (adjacent, brace-less slots)
        dedup: List[Position] = []
        for p in seq:
            if dedup and dedup[-1].offset == p.offset and dedup[-1].slot is not p.slot:
                prev_owner = dedup[-1].slot.owner
                if prev_owner is not None and prev_owner.struct == "array" and p.slot.role == "inner":
                    continue                # the last cell's end, not a caret as tall as the matrix
                dedup[-1] = p
            elif dedup and dedup[-1].offset == p.offset and dedup[-1].slot is p.slot and dedup[-1].idx == p.idx:
                continue
            else:
                dedup.append(p)
        self.positions = dedup
        for i, p in enumerate(dedup):
            p.order = i
            self._by_key[(id(p.slot), p.idx)] = p

    def position_at(self, slot: Slot, idx: int) -> Position:
        p = self._by_key.get((id(slot), idx))
        if p is not None:
            return p
        raw = self._make_position(slot, idx)
        return min(self.positions, key=lambda q: (abs(q.offset - raw.offset), q.slot is not slot))

    # ---- offset <-> position ----------------------------------------------
    def locate(self, offset: int) -> Position:
        """The caret stop for a raw source offset (always succeeds)."""
        offset = max(0, min(offset, len(self.text)))
        best: Optional[Slot] = None
        for s in self.slots:
            if s.content[0] <= offset <= s.content[1]:
                if best is None or s.depth > best.depth or (s.depth == best.depth and s.order > best.order):
                    best = s
        if best is None:
            # outside every slot (e.g. leading/trailing junk): clamp to the root
            best = self.root
            offset = max(best.content[0], min(offset, best.content[1]))
        idx = 0
        for i, it in enumerate(best.items):
            if it.end <= offset:
                idx = i + 1
            elif it.start < offset < it.end:
                # inside an item but not in one of its slots: snap to the nearer side
                idx = i if offset - it.start <= it.end - offset else i + 1
                break
            else:
                break
        return self.position_at(best, idx)

    # ---- geometry ----------------------------------------------------------
    def slot_rect(self, s: Slot) -> Tuple[float, float, float, float]:
        left, right, top, bottom = self._slot_extent(s)
        if not s.items:
            if s.placeholder is not None:
                p = s.placeholder
                return p.x, p.right, p.y, p.bottom
            n = s.node
            return n.x - 0.1, n.right + 0.1, top, bottom
        return left, right, top, bottom

    def hit_test(self, x: float, y: float) -> Position:
        """Caret stop nearest to a point (em)."""
        inside, nearest = [], []
        for s in self.slots:
            l, r, t, b = self.slot_rect(s)
            dx = max(l - x, 0.0, x - r)
            dy = max(t - y, 0.0, y - b)
            if dx == 0.0 and dy == 0.0:
                inside.append(s)
            nearest.append((dx * dx + dy * dy, -s.depth, -s.order, s))
        if inside:
            slot = max(inside, key=lambda s: (s.depth, s.order))
        else:
            slot = min(nearest, key=lambda t: t[:3])[3]
        cands = [self._by_key[(id(slot), i)] for i in range(len(slot.items) + 1)
                 if (id(slot), i) in self._by_key]
        if not cands:
            return self.locate(slot.content[0])
        if slot.lines:
            def vdist(p: Position) -> float:
                return max(p.top - y, 0.0, y - p.bottom)
            best = min(vdist(p) for p in cands)
            cands = [p for p in cands if vdist(p) <= best + 1e-9]
        return min(cands, key=lambda p: abs(p.x - x))

    # ---- selection ---------------------------------------------------------
    @staticmethod
    def _lift(pos: Position, target: Slot) -> Tuple[int, int]:
        """Item index range [lo, hi] of ``target`` covered by ``pos``."""
        if pos.slot is target:
            return pos.idx, pos.idx
        s = pos.slot
        while s.owner is not None and s.owner.parent is not target:
            s = s.owner.parent
        item = s.owner
        assert item is not None
        i = target.items.index(item)
        return i, i + 1

    def selection(self, a: int, b: int) -> Optional[Selection]:
        """Structured selection between two raw offsets (None when empty)."""
        pa, pb = self.locate(a), self.locate(b)
        if pa is pb:
            return None
        chain_a = pa.slot.ancestors()
        chain_b = set(id(s) for s in pb.slot.ancestors())
        target = next(s for s in chain_a if id(s) in chain_b)
        lo1, hi1 = self._lift(pa, target)
        lo2, hi2 = self._lift(pb, target)
        lo, hi = min(lo1, lo2), max(hi1, hi2)
        if hi <= lo:
            return None
        return Selection(slot=target, lo=lo, hi=hi,
                         start=target.items[lo].start, end=target.items[hi - 1].end)

    def selection_rects(self, sel: Selection) -> List[Tuple[float, float, float, float]]:
        rects: List[List[float]] = []
        items = sel.slot.items[sel.lo:sel.hi]
        for it in items:
            if it.is_break:
                continue
            r = [it.x0, it.x1, it.top, it.bottom]
            if rects:
                last = rects[-1]
                same_line = abs((last[2] + last[3]) - (r[2] + r[3])) < 0.5 * (last[3] - last[2] + r[3] - r[2]) \
                    and it.x0 >= last[0] - 1e-9
                if same_line:
                    last[1] = max(last[1], r[1])
                    last[2], last[3] = min(last[2], r[2]), max(last[3], r[3])
                    continue
            rects.append(r)
        return [tuple(r) for r in rects]  # type: ignore[misc]

    # ---- navigation --------------------------------------------------------
    def step(self, pos: Position, direction: int) -> Position:
        i = max(0, min(len(self.positions) - 1, pos.order + (1 if direction > 0 else -1)))
        return self.positions[i]

    # ---- lines -------------------------------------------------------------
    def line_container(self, pos: Position) -> Optional[Slot]:
        """Innermost slot around ``pos`` that holds ``\\\\`` line breaks."""
        for s in pos.slot.ancestors():
            if s.lines:
                return s
        return None

    @staticmethod
    def line_of(pos: Position, container: Slot) -> int:
        """Line of ``container`` that ``pos`` is on (also for nested slots)."""
        if pos.slot is container:
            return pos.line
        s = pos.slot
        while s.owner is not None and s.owner.parent is not container:
            s = s.owner.parent
        return s.owner.line if s.owner is not None else 0

    def line_start(self, pos: Position) -> Optional[Position]:
        s = pos.slot
        if not s.lines:
            return None
        cands = [self._by_key[(id(s), i)] for i in range(len(s.items) + 1) if (id(s), i) in self._by_key]
        cands = [p for p in cands if p.line == pos.line]
        return min(cands, key=lambda p: p.idx) if cands else None

    def line_end(self, pos: Position) -> Optional[Position]:
        s = pos.slot
        if not s.lines:
            return None
        cands = [self._by_key[(id(s), i)] for i in range(len(s.items) + 1) if (id(s), i) in self._by_key]
        cands = [p for p in cands if p.line == pos.line]
        return max(cands, key=lambda p: p.idx) if cands else None

    def vertical(self, pos: Position, direction: int) -> Optional[Position]:
        """Nearest caret stop above (``direction < 0``) or below (> 0)."""
        mid = (pos.top + pos.bottom) / 2.0
        height = max(pos.bottom - pos.top, 0.2)
        best, best_cost = None, None
        container = self.line_container(pos)
        cur_line = self.line_of(pos, container) if container is not None else 0
        # Positions of the slot we are in (and of its enclosing slots) span this
        # caret vertically; "up/down" means into a *different*, nested or
        # neighbouring slot, never out to the surrounding row.
        enclosing = {id(s) for s in pos.slot.ancestors()}
        for p in self.positions:
            if id(p.slot) in enclosing:
                continue
            if container is not None:
                if container not in p.slot.ancestors() or self.line_of(p, container) != cur_line:
                    continue                # stay on this line: other lines are handled below
            pm = (p.top + p.bottom) / 2.0
            dy = pm - mid
            if direction < 0 and dy > -0.3 * height:
                continue
            if direction > 0 and dy < 0.3 * height:
                continue
            cost = abs(p.x - pos.x) * 2.0 + abs(dy)
            if best_cost is None or cost < best_cost:
                best, best_cost = p, cost
        if best is not None or container is None:
            return best
        target = cur_line + (1 if direction > 0 else -1)
        if not 0 <= target < len(container.lines):
            return None
        cands = [p for p in self.positions if p.slot is container and p.line == target]
        return min(cands, key=lambda p: abs(p.x - pos.x)) if cands else None

    # ---- text helpers ------------------------------------------------------
    def item_text(self, it: Item) -> str:
        return self.text[it.start:it.end]

    def slot_text(self, s: Slot) -> str:
        return self.text[s.content[0]:s.content[1]]


_COMMAND_RE = re.compile(r"\\([A-Za-z]+|.)")


def command_name(text: str) -> Optional[str]:
    m = _COMMAND_RE.match(text.strip())
    return m.group(1) if m else None
