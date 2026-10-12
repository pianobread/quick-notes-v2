"""Small text-editing helpers for the basic equation editor's input window.

Pure functions over ``(text, cursor)`` -- no Qt -- so the behaviour can be unit
tested directly. ``ui.latex_line_edit.LatexLineEdit`` wires them to key events.
Nothing here renders, parses or rewrites the equation: every helper only
answers a question about the text or describes one local edit.

Brackets are ``{}``, ``()`` and ``[]``. A bracket preceded by an odd number of
backslashes (``\\{``, ``\\(``, ...) is a literal character, not a delimiter.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .latex_commands import COMMON_COMMANDS, LATEX_COMMANDS

PAIRS: Dict[str, str] = {"{": "}", "(": ")", "[": "]"}
_CLOSERS = {close: open_ for open_, close in PAIRS.items()}

_COMMAND_PREFIX_RE = re.compile(r"\\[A-Za-z]*$")
_COMMON = frozenset(COMMON_COMMANDS)
_COMMAND_ORDER = {name: index for index, name in enumerate(LATEX_COMMANDS)}


# -- autocomplete -----------------------------------------------------------


def command_prefix(text: str, cursor: int) -> Optional[Tuple[int, str]]:
    """Return ``(start, prefix)`` if the cursor is right after a partially
    typed command such as ``\\fr``, else ``None``.

    ``\\\\`` (a line break) and a backslash that is itself escaped do not start
    a command.
    """
    match = _COMMAND_PREFIX_RE.search(text[:cursor])
    if match is None:
        return None
    start = match.start()
    if _is_escaped(text, start):
        return None
    return start, match.group(0)


def suggest_commands(prefix: str, limit: int = 50) -> List[str]:
    """Supported commands starting with ``prefix`` (which includes the
    backslash). Common commands come first, then shorter names, then
    alphabetical. A lone exact match is not a suggestion -- there is nothing
    left to complete."""
    matches = [name for name in LATEX_COMMANDS if name.startswith(prefix)]
    if matches == [prefix]:
        return []
    # Common commands keep their curated order; the rest: shorter, then A-Z.
    matches.sort(
        key=lambda name: (0, _COMMAND_ORDER[name], "") if name in _COMMON else (1, len(name), name)
    )
    return matches[:limit]


def apply_completion(text: str, cursor: int, command: str) -> Tuple[str, int]:
    """Replace the partial command before ``cursor`` with ``command``. Text
    after the cursor is kept untouched. Returns ``(new_text, new_cursor)``."""
    found = command_prefix(text, cursor)
    if found is None:
        return text, cursor
    start, _ = found
    return text[:start] + command + text[cursor:], start + len(command)


# -- automatic bracket pairing ----------------------------------------------


def closer_to_insert(text: str, cursor: int, char: str) -> Optional[str]:
    """The closing bracket to insert after typing opener ``char`` at
    ``cursor`` -- or ``None`` when the character should be typed as-is
    (not an opener, or an escaped literal such as ``\\{``)."""
    closer = PAIRS.get(char)
    if closer is None or _is_escaped(text, cursor):
        return None
    return closer


def should_skip_closer(text: str, cursor: int, char: str) -> bool:
    """True if typing closer ``char`` should just step over the identical
    closer already sitting right after the cursor."""
    return char in _CLOSERS and text[cursor : cursor + 1] == char


def can_delete_pair(text: str, cursor: int, auto_closers: Iterable[int]) -> bool:
    """True if Backspace at ``cursor`` sits between an empty bracket pair whose
    closer (at index ``cursor``) was inserted automatically. Pairs the user
    typed, pasted or loaded are never removed in one go."""
    if cursor < 1 or cursor >= len(text):
        return False
    return (
        cursor in set(auto_closers)
        and PAIRS.get(text[cursor - 1]) == text[cursor]
        and not _is_escaped(text, cursor - 1)
    )


def shift_positions(positions: Iterable[int], old: str, new: str) -> Set[int]:
    """Re-map remembered character positions after ``old`` became ``new``
    (one contiguous edit). Positions inside the replaced region are dropped."""
    prefix = 0
    limit = min(len(old), len(new))
    while prefix < limit and old[prefix] == new[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and old[-1 - suffix] == new[-1 - suffix]:
        suffix += 1
    removed_end = len(old) - suffix
    delta = len(new) - len(old)
    result: Set[int] = set()
    for pos in positions:
        if pos < prefix:
            result.add(pos)
        elif pos >= removed_end:
            result.add(pos + delta)
    return result


# -- bracket navigation -----------------------------------------------------


def bracket_pairs(text: str) -> Dict[int, int]:
    """Map every properly matched bracket index to its partner's index (both
    directions). Unbalanced or mismatched brackets are simply absent."""
    pairs: Dict[int, int] = {}
    stack: List[int] = []
    for index, char in enumerate(text):
        if char in PAIRS and not _is_escaped(text, index):
            stack.append(index)
        elif char in _CLOSERS and not _is_escaped(text, index):
            if stack and text[stack[-1]] == _CLOSERS[char]:
                opener = stack.pop()
                pairs[opener] = index
                pairs[index] = opener
    return pairs


def bracket_jump(text: str, cursor: int, direction: int) -> Optional[int]:
    """New cursor position for Ctrl+Right (``direction=1``) / Ctrl+Left
    (``direction=-1``), or ``None`` when no matched bracket touches the cursor
    (the caller then keeps the normal word navigation).

    Moving right: in front of an opener -> just after its closer; just inside
    an opener -> just before its closer; in front of a closer -> just after it.
    Moving left is the mirror image. The first rule that actually moves the
    cursor wins, so nested groups are crossed one level at a time.
    """
    pairs = bracket_pairs(text)
    after = cursor if cursor in pairs else None
    before = cursor - 1 if cursor >= 1 and cursor - 1 in pairs else None

    def is_opener(index: Optional[int]) -> bool:
        return index is not None and text[index] in PAIRS

    def is_closer(index: Optional[int]) -> bool:
        return index is not None and text[index] in _CLOSERS

    candidates: List[int] = []
    if direction > 0:
        if is_opener(after):
            candidates.append(pairs[after] + 1)
        if is_opener(before):
            candidates.append(pairs[before])
        if is_closer(after):
            candidates.append(after + 1)
    else:
        if is_closer(before):
            candidates.append(pairs[before])
        if is_closer(after):
            candidates.append(pairs[after] + 1)
        if is_opener(before):
            candidates.append(before)
    for target in candidates:
        if target != cursor:
            return target
    return None


def _is_escaped(text: str, index: int) -> bool:
    """True if the character at ``index`` is preceded by an odd number of
    backslashes."""
    count = 0
    while index - 1 - count >= 0 and text[index - 1 - count] == "\\":
        count += 1
    return count % 2 == 1
