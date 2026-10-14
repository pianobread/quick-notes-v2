"""Python model of the box tree returned by ``ratex_layout_json``.

Qt-free on purpose: the structural editor (``structure.py`` / ``model.py``)
and its tests only ever see :class:`LayoutDoc`, so they can be driven with
JSON produced by the real DLL or by ``fake_layout.FakeLayout``.

Coordinates are **em of the root font size**, y down, origin at the top-left
of the equation *without* padding. A point maps to the SVG that
``renderer.render_svg(latex, font_size=F, padding=P)`` produced as
``px = em * F + P``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

Range = Tuple[int, int]


class LayoutError(ValueError):
    """The JSON is not a layout document this module understands."""


@dataclass
class Glyph:
    char: str
    x: float
    src: Optional[Range]


@dataclass
class LayoutNode:
    kind: str
    x: float
    y: float          # top edge
    w: float
    h: float          # height above the baseline
    d: float          # depth below the baseline
    baseline: float
    scale: float = 1.0
    role: Optional[str] = None
    node: Optional[str] = None
    tags: List[Tuple[str, Range]] = field(default_factory=list)
    src: Optional[Range] = None
    content: Optional[Range] = None
    derived: bool = False
    char: Optional[str] = None
    glyphs: List[Glyph] = field(default_factory=list)
    row: Optional[int] = None
    col: Optional[int] = None
    bar: Optional[Tuple[float, float]] = None
    children: List["LayoutNode"] = field(default_factory=list)
    parent: Optional["LayoutNode"] = field(default=None, repr=False, compare=False)

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.baseline + self.d

    def walk(self) -> Iterator["LayoutNode"]:
        yield self
        for c in self.children:
            yield from c.walk()

    def contains_point(self, px: float, py: float, pad: float = 0.0) -> bool:
        return (self.x - pad <= px <= self.right + pad
                and self.y - pad <= py <= self.bottom + pad)


@dataclass
class LayoutDoc:
    latex: str
    width: float
    height: float
    depth: float
    px_per_em: float
    padding: float
    root: LayoutNode
    display_mode: bool = True

    @property
    def baseline(self) -> float:
        return self.height

    def to_px(self, em: float) -> float:
        """em -> SVG user units (the viewBox frame)."""
        return em * self.px_per_em + self.padding

    @property
    def svg_size(self) -> Tuple[float, float]:
        return (self.width * self.px_per_em + 2 * self.padding,
                (self.height + self.depth) * self.px_per_em + 2 * self.padding)


def _range(v, what: str) -> Optional[Range]:
    if v is None:
        return None
    try:
        a, b = int(v[0]), int(v[1])
    except (TypeError, ValueError, IndexError) as exc:
        raise LayoutError(f"bad range for {what}: {v!r}") from exc
    if a > b:
        raise LayoutError(f"inverted range for {what}: {v!r}")
    return (a, b)


def _node(d: dict, parent: Optional[LayoutNode]) -> LayoutNode:
    try:
        n = LayoutNode(
            kind=str(d["kind"]),
            x=float(d["x"]), y=float(d["y"]), w=float(d["w"]),
            h=float(d["h"]), d=float(d["d"]),
            baseline=float(d.get("baseline", float(d["y"]) + float(d["h"]))),
            scale=float(d.get("scale", 1.0)),
            role=d.get("role"),
            node=d.get("node"),
            tags=[(str(t["node"]), _range(t["src"], "tag") or (0, 0)) for t in d.get("tags", [])],
            src=_range(d.get("src"), "src"),
            content=_range(d.get("content"), "content"),
            derived=bool(d.get("derived", False)),
            char=d.get("char"),
            glyphs=[Glyph(str(g["char"]), float(g["x"]), _range(g.get("src"), "glyph"))
                    for g in d.get("glyphs", [])],
            row=d.get("row"), col=d.get("col"),
            bar=(float(d["bar"]["y"]), float(d["bar"]["thickness"])) if d.get("bar") else None,
            parent=parent,
        )
    except KeyError as exc:
        raise LayoutError(f"layout node is missing field {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise LayoutError(f"malformed layout node: {exc}") from exc
    n.children = [_node(c, n) for c in d.get("children", [])]
    return n


def parse_layout(data: Union[str, bytes, dict]) -> LayoutDoc:
    """Parse the JSON of ``ratex_layout_json`` (text, bytes or a dict)."""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode("utf-8")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise LayoutError(f"layout is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LayoutError("layout JSON must be an object")
    if data.get("version") != 1:
        raise LayoutError(f"unsupported layout version {data.get('version')!r}")
    try:
        return LayoutDoc(
            latex=str(data["latex"]),
            width=float(data["width"]), height=float(data["height"]), depth=float(data["depth"]),
            px_per_em=float(data["px_per_em"]), padding=float(data["padding"]),
            root=_node(data["root"], None),
            display_mode=bool(data.get("display_mode", True)),
        )
    except KeyError as exc:
        raise LayoutError(f"layout document is missing field {exc}") from exc


def remap_ranges(doc: LayoutDoc, fn: Callable[[int], int], latex: str) -> LayoutDoc:
    """Rewrite every source offset through ``fn`` (monotonic) in place.

    Used when the layout was computed for a slightly different string than
    the one the user is editing (placeholders inserted into empty slots).
    """
    def r(v: Optional[Range]) -> Optional[Range]:
        return None if v is None else (fn(v[0]), fn(v[1]))

    for n in doc.root.walk():
        n.src = r(n.src)
        n.content = r(n.content)
        n.tags = [(name, r(rg)) for name, rg in n.tags]  # type: ignore[misc]
        for g in n.glyphs:
            g.src = r(g.src)
    doc.latex = latex
    return doc
