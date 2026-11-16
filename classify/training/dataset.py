"""The user's review decisions: an append-only file, and the training examples built from it.

One JSON object per line. A line is either a ``decision`` (what the user said about one
proposed stretch, with the text, the formatting and the neighbouring blocks it was judged in)
or an ``undo`` of the last decision for an id. The newest line for an id wins, so correcting
yourself never rewrites the file and a crash can only lose the line being written.

The file holds note text. It stays in the profile folder; never put it in a log or a patch.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Set, Tuple

from classify.training.proposals import Proposal
from classify.types import LABELS, BlockInfo

logger = logging.getLogger(__name__)

FORMAT = 1
ACCEPT, ALT, SET, REJECT = "accept", "alt", "set", "reject"
DECISIONS = (ACCEPT, ALT, SET, REJECT)

#: One note in five is never trained on, so models can be compared on notes they have not seen.
HOLDOUT_EVERY = 5


def is_holdout(note_uid: str) -> bool:
    """Stable: a note is a test note in every session, whichever notes were reviewed before."""
    digest = hashlib.sha256(note_uid.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % HOLDOUT_EVERY == 0


# -- block <-> json ---------------------------------------------------------------

def block_to_dict(block: BlockInfo) -> dict:
    return {
        "text": block.text, "heading": block.heading, "bold_fraction": round(block.bold_fraction, 4),
        "bold_any": block.bold_any, "list_item": block.list_item, "checkbox": block.checkbox,
        "pos": block.pos, "n": block.n_in_note, "bold_ranges": [[a, b] for a, b in block.bold_ranges],
    }


def block_from_dict(data: dict) -> BlockInfo:
    return BlockInfo(
        text=str(data["text"]), heading=int(data.get("heading", 0)),
        bold_fraction=float(data.get("bold_fraction", 0.0)), bold_any=bool(data.get("bold_any", False)),
        list_item=bool(data.get("list_item", False)), checkbox=bool(data.get("checkbox", False)),
        pos=int(data.get("pos", 0)), n_in_note=int(data.get("n", 1)),
        bold_ranges=tuple((int(a), int(b)) for a, b in data.get("bold_ranges", ())),
    )


@dataclass(frozen=True)
class Decision:
    id: str
    decision: str                  # accept | alt | set | reject
    label: Optional[str]           # what the user decided; None for reject
    note_uid: str
    block: BlockInfo
    prev_text: str
    next_text: str
    start: int
    end: int
    top: str                       # the teacher's first guess
    top_score: float
    second: Optional[str]
    second_score: float
    teacher: str
    ts: str = ""

    @property
    def snippet(self) -> str:
        return self.block.text[self.start:self.end]


def decision_record(proposal: Proposal, decision: str, label: Optional[str]) -> dict:
    if decision not in DECISIONS:
        raise ValueError(f"unknown decision {decision!r}")
    if (label is None) != (decision == REJECT):
        raise ValueError("a label is given exactly when the decision is not a reject")
    if label is not None and label not in LABELS:
        raise ValueError(f"unknown label {label!r}")
    return {
        "v": FORMAT, "t": "decision", "id": proposal.id, "ts": _now(), "decision": decision, "label": label,
        "note": proposal.note_uid, "block": block_to_dict(proposal.block),
        "prev": proposal.prev_text, "next": proposal.next_text,
        "span": [proposal.start, proposal.end], "snippet": proposal.snippet,
        "top": proposal.label, "top_score": round(proposal.score, 4),
        "second": proposal.second, "second_score": round(proposal.second_score, 4),
        "teacher": proposal.teacher,
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _decision_from(record: dict) -> Optional[Decision]:
    try:
        label = record.get("label")
        kind = record["decision"]
        if kind not in DECISIONS or (label is not None and label not in LABELS):
            return None
        if (label is None) != (kind == REJECT) or record["top"] not in LABELS:
            return None
        block = block_from_dict(record["block"])
        start, end = (int(x) for x in record["span"])
        if not (0 <= start < end <= len(block.text)):
            return None
        second = record.get("second")
        return Decision(
            id=str(record["id"]), decision=kind, label=label, note_uid=str(record["note"]), block=block,
            prev_text=str(record.get("prev", "")), next_text=str(record.get("next", "")), start=start, end=end,
            top=record["top"], top_score=float(record.get("top_score", 0.0)),
            second=second if second in LABELS else None, second_score=float(record.get("second_score", 0.0)),
            teacher=str(record.get("teacher", "")), ts=str(record.get("ts", "")))
    except (KeyError, TypeError, ValueError):
        return None


class ReviewStore:
    """Append-only decisions file. One writer (the UI thread)."""

    def __init__(self, path: str):
        self.path = path

    # -- reading ------------------------------------------------------------------
    def _records(self) -> List[dict]:
        out: List[dict] = []
        try:
            with open(self.path, encoding="utf-8", newline="") as handle:
                for line_no, line in enumerate(handle, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except ValueError:
                        logger.warning("Review file: line %d is damaged and was skipped", line_no)
                        continue
                    if isinstance(record, dict):
                        out.append(record)
        except FileNotFoundError:
            pass
        return out

    def decisions(self) -> Dict[str, Decision]:
        """The standing decision per id, in the order they were first made."""
        standing: Dict[str, Decision] = {}
        for record in self._records():
            kind = record.get("t")
            if kind == "undo":
                standing.pop(str(record.get("id", "")), None)
            elif kind == "decision":
                decision = _decision_from(record)
                if decision is not None:
                    standing.pop(decision.id, None)      # a changed mind moves to the end
                    standing[decision.id] = decision
        return standing

    # -- writing ------------------------------------------------------------------
    def _append(self, record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        prefix = ""
        try:
            with open(self.path, "rb") as probe:
                probe.seek(0, os.SEEK_END)
                if probe.tell() > 0:
                    probe.seek(-1, os.SEEK_END)
                    if probe.read(1) != b"\n":          # a torn last line from a crash
                        prefix = "\n"
        except FileNotFoundError:
            pass
        with open(self.path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(prefix + line)
            handle.flush()
            os.fsync(handle.fileno())

    def record(self, proposal: Proposal, decision: str, label: Optional[str]) -> None:
        self._append(decision_record(proposal, decision, label))

    def undo(self, proposal_id: str) -> None:
        self._append({"v": FORMAT, "t": "undo", "id": proposal_id, "ts": _now()})


# -- examples ---------------------------------------------------------------------

@dataclass
class Example:
    """Everything the user said about one block of one note."""

    note_uid: str
    block: BlockInfo
    positive: Set[str] = field(default_factory=set)       # labels that apply somewhere in the block
    reviewed: Set[str] = field(default_factory=set)       # labels the user judged (the rest are unknown)
    spans: List[Tuple[int, int, str]] = field(default_factory=list)   # accepted stretches

    @property
    def negative(self) -> Set[str]:
        return self.reviewed - self.positive


def examples_from(decisions: Iterable[Decision]) -> List[Example]:
    """Group decisions by block.

    * accept / alt / set: the chosen label applies; for alt and set the teacher's first guess
      is judged wrong for that stretch.
    * reject: the teacher's first guess is wrong for that stretch.
    A label is negative for a block only if it was judged and no stretch of the block got it.
    Labels the user never saw for a block stay unknown: they are not counted as negatives.
    """
    by_block: Dict[Tuple[str, str], Example] = {}
    for d in decisions:
        key = (d.note_uid, d.block.text)
        ex = by_block.get(key)
        if ex is None:
            ex = by_block[key] = Example(d.note_uid, d.block)
        if d.label is not None:
            ex.positive.add(d.label)
            ex.reviewed.add(d.label)
            ex.spans.append((d.start, d.end, d.label))
        if d.decision != ACCEPT:
            ex.reviewed.add(d.top)
    return list(by_block.values())


def split_examples(examples: Iterable[Example]) -> Tuple[List[Example], List[Example]]:
    """(train, holdout) by note."""
    train, test = [], []
    for ex in examples:
        (test if is_holdout(ex.note_uid) else train).append(ex)
    return train, test


def counts(decisions: Iterable[Decision]) -> Dict[str, Dict[str, int]]:
    """Per label: how many stretches were accepted/chosen (``yes``) and how many first guesses
    were turned down (``no``)."""
    out = {label: {"yes": 0, "no": 0} for label in LABELS}
    for d in decisions:
        if d.label is not None:
            out[d.label]["yes"] += 1
        if d.decision != ACCEPT:
            out[d.top]["no"] += 1
    return out
