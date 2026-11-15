"""Turn an LLM's span labels into the span-markup format of data/spans.txt.

    python import_span_labels.py answers.jsonl > mine_spans.txt

Input: one JSON object per line, ``{"text": "<the block exactly as given>", "spans":
[{"quote": "<words copied from the text>", "label": "def|key|act|q|ex|warn"}, ...]}``.
Models are bad at character offsets and good at copying words, so the spans are QUOTES and
this script finds them. A span is kept only if its quote occurs verbatim in the text (after
whitespace folding) and nests or sits apart from the spans already kept; everything else is
reported on stderr and dropped. Review the output before training on it (see the plan).
PROMPT holds the instruction to give the model.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import List, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from classify.types import LABELS  # noqa: E402

PROMPT = """You label parts of sentences in personal notes. For every note line I give you,
return one JSON object per line: {"text": <the line, unchanged>, "spans": [{"quote": ..., "label": ...}]}.
A span is the SHORTEST stretch of words that carries the label. Copy its words exactly from the line.
Labels: def (a clause saying what something is), key (the takeaway or decision; a bolded phrase if there is one),
act (a task, with who and by when), q (the question clause), ex (from the example cue to the end of the example),
warn (the caution clause). A line can have several spans, or none. Do not label narration or context.
Do not include a leading bullet or the final full stop in a quote."""


def _fold(text: str) -> Tuple[str, List[int]]:
    """Whitespace-folded text and, for each folded character, its index in the original."""
    out, idx, prev_space = [], [], True
    for i, ch in enumerate(text):
        if ch.isspace():
            if not prev_space:
                out.append(" ")
                idx.append(i)
            prev_space = True
        else:
            out.append(ch)
            idx.append(i)
            prev_space = False
    return "".join(out).rstrip(), idx[: len("".join(out).rstrip())]


def locate(text: str, quote: str, taken: List[Tuple[int, int]]):
    """(start, end) of the first unused verbatim occurrence of ``quote`` in ``text``, or None."""
    folded, idx = _fold(text)
    needle = " ".join(quote.split())
    if not needle:
        return None
    pos = folded.find(needle)
    while pos != -1:
        a, b = idx[pos], idx[pos + len(needle) - 1] + 1
        if (a, b) not in taken:
            return a, b
        pos = folded.find(needle, pos + 1)
    return None


def to_markup(text: str, spans: List[Tuple[int, int, str]]) -> str:
    """Insert ``{label|`` ... ``}`` around the spans. Spans must nest or be disjoint; equal
    ranges become one multi-label span."""
    merged = {}
    for a, b, label in spans:
        merged.setdefault((a, b), []).append(label)
    opens, closes = {}, {}
    for (a, b), labels in sorted(merged.items(), key=lambda kv: (kv[0][0], -kv[0][1])):
        opens.setdefault(a, []).append(",".join(labels))
        closes[b] = closes.get(b, 0) + 1
    out = []
    for i in range(len(text) + 1):
        out.append("}" * closes.get(i, 0))
        for labels in opens.get(i, []):
            out.append("{" + labels + "|")
        if i < len(text):
            out.append(text[i])
    return "".join(out)


def _crosses(a: int, b: int, kept: List[Tuple[int, int, str]]) -> bool:
    return any((a < c < b < d) or (c < a < d < b) for c, d, _ in kept)


def convert(lines, warn=lambda msg: None) -> List[str]:
    out = []
    for n, raw in enumerate(lines, 1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
            text, items = obj["text"], obj.get("spans", [])
        except (ValueError, KeyError, TypeError):
            warn(f"line {n}: not a valid object, skipped")
            continue
        kept: List[Tuple[int, int, str]] = []
        for item in items:
            label, quote = str(item.get("label", "")), str(item.get("quote", ""))
            if label not in LABELS:
                warn(f"line {n}: unknown label {label!r} dropped")
                continue
            found = locate(text, quote, [(a, b) for a, b, l in kept if l == label])
            if found is None:
                warn(f"line {n}: quote not found verbatim, dropped: {quote[:50]!r}")
                continue
            if _crosses(found[0], found[1], kept):
                warn(f"line {n}: span overlaps another span partially, dropped: {quote[:50]!r}")
                continue
            kept.append((found[0], found[1], label))
        out.append(to_markup(text, kept))
    return out


def main() -> None:
    src = sys.stdin if len(sys.argv) < 2 else open(sys.argv[1], encoding="utf-8")
    lines = convert(src.read().splitlines(), warn=lambda m: print(m, file=sys.stderr))
    sys.stdout.write("=== imported\n" + "\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
