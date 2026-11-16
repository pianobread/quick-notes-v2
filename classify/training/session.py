"""One review sitting: the queue of proposals, the user's answers, undo. Qt-free.

Every answer is written to the review file at once, so closing the window or a crash loses
nothing. ``skip`` is the one answer that is not written: a skipped snippet is simply asked
again in a later sitting."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from classify.training.dataset import ACCEPT, ALT, REJECT, SET, ReviewStore
from classify.training.proposals import Proposal
from classify.types import LABELS

SKIP = "skip"


@dataclass(frozen=True)
class _Step:
    proposal: Proposal
    kind: str                      # accept | alt | set | reject | skip


class ReviewSession:
    def __init__(self, proposals: Sequence[Proposal], store: ReviewStore):
        self._queue: List[Proposal] = list(proposals)
        self._store = store
        self._at = 0
        self._history: List[_Step] = []

    # -- where we are ---------------------------------------------------------
    @property
    def total(self) -> int:
        return len(self._queue)

    @property
    def position(self) -> int:
        """How many have been answered or skipped so far."""
        return self._at

    @property
    def finished(self) -> bool:
        return self._at >= len(self._queue)

    @property
    def current(self) -> Optional[Proposal]:
        return None if self.finished else self._queue[self._at]

    @property
    def can_undo(self) -> bool:
        return bool(self._history)

    def answered(self) -> Dict[str, int]:
        """This sitting's answers by kind (skips included)."""
        out = {ACCEPT: 0, ALT: 0, SET: 0, REJECT: 0, SKIP: 0}
        for step in self._history:
            out[step.kind] += 1
        return out

    # -- answering ------------------------------------------------------------
    def _advance(self, proposal: Proposal, kind: str) -> None:
        self._history.append(_Step(proposal, kind))
        self._at += 1

    def accept(self) -> bool:
        p = self.current
        if p is None:
            return False
        self._store.record(p, ACCEPT, p.label)
        self._advance(p, ACCEPT)
        return True

    def alternative(self) -> bool:
        """Choose the teacher's second guess. Does nothing when there is none."""
        p = self.current
        if p is None or p.second is None:
            return False
        self._store.record(p, ALT, p.second)
        self._advance(p, ALT)
        return True

    def set_label(self, label: str) -> bool:
        """Choose any label. Choosing the first guess is an accept, the second an alternative."""
        p = self.current
        if p is None or label not in LABELS:
            return False
        if label == p.label:
            return self.accept()
        if label == p.second:
            return self.alternative()
        self._store.record(p, SET, label)
        self._advance(p, SET)
        return True

    def reject(self) -> bool:
        p = self.current
        if p is None:
            return False
        self._store.record(p, REJECT, None)
        self._advance(p, REJECT)
        return True

    def skip(self) -> bool:
        p = self.current
        if p is None:
            return False
        self._advance(p, SKIP)
        return True

    def undo(self) -> Optional[Proposal]:
        """Take back the last answer and show that snippet again."""
        if not self._history:
            return None
        step = self._history.pop()
        if step.kind != SKIP:
            self._store.undo(step.proposal.id)
        self._at -= 1
        return step.proposal
