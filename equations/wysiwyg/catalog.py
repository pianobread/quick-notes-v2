"""The catalogue of things the visual equation editor can insert from a list.

Qt-free.  Every :class:`Entry` is a piece of LaTeX plus where the caret should
go afterwards (an empty ``{}`` slot for structures such as fractions).  The
editor's symbol palette and the popup that opens when you type ``\\`` are both
built from this list; the user's *favourites* are a re-orderable list of entry
ids (the LaTeX itself) mixed with named separators, see :mod:`favorites`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from . import matrix, symbols


@dataclass(frozen=True)
class Entry:
    latex: str                      # what is inserted; also the entry's id
    label: str                      # human name ("Fraction", "alpha")
    category: str
    caret: Optional[int] = None     # caret offset inside ``latex`` (None: at the end)
    preview: str = ""               # what to draw in the list ("" -> ``latex``)
    aliases: Tuple[str, ...] = ()   # names matched while typing after a backslash

    @property
    def id(self) -> str:
        return self.latex

    @property
    def preview_latex(self) -> str:
        return self.preview or self.latex

    @property
    def command(self) -> str:
        """First alias: the name that completes this entry (``frac``, ``alpha``)."""
        return self.aliases[0] if self.aliases else ""


TEMPLATES_CATEGORY = "My templates"
CARET_MARK = "\u2038"            # where the caret goes in a template's LaTeX (‸)

CATEGORIES = [
    TEMPLATES_CATEGORY, "Structures", "Calculus", "Matrices", "Greek", "Greek capitals", "Operators",
    "Relations", "Arrows", "Sets & logic", "Functions", "Accents & fonts", "Misc",
]

_ENTRIES: List[Entry] = []


def _add(latex: str, label: str, category: str, *, caret: Optional[int] = None,
         preview: str = "", aliases: Sequence[str] = ()) -> None:
    if any(e.latex == latex for e in _ENTRIES):
        return                      # already listed in an earlier category
    _ENTRIES.append(Entry(latex, label, category, caret, preview, tuple(aliases)))


def _tpl(latex: str, label: str, category: str, preview: str, *aliases: str) -> None:
    """A structure written with ``‸`` (U+2038) where the caret goes."""
    at = latex.index("‸")
    _add(latex.replace("‸", "", 1), label, category, caret=at, preview=preview, aliases=aliases)


def _symbols(table: Dict[str, str], category: str) -> None:
    for name, char in table.items():
        _add("\\" + name, name, category, aliases=(name,))


# --- structures -----------------------------------------------------------------
S = "Structures"
_tpl(r"\frac{‸}{}", "Fraction", S, r"\frac{a}{b}", "frac", "fraction", "over", "divide")
_tpl(r"^{‸}", "Superscript (power)", S, r"x^{n}", "sup", "power", "superscript")
_tpl(r"_{‸}", "Subscript", S, r"x_{n}", "sub", "subscript", "index")
_tpl(r"\sqrt{‸}", "Square root", S, r"\sqrt{x}", "sqrt", "root", "square")
_tpl(r"\sqrt[3]{‸}", "Cube root", S, r"\sqrt[3]{x}", "cbrt", "cube")
_tpl(r"\sqrt[‸]{}", "Root with index", S, r"\sqrt[n]{x}", "nroot", "root", "nth")
_tpl(r"\binom{‸}{}", "Binomial", S, r"\binom{n}{k}", "binom", "choose")
_tpl(r"\left(‸\right)", "Parentheses", S, r"\left(x\right)", "left", "paren", "parentheses")
_tpl(r"\left[‸\right]", "Square brackets", S, r"\left[x\right]", "bracket", "brackets")
_tpl(r"\left\{‸\right\}", "Curly braces", S, r"\left\{x\right\}", "brace", "braces")
_tpl(r"\left|‸\right|", "Absolute value", S, r"\left|x\right|", "abs", "absolute", "mod")
_tpl(r"\left\|‸\right\|", "Norm", S, r"\left\|x\right\|", "norm")
_tpl(r"\left\lfloor‸\right\rfloor", "Floor", S, r"\left\lfloor x\right\rfloor", "floor")
_tpl(r"\left\lceil‸\right\rceil", "Ceiling", S, r"\left\lceil x\right\rceil", "ceil", "ceiling")

# --- calculus -------------------------------------------------------------------
C = "Calculus"
_tpl(r"\sum_{‸}^{}", "Sum", C, r"\sum_{i}^{n}", "sum")
_tpl(r"\prod_{‸}^{}", "Product", C, r"\prod_{i}^{n}", "prod", "product")
_tpl(r"\int_{‸}^{}", "Integral", C, r"\int_{a}^{b}", "int", "integral")
_tpl(r"\oint_{‸}", "Contour integral", C, r"\oint_{C}", "oint")
_tpl(r"\iint_{‸}", "Double integral", C, r"\iint_{D}", "iint")
_tpl(r"\lim_{‸}", "Limit", C, r"\lim_{x\to 0}", "lim", "limit")
_tpl(r"\frac{d}{d‸}", "Derivative", C, r"\frac{d}{dx}", "deriv", "derivative", "ddx")
_tpl(r"\frac{\partial}{\partial ‸}", "Partial derivative", C, r"\frac{\partial}{\partial x}", "pdv", "partial")
_add(r"\partial", "Partial", C, aliases=("partial",))
_add(r"\nabla", "Nabla", C, aliases=("nabla", "grad"))
_add(r"\infty", "Infinity", C, aliases=("infty", "infinity"))
_add(r"\to", "Tends to", C, aliases=("to",))

# --- matrices -------------------------------------------------------------------
M = "Matrices"
for _env, _label, _r, _c in [
    ("pmatrix", "2x2 matrix", 2, 2), ("pmatrix", "3x3 matrix", 3, 3), ("pmatrix", "Column vector (3)", 3, 1),
    ("pmatrix", "Row vector (3)", 1, 3), ("bmatrix", "2x2 matrix [ ]", 2, 2), ("vmatrix", "Determinant 2x2", 2, 2),
    ("cases", "Cases", 2, 2),
]:
    _src, _at = matrix.template(_env, _r, _c)
    # preview with letters in the cells so the shape is visible
    _grid = [[chr(ord("a") + i * _c + j) for j in range(_c)] for i in range(_r)]
    _p = "\\begin{%s}" % _env + "\\\\".join("&".join(row) for row in _grid) + "\\end{%s}" % _env
    _add(_src, _label, M, caret=_at, preview=_p, aliases=("matrix", _env) if _label.startswith("2x2 matrix") and _env == "pmatrix" else (_env,))

# --- symbols (from the completion tables) ----------------------------------------
_symbols({k: v for k, v in symbols._GREEK.items() if k[0].islower()}, "Greek")
_symbols({k: v for k, v in symbols._GREEK.items() if k[0].isupper()}, "Greek capitals")
_symbols(symbols._OPERATORS, "Operators")
_symbols(symbols._RELATIONS, "Relations")
_symbols(symbols._ARROWS, "Arrows")
_SETS = "Sets & logic"
for _n in ("forall", "exists", "neg", "emptyset", "wedge", "vee"):
    _add("\\" + _n, _n, _SETS, aliases=(_n,))
for _n, _l in (("N", "Natural numbers"), ("Z", "Integers"), ("Q", "Rationals"), ("R", "Reals"), ("C", "Complex numbers")):
    _add(r"\mathbb{%s}" % _n, _l, _SETS, aliases=("bb" + _n, "mathbb" + _n))
_symbols({n: symbols.SYMBOLS[n] for n in ("sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
                                          "sinh", "cosh", "tanh", "log", "ln", "exp", "max", "min", "sup", "inf",
                                          "det", "gcd", "dim", "ker")}, "Functions")

# --- accents and fonts ----------------------------------------------------------
A = "Accents & fonts"
_tpl(r"\hat{‸}", "Hat", A, r"\hat{x}", "hat")
_tpl(r"\vec{‸}", "Vector arrow", A, r"\vec{v}", "vec", "vector")
_tpl(r"\bar{‸}", "Bar", A, r"\bar{x}", "bar")
_tpl(r"\overline{‸}", "Overline", A, r"\overline{AB}", "overline")
_tpl(r"\underline{‸}", "Underline", A, r"\underline{x}", "underline")
_tpl(r"\tilde{‸}", "Tilde", A, r"\tilde{x}", "tilde")
_tpl(r"\dot{‸}", "Dot", A, r"\dot{x}", "dot")
_tpl(r"\text{‸}", "Text", A, r"\text{text}", "text")
_tpl(r"\mathbf{‸}", "Bold", A, r"\mathbf{x}", "mathbf", "bold")
_tpl(r"\mathrm{‸}", "Upright", A, r"\mathrm{d}", "mathrm", "roman")
_tpl(r"\mathbb{‸}", "Blackboard bold", A, r"\mathbb{R}", "mathbb", "blackboard")
_tpl(r"\mathcal{‸}", "Calligraphic", A, r"\mathcal{L}", "mathcal", "calligraphic")

# --- misc -----------------------------------------------------------------------
X = "Misc"
for _n in ("ldots", "cdots", "vdots", "ddots", "hbar", "ell", "angle", "triangle", "prime", "aleph", "Re", "Im"):
    _add("\\" + _n, _n, X, aliases=(_n,))
_add(r"^\circ", "Degree", X, aliases=("deg", "degree", "circ"), preview=r"90^\circ")
_add(r"\,", "Thin space", X, preview=r"a\,b", aliases=("thin",))
_add(r"\quad", "Wide space", X, preview=r"a\quad b", aliases=("quad",))

_BUILTIN: List[Entry] = list(_ENTRIES)
ENTRIES: List[Entry] = list(_BUILTIN)       # built-ins, then the user's templates (kept in place)
BY_ID: Dict[str, Entry] = {e.id: e for e in ENTRIES}


# --- the user's own templates ---------------------------------------------------------
def template_alias(raw: str) -> str:
    """A template's shortcut as it can be typed after a backslash: letters only."""
    return "".join(ch for ch in (raw or "") if ch.isascii() and ch.isalpha())[:24]


