"""Span utilities: words, turning per-word scores into spans, snapping to clauses, resolving
overlaps for painting, and scoring spans against gold annotations. Pure Python, no numpy
(the numpy model code calls into this)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from classify.segment import Segment
from classify.types import LABELS, Span

_WORD = re.compile(r"\S+")
_TRAILING = ".,;:!"
#: A gap made only of one of these words (and punctuation) does not split a span in two.
_LINKING = re.compile(r"\W*(?:but|so|and|which|because|since|otherwise|unless|while|yet|then|that is|so that)?\W*",
                      re.IGNORECASE)

#: When two labels cover the same characters the first one in this list is painted.
PAINT_PRIORITY = ("warn", "act", "q", "def", "ex", "key")


def word_ranges(text: str) -> List[Tuple[int, int]]:
    """Whitespace-delimited words of ``text`` as ``(start, end)``. The unit of the word
    head and of the evaluation."""
    return [(m.start(), m.end()) for m in _WORD.finditer(text)]


def trim_span(text: str, start: int, end: int) -> Tuple[int, int]:
    """Drop whitespace and trailing punctuation from a span's end (a highlight should not
    end on a comma or full stop) and whitespace from its start."""
    while start < end and text[start].isspace():
        start += 1
    while end > start and (text[end - 1].isspace() or text[end - 1] in _TRAILING):
        end -= 1
    return start, end


# -- words to spans ---------------------------------------------------------------

@dataclass(frozen=True)
class DecodeConfig:
    high: float = 0.5           # a word at or above this starts a span
    low: float = 0.35           # neighbours at or above this extend it
    min_words: int = 2          # shorter runs are dropped
    bridge: int = 1             # a gap of up to this many words inside a span is filled
    snap: bool = True           # extend a span to a whole clause it mostly covers
    snap_cover: float = 0.5


def _runs(prob: Sequence[float], cfg: DecodeConfig, high: float, low: float) -> List[Tuple[int, int]]:
    n = len(prob)
    on = [False] * n
    for i in range(n):
        if prob[i] >= high:
            on[i] = True
    changed = True
    while changed:                                  # hysteresis: grow into neighbours >= low
        changed = False
        for i in range(n):
            if on[i]:
                continue
            if prob[i] >= low and ((i > 0 and on[i - 1]) or (i + 1 < n and on[i + 1])):
                on[i] = True
                changed = True
    i = 0
    while i < n:                                    # bridge short gaps
        if not on[i]:
            j = i
            while j < n and not on[j]:
                j += 1
            if 0 < i and j < n and (j - i) <= cfg.bridge:
                for k in range(i, j):
                    on[k] = True
            i = j
        else:
            i += 1
    runs: List[Tuple[int, int]] = []
    i = 0
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


def decode_label(text: str, prob: Sequence[float], label: str, segments: Sequence[Segment],
                 cfg: DecodeConfig = DecodeConfig(), high: Optional[float] = None,
                 low: Optional[float] = None) -> List[Span]:
    """Spans for one label from one probability per word of ``text``."""
    words = word_ranges(text)
    if len(prob) != len(words):
        raise ValueError("one probability per word expected")
    hi = cfg.high if high is None else high
    lo = min(cfg.low if low is None else low, hi)
    spans: List[Span] = []
    for a, b in _runs(prob, cfg, hi, lo):
        if b - a < cfg.min_words:
            continue
        start, end = words[a][0], words[b - 1][1]
        if cfg.snap:
            start, end = snap_to_segments(text, start, end, segments, cfg.snap_cover)
        start, end = trim_span(text, start, end)
        if end > start:
            score = sum(prob[a:b]) / (b - a)
            spans.append(Span(start, end, label, float(score)))
    return merge_spans(text, spans)


def snap_to_segments(text: str, start: int, end: int, segments: Sequence[Segment],
                     cover: float = 0.5) -> Tuple[int, int]:
    """Grow ``[start, end)`` to the edges of every clause it covers at least ``cover`` of."""
    new_start, new_end = start, end
    for seg in segments:
        overlap = min(end, seg.end) - max(start, seg.start)
        length = seg.end - seg.start
        if overlap > 0 and length > 0 and overlap / length >= cover:
            new_start = min(new_start, seg.content_start)
            new_end = max(new_end, seg.end)
    return new_start, new_end


def merge_spans(text: str, spans: Iterable[Span]) -> List[Span]:
    """Join same-label spans that overlap, touch, or are separated by punctuation only."""
    out: List[Span] = []
    for span in sorted(spans, key=lambda s: (s.label, s.start, s.end)):
        prev = out[-1] if out else None
        if (prev is not None and prev.label == span.label
                and (span.start <= prev.end or _LINKING.fullmatch(text[prev.end:span.start]))):
            n_prev, n_new = prev.end - prev.start, span.end - span.start
            score = (prev.score * n_prev + span.score * n_new) / max(n_prev + n_new, 1)
            out[-1] = Span(prev.start, max(prev.end, span.end), span.label, score)
        else:
            out.append(span)
    return sorted(out, key=lambda s: (s.start, s.end, s.label))


def resolve_overlaps(spans: Sequence[Span], priority: Sequence[str] = PAINT_PRIORITY) -> List[Span]:
    """Non-overlapping pieces for painting: where labels overlap, the one earliest in
    ``priority`` wins the characters. Pieces of one label that end up adjacent are joined."""
    if not spans:
        return []
    rank = {label: i for i, label in enumerate(priority)}
    cuts = sorted({s.start for s in spans} | {s.end for s in spans})
    pieces: List[Span] = []
    for a, b in zip(cuts, cuts[1:]):
        covering = [s for s in spans if s.start <= a and s.end >= b]
        if not covering:
            continue
        best = min(covering, key=lambda s: (rank.get(s.label, 99), -s.score))
        if pieces and pieces[-1].label == best.label and pieces[-1].end == a:
            pieces[-1] = Span(pieces[-1].start, b, best.label, pieces[-1].score)
        else:
            pieces.append(Span(a, b, best.label, best.score))
    return pieces


# -- scoring ----------------------------------------------------------------------

def word_label_flags(text: str, spans: Sequence[Span], label: str, cover: float = 0.5) -> List[bool]:
    """Per word: is it (at least ``cover``) inside a span of ``label``?"""
    flags = []
    for a, b in word_ranges(text):
        length = b - a
        covered = 0
        for s in spans:
            if s.label == label:
                covered += max(0, min(b, s.end) - max(a, s.start))
        flags.append(length > 0 and covered / length >= cover)
    return flags


def _iou(a: Span, b: Span) -> float:
    inter = max(0, min(a.end, b.end) - max(a.start, b.start))
    union = (a.end - a.start) + (b.end - b.start) - inter
    return inter / union if union else 0.0


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: "Counts") -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    @property
    def support(self) -> int:
        return self.tp + self.fn


@dataclass
class SpanScores:
    """Accumulates word-level and span-level counts over many blocks."""

    words: Dict[str, Counts] = field(default_factory=lambda: {l: Counts() for l in LABELS})
    spans: Dict[str, Counts] = field(default_factory=lambda: {l: Counts() for l in LABELS})
    #: any highlight vs any gold span, labels ignored: "is the highlighted text worth highlighting"
    any_words: Counts = field(default_factory=Counts)
    blocks: Dict[str, Counts] = field(default_factory=lambda: {l: Counts() for l in LABELS})

    def add_block(self, text: str, gold: Sequence[Span], pred: Sequence[Span],
                  iou: float = 0.5) -> None:
        any_gold = [False] * len(word_ranges(text))
        any_pred = [False] * len(any_gold)
        for label in LABELS:
            g = word_label_flags(text, gold, label)
            p = word_label_flags(text, pred, label)
            c = self.words[label]
            for gi, pi in zip(g, p):
                c.tp += gi and pi
                c.fp += pi and not gi
                c.fn += gi and not pi
            any_gold = [x or y for x, y in zip(any_gold, g)]
            any_pred = [x or y for x, y in zip(any_pred, p)]
            gs = [s for s in gold if s.label == label]
            ps = [s for s in pred if s.label == label]
            matched = set()
            sc = self.spans[label]
            for s in ps:
                best, best_i = 0.0, -1
                for i, t in enumerate(gs):
                    if i not in matched and _iou(s, t) > best:
                        best, best_i = _iou(s, t), i
                if best >= iou:
                    matched.add(best_i)
                    sc.tp += 1
                else:
                    sc.fp += 1
            sc.fn += len(gs) - len(matched)
            bc = self.blocks[label]
            bc.tp += bool(gs) and bool(ps)
            bc.fp += bool(ps) and not gs
            bc.fn += bool(gs) and not ps
        for gi, pi in zip(any_gold, any_pred):
            self.any_words.tp += gi and pi
            self.any_words.fp += pi and not gi
            self.any_words.fn += gi and not pi

    def merge(self, other: "SpanScores") -> None:
        for label in LABELS:
            self.words[label].add(other.words[label])
            self.spans[label].add(other.spans[label])
            self.blocks[label].add(other.blocks[label])
        self.any_words.add(other.any_words)

    @staticmethod
    def _macro(table: Dict[str, Counts]) -> float:
        live = [c.f1 for c in table.values() if c.support]
        return sum(live) / len(live) if live else 0.0

    def summary(self) -> Dict[str, float]:
        micro = Counts()
        for c in self.words.values():
            micro.add(c)
        return {
            "word_macro_f1": self._macro(self.words),
            "word_micro_f1": micro.f1,
            "word_micro_p": micro.precision,
            "word_micro_r": micro.recall,
            "span_macro_f1": self._macro(self.spans),
            "block_macro_f1": self._macro(self.blocks),
            "any_word_p": self.any_words.precision,
            "any_word_r": self.any_words.recall,
        }
