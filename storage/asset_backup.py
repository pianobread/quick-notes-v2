"""Asset side of backups (storage plan 4.6). No SQL, no Qt.

A backup is a **pair**: a verified database snapshot plus the set of asset files
it needs. The set is written next to the snapshot (``notes-<label>-<stamp>.assets``,
JSON ``{"format": 1, "assets": [{"hash", "size"}]}``) and vouched for by the
manifest (count and SHA-256). A snapshot made before asset lists existed has no
such file and no ``assets`` key in its manifest: it holds its pictures inline
and needs no asset files.

Nothing here changes or deletes data. It answers two questions: *what does this
snapshot need*, and *does this machine (or the off-site copy) have it*.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from pathlib import Path
from typing import Callable, Dict, List, Optional

from storage.asset_store import CORRUPT, MISSING, OK, WRONG_SIZE, AssetError, AssetStore, check_hash
from storage.safety import SnapshotInfo

logger = logging.getLogger(__name__)


def list_checksum_ok(raw: bytes, expected: Optional[str]) -> bool:
    """Does ``raw`` match the checksum its manifest recorded?

    Accepts the exact bytes, and also the same text with Windows line endings:
    the first build wrote asset lists through text mode, so on Windows the file
    holds ``\r\n`` while the manifest hashed ``\n``. Line endings cannot change
    what a JSON list says (its entries and count are still checked), so such
    snapshots stay usable instead of looking damaged forever."""
    if not expected:
        return True
    if hashlib.sha256(raw).hexdigest() == expected:
        return True
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == expected


class AssetListError(Exception):
    """The asset list of a snapshot is missing, damaged or does not match its manifest."""


@dataclasses.dataclass(frozen=True)
class NeededAsset:
    hash: str
    size: Optional[int]


def parse_asset_list(raw: bytes, name: str, expected_sha256: Optional[str], expected_count: Optional[int]) -> List[NeededAsset]:
    """Parse the bytes of an asset list, checking them against the checksum and entry
    count their manifest recorded. Raises ``AssetListError``; a damaged list must never
    read as "needs nothing"."""
    if not list_checksum_ok(raw, expected_sha256):
        raise AssetListError(f"asset list of {name} does not match its manifest")
    try:
        data = json.loads(raw.decode("utf-8"))
        items = [
            NeededAsset(check_hash(entry["hash"]), None if entry.get("size") is None else int(entry["size"]))
            for entry in data["assets"]
        ]
    except (ValueError, KeyError, TypeError) as exc:
        raise AssetListError(f"asset list of {name} is malformed: {exc}") from exc
    if expected_count is not None and len(items) != expected_count:
        raise AssetListError(f"asset list of {name} has {len(items)} entries, manifest says {expected_count}")
    return items


def read_asset_list(snapshot: SnapshotInfo) -> Optional[List[NeededAsset]]:
    """The assets ``snapshot`` needs, or None for a snapshot that predates asset
    lists (nothing needed). Raises ``AssetListError`` if the list should exist but
    is missing, unreadable or does not match the manifest's checksum: a damaged
    list must never read as "needs nothing"."""
    if snapshot.assets_path is None:
        return None
    try:
        raw = snapshot.assets_path.read_bytes()
    except OSError as exc:
        raise AssetListError(f"asset list of {snapshot.path.name} cannot be read: {exc}") from exc
    return parse_asset_list(raw, snapshot.path.name, snapshot.assets_sha256, snapshot.asset_count)


@dataclasses.dataclass
class AssetCoverage:
    """How well a store covers one snapshot's needs."""

    needed: int = 0
    ok: int = 0
    missing: List[str] = dataclasses.field(default_factory=list)
    damaged: List[str] = dataclasses.field(default_factory=list)   # wrong size, or (deep) wrong content
    unreadable: List[str] = dataclasses.field(default_factory=list)
    list_problem: Optional[str] = None

    @property
    def complete(self) -> bool:
        return not (self.missing or self.damaged or self.unreadable or self.list_problem)

    @property
    def problems(self) -> List[str]:
        return self.missing + self.damaged + self.unreadable

    def summary(self) -> str:
        if self.list_problem:
            return f"asset list problem: {self.list_problem}"
        if self.complete:
            return f"all {self.needed} asset(s) present"
        return (
            f"{len(self.missing)} missing, {len(self.damaged)} damaged, "
            f"{len(self.unreadable)} unreadable of {self.needed} needed"
        )


def snapshot_coverage(snapshot: SnapshotInfo, store: AssetStore, *, deep: bool = False) -> AssetCoverage:
    """Does ``store`` hold every asset ``snapshot`` needs? Fast mode checks
    existence and size; ``deep`` rehashes. Never changes anything. An
    incomplete snapshot is reported, never silently treated as good."""
    cov = AssetCoverage()
    try:
        needed = read_asset_list(snapshot)
    except AssetListError as exc:
        cov.list_problem = str(exc)
        return cov
    for item in needed or []:
        cov.needed += 1
        try:
            status = store.verify(item.hash, expected_size=item.size, deep=deep)
        except AssetError:
            cov.unreadable.append(item.hash)
            continue
        if status == OK:
            cov.ok += 1
        elif status == MISSING:
            cov.missing.append(item.hash)
        else:  # WRONG_SIZE / CORRUPT
            cov.damaged.append(item.hash)
    return cov


def recover_assets(
    store: AssetStore,
    hashes: List[str],
    fetch: Callable[[str, Path], None],
    *,
    sizes: Optional[Dict[str, Optional[int]]] = None,
) -> "RecoveryReport":
    """Fetch missing or damaged assets from another copy. **Files only** (safe on a
    worker thread): the caller re-verifies and updates the catalog on the main thread.

    ``fetch(hash, dest)`` writes the remote object to ``dest`` or raises. Each
    download goes through ``AssetStore.put_file``, which hashes what it received:
    a remote object whose content does not match its name can never enter the
    store under that name. A damaged local object is quarantined first (moved,
    never deleted).
    """
    report = RecoveryReport()
    tmp_root = store.tmp_dir
    store.ensure_layout()
    for asset_hash in hashes:
        scratch = tmp_root / f"fetch-{asset_hash[:16]}.part"
        try:
            try:
                status = store.verify(asset_hash, expected_size=(sizes or {}).get(asset_hash), deep=True)
            except AssetError:
                status = CORRUPT
            if status == OK:
                report.already_ok.append(asset_hash)
                continue
            fetch(asset_hash, scratch)
            if status in (WRONG_SIZE, CORRUPT):
                store.quarantine(asset_hash, force=True)
            stored = store.put_file(scratch)
            if stored != asset_hash:
                # The remote object is not what its name says. put_file filed it under
                # its real hash; the requested one stays missing.
                report.failed[asset_hash] = "remote copy does not match its name"
                continue
            report.recovered.append(asset_hash)
        except Exception as exc:  # noqa: BLE001 - one object must not stop the rest
            logger.warning("Could not recover asset %s: %s", asset_hash, exc)
            report.failed[asset_hash] = str(exc)
        finally:
            try:
                scratch.unlink()
            except OSError:
                pass
    return report


@dataclasses.dataclass
class RecoveryReport:
    recovered: List[str] = dataclasses.field(default_factory=list)
    already_ok: List[str] = dataclasses.field(default_factory=list)
    failed: Dict[str, str] = dataclasses.field(default_factory=dict)

    def summary(self) -> str:
        return f"{len(self.recovered)} recovered, {len(self.already_ok)} already fine, {len(self.failed)} not available"
