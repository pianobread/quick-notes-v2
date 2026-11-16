"""What a teacher proposes and what the user is shown."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Set, Tuple

from classify.types import LABELS, BlockInfo

CONTEXT_CHARS = 300


@dataclass(frozen=True)
class NoteBlocks:
    """One note as the classifier sees it: a stable id and its classifiable blocks."""

    uid: str
    blocks: Tuple[BlockInfo, ...]

    def context(self, index: int) -> Tuple[str, str]:
        prev = self.blocks[index - 1].text[:CONTEXT_CHARS] if index > 0 else ""
        nxt = self.blocks[index + 1].text[:CONTEXT_CHARS] if index + 1 < len(self.blocks) else ""
        return prev, nxt


@dataclass(frozen=True)
class Proposal:
    """``block.text[start:end]`` looks like ``label`` to the teacher; ``second`` is its next guess."""

    note_uid: str
    block: BlockInfo
    prev_text: str
    next_text: str
    start: int
    end: int
    label: str
    score: float
    second: Optional[str]
    second_score: float
    teacher: str

    @property
    def snippet(self) -> str:
        return self.block.text[self.start:self.end]

    @property
    def margin(self) -> float:
        """How far the first guess is ahead of the second. Small means the teacher was unsure."""
        return self.score - (self.second_score if self.second else 0.0)

    @property
    def id(self) -> str:
        return proposal_id(self.note_uid, self.block.text, self.start, self.end)


def proposal_id(note_uid: str, block_text: str, start: int, end: int) -> str:
    """The same stretch of the same text in the same note always has the same id, whichever
    teacher found it and whatever label it gave, so a decision is never asked for twice."""
    raw = f"{note_uid}\x1f{block_text}\x1f{start}\x1f{end}".encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:20]


def best_other(scores: dict, top: str, floor: float = 0.05) -> Tuple[Optional[str], float]:
    """The strongest label other than ``top`` in ``scores`` (``None`` if all are below ``floor``)."""
    best, best_score = None, 0.0
    for label in LABELS:
        if label == top:
            continue
        value = float(scores.get(label, 0.0))
        if value > best_score:
            best, best_score = label, value
    if best is None or best_score < floor:
        return None, 0.0
    return best, best_score


def order_proposals(proposals: Sequence[Proposal], mode: str = "useful",
                    skip_ids: Iterable[str] = ()) -> List[Proposal]:
    """The review order.

    ``useful``: the ones the teacher was least sure about first, taking turns between labels
    so a rare label (a question, a warning) is not buried behind a hundred definitions.
    ``note``: note by note, block by block.
    Proposals whose id is in ``skip_ids`` (already decided) are left out. Proposals with the
    same id (two teachers, or a repeated run) are listed once.
    """
    skip: Set[str] = set(skip_ids)
    seen: Set[str] = set()
    fresh: List[Proposal] = []
    for p in proposals:
        if p.id in skip or p.id in seen:
            continue
        seen.add(p.id)
        fresh.append(p)
    if mode == "note":
        return fresh
    queues = {label: sorted((p for p in fresh if p.label == label), key=lambda p: (p.margin, p.score))
              for label in LABELS}
    out: List[Proposal] = []
    while any(queues.values()):
        for label in LABELS:
            if queues[label]:
                out.append(queues[label].pop(0))
    return out
