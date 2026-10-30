"""Turning ``asset://`` references back into self-contained HTML. No SQL, no Qt.

Anything that leaves the app, or that Qt renders without our image handler,
cannot resolve ``asset://sha256/<hash>``: the PDF exporter, the JSON export,
the history preview, a copy pasted into another program. For those the
reference is replaced by the picture's bytes as a ``data:`` URI, exactly the
form notes used before the asset store, so old tools keep working.

A reference that cannot be resolved (missing or damaged file) is **left as it
is**, never dropped: the receiver then shows a placeholder, and nothing claims
the picture is fine.
"""
from __future__ import annotations

import base64
import logging
import re
from typing import Callable, Optional

from storage.refs import _ASSET_RE, _COMPONENT_RE  # same shapes the reference index uses

logger = logging.getLogger(__name__)

AssetReader = Callable[[str], bytes]  # hash -> verified bytes; raises if unavailable


def sniff_image_mime(data: bytes) -> Optional[str]:
    """MIME type from the file's own signature, or None if it is not a known picture."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM") and len(data) > 14:
        return "image/bmp"
    head = data[:2048].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "image/svg+xml"
    return None


def data_uri(data: bytes, mime: Optional[str] = None) -> str:
    mime = mime or sniff_image_mime(data) or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def inline_asset_uris(content_html: str, reader: Optional[AssetReader]) -> str:
    """``content_html`` with every resolvable ``asset://sha256/<hash>`` replaced
    by a ``data:`` URI. Unresolvable ones stay untouched."""
    if not content_html or reader is None or "asset://" not in content_html:
        return content_html
    cache = {}

    def replace(match: "re.Match[str]") -> str:
        asset_hash = match.group(1).lower()
        if asset_hash not in cache:
            try:
                cache[asset_hash] = data_uri(reader(asset_hash))
            except Exception as exc:  # noqa: BLE001 - one bad picture must not abort an export
                logger.warning("Could not inline asset %s: %s", asset_hash, exc)
                cache[asset_hash] = None
        return cache[asset_hash] or match.group(0)

    return _ASSET_RE.sub(replace, content_html)


ComponentPictureReader = Callable[[str], Optional[bytes]]  # component uri -> SVG bytes, or None


def inline_component_uris(content_html: str, reader: Optional[ComponentPictureReader]) -> str:
    """``content_html`` with every resolvable ``component://v<n>/<hash>`` replaced by a ``data:`` URI of
    the component's picture (an SVG). Unresolvable ones stay untouched, like :func:`inline_asset_uris`."""
    if not content_html or reader is None or "component://" not in content_html:
        return content_html
    cache = {}

    def replace(match: "re.Match[str]") -> str:
        uri = match.group(0)
        if uri not in cache:
            try:
                data = reader(uri)
                cache[uri] = data_uri(data) if data else None
            except Exception as exc:  # noqa: BLE001 - one bad diagram must not abort an export or a copy
                logger.warning("Could not inline component %s: %s", uri, exc)
                cache[uri] = None
        return cache[uri] or uri

    return _COMPONENT_RE_FULL.sub(replace, content_html)


_COMPONENT_RE_FULL = re.compile(r"component://v\d+/[0-9a-fA-F]{64}(?![0-9a-zA-Z])")
