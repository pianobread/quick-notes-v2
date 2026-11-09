"""Carrying components (chemistry diagrams, flowcharts, ...) through the clipboard. No Qt, no UI.

A note holds ``component://v1/<manifest hash>``. The manifest and its data live in this profile's
database and asset store, so the reference alone means nothing to anything else: another profile (the
``dev`` copy beside the installed app), a restored backup, a second window that never saw the
diagram. Equations paste anywhere because the LaTeX *is* the reference. For components the
clipboard therefore carries the **manifest text and the blobs it names** next to the note's HTML,
and a paste stores them before the reference is used.

Rules (the same as for the ``.qnotes`` bundle, ``storage/bundle.py``):

* The payload is untrusted. A manifest must hash to its own key; each blob's bytes are hashed
  against the name it was sent under (rule 12 of the storage handoff); sizes and counts are bounded.
* The picture (preview) travels too, so a pasted diagram is drawn at once even where the web host cannot
  draw it again. It is derived data: it only fills a gap in the preview cache and never replaces a
  picture that is already there.
* **File first, database second:** the blobs are stored, then the manifest (``put_manifest_verbatim``,
  which refuses unless every blob is registered present). A manifest of a type this build does not
  understand is stored byte for byte, like everywhere else.
* One component that cannot be stored is reported and skipped; the others still arrive. Nothing here
  ever raises for bad input.
* The hash of a manifest does not change, so the pasted HTML needs no rewriting. Pasting into the
  profile it was copied from stores nothing new (everything is already there).

Format (JSON, UTF-8)::

    {"format": 1, "components": [
        {"hash": "<manifest hash>", "manifest": "<manifest json text, verbatim>",
         "blobs": {"<blob hash>": "<base64 bytes>"},
         "previews": {"<blob hash>": "<svg text>"}} ]}      (previews is optional)
"""
from __future__ import annotations

import base64
import binascii
import dataclasses
import json
import logging
from typing import Dict, Iterable, List, Optional

from storage.asset_store import AssetError, AssetStore, check_hash, hash_bytes
from storage.catalog import AssetCatalog
from storage.components import ComponentService
from storage.database import StorageError
from storage.manifest import parse_stored
from storage.preview_cache import MAX_PREVIEW_BYTES, PreviewCache

logger = logging.getLogger(__name__)

FORMAT = 1
#: What one copy carries at most (the base64 text counts). A bigger selection still copies and pastes
#: inside this profile; it just cannot be moved to another one.
MAX_EXPORT_BYTES = 24 * 1024 * 1024
#: What a paste accepts at most. Larger than the export limit: another build may have a higher one.
MAX_IMPORT_BYTES = 48 * 1024 * 1024
MAX_COMPONENTS = 64
MAX_MANIFEST_TEXT = 1024 * 1024
MAX_BLOB_BYTES = 32 * 1024 * 1024


@dataclasses.dataclass
class TransferReport:
    #: manifest hashes that exist in this profile after the paste (new or already there)
    available: List[str] = dataclasses.field(default_factory=list)
    #: manifest hash -> why it could not be stored
    skipped: Dict[str, str] = dataclasses.field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.skipped


def export_components(
    catalog: AssetCatalog,
    store: AssetStore,
    manifest_hashes: Iterable[str],
    *,
    previews: Optional[PreviewCache] = None,
    max_bytes: Optional[int] = None,
) -> Optional[bytes]:
    """The clipboard payload for these manifests, or None if there is nothing worth carrying.

    A component whose manifest is not here, whose data is missing or damaged (``store.read`` verifies),
    or that would push the payload over ``max_bytes`` is left out; the paste then relies on this
    profile already having it."""
    max_bytes = MAX_EXPORT_BYTES if max_bytes is None else max_bytes
    entries: List[dict] = []
    seen: set = set()
    total = 0
    for manifest_hash in manifest_hashes:
        if manifest_hash in seen or len(entries) >= MAX_COMPONENTS:
            continue
        seen.add(manifest_hash)
        try:
            stored = catalog.get_manifest(manifest_hash)
            if stored is None or not stored.intact or len(stored.json) > MAX_MANIFEST_TEXT:
                continue
            blobs = {h: base64.b64encode(store.read(h)).decode("ascii") for h in sorted(stored.blob_hashes)}
        except (AssetError, StorageError, ValueError, OSError) as exc:
            logger.warning("component %.12s is not copied with its data: %s", manifest_hash, exc)
            continue
        pictures = _pictures_of(previews, stored.blob_hashes)
        size = len(stored.json) + sum(len(b) for b in blobs.values()) + sum(len(v) for v in pictures.values())
        if total + size > max_bytes:
            logger.info("component %.12s is too large to carry on the clipboard", manifest_hash)
            continue
        total += size
        entry = {"hash": manifest_hash, "manifest": stored.json, "blobs": blobs}
        if pictures:
            entry["previews"] = pictures
        entries.append(entry)
    if not entries:
        return None
    return json.dumps({"format": FORMAT, "components": entries}, separators=(",", ":")).encode("utf-8")


