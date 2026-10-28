"""The asset catalog: every SQL statement about assets, manifests and drafts.

Together with ``database.py`` and ``notes_repository.py`` this is one of the only
places allowed to contain SQL. **Main thread only**: it uses the one shared
connection, and background threads must touch files only (``AssetStore``) and
hand their results back (storage plan 4.4).

What lives here:

* ``assets``: one row per stored object, registered *after* its file is durable.
* ``asset_refs``: a **derived index** of who refers to what. It is recomputed
  from the HTML and the manifests (``rebuild_refs``) and is never trusted by
  garbage collection; it only answers "where is this used" cheaply.
* ``component_manifests``: immutable manifests, keyed by their own hash.
* ``component_drafts``: one editing checkpoint per component being edited.

Reference shapes in ``asset_refs(owner_type, owner_id, hash)``:

    note      <note id>      -> asset hashes and manifest hashes named in its HTML
    revision  <revision id>  -> the same, for a stored history entry
    manifest  <manifest hash>-> the blob hashes listed in the manifest

A note therefore points at a *manifest* hash, and the manifest at its blobs.
``owners_of`` follows that one extra step.

Functions taking a ``cursor`` run inside the caller's transaction, so reference
changes are atomic with the note save that caused them.
"""
from __future__ import annotations

import dataclasses
import logging
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Set

from storage.asset_store import check_hash
from storage.database import Database, StorageError
from storage.manifest import ComponentManifest, StoredManifest, parse_stored
from storage.refs import extract_asset_hashes, extract_manifest_hashes, extract_reference_hashes

logger = logging.getLogger(__name__)

ASSET_KINDS = ("source", "media")
STATE_PRESENT = "present"
STATE_MISSING = "missing"
STATE_QUARANTINED = "quarantined"
ASSET_STATES = (STATE_PRESENT, STATE_MISSING, STATE_QUARANTINED)

OWNER_NOTE = "note"
OWNER_REVISION = "revision"
OWNER_MANIFEST = "manifest"


class MissingBlobError(StorageError):
    """A manifest or draft names an asset that is not registered as present.

    Raised before anything is written, so a reference to a missing file is never
    committed (file first, database second)."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclasses.dataclass(frozen=True)
class AssetRow:
    hash: str
    size: int
    kind: str
    mime: Optional[str]
    state: str
    created_at: str


@dataclasses.dataclass(frozen=True)
class DraftInfo:
    note_id: int
    slot: str
    native_hash: str
    updated_at: str


@dataclasses.dataclass(frozen=True)
class Owner:
    owner_type: str
    owner_id: str
    #: Set when the owner reaches the asset through a manifest (that manifest's hash).
    via_manifest: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class RebuildReport:
    notes: int
    revisions: int
    manifests: int
    refs: int


# -- statements that run inside the caller's transaction ------------------------------


def insert_asset(cursor, asset_hash: str, size: int, kind: str, mime: Optional[str] = None) -> bool:
    """Register an object. ``INSERT OR IGNORE``: an existing row is left alone
    (including its state). True if a row was added."""
    check_hash(asset_hash)
    if kind not in ASSET_KINDS:
        raise ValueError(f"asset kind must be one of {ASSET_KINDS}: {kind!r}")
    if size < 0:
        raise ValueError("asset size cannot be negative")
    cursor.execute(
        "INSERT OR IGNORE INTO assets (hash, size, kind, mime, derived, state, created_at) "
        "VALUES (?, ?, ?, ?, 0, 'present', ?)",
        (asset_hash, int(size), kind, mime, utc_now()),
    )
    added = cursor.rowcount == 1
    # Stored again after an "Erase now": it is no longer erased.
    cursor.execute("DELETE FROM erased_assets WHERE hash = ?", (asset_hash,))
    return added


def sync_refs(cursor, owner_type: str, owner_id, hashes: Iterable[str]) -> None:
    """Make the references of one owner exactly ``hashes`` (a diff: only the
    changes are written). Cheap when nothing changed."""
    owner = str(owner_id)
    wanted: Set[str] = set(hashes)
    have = {
        row[0]
        for row in cursor.execute(
            "SELECT hash FROM asset_refs WHERE owner_type = ? AND owner_id = ?", (owner_type, owner)
        ).fetchall()
    }
    gone = have - wanted
    new = wanted - have
    if gone:
        cursor.executemany(
            "DELETE FROM asset_refs WHERE owner_type = ? AND owner_id = ? AND hash = ?",
            [(owner_type, owner, h) for h in sorted(gone)],
        )
    if new:
        cursor.executemany(
            "INSERT OR IGNORE INTO asset_refs (owner_type, owner_id, hash) VALUES (?, ?, ?)",
            [(owner_type, owner, h) for h in sorted(new)],
        )


def sync_html_refs(cursor, owner_type: str, owner_id, content_html: Optional[str]) -> Set[str]:
    """Derive references from note or revision HTML and record them. Returns them."""
    hashes = extract_reference_hashes(content_html)
    sync_refs(cursor, owner_type, owner_id, hashes)
    return hashes


def clear_owner_refs(cursor, owner_type: str, owner_ids: Iterable) -> None:
    ids = [str(i) for i in owner_ids]
    if ids:
        cursor.executemany(
            "DELETE FROM asset_refs WHERE owner_type = ? AND owner_id = ?", [(owner_type, i) for i in ids]
        )


def forget_notes(cursor, note_ids: List[int]) -> None:
    """Remove every catalog trace of notes that are being erased: their
    references, their revisions' references and their editing drafts. Call it
    *before* the revisions themselves are deleted. Assets and manifests stay:
    deciding that nothing refers to them any more is garbage collection's job."""
    if not note_ids:
        return
    marks = ",".join("?" for _ in note_ids)
    ids = tuple(note_ids)
    cursor.execute(
        "DELETE FROM asset_refs WHERE owner_type = 'revision' AND owner_id IN "
        f"(SELECT CAST(id AS TEXT) FROM note_revisions WHERE note_id IN ({marks}))",
        ids,
    )
    cursor.execute(
        f"DELETE FROM asset_refs WHERE owner_type = 'note' AND owner_id IN ({','.join('?' for _ in note_ids)})",
        tuple(str(i) for i in note_ids),
    )
    cursor.execute(f"DELETE FROM component_drafts WHERE note_id IN ({marks})", ids)


