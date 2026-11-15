"""Rule-based labelling: regexes on the text plus format rules (checkbox, trailing ``?``).

Deliberately precision-first: a missed highlight is cheaper than a wrong one. Written
fresh for the prototype (the benchmark kit's ``RULES`` were not available); the seed-set
score of the kit's rules (0.818 F1) therefore does not apply to these.
"""
from __future__ import annotations

import re
from typing import Dict, List

from classify.types import LABELS, BlockInfo

_I = re.IGNORECASE

# "X is a/an/the ...", "X refers to", "means", "is defined as", "stands for", "is called".
_DEF = [
    re.compile(r"^[\w\-' ()/]{1,60}?\s+(?:is|are)\s+(?:a|an|the|any|when|where|defined as)\b", _I),
    re.compile(r"\b(?:refers? to|is defined as|are defined as|stands? for|is known as|is called|"
               r"are called|is short for|denotes?)\b", _I),
    re.compile(r"^[\w\-' ()/]{1,60}?\s+means\b", _I),
    re.compile(r"^[\w\-' ()/]{1,60}?\s+(?:is|are|was|were)\s+used to\b", _I),
    re.compile(r"^(?:the\s+)?[\w\-' ()/]{1,60}?\s+(?:was|were)\s+(?:a|an|the)\b", _I),
    re.compile(r"^(?:definition|def|term)\s*[:\-]", _I),
]
_KEY = [
    re.compile(r"^(?:key|main|core|big)\s+(?:point|idea|takeaway|insight)\b", _I),
    re.compile(r"^(?:important|remember|note|tl;?dr|takeaway|summary|in short|in summary|bottom line)\b\s*[:\-!]?", _I),
    re.compile(r"\b(?:the key (?:is|point|thing)|most important|it is crucial|it's crucial|"
               r"essential(?:ly)?|the main (?:point|idea))\b", _I),
    re.compile(r"\b(?:important|decision|key|main|central|core|matters?|biggest|"
               r"single priority)\b", _I),
]
_ACT = [
    re.compile(r"^(?:todo|to-do|to do|action(?: item)?|task|next step)\s*[:\-]", _I),
    re.compile(r"^(?:i |we )?(?:need|have|got) to\b", _I),
    re.compile(r"^(?:don't forget|remember) to\b", _I),
    re.compile(r"^[A-Z][\w']{1,20} (?:to|will) [a-z]+\b.*\b(?:by|before|on|this|next|tomorrow|tonight)\b"),
    re.compile(r"^(?:email|call|text|buy|send|book|schedule|fix|review|check|finish|submit|"
               r"update|ask|order|pay|write|prepare|follow up|reply|cancel|renew|pick up|"
               r"set up|clean|organi[sz]e|read|re-read|practice|set|try|do|add|run|find|draft|"
               r"rewrite|talk|charge|sketch|record|track|print|schedule)\b", _I),
]
_EX = [
    re.compile(r"\b(?:for example|for instance|e\.g\.?|such as|as an example|eg\b|example|"
               r"typical|a case of|one way)\b", _I),
    re.compile(r"^(?:example|ex|e\.g\.)\s*\d*\s*[:\-.]", _I),
    re.compile(r"^(?:suppose|say|imagine|consider)\b", _I),
]
_WARN = [
    re.compile(r"^(?:warning|caution|danger|beware|careful|watch out|caveat|gotcha|pitfall)\b", _I),
    re.compile(r"\b(?:do not|don't|never|avoid|must not|mustn't|be careful|watch out|"
               r"beware|risk of|can cause|will break|dangerous)\b", _I),
]

_RULES: Dict[str, list] = {"def": _DEF, "key": _KEY, "act": _ACT, "ex": _EX, "warn": _WARN}
_QUESTION_START = re.compile(r"^(?:who|what|why|how|when|where|which|is|are|do|does|did|can|"
                             r"could|should|would|will)\b", _I)

# An action verb opening a long sentence is usually narration, not a task: only
# list items / short blocks count for the bare-verb rule (the last entry of _ACT).
_BARE_VERB_MAX_WORDS = 12


def rule_hits(block: BlockInfo) -> Dict[str, bool]:
    """Which labels the rules assign to ``block`` (all six keys present)."""
    text = block.text.strip()
    hits = {label: False for label in LABELS}
    if not text:
        return hits
    words = len(text.split())
    is_question = text.endswith("?")
    hits["q"] = is_question and (words >= 2 or _QUESTION_START.match(text) is not None)
    if block.checkbox:
        hits["act"] = True
    if not is_question:
        for label, patterns in _RULES.items():
            for index, pattern in enumerate(patterns):
                if label == "act" and index == len(patterns) - 1:
                    if not (block.list_item or words <= _BARE_VERB_MAX_WORDS):
                        continue
                if pattern.search(text):
                    hits[label] = True
                    break
        # Bold text is the writer's own emphasis (the benchmark kit's rules did the same).
        if not block.heading and block.bold_any and words >= 2:
            hits["key"] = True
        if hits["ex"] and re.search(r"\bexamples?\b|\bfor instance\b", text, _I):
            hits["def"] = False
    return hits


def rule_labels(block: BlockInfo) -> List[str]:
    return [label for label, hit in rule_hits(block).items() if hit]
