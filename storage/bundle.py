"""The ``.qnotes`` export bundle (storage plan 4.8 step 4). No Qt.

A bundle is a zip holding everything a set of notes needs to be restored on
another installation:

    bundle.json              notes (with their UUIDs), manifests, the asset list
    assets/<sha256>          one entry per asset, named by its own hash

``bundle.json``::

    {"format": "quick_notes_bundle", "version": 1, "exported_at": "...",
     "notes":     [{"uuid", "content_html", "created_at", "modified_at"}, ...],
     "manifests": {"<manifest hash>": "<manifest json text, verbatim>"},
     "assets":    {"<asset hash>": {"size": n, "kind": "media", "mime": null}}}

Note HTML keeps its ``asset://`` and ``component://`` references; nothing is
inlined. Old pictures that are still ``data:`` URIs simply stay in the HTML.

Rules (the same ones as the rest of the storage layer):

* **Export is verified before it is published.** It is written to ``<name>.part``,
  fsynced, re-opened and every asset rehashed, and only then renamed. A bundle
  that cannot be verified never appears under its final name.
* **Missing or damaged assets never stop an export** and never look complete: they
  are listed in ``ExportReport.missing_assets`` and the note keeps its reference.
* **Import trusts nothing in the file.** Only the entry names ``bundle.json`` and
  ``assets/<64 hex>`` are ever read, and never extracted to a path of the zip's
  choosing. Every asset goes through ``AssetStore.put_file`` (hashed against its
  name, rule 12); a manifest must hash to its own key; sizes are bounded.
* **File first, database second:** assets, then manifests, then notes. A crash
  half way leaves whole notes only, and a second import skips them by UUID.
* **UUID policy** (single device, no merging, nothing is ever overwritten): a note
  whose UUID is already a *live* note with identical content is skipped; same UUID
  with different content, or a match that sits in the Trash, is imported as a new
  note with a fresh UUID (a copy), so no edit is lost and the user sees it.

Database work happens only in ``plan_export`` and ``import_bundle`` (main thread).
``write_bundle`` touches files only and may run on a worker.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import re
import tempfile
import uuid as uuidlib
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from storage.asset_store import AssetError, AssetStore, check_hash
from storage.catalog import ASSET_KINDS, AssetCatalog
from storage.database import StorageError
from storage.manifest import manifest_hash_of, parse_stored
from storage.notes_repository import NotesRepository
from storage.refs import extract_asset_hashes, extract_manifest_hashes
from utils.html_text import html_to_plain_text

logger = logging.getLogger(__name__)

BUNDLE_FORMAT = "quick_notes_bundle"
BUNDLE_VERSION = 1
BUNDLE_EXTENSION = ".qnotes"
BUNDLE_JSON = "bundle.json"
ASSET_DIR = "assets/"

#: ``bundle.json`` is held in memory, so it is bounded (notes with large inline
#: pictures can be big; assets are streamed and have no such limit).
MAX_BUNDLE_JSON_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 1_000_000
_CHUNK = 1024 * 1024
_ASSET_NAME = re.compile(r"^assets/([0-9a-f]{64})$")


class BundleError(StorageError):
    """The file is not a usable bundle (not a zip, wrong format, too new, malformed)."""


# --------------------------------------------------------------------- export


@dataclasses.dataclass
class ExportPlan:
    """Everything the file writer needs, gathered on the main thread."""

    notes: List[dict]
    manifests: Dict[str, str]
    #: asset hash -> (kind, mime)
    assets: Dict[str, tuple]
    missing_manifests: List[str]


@dataclasses.dataclass
class ExportReport:
    path: Path
    notes: int
    assets: int
    manifests: int
    #: referenced by a note or manifest but absent or damaged in the store: not in the bundle
    missing_assets: List[str]
    missing_manifests: List[str]

    @property
    def complete(self) -> bool:
        return not self.missing_assets and not self.missing_manifests


def plan_export(repository: NotesRepository, catalog: AssetCatalog, note_ids: List[int]) -> ExportPlan:
    """Collect notes, the manifests they name and the assets those need (main thread)."""
    notes = repository.get_many(list(note_ids))
    uuids = repository.get_uuids([n.id for n in notes])
    entries: List[dict] = []
    manifest_hashes: set = set()
    asset_hashes: set = set()
    for note in notes:
        entries.append(
            {
                "uuid": uuids.get(note.id),
                "content_html": note.content_html,
                "created_at": note.created_at.isoformat(),
                "modified_at": note.modified_at.isoformat(),
            }
        )
        manifest_hashes |= extract_manifest_hashes(note.content_html)
        asset_hashes |= extract_asset_hashes(note.content_html)

    manifests: Dict[str, str] = {}
    missing_manifests: List[str] = []
    for manifest_hash in sorted(manifest_hashes):
        stored = catalog.get_manifest(manifest_hash)
        if stored is None or not stored.intact:
            missing_manifests.append(manifest_hash)
            continue
        manifests[manifest_hash] = stored.json
        asset_hashes |= set(stored.blob_hashes)

    assets: Dict[str, tuple] = {}
    for asset_hash in sorted(asset_hashes):
        row = catalog.get_asset(asset_hash)
        assets[asset_hash] = (row.kind if row else "media", row.mime if row else None)
    return ExportPlan(entries, manifests, assets, missing_manifests)


def write_bundle(plan: ExportPlan, store: AssetStore, path: Path) -> ExportReport:
    """Write and verify the bundle, then publish it atomically. Files only."""
    path = Path(path)
    part = path.with_name(path.name + ".part")
    included: Dict[str, dict] = {}
    missing_assets: List[str] = []
    try:
        with zipfile.ZipFile(part, "w", allowZip64=True) as zf:
            for asset_hash, (kind, mime) in plan.assets.items():
                try:
                    data = store.read(asset_hash)  # verified against its name
                except (AssetError, OSError) as exc:
                    logger.warning("Bundle: asset %s left out (%s)", asset_hash, exc)
                    missing_assets.append(asset_hash)
                    continue
                zf.writestr(zipfile.ZipInfo(ASSET_DIR + asset_hash, (1980, 1, 1, 0, 0, 0)), data, zipfile.ZIP_STORED)
                included[asset_hash] = {"size": len(data), "kind": kind, "mime": mime}
            document = {
                "format": BUNDLE_FORMAT,
                "version": BUNDLE_VERSION,
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "notes": plan.notes,
                "manifests": plan.manifests,
                "assets": included,
            }
            zf.writestr(BUNDLE_JSON, json.dumps(document, ensure_ascii=False), zipfile.ZIP_DEFLATED)
        _fsync_path(part)
        info = inspect_bundle(part, check_assets=True)
        if info.bad_assets or info.bad_manifests or len(info.notes) != len(plan.notes):
            raise BundleError("the bundle did not verify after writing; it was not kept")
        os.replace(part, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            part.unlink()
        except OSError:
            pass
        raise
    return ExportReport(path, len(plan.notes), len(included), len(plan.manifests), missing_assets, plan.missing_manifests)


def _fsync_path(path: Path) -> None:
    with open(path, "r+b") as handle:  # a writable handle: Windows fsync needs one
        handle.flush()
        os.fsync(handle.fileno())


def _fsync_dir(folder: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


# ------------------------------------------------------------------- reading


@dataclasses.dataclass
class BundleInfo:
    notes: List[dict]
    #: entries of ``notes`` that were malformed and are ignored
    invalid_notes: int
    manifests: Dict[str, str]
    #: manifest hash -> reason (text does not hash to its key, ...)
    bad_manifests: Dict[str, str]
    #: asset hash -> {"size", "kind", "mime"} as declared
    assets: Dict[str, dict]
    #: asset hash -> reason, only filled when ``check_assets`` was requested
    bad_assets: Dict[str, str]
    exported_at: Optional[str]


def _open_zip(path: Path) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise BundleError(f"this is not a Quick Notes bundle ({exc})") from exc
    return zf


def is_bundle(path: Path) -> bool:
    """True if the file is a zip (so the importer can tell a bundle from old JSON)."""
    try:
        with open(path, "rb") as handle:
            return handle.read(4) == b"PK\x03\x04"
    except OSError:
        return False


def _read_json_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> object:
    if info.file_size > MAX_BUNDLE_JSON_BYTES:
        raise BundleError("bundle.json is too large")
    chunks, total = [], 0
    try:
        with zf.open(info) as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                total += len(chunk)
                if total > MAX_BUNDLE_JSON_BYTES:
                    raise BundleError("bundle.json is too large")
                chunks.append(chunk)
        return json.loads(b"".join(chunks).decode("utf-8"))
    except (zipfile.BadZipFile, ValueError, OSError, RuntimeError) as exc:
        raise BundleError(f"bundle.json cannot be read ({exc})") from exc


def _entries(zf: zipfile.ZipFile) -> Dict[str, zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise BundleError("the bundle has too many entries")
    by_name: Dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        if info.filename in by_name:
            raise BundleError(f"the bundle lists {info.filename!r} twice")  # ambiguous: refuse
        by_name[info.filename] = info
    return by_name


def _hash_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> str:
    digest = hashlib.sha256()
    with zf.open(info) as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _norm_uuid(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    try:
        return str(uuidlib.UUID(value))
    except ValueError:
        return None


def inspect_bundle(path: Path, *, check_assets: bool = False) -> BundleInfo:
    """Validate the structure of a bundle. Raises ``BundleError`` when it is not
    usable at all; per-item problems are returned, not raised. ``check_assets``
    additionally rehashes every asset entry (a full read)."""
    zf = _open_zip(Path(path))
    with zf:
        by_name = _entries(zf)
        meta = by_name.get(BUNDLE_JSON)
        if meta is None:
            raise BundleError("this is not a Quick Notes bundle (no bundle.json)")
        doc = _read_json_entry(zf, meta)
        if not isinstance(doc, dict) or doc.get("format") != BUNDLE_FORMAT:
            raise BundleError("this is not a Quick Notes bundle")
        version = doc.get("version")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise BundleError("the bundle has no valid version")
        if version > BUNDLE_VERSION:
            raise BundleError("this bundle was made by a newer Quick Notes; update the app to import it")

        raw_notes = doc.get("notes")
        if not isinstance(raw_notes, list):
            raise BundleError("the bundle has no notes list")
        notes: List[dict] = []
        invalid = 0
        for entry in raw_notes:
            if not isinstance(entry, dict) or not isinstance(entry.get("content_html"), str) or not entry["content_html"].strip():
                invalid += 1
                continue
            notes.append(
                {
                    "uuid": _norm_uuid(entry.get("uuid")),
                    "content_html": entry["content_html"],
                    "created_at": entry.get("created_at") if isinstance(entry.get("created_at"), str) else None,
                    "modified_at": entry.get("modified_at") if isinstance(entry.get("modified_at"), str) else None,
                }
            )

        manifests: Dict[str, str] = {}
        bad_manifests: Dict[str, str] = {}
        raw_manifests = doc.get("manifests", {})
        if not isinstance(raw_manifests, dict):
            raise BundleError("the manifest list is malformed")
        for key, text in raw_manifests.items():
            try:
                key = check_hash(key)
            except ValueError:
                bad_manifests[str(key)] = "not a valid hash"
                continue
            if not isinstance(text, str):
                bad_manifests[key] = "manifest is not text"
            elif manifest_hash_of(text) != key:
                bad_manifests[key] = "text does not match its hash"
            else:
                manifests[key] = text

        assets: Dict[str, dict] = {}
        raw_assets = doc.get("assets", {})
        if not isinstance(raw_assets, dict):
            raise BundleError("the asset list is malformed")
        for key, meta_entry in raw_assets.items():
            try:
                key = check_hash(key)
            except ValueError:
                continue
            meta_entry = meta_entry if isinstance(meta_entry, dict) else {}
            size = meta_entry.get("size")
            kind = meta_entry.get("kind")
            mime = meta_entry.get("mime")
            assets[key] = {
                "size": size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None,
                "kind": kind if kind in ASSET_KINDS else "media",
                "mime": mime if isinstance(mime, str) and len(mime) <= 100 else None,
            }

        bad_assets: Dict[str, str] = {}
        if check_assets:
            for key, declared in assets.items():
                info = by_name.get(ASSET_DIR + key)
                if info is None:
                    bad_assets[key] = "not in the bundle"
                    continue
                try:
                    if declared["size"] is not None and info.file_size != declared["size"]:
                        bad_assets[key] = "wrong size"
                    elif _hash_entry(zf, info) != key:
                        bad_assets[key] = "contents do not match the name"
                except (zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
                    bad_assets[key] = f"unreadable ({exc})"
    exported = doc.get("exported_at")
    return BundleInfo(notes, invalid, manifests, bad_manifests, assets, bad_assets, exported if isinstance(exported, str) else None)


# -------------------------------------------------------------------- import


@dataclasses.dataclass
class ImportResult:
    imported: int = 0
    #: already present with the same UUID and content
    skipped_existing: int = 0
    #: imported as new notes because the UUID matched a note with different content, or one in the Trash
    copies: int = 0
    invalid_notes: int = 0
    assets_added: int = 0
    #: declared asset hash -> reason it could not be brought in
    unavailable_assets: Dict[str, str] = dataclasses.field(default_factory=dict)
    #: manifest hash -> reason it was not stored
    unavailable_manifests: Dict[str, str] = dataclasses.field(default_factory=dict)

    @property
    def total_notes(self) -> int:
        return self.imported + self.copies

    @property
    def complete(self) -> bool:
        return not self.unavailable_assets and not self.unavailable_manifests


def _parse_time(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def import_note_dedup(
    repository: NotesRepository,
    content_html: str,
    created_at: Optional[datetime],
    modified_at: Optional[datetime],
    note_uuid: Optional[str],
) -> str:
    """Import one note under the UUID policy. Returns "imported", "skipped" or "copy"."""
    plain = html_to_plain_text(content_html)
    if note_uuid:
        found = repository.find_by_uuid(note_uuid)
        if found is not None:
            _, existing_html, in_trash = found
            if not in_trash and existing_html == content_html:
                return "skipped"
            repository.import_note(content_html, plain, created_at, modified_at)  # fresh UUID
            return "copy"
    repository.import_note(content_html, plain, created_at, modified_at, note_uuid=note_uuid)
    return "imported"


def stage_asset(zf: zipfile.ZipFile, info: zipfile.ZipInfo, store: AssetStore) -> str:
    """Copy one bundle entry into a temp file inside the store, then ``put_file``
    it (hashed while copying, verified, durable). Returns the hash the *bytes*
    have, which the caller compares with the name. Files only."""
    store.ensure_layout()
    fd, tmp_name = tempfile.mkstemp(dir=store.tmp_dir, suffix=".part")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, zf.open(info) as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                out.write(chunk)
        return store.put_file(tmp)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def import_bundle(
    path: Path,
    repository: NotesRepository,
    catalog: AssetCatalog,
    store: AssetStore,
    *,
    should_stop=None,
) -> ImportResult:
    """Import a bundle: assets, then manifests, then notes (main thread).

    Raises ``BundleError`` only when the file is not usable at all. Anything
    that cannot be brought in is reported in the result and the rest goes ahead;
    a note whose picture is unavailable still imports and shows the placeholder.
    """
    path = Path(path)
    info = inspect_bundle(path)
    result = ImportResult(invalid_notes=info.invalid_notes)
    result.unavailable_manifests.update({k: v for k, v in info.bad_manifests.items()})

    good_assets: set = set()
    with _open_zip(path) as zf:
        by_name = _entries(zf)
        for asset_hash, declared in info.assets.items():
            entry = by_name.get(ASSET_DIR + asset_hash)
            if entry is None:
                result.unavailable_assets[asset_hash] = "not in the bundle"
                continue
            if declared["size"] is not None and entry.file_size != declared["size"]:
                result.unavailable_assets[asset_hash] = "wrong size"
                continue
            try:
                actual = stage_asset(zf, entry, store)
            except (AssetError, OSError, zipfile.BadZipFile, RuntimeError, EOFError) as exc:
                result.unavailable_assets[asset_hash] = f"could not be stored ({exc})"
                continue
            if actual != asset_hash:
                result.unavailable_assets[asset_hash] = "contents do not match the name"
                continue
            size = store.size_of(asset_hash)
            if size is None:
                result.unavailable_assets[asset_hash] = "vanished after it was stored"
                continue
            if catalog.register_asset(asset_hash, size, declared["kind"], declared["mime"]):
                result.assets_added += 1
            good_assets.add(asset_hash)

    for manifest_hash, text in info.manifests.items():
        try:
            catalog.put_manifest_verbatim(manifest_hash, text)
        except StorageError as exc:
            result.unavailable_manifests[manifest_hash] = str(exc)

    for entry in info.notes:
        if should_stop is not None and should_stop():
            break
        outcome = import_note_dedup(
            repository,
            entry["content_html"],
            _parse_time(entry["created_at"]),
            _parse_time(entry["modified_at"]),
            entry["uuid"],
        )
        if outcome == "skipped":
            result.skipped_existing += 1
        elif outcome == "copy":
            result.copies += 1
        else:
            result.imported += 1
    return result
