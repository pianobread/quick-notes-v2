"""Equation persistence model (implementation plan section 4, 16).

The canonical representation of an equation is LaTeX. Quick Notes stores
equations as self-contained resource URIs embedded directly in the note's
HTML, so a note stays editable after being closed and reopened without any
external files:

    equation://v2/<base64url-encoded-json>

The JSON payload is intentionally tiny::

    {"version": 2, "latex": "\\frac{a^2+b}{\\sqrt{x+1}}"}

An optional ``editor`` field ("basic" or "advanced") may be present so
Quick Notes knows which editor to reopen on double-click, but nothing
about the rendering pipeline depends on it -- both editors render through
the exact same ``LaTeX -> RaTeX`` path (section 16).

Older notes may still contain resources from the previous Matplotlib-based
renderer (``equation://v1/<base64url-encoded-raw-source>``). Those decode
transparently here too: the legacy source is run through the same
basic-syntax-to-LaTeX conversion used by the basic editor, so old notes
keep rendering (now through RaTeX) with no separate migration step.
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from typing import Optional, Set

CURRENT_VERSION = 2
VALID_EDITORS = {"basic", "advanced"}

_V2_RE = re.compile(r"^equation://v2/([A-Za-z0-9_-]+)$")
_V1_RE = re.compile(r"^equation://v1/([A-Za-z0-9_-]+)$")
_ANY_RE = re.compile(r"equation://v[12]/[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class EquationResource:
    """A decoded equation resource: LaTeX plus a little bookkeeping."""

    latex: str
    editor: Optional[str] = None
    version: int = CURRENT_VERSION


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64_decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded)


def encode_equation_uri(latex: str, editor: Optional[str] = None) -> str:
    """Build a versioned ``equation://`` resource URI for a LaTeX string."""
    payload = {"version": CURRENT_VERSION, "latex": latex}
    if editor in VALID_EDITORS:
        payload["editor"] = editor
    encoded_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    encoded = _b64_encode(encoded_json.encode("utf-8"))
    return f"equation://v{CURRENT_VERSION}/{encoded}"


def decode_equation_uri(resource_name: str) -> Optional[EquationResource]:
    """Decode a resource URI, transparently migrating legacy v1 resources.

    Returns None if ``resource_name`` isn't a (v1 or v2) equation resource,
    or if it is but can't be decoded (corrupt data never crashes the note
    editor -- see implementation plan section 12).
    """
    if not resource_name:
        return None

    match = _V2_RE.match(resource_name)
    if match:
        return _decode_v2(match.group(1))

    match = _V1_RE.match(resource_name)
    if match:
        return _decode_v1(match.group(1))

    return None


def _decode_v2(encoded: str) -> Optional[EquationResource]:
    try:
        raw = _b64_decode(encoded)
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None

    if not isinstance(payload, dict):
        return None
    latex = payload.get("latex")
    if not isinstance(latex, str):
        return None

    editor = payload.get("editor")
    editor = editor if editor in VALID_EDITORS else None
    try:
        version = int(payload.get("version", CURRENT_VERSION))
    except (TypeError, ValueError):
        version = CURRENT_VERSION

    return EquationResource(latex=latex, editor=editor, version=version)


def _decode_v1(encoded: str) -> Optional[EquationResource]:
    try:
        raw_source = _b64_decode(encoded).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None

    # Local import: latex.py depends on nothing here, but importing lazily
    # keeps this module's own dependency surface (just base64/json/re) easy
    # to reason about, and avoids any risk of a circular import later.
    from .latex import basic_syntax_to_latex

    latex = basic_syntax_to_latex(raw_source)
    return EquationResource(latex=latex, editor="basic", version=1)


def find_equation_resource_names(html: str) -> Set[str]:
    """Return every ``equation://`` resource name (v1 or v2) found in html."""
    return set(_ANY_RE.findall(html or ""))
