"""File-first operations that combine the asset store and the catalog.

Every method here follows the order of storage plan 4.4: **the file is durable
before the database learns about it**, so a crash at any point leaves at worst
an unreferenced file, never a manifest, draft or note pointing at nothing.

Threading: ``AssetStore.put_*`` touches files only and may run on a worker
thread. Everything on this service writes to the database and so runs on the
main thread. A worker that stored a file hands the hash back, and the main
thread calls :meth:`ComponentService.adopt`.

The URI to put in a note's ``<img src>`` comes from :func:`storage.refs.component_uri`
(``ManifestHandle.uri``); the note save then derives its references itself.
"""
from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Mapping, Optional

from storage.asset_store import CORRUPT, MISSING, AssetCorrupt, AssetError, AssetStore, WRONG_SIZE
from storage.catalog import MissingBlobError, AssetCatalog
from storage.manifest import ComponentManifest
from storage.refs import component_uri

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class ManifestHandle:
    hash: str
    uri: str
    created: bool  #: False when an identical manifest already existed


class ComponentService:
    def __init__(self, store: AssetStore, catalog: AssetCatalog):
        self.store = store
        self.catalog = catalog

    # -- blobs -----------------------------------------------------------------------

    def store_blob(self, data: bytes, *, kind: str = "source", mime: Optional[str] = None) -> str:
        """File first (durable, deduplicated), then the catalog row."""
        asset_hash = self.store.put_bytes(data)
        self.catalog.register_asset(asset_hash, len(data), kind, mime)
        return asset_hash

    def store_blob_file(self, source: Path, *, kind: str = "media", mime: Optional[str] = None) -> str:
        """Like :meth:`store_blob` for a file on disk (streamed, never held in memory)."""
        asset_hash = self.store.put_file(source)
        size = self.store.size_of(asset_hash)
        if size is None:
            raise MissingBlobError(f"asset {asset_hash} vanished right after it was stored")
        self.catalog.register_asset(asset_hash, size, kind, mime)
        return asset_hash

    def adopt(self, asset_hash: str, *, kind: str = "source", mime: Optional[str] = None) -> None:
        """Register a file that a worker thread already stored. It is checked
        in full first (it costs one read, once): the catalog never learns of an
        object that does not match its own name."""
        status = self.store.verify(asset_hash, deep=True)
        if status == MISSING:
            raise MissingBlobError(f"asset {asset_hash} is not in the store; nothing registered")
        if status != "ok":
            raise AssetCorrupt(asset_hash, status)
        size = self.store.size_of(asset_hash)
        assert size is not None
        self.catalog.register_asset(asset_hash, size, kind, mime)

    # -- manifests -----------------------------------------------------------------------

    def create_manifest(
        self,
        type: str,
        schema_version: int,
        text: Optional[Mapping[str, str]] = None,
        blobs: Optional[Mapping[str, str]] = None,
        blob_data: Optional[Mapping[str, bytes]] = None,
    ) -> ManifestHandle:
        """Create an immutable manifest.

        ``blobs`` are names for hashes already in the store (a worker stored
        them). ``blob_data`` are names for raw bytes, stored here first. The
        envelope is validated before any file is written. Each blob is checked
        to be in the store, with the size the catalog recorded, *before* the
        manifest row is committed. Raises ``ManifestError`` (bad envelope),
        ``MissingBlobError`` (a blob is not there) or ``AssetError``.
        """
        blob_data = dict(blob_data or {})
        hashes = dict(blobs or {})
        clash = set(hashes) & set(blob_data)
        if clash:
            raise ValueError(f"blob names given both as hashes and as data: {sorted(clash)}")
        # Validate the envelope with placeholder hashes first, so a bad request
        # writes nothing at all.
        ComponentManifest.build(type, schema_version, text, {**hashes, **{n: "0" * 64 for n in blob_data}})
        for name, data in blob_data.items():
            hashes[name] = self.store_blob(data, kind="source")
        manifest = ComponentManifest.build(type, schema_version, text, hashes)
        for name, asset_hash in manifest.blobs.items():
            self._require_present(name, asset_hash)
        created = self.catalog.put_manifest(manifest)
        return ManifestHandle(manifest.hash, component_uri(manifest.hash), created)

    def _require_present(self, name: str, asset_hash: str) -> None:
        row = self.catalog.get_asset(asset_hash)
        if row is None:
            # The file may be there (a crash between the file and its catalog row,
            # or a worker's result): adopt it after a full check, else refuse.
            self.adopt(asset_hash, kind="source")
            return
        status = self.store.verify(asset_hash, expected_size=row.size)
        if status == MISSING:
            raise MissingBlobError(f"blob {name!r} ({asset_hash}) is not in the asset store")
        if status in (WRONG_SIZE, CORRUPT):
            raise AssetError(f"blob {name!r} ({asset_hash}) does not match the catalog ({status})")

    # -- drafts (plan 4.1c) ---------------------------------------------------------------------

    def save_draft(self, note_id: int, slot: str, data: bytes) -> str:
        """Checkpoint a component being edited: the bytes go to the store, then
        the single draft row for ``(note_id, slot)`` is replaced. Returns the hash."""
        asset_hash = self.store_blob(data, kind="source")
        self.catalog.put_draft(note_id, slot, asset_hash)
        return asset_hash

    def read_draft(self, note_id: int, slot: str) -> Optional[bytes]:
        """The draft's bytes, verified against their name; None if there is no
        draft. Raises ``AssetMissing`` / ``AssetCorrupt`` if the file is gone or bad."""
        draft = self.catalog.get_draft(note_id, slot)
        return self.store.read(draft.native_hash) if draft else None

    def finish_draft(self, note_id: int, slot: str) -> bool:
        """The editor finished normally; the checkpoint is no longer wanted."""
        return self.catalog.delete_draft(note_id, slot)
