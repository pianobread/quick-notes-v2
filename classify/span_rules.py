"""Rule-based spans: the block rules applied to each clause, plus bold phrases.

This is the span baseline and the silver-label source for training the model heads. It is
precision-first like ``rules.py`` and uses the same patterns (``rule_hits``), so a block's
rule labels are the union of its clauses' rule labels (plus continuation, see below).
"""
from __future__ import annotations

from dataclasses import replace
from typing import List, Optional, Sequence

from classify.rules import rule_hits
from classify.segment import Segment, segment
from classify.spans import merge_spans
from classify.types import BlockInfo, Span

#: Labels a ``which`` / ``so`` / ``because`` / ``otherwise`` clause inherits from the clause
#: before it (a continuation is usually the same kind of statement). Tasks and questions do not.
INHERIT = frozenset({"def", "key", "ex", "warn"})


def _bold_inside(block: BlockInfo, start: int, end: int):
    return [(max(a, start), min(b, end)) for a, b in block.bold_ranges if a < end and b > start]


def segment_block(block: BlockInfo, seg: Segment, first: bool) -> BlockInfo:
    """The clause as a BlockInfo of its own (position fields are not used by rules)."""
    inside = _bold_inside(block, seg.start, seg.end)
    text = block.text[seg.start:seg.end]
    bold_chars = sum(len("".join(block.text[a:b].split())) for a, b in inside)
    visible = len("".join(text.split()))
    return BlockInfo(
        text=text, heading=block.heading if first else 0,
        bold_fraction=bold_chars / visible if visible else 0.0,
        bold_any=False,                       # bold is turned into key spans below, not whole-clause key
        list_item=block.list_item and first, checkbox=block.checkbox and first,
        bold_ranges=(),
    )


def rule_spans(block: BlockInfo, segments: Optional[Sequence[Segment]] = None) -> List[Span]:
    if not block.text:
        return []
    segs = list(segments) if segments is not None else segment(block.text)
    spans: List[Span] = []
    previous_labels: List[str] = []
    for i, seg in enumerate(segs):
        sub = segment_block(block, seg, i == 0)
        labels = [label for label, hit in rule_hits(sub).items() if hit]
        score = 1.0
        if not labels and seg.kind == "continue":
            labels = [l for l in previous_labels if l in INHERIT]
            score = 0.5
        for label in labels:
            spans.append(Span(seg.content_start, seg.end, label, score))
        previous_labels = labels
        if not block.heading:
            for a, b in _bold_inside(block, seg.start, seg.end):
                words = len(block.text[a:b].split())
                covers = (b - a) >= 0.5 * (seg.end - seg.start)
                if words >= 2 or covers:
                    spans.append(Span(seg.content_start if covers else a, seg.end if covers else b, "key", 1.0))
    return merge_spans(block.text, spans)
