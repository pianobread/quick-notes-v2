"""Commands that "complete to symbols".

``SYMBOLS`` maps a LaTeX command name (without the backslash) to the Unicode
character it renders as; the editor uses it to offer completions while a
command is being typed (``\\alp`` -> ``\\alpha`` α) and the offline layout
fake uses it to decide which commands are valid.
"""
from __future__ import annotations

from typing import List, Tuple

_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ",
    "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "ϕ", "varphi": "φ",
    "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
_OPERATORS = {
    "cdot": "⋅", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "ast": "∗",
    "star": "⋆", "circ": "∘", "bullet": "∙", "oplus": "⊕", "otimes": "⊗",
    "cup": "∪", "cap": "∩", "wedge": "∧", "vee": "∨", "setminus": "∖",
}
_RELATIONS = {
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "cong": "≅",
    "propto": "∝", "ll": "≪", "gg": "≫", "in": "∈", "notin": "∉", "ni": "∋",
    "subset": "⊂", "supset": "⊃", "subseteq": "⊆", "supseteq": "⊇",
    "mid": "∣", "parallel": "∥", "perp": "⊥",
}
_ARROWS = {
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "mapsto": "↦",
    "implies": "⟹", "iff": "⟺", "uparrow": "↑", "downarrow": "↓",
}
_MISC = {
    "infty": "∞", "partial": "∂", "nabla": "∇", "forall": "∀", "exists": "∃",
    "emptyset": "∅", "neg": "¬", "ldots": "…", "cdots": "⋯", "vdots": "⋮",
    "ddots": "⋱", "prime": "′", "hbar": "ℏ", "ell": "ℓ", "Re": "ℜ", "Im": "ℑ",
    "aleph": "ℵ", "angle": "∠", "triangle": "△", "degree": "°",
}
_BIGOPS = {"sum": "∑", "prod": "∏", "int": "∫", "oint": "∮", "iint": "∬",
           "bigcup": "⋃", "bigcap": "⋂", "coprod": "∐"}
_FUNCTIONS = {name: name for name in
              ("sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos",
               "arctan", "sinh", "cosh", "tanh", "log", "ln", "exp", "lim",
               "max", "min", "sup", "inf", "det", "gcd", "deg", "dim", "ker")}

#: names that are binary operators / relations / punctuation (used to find the
#: numerator when ``/`` is typed, and by the layout fake for spacing)
BINARY_OR_RELATION = set(_OPERATORS) | set(_RELATIONS) | set(_ARROWS)
BIG_OPERATORS = set(_BIGOPS)

SYMBOLS = {**_GREEK, **_OPERATORS, **_RELATIONS, **_ARROWS, **_MISC, **_BIGOPS, **_FUNCTIONS}

#: structural commands the editor itself understands (not "symbols")
STRUCTURAL = {"frac": "⁄", "sqrt": "√", "cbrt": "∛", "nroot": "ⁿ√", "left": "(", "right": ")", "text": "T",
              "mathbf": "B", "mathrm": "R", "mathbb": "ℝ", "mathcal": "𝒞",
              "hat": "x̂", "vec": "x⃗", "bar": "x̄", "overline": "x̅"}

#: commands that are valid in LaTeX but are not shown in the symbol list
SPACING = {";", ":", ",", "!", " ", "quad", "qquad"}


def completions(prefix: str, limit: int = 8) -> List[Tuple[str, str]]:
    """``(name, preview)`` pairs for commands starting with ``prefix``."""
    if not prefix:
        return []
    table = {**SYMBOLS, **STRUCTURAL}
    exact = [n for n in table if n == prefix]
    starts = sorted((n for n in table if n.startswith(prefix) and n != prefix), key=lambda n: (len(n), n))
    return [(n, table[n]) for n in (exact + starts)[:limit]]


def is_valid_command(name: str) -> bool:
    return name in SYMBOLS or name in STRUCTURAL or name in SPACING
