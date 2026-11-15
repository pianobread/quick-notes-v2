"""Data types shared by every part of the classifier."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Tuple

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
    #: ``[start, end)`` character ranges of ``text`` that are bold (span engines only;
    #: whole-block engines ignore it, so ``FEATURES_VERSION`` is unchanged).
    bold_ranges: Tuple[Tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Span:
    """A labelled stretch of a block's cleaned ``text``: ``text[start:end]``."""

    start: int
    end: int
    label: str
    score: float = 1.0


@dataclass(frozen=True)
class LabelResult:
    """What the classifier says about one block."""

    scores: Dict[str, float] = field(default_factory=dict)
    labels: FrozenSet[str] = frozenset()
    source: str = "rules"           # "rules" | "model"
    #: Where inside the block the labels apply. Empty for whole-block engines, in which
    #: case the labels cover the whole block.
    spans: Tuple[Span, ...] = ()


EMPTY_RESULT = LabelResult()
