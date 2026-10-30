"""The chemistry component: how an editor result maps onto the storage layer.

See ``docs/components/chemistry.md``. The editor is Ketcher; its own document
format is KET (JSON). We never read it: it is a blob that goes back to the editor.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from storage.manifest import MAX_TEXT_FIELD_BYTES
from webhost.session import EditorResult

#: A diagram is shown (note editor and PDF) at this fraction of the size the editor drew it, capped
#: at this width, unless the person resized it. One definition so both agree.
DEFAULT_SCALE = 0.6
DEFAULT_MAX_WIDTH = 480.0

COMPONENT = "chemistry"
MANIFEST_TYPE = "chemistry"
SCHEMA_VERSION = 1


def manifest_parts(result: EditorResult) -> Dict[str, Any]:
    """Arguments for ``ComponentService.create_manifest(**parts)``.

    * blob ``native``: the editor's document (the only thing needed to edit again).
    * text ``text`` / ``text_format``: the clipboard text and what it is (SMILES, or a
      molfile when SMILES was impossible). Left out if it would not fit a text field.
    * text ``editor``: which editor version wrote the blob.

    The SVG is *not* in the manifest (previews are not): keep it as a cache entry keyed by
    :func:`preview_cache_key`, or store it as an ordinary asset.
    """
    if result.empty:
        raise ValueError("an empty drawing has nothing to store; remove the component instead")
    text: Dict[str, str] = {"native_format": result.native_format, "editor": result.editor_version}
    if result.text and len(result.text.encode("utf-8")) <= MAX_TEXT_FIELD_BYTES:
        text["text"] = result.text
        text["text_format"] = result.text_format
    return {
        "type": MANIFEST_TYPE,
        "schema_version": SCHEMA_VERSION,
        "text": text,
        "blob_data": {"native": result.native},
    }


def preview_cache_key(manifest_hash: str, editor_version: str) -> str:
    """The SVG depends on the document and on the editor that drew it."""
    return f"chem-svg:{manifest_hash}:{editor_version}"


def clipboard_text(manifest_text: Dict[str, str]) -> Optional[str]:
    return manifest_text.get("text") or None