def drop_orphans(cursor) -> None:
    """Remove index rows and drafts whose note or revision no longer exists
    (after a bulk delete that did not go through ``forget_notes``)."""
    cursor.execute(
        "DELETE FROM asset_refs WHERE owner_type = 'note' AND owner_id NOT IN (SELECT CAST(id AS TEXT) FROM notes)"
    )
    cursor.execute(
        "DELETE FROM asset_refs WHERE owner_type = 'revision' "
        "AND owner_id NOT IN (SELECT CAST(id AS TEXT) FROM note_revisions)"
    )
    cursor.execute("DELETE FROM component_drafts WHERE note_id NOT IN (SELECT id FROM notes)")


def _tables(conn: sqlite3.Connection) -> Set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def collect_asset_set(conn: sqlite3.Connection) -> Dict[str, Optional[int]]:
    """Every asset file the data in ``conn`` needs, as ``{hash: size or None}``.

    Computed from the content itself, **not** from ``asset_refs`` (a derived index
    nobody should trust for backups or GC): ``asset://`` references in every note
    (Trash included) and revision, the blobs of **every** manifest in the
    database (not only referenced ones), and the checkpoint of every draft.
    Over-inclusive on purpose. Works on any database file, including a snapshot
    or an older format that lacks the tables (they simply contribute nothing).
    Read-only; runs on whatever connection it is given.
    """
    tables = _tables(conn)
    needed: Set[str] = set()
    for table in ("notes", "note_revisions"):
        if table in tables:
            rows = conn.execute(
                f"SELECT content_html FROM {table} WHERE instr(content_html, 'asset://') > 0"
            )
            for (html,) in rows:
                needed |= extract_asset_hashes(html)
    if "component_manifests" in tables:
        for hash_, text in conn.execute("SELECT hash, json FROM component_manifests"):
            needed |= set(parse_stored(hash_, text).blob_hashes)
    if "component_drafts" in tables:
        needed |= {r[0] for r in conn.execute("SELECT native_hash FROM component_drafts")}
    sizes: Dict[str, Optional[int]] = {h: None for h in needed}
    if "assets" in tables and needed:
        for hash_, size in conn.execute("SELECT hash, size FROM assets"):
            if hash_ in sizes:
                sizes[hash_] = int(size)
    return sizes


