"""The diagram component (flowcharts, mind maps, sketches): how an editor result maps onto storage.

See ``docs/components/diagram.md``. The editor is Excalidraw; its own document format is JSON
(``type: "excalidraw"``). We never read it: it is a blob that goes back to the editor.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from storage.manifest import MAX_TEXT_FIELD_BYTES
from webhost.session import EditorResult

COMPONENT = "diagram"
MANIFEST_TYPE = "diagram"
SCHEMA_VERSION = 1


def manifest_parts(result: EditorResult) -> Dict[str, Any]:
    """Arguments for ``ComponentService.create_manifest(**parts)``.

    * blob ``native``: the editor's document (the only thing needed to edit again).
    * text ``text`` / ``text_format``: the words in the drawing, one per line, top to bottom (format
      ``text``). Left out if it would not fit a text field, or if the drawing has no text.
    * text ``editor``: which editor version wrote the blob.

    The SVG is *not* in the manifest (previews are not): keep it as a cache entry, see
    :func:`preview_cache_key`.
    """
    if result.empty:
        raise ValueError("an empty drawing has nothing to store; remove the component instead")
    text: Dict[str, str] = {"native_format": result.native_format, "editor": result.editor_version}
    if result.text and len(result.text.encode("utf-8")) <= MAX_TEXT_FIELD_BYTES:
        text["text"] = result.text
        text["text_format"] = result.text_format or "text"
    return {
        "type": MANIFEST_TYPE,
        "schema_version": SCHEMA_VERSION,
        "text": text,
        "blob_data": {"native": result.native},
    }


def preview_cache_key(manifest_hash: str, editor_version: str) -> str:
    """The SVG depends on the document and on the editor that drew it."""
    return f"diagram-svg:{manifest_hash}:{editor_version}"


def clipboard_text(manifest_text: Dict[str, str]) -> Optional[str]:
    return manifest_text.get("text") or None
