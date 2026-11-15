"""Parser for span-annotated note files (``dev_tools/classifier_bench/data/spans.txt``).

A line is one block. Inline ``{label|text}`` / ``{label,label|text}`` marks a span; ``**bold**``
is bold as in the other label files; ``# `` / ``- `` / ``- [ ] `` prefixes are headings,
bullets and checkboxes. ``=== name`` starts a note. The result is a list of notes, each a
list of ``(BlockInfo, [Span, ...])`` with spans in the cleaned text's coordinates, built
through the same cleaner the Qt adapter uses, so a gold span lines up with what the app sees.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass
from typing import List, Sequence, Tuple

from classify.text import clean_text_mapped
from classify.types import LABELS, BlockInfo, Span

_OPEN = re.compile(r"\{([a-z]+(?:,[a-z]+)*)\|")
_HEADING = re.compile(r"^(#{1,3})\s+(.*)$")
_CHECKBOX = re.compile(r"^[-*]\s+\[[ xX]\]\s+(.*)$")
_BULLET = re.compile(r"^(?:[-*+]|\d+[.)])\s+(.*)$")


@dataclass
class SpanNote:
    name: str
    blocks: List[Tuple[BlockInfo, List[Span]]]


class SpanMarkupError(ValueError):
    pass


def _scan(body: str, line_no: int):
    """(plain text, bold flag per char, [(start, end, label)]) for one line body."""
    plain: List[str] = []
    bold: List[bool] = []
    spans: List[Tuple[int, int, str]] = []
    stack: List[Tuple[int, List[str]]] = []
    in_bold = False
    i = 0
    while i < len(body):
        if body.startswith("**", i):
            in_bold = not in_bold
            i += 2
            continue
        m = _OPEN.match(body, i)
        if m:
            labels = m.group(1).split(",")
            for label in labels:
                if label not in LABELS:
                    raise SpanMarkupError(f"line {line_no}: unknown label {label!r}")
            stack.append((len(plain), labels))
            i = m.end()
            continue
        if body[i] == "}" and stack:
            start, labels = stack.pop()
            for label in labels:
                spans.append((start, len(plain), label))
            i += 1
            continue
        plain.append(body[i])
        bold.append(in_bold)
        i += 1
    if stack:
        raise SpanMarkupError(f"line {line_no}: unclosed span")
    return "".join(plain), bold, spans


def parse_block(line: str, line_no: int = 0) -> Tuple[BlockInfo, List[Span]]:
    """One line to ``(BlockInfo, gold spans)``. ``pos`` / ``n_in_note`` are filled in by
    :func:`parse_span_notes`."""
    body = line.strip()
    heading = 0
    checkbox = False
    list_item = False
    m = _HEADING.match(body)
    if m:
        heading, body = len(m.group(1)), m.group(2)
    else:
        m = _CHECKBOX.match(body)
        if m:
            checkbox = list_item = True
            body = m.group(1)
        else:
            m = _BULLET.match(body)
            if m:
                list_item = True
                body = m.group(1)
    plain, bold, raw_spans = _scan(body, line_no)
    text, offsets = clean_text_mapped(plain)
    if heading:
        bold_flags = [True] * len(text)
    else:
        bold_flags = [bold[o] for o in offsets]
    ranges = bold_ranges_from_flags(text, bold_flags)
    visible = [i for i, ch in enumerate(text) if not ch.isspace()]
    bold_visible = sum(1 for i in visible if bold_flags[i])
    fraction = bold_visible / len(visible) if visible else 0.0
    spans = []
    for start, end, label in raw_spans:
        s = bisect_left(offsets, start)
        e = bisect_left(offsets, end)
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e > s:
            spans.append(Span(s, e, label))
    info = BlockInfo(text=text, heading=heading, bold_fraction=fraction,
                     bold_any=bool(bold_visible), list_item=list_item, checkbox=checkbox,
                     bold_ranges=tuple(ranges))
    return info, spans


def bold_ranges_from_flags(text: str, flags: Sequence[bool]) -> List[Tuple[int, int]]:
    """Maximal bold runs of ``text``, trimmed of whitespace; runs separated only by
    whitespace are merged. One implementation for the markup and the Qt builder."""
    runs: List[List[int]] = []
    start = None
    for i, on in enumerate(list(flags) + [False]):
        if on and start is None:
            start = i
        elif not on and start is not None:
            runs.append([start, i])
            start = None
    out: List[List[int]] = []
    for s, e in runs:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if e <= s:
            continue
        if out and not text[out[-1][1]:s].strip():
            out[-1][1] = e
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def parse_span_notes(lines: Sequence[str]) -> List[SpanNote]:
    notes: List[SpanNote] = []
    current: SpanNote | None = None
    for line_no, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        if line.startswith("==="):
            current = SpanNote(line[3:].strip(), [])
            notes.append(current)
            continue
        if current is None:
            raise SpanMarkupError(f"line {line_no}: block before any '=== name'")
        info, spans = parse_block(line, line_no)
        if info.text:
            current.blocks.append((info, spans))
    from dataclasses import replace
    for note in notes:
        n = len(note.blocks)
        note.blocks = [(replace(info, pos=i, n_in_note=n), spans)
                       for i, (info, spans) in enumerate(note.blocks)]
    return notes


def load_span_file(path: str) -> List[SpanNote]:
    with open(path, encoding="utf-8") as handle:
        return parse_span_notes(handle.read().splitlines())