def clean_template(item: object) -> Optional[Dict[str, str]]:
    """``{"name", "latex", "alias"}`` with everything trimmed, or None when unusable."""
    if not isinstance(item, dict) or not isinstance(item.get("latex"), str):
        return None
    latex = item["latex"].replace("\r", " ").replace("\n", " ").strip()
    if not latex.replace(CARET_MARK, "").strip():
        return None
    name = item.get("name") if isinstance(item.get("name"), str) else ""
    alias = item.get("alias") if isinstance(item.get("alias"), str) else ""
    return {"name": name.strip()[:60] or latex.replace(CARET_MARK, "")[:30],
            "latex": latex[:2000], "alias": template_alias(alias)}


def _template_caret(latex: str) -> Tuple[str, Optional[int]]:
    """Split the caret mark off; without one the caret goes into the first empty ``{}``."""
    if CARET_MARK in latex:
        at = latex.index(CARET_MARK)
        return latex.replace(CARET_MARK, ""), at
    at = latex.find("{}")
    return latex, (at + 1 if at >= 0 else None)


def template_entry(item: Dict[str, str]) -> Entry:
    latex, caret = _template_caret(item["latex"])
    preview = latex.replace("{}", "{\\square}")
    aliases = (item["alias"],) if item.get("alias") else ()
    return Entry(latex, item["name"], TEMPLATES_CATEGORY, caret, preview, aliases)