def collect_live_references(conn: sqlite3.Connection):
    """``(assets, manifests, drafts)``: hashes named by notes (Trash included) and
    every revision, scanned from the HTML itself (never from ``asset_refs``), plus
    the checkpoint hash of every draft. Over-inclusive, like ``collect_asset_set``.
    Read-only."""
    tables = _tables(conn)
    assets: Set[str] = set()
    manifests: Set[str] = set()
    for table in ("notes", "note_revisions"):
        if table not in tables:
            continue
        rows = conn.execute(
            f"SELECT content_html FROM {table} "
            "WHERE instr(content_html, 'asset://') > 0 OR instr(content_html, 'component://') > 0"
        )
        for (html,) in rows:
            assets |= extract_asset_hashes(html)
            manifests |= extract_manifest_hashes(html)
    drafts: Set[str] = set()
    if "component_drafts" in tables:
        drafts = {r[0] for r in conn.execute("SELECT native_hash FROM component_drafts")}
    return assets, manifests, drafts


def _row_to_asset(row) -> AssetRow:
    return AssetRow(row["hash"], row["size"], row["kind"], row["mime"], row["state"], row["created_at"])


def _row_to_draft(row) -> DraftInfo:
    return DraftInfo(row["note_id"], row["slot"], row["native_hash"], row["updated_at"])


