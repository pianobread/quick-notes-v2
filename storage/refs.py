"""Finding asset and component references inside note HTML. No SQL, no Qt.

Two URI forms identify stored data (storage plan 4.1a, 3.2). Both survive Qt's
HTML round-trip because they sit in ``<img src>`` (or ``href``):

    asset://sha256/<64 hex>        a content-addressed asset (a picture, ...)
    component://v1/<64 hex>        a component manifest (identified by its own hash)

Extraction is deliberately *over-inclusive*: it scans the whole HTML text for
the URI shapes instead of parsing attributes. A reference that merely appears in
text is counted too. That errs in the safe direction: a later garbage collector
would keep something too long, never delete something still shown. Hex digits
are matched case-insensitively and lower-cased, for the same reason.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional, Set

ASSET_PREFIX = "asset://sha256/"
COMPONENT_PREFIX = "component://v1/"

_HEX = r"[0-9a-fA-F]{64}"
_ASSET_RE = re.compile(r"asset://sha256/(" + _HEX + r")(?![0-9a-zA-Z])")
# Any version number: a future ``component://v2/`` must still count as a reference.
_COMPONENT_URI_RE = re.compile(r"^component://v(\d+)/(" + _HEX + r")$")
_COMPONENT_RE = re.compile(r"component://v\d+/(" + _HEX + r")(?![0-9a-zA-Z])")


def asset_uri(asset_hash: str) -> str:
    return ASSET_PREFIX + asset_hash


def component_uri(manifest_hash: str) -> str:
    return COMPONENT_PREFIX + manifest_hash


def parse_component_uri(uri: Optional[str]) -> Optional[tuple]:
    """``(version, manifest_hash)`` for a whole ``component://v<n>/<hash>`` URI, else None.
    The hash is lower-cased. Unlike the extractors this is strict: the string must be exactly one URI."""
    match = _COMPONENT_URI_RE.match(uri or "")
    return (int(match.group(1)), match.group(2).lower()) if match else None


def extract_asset_hashes(content_html: Optional[str]) -> Set[str]:
    """Hashes named by ``asset://sha256/...`` references."""
    html = content_html or ""
    if "asset://" not in html:  # cheap exit: most notes, and notes full of data: pictures
        return set()
    return {m.group(1).lower() for m in _ASSET_RE.finditer(html)}


def extract_manifest_hashes(content_html: Optional[str]) -> Set[str]:
    """Hashes named by ``component://v<n>/...`` references."""
    html = content_html or ""
    if "component://" not in html:
        return set()
    return {m.group(1).lower() for m in _COMPONENT_RE.finditer(html)}


def extract_reference_hashes(content_html: Optional[str]) -> Set[str]:
    """Every asset hash and manifest hash the HTML refers to."""
    return extract_asset_hashes(content_html) | extract_manifest_hashes(content_html)


def union(*groups: Iterable[str]) -> Set[str]:
    out: Set[str] = set()
    for group in groups:
        out.update(group)
    return out