def set_user_templates(items: Optional[Sequence[object]]) -> List[Dict[str, str]]:
    """Replace the user's templates; returns the cleaned list that was kept.

    They join the ``\\`` list and the symbol list like any built-in. A template whose LaTeX is
    already in the catalogue (or listed twice) is dropped, since the LaTeX is the entry's id."""
    builtin_ids = {e.id for e in _BUILTIN}
    kept, entries = [], []
    for raw in items or ():
        item = clean_template(raw)
        if item is None:
            continue
        entry = template_entry(item)
        if entry.id in builtin_ids or any(e.id == entry.id for e in entries):
            continue
        kept.append(item)
        entries.append(entry)
    ENTRIES[:] = entries + _BUILTIN
    BY_ID.clear()
    BY_ID.update({e.id: e for e in ENTRIES})
    return kept


def user_templates() -> List[Entry]:
    return [e for e in ENTRIES if e.category == TEMPLATES_CATEGORY]


def by_category() -> List[Tuple[str, List[Entry]]]:
    out = []
    for cat in CATEGORIES:
        items = [e for e in ENTRIES if e.category == cat]
        if items:
            out.append((cat, items))
    return out


def get(entry_id: str) -> Optional[Entry]:
    return BY_ID.get(entry_id)


def get_by_label(label: str) -> Entry:
    return next(e for e in ENTRIES if e.label == label)


def search(query: str, favorites: Sequence[str] = (), limit: int = 60, substring: bool = True) -> List[Entry]:
    """Entries matching what was typed after a backslash (or in a search box).

    Better matches come first and, among equally good ones, favourites; an empty
    query lists the favourites followed by everything else.  ``substring=False``
    keeps only names / words that *start* with the query (the ``\\`` list)."""
    q = query.strip().lower().lstrip("\\")
    fav_rank = {fid: i for i, fid in enumerate(favorites)}
    scored = []
    for order, e in enumerate(ENTRIES):
        if not q:
            score = 0
        else:
            names = [a.lower() for a in e.aliases]
            if e.category != TEMPLATES_CATEGORY:        # a template's LaTeX is not a command name
                names.append(e.latex.lower().lstrip("\\"))
            words = e.label.lower().split()
            if any(n == q for n in names):
                score = 0
            elif any(n.startswith(q) for n in names):
                score = 1
            elif any(w.startswith(q) for w in words):
                score = 2
            elif substring and (q in e.label.lower() or any(q in n for n in names)):
                score = 3
            else:
                continue
        fav = fav_rank.get(e.id)
        scored.append((score, (0 if fav is not None else 1), fav if fav is not None else order, order, e))
    scored.sort(key=lambda t: t[:4])
    return [t[4] for t in scored][:limit]
