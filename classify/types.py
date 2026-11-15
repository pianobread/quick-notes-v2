"""Data types shared by every part of the classifier."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet

#: def = definition, key = key point, act = action item, q = question,
#: ex = example, warn = warning.
LABELS = ("def", "key", "act", "q", "ex", "warn")

LABEL_NAMES = {
    "def": "Definition",
    "key": "Key point",
    "act": "Action",
    "q": "Question",
    "ex": "Example",
    "warn": "Warning",
}


@dataclass(frozen=True)
class BlockInfo:
    """One block (paragraph or list item) of a note, with the formatting facts the
    classifier uses. ``text`` is already cleaned (see ``classify.text.clean_text``)."""

    text: str
    heading: int = 0                # 0 = body text, 1..3 = heading level
    bold_fraction: float = 0.0      # share of the visible characters that are bold
    bold_any: bool = False
    list_item: bool = False
    checkbox: bool = False
    pos: int = 0                    # index of the block in the note
    n_in_note: int = 1              # number of blocks in the note


@dataclass(frozen=True)
class LabelResult:
    """What the classifier says about one block."""

    scores: Dict[str, float] = field(default_factory=dict)
    labels: FrozenSet[str] = frozenset()
    source: str = "rules"           # "rules" | "model"


EMPTY_RESULT = LabelResult()
