"""Splitting a block into sentences and clauses (no model, no dependencies).

The segments are the units a span is allowed to start and end on: a highlight that stops in
the middle of a clause looks wrong, so the decoder snaps to these boundaries. Each segment
also records the word that joined it to the previous one (``but``, ``so``, ``which``, ...),
because a ``so`` / ``which`` / ``because`` clause usually continues the previous clause's
label while a ``but`` / ``however`` clause usually starts a new one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

_I = re.IGNORECASE

# Words that end in a full stop without ending a sentence.
_ABBREV = {
    "e.g", "i.e", "etc", "vs", "cf", "approx", "est", "fig", "no", "dr", "mr", "mrs", "ms",
    "prof", "st", "inc", "ltd", "jr", "sr", "al", "ca", "ch", "sec", "eq", "vol", "pp", "min",
    "max", "avg", "a.m", "p.m", "u.s", "u.k",
}
_SENTENCE_END = re.compile(r"""([.!?]+["')\]]*)(\s+)(?=["'(\[]?[A-Z0-9])""")
_QUESTION_END = re.compile(r"""([?!]+["')\]]*)(\s+)(?=["'(\[]?[A-Za-z])""")

#: Clause joiners. ``continue`` joiners extend the previous clause, ``contrast`` joiners
#: start a new thought, ``cue`` joiners open a clause that is usually a label of its own
#: (a caution, an example, an instruction).
_CONTINUE = r"so|which|because|since|so that|and then|where|when|that is|meaning|which means|otherwise|unless"
_CONTRAST = r"but|yet|however|while|whereas|although|though|instead"
_CUE = (r"don't|do not|never|always|make sure|remember|careful|be careful|watch out|avoid|"
        r"e\.g\.?|for example|for instance|such as|think of|note that|but note|beware")
_COMMA_SPLIT = re.compile(
    rf"\s*,\s+(?=(?P<j>{_CONTINUE}|{_CONTRAST}|{_CUE})\b)", _I)
_PLAIN_SPLIT = re.compile(rf"\s+(?=(?P<j>{_CONTRAST})\s+\S+\s+\S+)", _I)
_AND_SUBJECT = re.compile(
    r"\s*,\s+(?=(?P<j>and)\s+(?:it|they|we|you|i|he|she|this|that|there|the|then)\b)", _I)
_HARD = re.compile(r"\s*(?:;|—|–|--|(?<=[A-Za-z)])\s-\s(?=[A-Za-z]))\s*")
_QUESTION_START = (r"do|does|did|can|could|should|would|will|is|are|was|were|has|have|why|how|what|"
                   r"when|where|who|which")
_QUESTION_SPLIT = re.compile(rf"\s*[,\u2014\u2013-]\s+(?=(?P<j>{_QUESTION_START})\b[^?]*\?\s*$)", _I)
_PAREN = re.compile(r"\(([^()]{8,})\)")
_WORD = re.compile(r"\w+(?:['’\-.]\w+)*")


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    joiner: str = ""        # lower-case word that introduced this clause, "" for a sentence start
    kind: str = "sentence"  # "sentence" | "continue" | "contrast" | "cue" | "aside"
    lead: int = 0           # characters of a leading "but " / "so " / "and " that a highlight skips

    @property
    def content_start(self) -> int:
        """Where a highlight of this clause starts (after a linking word like "but")."""
        return self.start + self.lead


def _n_words(text: str) -> int:
    return len(_WORD.findall(text))


def _is_abbreviation(before: str) -> bool:
    """True if the full stop that ends ``before`` belongs to an abbreviation or an initial."""
    words = before.rstrip(".!?\"')]").split()
    if not words:
        return False
    word = words[-1].lower().lstrip("(\"'[")
    if word in _ABBREV or re.fullmatch(r"(?:[a-z]\.)+[a-z]", word):
        return True
    return len(word) == 1 and word.isalpha()      # an initial: "J. Smith"


def sentence_ranges(text: str) -> List[Tuple[int, int]]:
    cuts = [0]
    for pattern in (_SENTENCE_END, _QUESTION_END):
        for m in pattern.finditer(text):
            punct = m.group(1)
            if punct.startswith(".") and _is_abbreviation(text[: m.start(1) + 1]):
                continue
            cuts.append(m.end())
    cuts = sorted(set(cuts))
    cuts.append(len(text))
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]


def _classify_joiner(word: str) -> str:
    w = word.lower()
    if re.fullmatch(_CONTINUE, w):
        return "continue"
    if re.fullmatch(_CONTRAST, w):
        return "contrast"
    return "cue"


def _trim(text: str, start: int, end: int) -> Tuple[int, int]:
    while start < end and (text[start].isspace() or text[start] in ",;:—–-"):
        start += 1
    while end > start and (text[end - 1].isspace() or text[end - 1] in ",;:—–-"):
        end -= 1
    # drop sentence-final punctuation from the segment, but keep a closing ")" and quotes
    while end > start and text[end - 1] in ".!":
        end -= 1
    return start, end


def _split_clauses(text: str, start: int, end: int) -> List[Tuple[int, int, str, str]]:
    """Clause pieces of ``text[start:end]`` as (start, end, joiner, kind)."""
    chunk = text[start:end]
    cuts: List[Tuple[int, str, str]] = []
    for m in _HARD.finditer(chunk):
        cuts.append((m.start(), m.end(), "aside", ""))
    for pattern in (_COMMA_SPLIT, _PLAIN_SPLIT, _AND_SUBJECT):
        for m in pattern.finditer(chunk):
            word = m.group("j")
            cuts.append((m.start(), m.end(), _classify_joiner(word), word.lower()))
    if chunk.rstrip().endswith("?"):
        for m in _QUESTION_SPLIT.finditer(chunk):
            cuts.append((m.start(), m.end(), "cue", "?"))
    cuts.sort()
    pieces: List[Tuple[int, int, str, str]] = []
    pos = 0
    kind, joiner = "sentence", ""
    last_end = 0
    for cut_start, cut_end, k, j in cuts:
        if cut_start < last_end:
            continue                       # overlaps a cut already taken
        pieces.append((start + pos, start + cut_start, joiner, kind))
        pos = cut_end
        last_end = cut_end
        kind, joiner = k, j
    pieces.append((start + pos, end, joiner, kind))
    return pieces


def segment(text: str, min_words: int = 2) -> List[Segment]:
    """Sentences and clauses of ``text`` in order. Pieces under ``min_words`` words are
    merged into a neighbour. Parenthetical remarks of 3+ words become their own segment."""
    pieces: List[Tuple[int, int, str, str]] = []
    for s_start, s_end in sentence_ranges(text):
        # a parenthesis becomes an aside of its own; the text around it stays one clause
        holes = [(m.start(), m.end(), m.start(1), m.end(1)) for m in _PAREN.finditer(text, s_start, s_end)
                 if _n_words(m.group(1)) >= 3]
        cursor = s_start
        parts: List[Tuple[int, int, str, str]] = []
        for h_start, h_end, in_start, in_end in holes:
            if h_start > cursor:
                parts.extend(_split_clauses(text, cursor, h_start))
            parts.append((in_start, in_end, "(", "aside"))
            cursor = h_end
        if cursor < s_end:
            parts.extend(_split_clauses(text, cursor, s_end))
        first = True
        for a, b, joiner, kind in parts:
            a, b = _trim(text, a, b)
            if b <= a or not re.search(r"\w", text[a:b]):
                continue
            if first:
                joiner, kind = "", "sentence"
                first = False
            pieces.append((a, b, joiner, kind))
    merged: List[Tuple[int, int, str, str]] = []
    for a, b, joiner, kind in pieces:
        if merged and _n_words(text[a:b]) < min_words and kind != "sentence":
            pa, pb, pj, pk = merged[-1]
            merged[-1] = (pa, b, pj, pk)
        elif merged and _n_words(text[merged[-1][0]:merged[-1][1]]) < min_words and kind != "sentence":
            pa, pb, pj, pk = merged[-1]
            merged[-1] = (pa, b, pj, pk)
        else:
            merged.append((a, b, joiner, kind))
    out = []
    for a, b, j, k in merged:
        lead = 0
        if k in ("continue", "contrast") and j and text[a:b].lower().startswith(j):
            lead = len(j)
            while a + lead < b and text[a + lead].isspace():
                lead += 1
            if a + lead >= b:
                lead = 0
        out.append(Segment(a, b, j, k, lead))
    return out