class AssetCatalog:
    """Catalog operations on the shared database. Main thread only."""

    def __init__(self, database: Database):
        self._db = database

    # -- assets ---------------------------------------------------------------

    def register_asset(self, asset_hash: str, size: int, kind: str, mime: Optional[str] = None) -> bool:
        """Record an object whose file is **already durable** (call after
        ``AssetStore.put_*`` returned). Idempotent. True if newly recorded.

        A row that is currently 'missing' is not flipped back here: re-putting
        the bytes is followed by ``verify``, which decides the state."""
        with self._db.transaction() as cursor:
            return insert_asset(cursor, asset_hash, size, kind, mime)

    def get_asset(self, asset_hash: str) -> Optional[AssetRow]:
        row = self._db.connection.execute(
            "SELECT * FROM assets WHERE hash = ?", (check_hash(asset_hash),)
        ).fetchone()
        return _row_to_asset(row) if row else None

    def list_assets(self, *, state: Optional[str] = None, created_since: Optional[str] = None) -> List[AssetRow]:
        sql, params = "SELECT * FROM assets", []
        clauses = []
        if state is not None:
            clauses.append("state = ?")
            params.append(state)
        if created_since is not None:
            clauses.append("created_at >= ?")
            params.append(created_since)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at, hash"
        return [_row_to_asset(r) for r in self._db.connection.execute(sql, params).fetchall()]

    def set_asset_state(self, asset_hash: str, state: str) -> None:
        if state not in ASSET_STATES:
            raise ValueError(f"unknown asset state: {state!r}")
        with self._db.transaction() as cursor:
            cursor.execute("UPDATE assets SET state = ? WHERE hash = ?", (state, check_hash(asset_hash)))

    # -- manifests ---------------------------------------------------------------

    def put_manifest(self, manifest: ComponentManifest) -> bool:
        """Store an immutable manifest and index its blob references, in one
        transaction. Every blob must already be registered as present (the
        caller made the files durable first); otherwise nothing is written.
        True if the manifest is new (same content is the same manifest)."""
        with self._db.transaction() as cursor:
            for name, blob in manifest.blobs.items():
                row = cursor.execute("SELECT state FROM assets WHERE hash = ?", (blob,)).fetchone()
                if row is None or row["state"] != STATE_PRESENT:
                    found = "not registered" if row is None else row["state"]
                    raise MissingBlobError(f"blob {name!r} ({blob}) is {found}; manifest not stored")
            cursor.execute(
                "INSERT OR IGNORE INTO component_manifests (hash, json, created_at) VALUES (?, ?, ?)",
                (manifest.hash, manifest.to_json(), utc_now()),
            )
            created = cursor.rowcount == 1
            sync_refs(cursor, OWNER_MANIFEST, manifest.hash, manifest.blob_hashes)
            return created

    def put_manifest_verbatim(self, manifest_hash: str, json_text: str) -> bool:
        """Store a manifest **byte for byte** (an import, or a type this build
        does not understand). Refused unless the text hashes to ``manifest_hash``
        and every blob it names is registered as present. True if new."""
        manifest_hash = check_hash(manifest_hash)
        stored = parse_stored(manifest_hash, json_text)
        if not stored.intact:
            raise StorageError(f"manifest text does not match its hash {manifest_hash}")
        with self._db.transaction() as cursor:
            for blob in stored.blob_hashes:
                row = cursor.execute("SELECT state FROM assets WHERE hash = ?", (blob,)).fetchone()
                if row is None or row["state"] != STATE_PRESENT:
                    found = "not registered" if row is None else row["state"]
                    raise MissingBlobError(f"blob {blob} is {found}; manifest not stored")
            cursor.execute(
                "INSERT OR IGNORE INTO component_manifests (hash, json, created_at) VALUES (?, ?, ?)",
                (manifest_hash, json_text, utc_now()),
            )
            created = cursor.rowcount == 1
            sync_refs(cursor, OWNER_MANIFEST, manifest_hash, stored.blob_hashes)
            return created

    def get_manifest(self, manifest_hash: str) -> Optional[StoredManifest]:
        """The stored manifest, verbatim. Unknown types or newer versions are
        returned untouched (``usable`` is False for what this build cannot read)."""
        row = self._db.connection.execute(
            "SELECT hash, json FROM component_manifests WHERE hash = ?", (check_hash(manifest_hash),)
        ).fetchone()
        return parse_stored(row["hash"], row["json"]) if row else None

    def has_manifest(self, manifest_hash: str) -> bool:
        return (
            self._db.connection.execute(
                "SELECT 1 FROM component_manifests WHERE hash = ?", (check_hash(manifest_hash),)
            ).fetchone()
            is not None
        )

    def list_manifest_hashes(self) -> List[str]:
        return [r[0] for r in self._db.connection.execute("SELECT hash FROM component_manifests ORDER BY hash")]

    def list_manifest_rows(self) -> List[tuple]:
        """``(hash, created_at)`` of every stored manifest."""
        return [(r[0], r[1]) for r in self._db.connection.execute(
            "SELECT hash, created_at FROM component_manifests ORDER BY hash")]

    def delete_manifests(self, manifest_hashes: Iterable[str]) -> int:
        """Remove manifest rows and the index rows they own (own transaction).
        The caller has already decided nothing refers to them."""
        hashes = [check_hash(h) for h in manifest_hashes]
        with self._db.transaction() as cursor:
            for h in hashes:
                cursor.execute("DELETE FROM component_manifests WHERE hash = ?", (h,))
                cursor.execute("DELETE FROM asset_refs WHERE owner_type = 'manifest' AND owner_id = ?", (h,))
        return len(hashes)

    def drop_assets(self, asset_hashes: Iterable[str]) -> int:
        """Forget assets whose files are gone from the store (moved to hold or
        erased): the row and every index row pointing at them (own transaction)."""
        hashes = [check_hash(h) for h in asset_hashes]
        with self._db.transaction() as cursor:
            for h in hashes:
                cursor.execute("DELETE FROM assets WHERE hash = ?", (h,))
                cursor.execute("DELETE FROM asset_refs WHERE hash = ?", (h,))
        return len(hashes)

    def live_references(self):
        """``(assets, manifests, drafts)`` found in notes, Trash, revisions and drafts."""
        return collect_live_references(self._db.connection)

    def count_notes(self) -> int:
        """Notes including those in the Trash."""
        return int(self._db.connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0])

    # -- erased tombstones (plan 4.5) ---------------------------------------------------

    def add_erased(self, asset_hashes: Iterable[str]) -> None:
        now = utc_now()
        with self._db.transaction() as cursor:
            for h in asset_hashes:
                cursor.execute(
                    "INSERT OR REPLACE INTO erased_assets (hash, erased_at) VALUES (?, ?)", (check_hash(h), now)
                )

    def erased_among(self, asset_hashes: Iterable[str]) -> Set[str]:
        wanted = {check_hash(h) for h in asset_hashes}
        if not wanted:
            return set()
        rows = self._db.connection.execute("SELECT hash FROM erased_assets")
        return {r[0] for r in rows} & wanted

    # -- references -------------------------------------------------------------------

    def set_asset_refs(self, owner_type: str, owner_id, hashes: Iterable[str]) -> None:
        """Replace one owner's references (own transaction). Saves in the
        repository use ``sync_refs`` inside their own transaction instead."""
        with self._db.transaction() as cursor:
            sync_refs(cursor, owner_type, owner_id, hashes)

    def refs_of(self, owner_type: str, owner_id) -> Set[str]:
        rows = self._db.connection.execute(
            "SELECT hash FROM asset_refs WHERE owner_type = ? AND owner_id = ?", (owner_type, str(owner_id))
        ).fetchall()
        return {r[0] for r in rows}

    def owners_of(self, target_hash: str) -> List[Owner]:
        """Who refers to ``target_hash``, directly or through a manifest."""
        conn = self._db.connection
        owners: List[Owner] = []
        direct = conn.execute(
            "SELECT owner_type, owner_id FROM asset_refs WHERE hash = ? ORDER BY owner_type, owner_id",
            (check_hash(target_hash),),
        ).fetchall()
        for row in direct:
            owners.append(Owner(row["owner_type"], row["owner_id"]))
            if row["owner_type"] == OWNER_MANIFEST:
                via = conn.execute(
                    "SELECT owner_type, owner_id FROM asset_refs WHERE hash = ? AND owner_type != 'manifest' "
                    "ORDER BY owner_type, owner_id",
                    (row["owner_id"],),
                ).fetchall()
                owners.extend(Owner(v["owner_type"], v["owner_id"], row["owner_id"]) for v in via)
        return owners

    def rebuild_refs(self) -> RebuildReport:
        """Recompute ``asset_refs`` from scratch: every note (Trash included),
        every revision and every manifest. One transaction, so a failure leaves
        the old index. The index is derived, so this is always safe."""
        notes = revisions = manifests = total = 0
        with self._db.transaction() as cursor:
            cursor.execute("DELETE FROM asset_refs")
            rows: Dict[tuple, Set[str]] = {}
            for row in cursor.execute("SELECT id, content_html FROM notes").fetchall():
                notes += 1
                hashes = extract_reference_hashes(row["content_html"])
                if hashes:
                    rows[(OWNER_NOTE, str(row["id"]))] = hashes
            for row in cursor.execute("SELECT id, content_html FROM note_revisions").fetchall():
                revisions += 1
                hashes = extract_reference_hashes(row["content_html"])
                if hashes:
                    rows[(OWNER_REVISION, str(row["id"]))] = hashes
            for row in cursor.execute("SELECT hash, json FROM component_manifests").fetchall():
                manifests += 1
                hashes = set(parse_stored(row["hash"], row["json"]).blob_hashes)
                if hashes:
                    rows[(OWNER_MANIFEST, row["hash"])] = hashes
            for (owner_type, owner_id), hashes in rows.items():
                total += len(hashes)
                cursor.executemany(
                    "INSERT INTO asset_refs (owner_type, owner_id, hash) VALUES (?, ?, ?)",
                    [(owner_type, owner_id, h) for h in sorted(hashes)],
                )
        return RebuildReport(notes=notes, revisions=revisions, manifests=manifests, refs=total)

    # -- editing drafts (plan 4.1c) ---------------------------------------------------------

    def put_draft(self, note_id: int, slot: str, native_hash: str) -> Optional[str]:
        """Replace the draft slot for one component being edited. The blob must
        already be registered (file first). Returns the hash it replaced, if any:
        that object is now unreferenced and is swept after a short grace."""
        if not slot or not isinstance(slot, str):
            raise ValueError("a draft needs a slot name")
        with self._db.transaction() as cursor:
            row = cursor.execute("SELECT state FROM assets WHERE hash = ?", (check_hash(native_hash),)).fetchone()
            if row is None or row["state"] != STATE_PRESENT:
                raise MissingBlobError(f"draft blob {native_hash} is not registered as present")
            previous = cursor.execute(
                "SELECT native_hash FROM component_drafts WHERE note_id = ? AND slot = ?", (note_id, slot)
            ).fetchone()
            cursor.execute(
                "INSERT OR REPLACE INTO component_drafts (note_id, slot, native_hash, updated_at) VALUES (?, ?, ?, ?)",
                (note_id, slot, native_hash, utc_now()),
            )
            return previous["native_hash"] if previous and previous["native_hash"] != native_hash else None

    def get_draft(self, note_id: int, slot: str) -> Optional[DraftInfo]:
        row = self._db.connection.execute(
            "SELECT * FROM component_drafts WHERE note_id = ? AND slot = ?", (note_id, slot)
        ).fetchone()
        return _row_to_draft(row) if row else None

    def list_drafts(self, note_id: Optional[int] = None) -> List[DraftInfo]:
        sql, params = "SELECT * FROM component_drafts", ()
        if note_id is not None:
            sql, params = sql + " WHERE note_id = ?", (note_id,)
        rows = self._db.connection.execute(sql + " ORDER BY updated_at, note_id, slot", params).fetchall()
        return [_row_to_draft(r) for r in rows]

    def delete_draft(self, note_id: int, slot: str) -> bool:
        """Drop the slot when the editor finishes ("Done"). True if there was one."""
        with self._db.transaction() as cursor:
            cursor.execute("DELETE FROM component_drafts WHERE note_id = ? AND slot = ?", (note_id, slot))
            return cursor.rowcount == 1
