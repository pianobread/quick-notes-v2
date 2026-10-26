"""Pure editing rules: text + caret (+ structure) in, text + caret out.

Nothing here knows about Qt, layouts as pixels, undo or rendering. Every
function takes the *current* LaTeX, the caret as a source offset and (when a
fresh one is available) the :class:`~.structure.Structure` of that exact
text, and returns an :class:`Edit` describing the new text and caret.

Structure-aware rules need a structure; without one (the text currently does
not parse) they degrade to plain text editing, which is what lets the user
type their way out of a syntax error.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from . import symbols
from .structure import TEXT_WRAPPERS, Item, Position, Slot, Structure

OPERATOR_CHARS = set("+-−=<>≤≥≠≈≡±∓×÷·∙∗⋅,;:∈∉⊂⊃⊆⊇→←⇒⇔∧∨")
OPERATOR_COMMANDS = set(symbols.BINARY_OR_RELATION) | {"mid", "colon"}
#: completion names that are not LaTeX commands: they only stand for a template
PSEUDO_COMMANDS = {"cbrt", "nroot"}
#: words that become a root when typed without a backslash
ROOT_WORDS = {"sqrt": r"\sqrt{}", "cbrt": r"\sqrt[3]{}"}
OPENERS = {"(": ")", "[": "]"}
CLOSERS = {")": "(", "]": "["}
_PENDING_RE = re.compile(r"(?<!\\)\\([A-Za-z]*)$")

# commands that become a structure with empty slots when completed
STRUCTURE_TEMPLATES = {
    "frac": (r"\frac{}{}", len(r"\frac{")),
    "sqrt": (r"\sqrt{}", len(r"\sqrt{")),
    "cbrt": (r"\sqrt[3]{}", len(r"\sqrt[3]{")),
    "nroot": (r"\sqrt[]{}", len(r"\sqrt[")),
    "left": (r"\left(\right)", len(r"\left(")),
    "text": (r"\text{}", len(r"\text{")),
    "mathbf": (r"\mathbf{}", len(r"\mathbf{")),
    "mathrm": (r"\mathrm{}", len(r"\mathrm{")),
    "mathbb": (r"\mathbb{}", len(r"\mathbb{")),
    "mathcal": (r"\mathcal{}", len(r"\mathcal{")),
    "hat": (r"\hat{}", len(r"\hat{")),
    "vec": (r"\vec{}", len(r"\vec{")),
    "bar": (r"\bar{}", len(r"\bar{")),
    "overline": (r"\overline{}", len(r"\overline{")),
}


@dataclass
class Edit:
    text: str
    caret: int


@dataclass
class Move:
    """A caret-only result (no text change)."""
    caret: int


Result = Optional[object]  # Edit | Move | None


# --------------------------------------------------------------------------
# command mode ("\alp|")
# --------------------------------------------------------------------------

def pending_command(text: str, caret: int) -> Optional[Tuple[str, int]]:
    """``(name, start)`` of the control word being typed right before the
    caret (``\\alp`` -> ``("alp", index of the backslash)``), else None."""
    m = _PENDING_RE.search(text[:caret])
    if not m:
        return None
    return m.group(1), m.start()


def complete_command(text: str, caret: int, name: str) -> Edit:
    """Replace the pending ``\\prefix`` by the full command ``name``.

    Structural commands (``\\frac``, ``\\sqrt``, ...) are inserted together
    with their empty slots and the caret goes into the first one; symbols get a
    separating space when a letter or digit follows so they stay valid.
    """
    pend = pending_command(text, caret)
    assert pend is not None
    _, start = pend
    tail = text[caret:]
    if name in STRUCTURE_TEMPLATES:
        tpl, inside = STRUCTURE_TEMPLATES[name]
        return Edit(text[:start] + tpl + tail, start + inside)
    sep = " " if tail[:1].isalnum() else ""
    new = "\\" + name + sep
    return Edit(text[:start] + new + tail, start + len(new))


def _extends_command(text: str, caret: int, ch: str) -> bool:
    """True if typing the letter ``ch`` continues the pending command rather than
    ending it (``\\in`` + ``t``) -- False when the command is already complete and
    the letter would make an unknown name (``\\alpha`` + ``x``)."""
    pend = pending_command(text, caret)
    if pend is None:
        return False
    name = pend[0]
    if not name:
        return True
    if symbols.completions(name + ch, 1):
        return True
    return not symbols.is_valid_command(name)


# --------------------------------------------------------------------------
# inserting
# --------------------------------------------------------------------------

def insert_plain(text: str, caret: int, s: str) -> Edit:
    return Edit(text[:caret] + s + text[caret:], caret + len(s))


def _is_boundary(st: Structure, it: Item) -> bool:
    """Items that end the operand to the left of a typed ``/``."""
    if it.is_struct:
        return False
    t = st.item_text(it).strip()
    if t.startswith("\\"):
        name = t[1:]
        return name in OPERATOR_COMMANDS or name in symbols.SPACING
    if not t:
        return True
    ch = t[0]
    return ch in OPERATOR_CHARS or ch in OPENERS


def _operand_start(st: Structure, slot: Slot, idx: int) -> int:
    """Index of the first item of the operand ending before ``idx``."""
    j = idx
    while j > 0:
        it = slot.items[j - 1]
        t = st.item_text(it).strip()
        if not it.is_struct and t in CLOSERS:
            depth, k = 0, j - 1
            while k >= 0:
                tk = st.item_text(slot.items[k]).strip() if not slot.items[k].is_struct else ""
                if tk in CLOSERS:
                    depth += 1
                elif tk in OPENERS:
                    depth -= 1
                    if depth == 0:
                        break
                k -= 1
            j = max(k, 0)
            break
        if _is_boundary(st, it):
            break
        j -= 1
    return j


def make_fraction(text: str, caret: int, st: Optional[Structure]) -> Edit:
    if st is None:
        return insert_plain(text, caret, "/")
    pos = st.locate(caret)
    slot, idx = pos.slot, pos.idx
    j = _operand_start(st, slot, idx)
    if j < idx:
        start = slot.items[j].start
        end = slot.items[idx - 1].end
        operand = text[start:end]
        # a single parenthesised group becomes the bare numerator
        if len(operand) >= 2 and operand[0] in OPENERS and operand[-1] == OPENERS[operand[0]]:
            inner = operand[1:-1]
            if _balanced(inner):
                operand = inner.strip()
    else:
        start = max(caret, 0)
        operand = ""
        # keep any whitespace between the previous item and the caret
        start = caret
    replace_to = max(caret, slot.items[idx - 1].end if idx > 0 else caret)
    new = text[:start] + "\\frac{" + operand + "}{}" + text[replace_to:]
    # With an operand the caret goes to the (empty) denominator; with nothing
    # to the left the numerator is empty too, so that is where typing starts.
    inner = len("\\frac{") + (len(operand) + len("}{") if operand else 0)
    return Edit(new, start + inner)


def _balanced(s: str) -> bool:
    depth = 0
    for ch in s:
        if ch in OPENERS:
            depth += 1
        elif ch in CLOSERS:
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def make_script(text: str, caret: int, st: Optional[Structure], op: str) -> Result:
    """``^`` / ``_``: attach (or jump into) a superscript / subscript."""
    if st is None:
        return insert_plain(text, caret, op)
    role = "superscript" if op == "^" else "subscript"
    pos = st.locate(caret)
    slot, idx = pos.slot, pos.idx
    owner = slot.owner
    if (owner is not None and owner.struct in ("supsub", "oplimits") and slot.role == "base"
            and idx >= len(slot.items)):
        # the caret sits between a base and its existing script(s): same as after the item
        slot, idx = owner.parent, owner.parent.items.index(owner) + 1
    if idx > 0:
        prev = slot.items[idx - 1]
        if prev.struct in ("supsub", "oplimits"):
            existing = [s for s in prev.slots if s.role == role]
            if existing:
                return Move(existing[0].content[1])      # jump into the existing script
            at = max(prev.end, min(caret, prev.end + _ws_len(text, prev.end)))
            new = text[:at] + op + "{}" + text[at:]
            return Edit(new, at + 2)
        new = text[:caret] + op + "{}" + text[caret:]
        return Edit(new, caret + 2)
    new = text[:caret] + "{}" + op + "{}" + text[caret:]
    return Edit(new, caret + 4)


def _ws_len(text: str, at: int) -> int:
    n = 0
    while at + n < len(text) and text[at + n].isspace():
        n += 1
    return n


def make_root_word(text: str, caret: int) -> Optional[Edit]:
    """Typing the word ``sqrt`` / ``cbrt`` (not preceded by a letter or backslash)."""
    for word, tpl in ROOT_WORDS.items():
        if not text[:caret].endswith(word):
            continue
        start = caret - len(word)
        if start > 0 and (text[start - 1].isalpha() or text[start - 1] == "\\"):
            continue
        inside = len(tpl) - 1 if "[3]" not in tpl else len(r"\sqrt[3]{")
        if tpl == r"\sqrt{}":
            inside = len(r"\sqrt{")
        return Edit(text[:start] + tpl + text[caret:], start + inside)
    return None


make_sqrt = make_root_word      # older name


def _in_text_mode(st: Optional[Structure], caret: int) -> bool:
    """True when the caret is inside ``\\text{..}`` and friends, where spaces are real."""
    if st is None:
        return False
    owner = st.locate(caret).slot.owner
    return owner is not None and getattr(owner.node, "node", None) in TEXT_WRAPPERS


def type_brace(text: str, caret: int, ch: str) -> Edit:
    """``{`` / ``}`` typed in the visual editor.

    They mean the visible brace glyphs, so ``{`` is written ``\\{`` -- except where a
    group is what is meant: right after a command that takes an argument (``\\frac`` +
    ``{`` completes it with its slots) and after ``^`` / ``_`` (``x^`` + ``{`` is a group).
    Typed right after a lone backslash it is already the escape, so it goes in as is.
    """
    pend = pending_command(text, caret)
    if pend is not None:
        name, start = pend
        if not name:
            return insert_plain(text, caret, ch)                  # \ + { is already \{
        if ch == "{":
            tpl = STRUCTURE_TEMPLATES.get(name)
            if tpl is None:
                from . import catalog
                entry = next((e for e in catalog.ENTRIES
                              if e.caret is not None and e.latex.startswith("\\" + name)
                              and not e.latex[1 + len(name):2 + len(name)].isalpha()), None)
                tpl = (entry.latex, entry.caret) if entry is not None else None
            if tpl is not None:
                return Edit(text[:start] + tpl[0] + text[caret:], start + tpl[1])
    if ch == "{" and text[:caret].rstrip()[-1:] in ("^", "_"):
        return Edit(text[:caret] + "{}" + text[caret:], caret + 1)
    return insert_plain(text, caret, "\\" + ch)


def type_char(text: str, caret: int, ch: str, st: Optional[Structure]) -> Result:
    """The rules applied when a single character is typed (no selection)."""
    if ch == " ":
        pend = pending_command(text, caret)
        if pend is not None and pend[0]:
            if symbols.is_valid_command(pend[0]) and pend[0] not in PSEUDO_COMMANDS:
                return insert_plain(text, caret, " ")          # terminates the command
            cands = symbols.completions(pend[0], 1)
            if cands:
                return complete_command(text, caret, cands[0][0])
            return insert_plain(text, caret, " ")
        if _in_text_mode(st, caret):
            return insert_plain(text, caret, " ")               # \text{a b}: a real space
        # LaTeX ignores a plain space in math, so a typed space would look like it was
        # swallowed. Write it as a visible one; every further space adds another.
        return insert_plain(text, caret, "\\;")
    if ch in "{}":
        return type_brace(text, caret, ch)
    if ch == "/":
        return make_fraction(text, caret, st)
    if ch in "^_":
        return make_script(text, caret, st, ch)
    if ch.isalpha() and ch.isascii():
        pend = pending_command(text, caret)
        if pend is not None and pend[0] and not _extends_command(text, caret, ch):
            e = insert_plain(text, caret, " " + ch)               # \alpha + x -> \alpha x
            return e
        e = insert_plain(text, caret, ch)
        if ch == "t":
            sq = make_root_word(e.text, e.caret)
            if sq is not None:
                return sq
        return e
    return insert_plain(text, caret, ch)


# --------------------------------------------------------------------------
# deleting
# --------------------------------------------------------------------------

def _slot_content_text(st: Structure, s: Slot) -> str:
    return st.text[s.content[0]:s.content[1]]


def _all_empty(st: Structure, owner: Item) -> bool:
    return all(not s.items and not _slot_content_text(st, s).strip() for s in owner.slots)


def _script_op_start(text: str, slot: Slot) -> int:
    """Index of the ``^`` / ``_`` that introduces script ``slot``."""
    i = (slot.node.src or slot.content)[0] - 1
    while i > 0 and text[i].isspace():
        i -= 1
    return i if i >= 0 and text[i] in "^_" else (slot.node.src or slot.content)[0]


def _unwrap(st: Structure, owner: Item, slot: Slot) -> Edit:
    """Remove ``owner``'s syntax but keep its content inline."""
    text = st.text
    if owner.struct in ("supsub", "oplimits"):
        op = _script_op_start(text, slot)
        end = (slot.node.src or slot.content)[1]
        content = _slot_content_text(st, slot)
        cut = op
        scripts = [s for s in owner.slots if s.role != "base"]
        base = next((s for s in owner.slots if s.role == "base"), None)
        if (len(scripts) == 1 and base is not None and not base.items
                and not _slot_content_text(st, base).strip() and text[:op].endswith("{}")
                and op - 2 >= owner.start):
            cut = op - 2                  # `{}^{2}`: the empty base goes with its only script
        return Edit(text[:cut] + content + text[end:], cut)
    if owner.struct == "radical":
        keep = [s for s in owner.slots if s.role == "radicand"] or owner.slots
    else:
        keep = owner.slots
    pieces, caret_in = [], 0
    for s in keep:
        if s is slot:
            caret_in = sum(len(p) for p in pieces)
        pieces.append(_slot_content_text(st, s))
    joined = "".join(pieces)
    return Edit(text[:owner.start] + joined + text[owner.end:], owner.start + caret_in)


def _delete_item_range(text: str, start: int, end: int) -> Edit:
    return Edit(text[:start] + text[end:], start)


def _whole_array(owner: Item) -> Tuple[int, int]:
    """Source range of a matrix *including* its ``\\begin{..}`` / ``\\end{..}``.

    The ``array`` box only spans the body; the ``\\left``-style wrapper item
    around it spans the environment (``pmatrix`` etc.).
    """
    wrapper = owner.parent.owner
    if wrapper is not None and wrapper.struct == "leftright":
        return wrapper.start, wrapper.end
    return owner.start, owner.end


def _remove_leaf(st: Structure, slot: Slot, it: Item, caret: int) -> Edit:
    """Delete one item of ``slot``.

    A brace-less script argument (``x^2``) cannot simply lose its only item --
    ``x^`` is not valid LaTeX -- so it is replaced by an empty group ``{}``.
    """
    text = st.text
    start, end = min(caret, it.start), max(caret, it.end)
    # array cells / delimiters / plain groups legitimately have no braces of their own
    braceless = (slot.owner is not None
                 and slot.owner.struct not in ("array", "leftright", "group", "wrapper")
                 and slot.role != "index"                       # ``[..]`` delimits a root index
                 and len(slot.items) == 1
                 and not (slot.content[0] > 0 and text[slot.content[0] - 1] == "{"))
    if braceless:
        return Edit(text[:start] + "{}" + text[end:], start + 1)
    return _delete_item_range(text, start, end)


def backspace(text: str, caret: int, st: Optional[Structure]) -> Result:
    if caret <= 0:
        return None
    if st is None:
        pend = pending_command(text, caret)
        return Edit(text[:caret - 1] + text[caret:], caret - 1)
    pos = st.locate(caret)
    slot, idx = pos.slot, pos.idx
    while True:
        while idx > 0:
            prev = slot.items[idx - 1]
            if prev.is_struct and prev.slots:
                if _all_empty(st, prev):
                    return _delete_item_range(text, prev.start, max(caret, prev.end))
                inner = prev.slots[-1]
                if inner.content[1] != caret:
                    return Move(inner.content[1])                 # step into the structure
                # Brace-less script (``x^2``): the end of the argument *is* the
                # caret, so there is nothing to step over -- edit inside instead.
                slot, idx = inner, len(inner.items)
                continue
            return _remove_leaf(st, slot, prev, caret)
        owner = slot.owner
        if owner is not None and owner.struct in ("supsub", "oplimits") and slot.role == "base":
            # The start of a script item's base is also "just in front of the whole item"
            # (``a-|x_{1}``: the caret after the minus is the start of the base ``x``).  There is
            # nothing to unwrap there: Backspace acts on whatever precedes the whole script item.
            slot, idx = owner.parent, owner.parent.items.index(owner)
            caret = owner.start
            continue
        # at the start of a slot
        if owner is None:
            # root: delete stray whitespace to the left, if any
            return Edit(text[:caret - 1] + text[caret:], caret - 1) if caret > 0 and text[caret - 1].isspace() else None
        if owner.struct == "array":
            body = re.sub(r"\\\\|&|\s+", "", text[owner.start:owner.end])
            # the engine can omit cells (a trailing row ending in an empty cell), so
            # also require that the *source* of the body holds nothing but separators
            if _all_empty(st, owner) and not body:
                return _delete_item_range(text, *_whole_array(owner))
            i = owner.slots.index(slot)
            if i > 0:                                   # to the end of the previous cell
                return Move(owner.slots[i - 1].content[1])
            front = _whole_array(owner)[0]              # first cell: out, in front of the matrix
            if front != caret:
                return Move(front)
            slot, idx, caret = owner.parent, owner.parent.items.index(owner), owner.start
            continue
        if owner.struct == "radical" and slot.role == "index":
            if not slot.items and not _slot_content_text(st, slot).strip():
                return remove_root_index(st, owner)
            return Move(owner.start)
        if owner.struct in ("supsub", "oplimits"):
            return _unwrap(st, owner, slot)
        if _all_empty(st, owner):
            return _delete_item_range(text, owner.start, owner.end)
        unwrapped = _unwrap(st, owner, slot)
        if unwrapped.text != text:
            return unwrapped
        # Nothing to unwrap (a matrix cell's group has no braces of its own): the caret is really
        # just in front of the owner, so Backspace acts on whatever precedes it.
        slot, idx, caret = owner.parent, owner.parent.items.index(owner), owner.start


def delete_forward(text: str, caret: int, st: Optional[Structure]) -> Result:
    if caret >= len(text):
        return None
    if st is None:
        return Edit(text[:caret] + text[caret + 1:], caret)
    pos = st.locate(caret)
    slot, idx = pos.slot, pos.idx
    while True:
        if idx < len(slot.items):
            nxt = slot.items[idx]
            if nxt.is_struct and nxt.slots:
                if _all_empty(st, nxt):
                    return _delete_item_range(text, min(caret, nxt.start), nxt.end)
                inside = nxt.slots[0].content[0]
                if inside != caret:
                    return Move(inside)                       # step into the structure
                slot, idx = nxt.slots[0], 0                   # already at its start: delete from there
                continue
            return _remove_leaf(st, slot, nxt, caret)
        owner = slot.owner
        if owner is None:
            return Edit(text[:caret] + text[caret + 1:], caret) if text[caret:caret + 1].isspace() else None
        i = owner.slots.index(slot)
        if i + 1 < len(owner.slots):
            target = owner.slots[i + 1].content[0]
        else:
            target = _whole_array(owner)[1] if owner.struct == "array" else owner.end   # out, behind it
        if target != caret:
            return Move(target)
        # That would not move the caret: it is already at the very end of the owner (a matrix body
        # ends where its \end{..} begins, a cell's group where the cell ends).  Go on from there.
        slot, idx = owner.parent, owner.parent.items.index(owner) + 1


def delete_range(text: str, start: int, end: int) -> Edit:
    return Edit(text[:start] + text[end:], start)


def wrap_numerator(text: str, start: int, end: int) -> Edit:
    """``/`` typed over a selection: the selection becomes the numerator."""
    sel = text[start:end]
    new = text[:start] + "\\frac{" + sel + "}{}" + text[end:]
    return Edit(new, start + len("\\frac{") + len(sel) + len("}{"))


# --------------------------------------------------------------------------
# roots
# --------------------------------------------------------------------------

def remove_root_index(st: Structure, owner: Item) -> Edit:
    """``\\sqrt[3]{x}`` -> ``\\sqrt{x}`` (caret at the start of the radicand)."""
    text = st.text
    index = next(s for s in owner.slots if s.role == "index")
    rad = next(s for s in owner.slots if s.role == "radicand")
    lo = (index.node.src or index.content)[0]
    hi = (index.node.src or index.content)[1]
    new = text[:lo] + text[hi:]
    return Edit(new, rad.content[0] - (hi - lo))


def add_root_index(st: Structure, owner: Item) -> Edit:
    """``\\sqrt{x}`` -> ``\\sqrt[]{x}`` with the caret inside the new index."""
    text = st.text
    rad = next(s for s in owner.slots if s.role == "radicand")
    at = (rad.node.src or rad.content)[0]
    return Edit(text[:at] + "[]" + text[at:], at + 1)


# --------------------------------------------------------------------------
# new lines
# --------------------------------------------------------------------------

def make_newline(text: str, caret: int, st: Optional[Structure]) -> Edit:
    """Enter: start a new line. Inside a nested slot the break goes after the
    outermost structure so a fraction or a root is never torn apart."""
    at = caret
    if st is not None:
        pos = st.locate(caret)
        slot = pos.slot
        item = None
        while slot.owner is not None:
            item = slot.owner
            slot = item.parent
        if item is not None:
            at = item.end
    return Edit(text[:at] + "\\\\" + text[at:], at + 2)
