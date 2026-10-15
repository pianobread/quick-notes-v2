"""The user's favourite symbols: an ordered list of entries and named separators.

Qt-free.  Stored in the settings file as plain JSON::

    [{"sep": "Structures"}, {"id": "\\frac{}{}"}, {"id": "\\sqrt{}"}, {"sep": "Greek"}, ...]

``id`` is an entry id from :mod:`catalog` (its LaTeX).  Unknown ids are dropped when
loading so a catalogue change never breaks an old settings file.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from . import catalog

Item = Dict[str, str]

DEFAULT_FAVORITES: List[Item] = (
    [{"sep": "Structures"}]
    + [{"id": i} for i in (r"\frac{}{}", r"\sqrt{}", r"\sqrt[3]{}", r"\sqrt[]{}", "^{}", "_{}", r"\left(\right)")]
    + [{"sep": "Calculus"}]
    + [{"id": i} for i in (r"\sum_{}^{}", r"\int_{}^{}", r"\lim_{}", r"\partial", r"\infty")]
    + [{"sep": "Matrices"}]
    + [{"id": catalog.get_by_label("2x2 matrix").id}, {"id": catalog.get_by_label("3x3 matrix").id}]
    + [{"sep": "Greek"}]
    + [{"id": "\\" + n} for n in ("alpha", "beta", "gamma", "delta", "theta", "lambda", "mu", "pi", "sigma", "phi", "omega")]
    + [{"sep": "Operators"}]
    + [{"id": "\\" + n} for n in ("cdot", "times", "div", "pm", "leq", "geq", "neq", "approx", "to", "Rightarrow")]
)


def default() -> List[Item]:
    return [dict(i) for i in DEFAULT_FAVORITES]


def normalize(raw: Optional[Sequence[object]]) -> List[Item]:
    """Validate a stored list; ``None`` (never customised) gives the defaults."""
    if raw is None:
        return default()
    out: List[Item] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("sep"), str):
            out.append({"sep": item["sep"][:60]})
        elif isinstance(item.get("id"), str) and catalog.get(item["id"]) is not None:
            out.append({"id": item["id"]})
    return out


def ids(items: Sequence[Item]) -> List[str]:
    """Entry ids in order (separators skipped), for ranking search results."""
    return [i["id"] for i in items if "id" in i]


def insert(items: List[Item], index: int, new: Item) -> List[Item]:
    index = max(0, min(index, len(items)))
    return items[:index] + [dict(new)] + items[index:]


def move(items: List[Item], src: int, dst: int) -> List[Item]:
    """Move ``items[src]`` so it ends up *before* the element that was at ``dst``
    (``dst == len(items)`` puts it last)."""
    if not 0 <= src < len(items):
        return list(items)
    item = items[src]
    rest = items[:src] + items[src + 1:]
    if dst > src:
        dst -= 1
    dst = max(0, min(dst, len(rest)))
    return rest[:dst] + [item] + rest[dst:]


def remove(items: List[Item], index: int) -> List[Item]:
    return items[:index] + items[index + 1:]