def _pictures_of(previews: Optional[PreviewCache], blob_hashes) -> Dict[str, str]:
    """The cached picture of the component, keyed by the blob hash the cache knows it under."""
    if previews is None:
        return {}
    for blob_hash in sorted(blob_hashes):
        try:
            data = previews.get(blob_hash)
            if data:
                return {blob_hash: data.decode("utf-8")}
        except (UnicodeDecodeError, ValueError, OSError):
            continue
    return {}


def import_components(
    service: ComponentService, payload: bytes, *, previews: Optional[PreviewCache] = None
) -> TransferReport:
    """Store what ``payload`` carries (main thread: it writes the database). Never raises."""
    report = TransferReport()
    if len(payload) > MAX_IMPORT_BYTES:
        report.skipped["*"] = "the clipboard data is too large"
        return report
    try:
        doc = json.loads(payload.decode("utf-8"))
        entries = doc["components"] if isinstance(doc, dict) and doc.get("format") == FORMAT else None
    except (ValueError, KeyError, UnicodeDecodeError):
        entries = None
    if not isinstance(entries, list):
        report.skipped["*"] = "not component clipboard data"
        return report
    for entry in entries[:MAX_COMPONENTS]:
        key = "?"
        try:
            key = check_hash(entry["hash"]).lower()
            stored = _import_one(service, key, entry["manifest"], entry.get("blobs", {}))
            report.available.append(key)
            _take_pictures(previews, stored.blob_hashes, entry.get("previews"))
        except (StorageError, AssetError, ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            logger.warning("could not take over component %.12s: %s", key, exc)
            report.skipped[key] = str(exc)
    return report


def _import_one(service: ComponentService, key: str, text, blobs):
    if not isinstance(text, str) or len(text) > MAX_MANIFEST_TEXT:
        raise ValueError("manifest text is missing or too large")
    if not isinstance(blobs, dict):
        raise ValueError("blob list is malformed")
    stored = parse_stored(key, text)
    if not stored.intact:
        raise ValueError("manifest text does not match its hash")
    for blob_hash in sorted(stored.blob_hashes):
        encoded = blobs.get(blob_hash)
        if encoded is None:
            _require_already_here(service, blob_hash)   # not sent: fine only if this profile has it
            continue
        if not isinstance(encoded, str) or len(encoded) > MAX_BLOB_BYTES * 4 // 3 + 8:
            raise ValueError(f"blob {blob_hash[:12]} is malformed or too large")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"blob {blob_hash[:12]} is not valid base64") from exc
        if hash_bytes(data) != blob_hash:
            raise ValueError(f"blob {blob_hash[:12]} does not match its name")
        if service.store_blob(data, kind="source") != blob_hash:   # file first: durable, then the catalog row
            raise ValueError(f"blob {blob_hash[:12]} was stored under another name")
    service.catalog.put_manifest_verbatim(key, text)
    return stored


def _take_pictures(previews: Optional[PreviewCache], blob_hashes, sent) -> None:
    """Keep a sent picture only for a blob of this manifest, only if the cache has none yet."""
    if previews is None or not isinstance(sent, dict):
        return
    for blob_hash, svg in sent.items():
        try:
            if blob_hash not in blob_hashes or not isinstance(svg, str) or previews.get(blob_hash) is not None:
                continue
            data = svg.encode("utf-8")
            if 0 < len(data) <= MAX_PREVIEW_BYTES:
                previews.put(blob_hash, "clipboard", data)
        except (ValueError, OSError) as exc:      # a picture is only a cache: it is drawn again when needed
            logger.debug("could not keep a pasted picture: %s", exc)


def _require_already_here(service: ComponentService, blob_hash: str) -> None:
    """A blob that was not sent must already be in the store, whole and registered."""
    service.adopt(blob_hash, kind="source")     # full check; raises MissingBlobError / AssetCorrupt if not
