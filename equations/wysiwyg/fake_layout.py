r"""A small, deterministic stand-in for ``ratex_layout_json``.

It parses a useful subset of LaTeX (letters, digits, operators, ``\\command``
symbols, ``{}`` groups, ``\\frac``, ``\\sqrt[n]{}``, ``^``/``_``, ``\\left..
\\right``, ``\\phantom``, ``\;``) and emits JSON in exactly the schema of the
real bridge -- same node kinds, roles, tags and source ranges, with
plausible (not typographically exact) geometry. It lets the editor model and
its tests run anywhere, with arbitrary text typed into the editor, without
the native DLL. ``tests/wysiwyg/test_real_parity.py`` checks that its
*structure* agrees with the real engine whenever the real bridge is
available.

Unknown commands, unbalanced braces and missing arguments raise
:class:`FakeLayoutError`, like a real parse error.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .symbols import BINARY_OR_RELATION, BIG_OPERATORS, SPACING, SYMBOLS, is_valid_command


class FakeLayoutError(ValueError):
    pass


_BIN_CHARS = set("+-*=<>")
_ARITH_DELIMS = {"(": "open", ")": "close", "[": "open", "]": "close"}
CHAR_W = 0.5
MEDIUM = 0.222


@dataclass
class Box:
    kind: str
    w: float
    h: float
    d: float
    tags: List[Tuple[str, Tuple[int, int]]] = field(default_factory=list)
    src: Optional[Tuple[int, int]] = None
    content: Optional[Tuple[int, int]] = None
    role: Optional[str] = None
    char: Optional[str] = None
    # (child, dx from parent's left, dy baseline shift: + is down)
    kids: List[Tuple["Box", float, float]] = field(default_factory=list)
    scale: float = 1.0
    bar: Optional[Tuple[float, float]] = None
    row: Optional[int] = None
    col: Optional[int] = None


class _Parser:
    def __init__(self, text: str):
        self.t = text
        self.i = 0

    # ---- helpers -----------------------------------------------------------
    def peek(self) -> str:
        return self.t[self.i] if self.i < len(self.t) else ""

    def skip_ws(self) -> None:
        while self.i < len(self.t) and self.t[self.i].isspace():
            self.i += 1

    def command_at(self) -> Optional[Tuple[str, int]]:
        if self.peek() != "\\":
            return None
        j = self.i + 1
        if j < len(self.t) and self.t[j].isalpha():
            while j < len(self.t) and self.t[j].isalpha():
                j += 1
        else:
            j += 1
        if j > len(self.t):
            raise FakeLayoutError("Incomplete control sequence")
        return self.t[self.i + 1:j], j

    # ---- grammar -----------------------------------------------------------
    def expr(self, stop: str = "") -> List[dict]:
        out: List[dict] = []
        while True:
            self.skip_ws()
            c = self.peek()
            if c == "" or c == "}" or (stop == "]" and c == "]"):
                return out
            cmd = self.command_at()
            if cmd and cmd[0] == "right":
                return out
            out.append(self.atom())

    def atom(self) -> dict:
        start = self.i
        base = self.base()
        sup = sub = None
        while True:
            self.skip_ws()
            c = self.peek()
            if c == "^":
                if sup is not None:
                    raise FakeLayoutError("Double superscript")
                self.i += 1
                sup = self.arg("superscript")
            elif c == "_":
                if sub is not None:
                    raise FakeLayoutError("Double subscript")
                self.i += 1
                sub = self.arg("subscript")
            else:
                break
        if sup is None and sub is None:
            return base
        return {"type": "supsub", "base": base, "sup": sup, "sub": sub, "src": (start, self.i)}

    def arg(self, what: str) -> dict:
        self.skip_ws()
        if self.peek() in ("", "}", "^", "_"):
            raise FakeLayoutError(f"Expected group after {what}")
        return self.base()

    def group(self) -> dict:
        start = self.i
        self.i += 1
        body = self.expr()
        if self.peek() != "}":
            raise FakeLayoutError("Unexpected end of input: missing }")
        self.i += 1
        return {"type": "group", "body": body, "src": (start, self.i), "content": (start + 1, self.i - 1)}

    def base(self) -> dict:
        self.skip_ws()
        c = self.peek()
        start = self.i
        if c == "":
            raise FakeLayoutError("Unexpected end of input")
        if c == "{":
            return self.group()
        if c == "}":
            raise FakeLayoutError("Unexpected }")
        if c == "\\":
            name, j = self.command_at()  # type: ignore[misc]
            self.i = j
            if name == "frac":
                a = self.arg("frac numerator")
                b = self.arg("frac denominator")
                return {"type": "frac", "num": a, "den": b, "src": (start, self.i)}
            if name == "sqrt":
                self.skip_ws()
                index = None
                if self.peek() == "[":
                    s0 = self.i
                    self.i += 1
                    body = self.expr("]")
                    if self.peek() != "]":
                        raise FakeLayoutError("Unclosed [")
                    self.i += 1
                    index = {"type": "group", "body": body, "src": (s0, self.i),
                             "content": (s0 + 1, self.i - 1)}
                rad = self.arg("sqrt")
                return {"type": "sqrt", "index": index, "rad": rad, "src": (start, self.i)}
            if name == "left":
                self.skip_ws()
                d = self.peek()
                if d == "":
                    raise FakeLayoutError("Missing delimiter after \\left")
                self.i += 1 if d != "\\" else len(self.command_at()[0]) + 1  # type: ignore[index]
                inner_start = self.i
                body = self.expr()
                inner_end = self.i
                cmd = self.command_at()
                if not cmd or cmd[0] != "right":
                    raise FakeLayoutError("Missing \\right")
                self.i = cmd[1]
                self.skip_ws()
                if self.peek() == "":
                    raise FakeLayoutError("Missing delimiter after \\right")
                self.i += 1 if self.peek() != "\\" else len(self.command_at()[0]) + 1  # type: ignore[index]
                return {"type": "leftright", "body": body, "src": (start, self.i),
                        "inner": (inner_start, inner_end)}
            if name == "phantom":
                a = self.arg("phantom")
                return {"type": "phantom", "arg": a, "src": (start, self.i)}
            if name in (";", ":", ",", "!", " ", "quad", "qquad"):
                return {"type": "space", "name": name, "src": (start, self.i)}
            if name in ("{", "}"):                      # the brace glyphs
                return {"type": "char", "ch": name, "src": (start, self.i)}
            if name in SYMBOLS:
                return {"type": "symbol", "name": name, "src": (start, self.i)}
            raise FakeLayoutError(f"Undefined control sequence: \\{name}")
        self.i += 1
        return {"type": "char", "ch": c, "src": (start, self.i)}


class FakeLayout:
    """Callable layout provider: ``FakeLayout()(latex) -> dict`` (the JSON schema)."""

    def __init__(self, display_mode: bool = True):
        self.display_mode = display_mode
        self.calls = 0
        self.fail_on: Optional[str] = None  # substring that forces a parse error (tests)

    # ---- public ------------------------------------------------------------
    def __call__(self, latex: str) -> Dict[str, Any]:
        self.calls += 1
        if self.fail_on and self.fail_on in latex:
            raise FakeLayoutError(f"forced failure for {latex!r}")
        p = _Parser(latex)
        items = p.expr()
        p.skip_ws()
        if p.i < len(latex):
            raise FakeLayoutError(f"Unexpected {latex[p.i]!r} at {p.i}")
        root = self._row(items, 1.0, role="root", content=(0, len(latex)), src=(0, len(latex)))
        width, height, depth = root.w, root.h, root.d
        node = self._emit(root, 0.0, height)
        node["role"] = "root"
        return {
            "version": 1, "latex": latex, "length": len(latex),
            "display_mode": self.display_mode, "px_per_em": 100.0, "padding": 2.0,
            "width": width, "height": height, "depth": depth, "baseline": height,
            "svg": {"width": width * 100 + 4, "height": (height + depth) * 100 + 4},
            "root": node,
        }

    def layout_json(self, latex: str, *, display_mode: bool = True,
                    font_size: float = 40.0, padding: float = 10.0) -> bytes:
        """Bridge-shaped entry point (``FakeRaTeXBridge.layout_json``)."""
        doc = self(latex)
        doc["px_per_em"], doc["padding"] = font_size, padding
        doc["svg"] = {"width": doc["width"] * font_size + 2 * padding,
                      "height": (doc["height"] + doc["depth"]) * font_size + 2 * padding}
        return json.dumps(doc).encode("utf-8")

    # ---- layout ------------------------------------------------------------
    def _glyph(self, ch: str, tag: str, src, scale: float, role=None) -> Box:
        h = 0.694 if ch.isupper() or ch.isdigit() else 0.431
        return Box("glyph", CHAR_W * scale, h * scale, 0.0, [(tag, src)], src, src, role, ch, scale=scale)

    def _item(self, n: dict, scale: float, role: Optional[str] = None) -> Box:
        t = n["type"]
        if t == "char":
            ch = n["ch"]
            tag = "textord" if ch.isdigit() else ("atom" if ch in _BIN_CHARS or ch in _ARITH_DELIMS
                                                 or ch in ",;:" else "mathord")
            return self._glyph(ch, tag, n["src"], scale, role)
        if t == "symbol":
            name = n["name"]
            tag = "op" if name in BIG_OPERATORS else ("atom" if name in BINARY_OR_RELATION else "mathord")
            b = self._glyph(SYMBOLS[name], tag, n["src"], scale, role)
            if name in BIG_OPERATORS:
                b.w, b.h, b.d = 1.0 * scale, 0.75 * scale, 0.25 * scale
            if len(SYMBOLS[name]) > 1:  # function names such as sin
                b.w = 0.45 * len(SYMBOLS[name]) * scale
            return b
        if t == "space":
            w = {";": 0.278, ":": 0.222, ",": 0.167, "!": -0.167, " ": 0.25, "quad": 1.0, "qquad": 2.0}[n["name"]]
            return Box("kern", w * scale, 0, 0, [("spacing", n["src"])], n["src"], n["src"], role, scale=scale)
        if t == "phantom":
            inner = self._item(n["arg"], scale)
            return Box("empty", inner.w, inner.h, inner.d, [("phantom", n["src"])], n["src"], n["src"], role,
                       scale=scale)
        if t == "group":
            return self._group(n, scale, role)
        if t == "frac":
            return self._frac(n, scale, role)
        if t == "sqrt":
            return self._sqrt(n, scale, role)
        if t == "supsub":
            return self._supsub(n, scale, role)
        if t == "leftright":
            return self._leftright(n, scale, role)
        raise AssertionError(t)

    def _group(self, n: dict, scale: float, role: Optional[str]) -> Box:
        b = self._row(n["body"], scale, role=role, content=n["content"], src=n["src"], tag="ordgroup")
        return b

    def _row(self, items: List[dict], scale: float, role=None, content=None, src=None, tag=None) -> Box:
        boxes: List[Box] = []
        prev_cls: Optional[str] = None
        for it in items:
            b = self._item(it, scale)
            cls = self._cls(it)
            if prev_cls is not None and cls is not None and ("bin" in (prev_cls, cls) or "rel" in (prev_cls, cls)):
                if not (prev_cls in ("bin", "rel") and cls in ("bin", "rel") and False):
                    boxes.append(Box("kern", MEDIUM * scale, 0, 0))
            boxes.append(b)
            if cls is not None:
                prev_cls = cls
        tags = [(tag, src)] if tag and src else []
        if not boxes:
            return Box("empty", 0, 0, 0, tags, src, content, role, scale=scale)
        x, kids = 0.0, []
        for b in boxes:
            kids.append((b, x, 0.0))
            x += b.w
        h = max(b.h for b in boxes)
        d = max(b.d for b in boxes)
        return Box("row", x, h, d, tags, src, content, role, kids=kids, scale=scale)

    @staticmethod
    def _cls(it: dict) -> Optional[str]:
        if it["type"] == "char":
            if it["ch"] in "+-*":
                return "bin"
            if it["ch"] in "=<>":
                return "rel"
            return "ord"
        if it["type"] == "symbol":
            if it["name"] in ("cdot", "times", "pm", "mp", "div", "ast", "cup", "cap", "wedge", "vee"):
                return "bin"
            if it["name"] in BINARY_OR_RELATION:
                return "rel"
            return "ord"
        if it["type"] == "space":
            return None
        return "ord"

    def _frac(self, n: dict, scale: float, role) -> Box:
        num = self._slot(n["num"], scale, "numerator")
        den = self._slot(n["den"], scale, "denominator")
        w = max(num.w, den.w) + 0.0
        axis = 0.25 * scale
        h = axis + 0.2 * scale + num.h + num.d + 0.45 * scale
        d = den.h + den.d + 0.2 * scale - axis + 0.1 * scale
        kids = [(num, (w - num.w) / 2, -(axis + 0.2 * scale + num.d + 0.0)),
                (den, (w - den.w) / 2, (den.h - axis) + 0.2 * scale + 0.0)]
        b = Box("fraction", w, h, d, [("genfrac", n["src"])], n["src"], n["src"], role, kids=kids,
                scale=scale, bar=(-axis, 0.04 * scale))
        # genfrac boxes are wrapped in 0.12em null delimiter spaces by the real engine; the
        # bridge folds them away, so the fake simply omits them.
        return b

    def _slot(self, n: dict, scale: float, role: str) -> Box:
        b = self._item(n, scale, role=role)
        b.role = role
        return b

    def _sqrt(self, n: dict, scale: float, role) -> Box:
        rad = self._slot(n["rad"], scale, "radicand")
        idx = self._slot(n["index"], 0.5 * scale, "index") if n["index"] else None
        pre = 0.83 * scale + (idx.w * 0.8 if idx else 0.0)
        h = rad.h + 0.18 * scale
        d = rad.d
        kids = [(rad, pre, 0.0)]
        if idx:
            kids.insert(0, (idx, 0.28 * scale, -0.35 * scale * 1.0 - 0.0))
        return Box("radical", pre + rad.w, h, d, [("sqrt", n["src"])], n["src"], n["src"], role,
                   kids=kids, scale=scale)

    def _supsub(self, n: dict, scale: float, role) -> Box:
        base = self._item(n["base"], scale, role="base")
        base.role = "base"
        s = 0.7 * scale
        sup = self._slot(n["sup"], s, "superscript") if n["sup"] else None
        sub = self._slot(n["sub"], s, "subscript") if n["sub"] else None
        kids = [(base, 0.0, 0.0)]
        w = base.w
        h, d = base.h, base.d
        sw = max(sup.w if sup else 0.0, sub.w if sub else 0.0)
        if sup:
            up = max(base.h - 0.25 * scale, 0.4 * scale)
            kids.append((sup, base.w, -up))
            h = max(h, up + sup.h)
        if sub:
            down = 0.15 * scale + 0.1 * sub.h
            kids.append((sub, base.w, down))
            d = max(d, down + sub.d)
        kind = "oplimits" if n["base"].get("type") == "symbol" and n["base"]["name"] in BIG_OPERATORS else "supsub"
        return Box(kind, w + sw, h, d, [("supsub", n["src"])], n["src"], n["src"], role, kids=kids, scale=scale)

    def _leftright(self, n: dict, scale: float, role) -> Box:
        inner = self._row(n["body"], scale, role="inner", content=n["inner"], src=n["inner"], tag="leftright-inner")
        h = max(inner.h, 0.75 * scale)
        d = max(inner.d, 0.25 * scale)
        dl = Box("glyph", 0.39 * scale, h, d, role="left-delim", char="(", scale=scale)
        dr = Box("glyph", 0.39 * scale, h, d, role="right-delim", char=")", scale=scale)
        kids = [(dl, 0.0, 0.0), (inner, dl.w, 0.0), (dr, dl.w + inner.w, 0.0)]
        return Box("leftright", dl.w + inner.w + dr.w, h, d, [("leftright", n["src"])], n["src"], n["src"], role,
                   kids=kids, scale=scale)

    # ---- emit --------------------------------------------------------------
    def _emit(self, b: Box, x: float, baseline: float) -> dict:
        derived = False
        src, content = b.src, b.content
        node: Dict[str, Any] = {
            "kind": b.kind,
            "tags": [{"node": n, "src": list(r)} for n, r in b.tags],
            "x": x, "y": baseline - b.h, "w": b.w, "h": b.h, "d": b.d,
            "baseline": baseline, "scale": b.scale,
        }
        if b.role:
            node["role"] = b.role
        if b.tags:
            node["node"] = b.tags[0][0]
        kids = [self._emit(c, x + dx, baseline + dy) for c, dx, dy in b.kids]
        if src is None and kids:
            rs = [k["src"] for k in kids if k.get("src")]
            if rs:
                src = (min(r[0] for r in rs), max(r[1] for r in rs))
                content = src
                derived = True
        node["src"] = list(src) if src else None
        node["content"] = list(content) if content else (list(src) if src else None)
        if derived:
            node["derived"] = True
        if b.char is not None:
            node["char"] = b.char
        if b.bar:
            node["bar"] = {"y": baseline + b.bar[0], "thickness": b.bar[1]}
        node["children"] = kids
        return node
