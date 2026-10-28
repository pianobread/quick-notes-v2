"""Immutable, content-addressed file store for note assets.

An asset is a file named by the SHA-256 of its bytes, written once and never
modified::

    <root>/objects/ab/<64 hex>     the objects (read-only attribute set)
    <root>/tmp/                    in-flight writes, swept at start
    <root>/cache/                  regenerable previews (not managed here yet)
    <root>/hold/                   GC'd but not yet erased (not managed here yet)
    <root>/quarantine/             bad files moved aside, never deleted

This module touches **files only**. It never opens the notes database, so it
is safe to call from a background thread; the one-writer rule for the database
(storage plan, section 4.4) stays intact. Registering an asset in the catalog
and referencing it from a note is the caller's step 5, done on the main thread
*after* ``put_*`` has returned: file first, database second.

Write protocol (plan 4.4), each numbered step is a fault-injection point:

    hashed        bytes hashed (in memory, or while streaming to tmp)
    exists_check  already present AND rehashes to its name: done, nothing written
    tmp_written   written to tmp/<random>.part, flushed, fsynced, closed
    renamed       atomically link tmp into objects/ab/<hash> (retried on PermissionError)

A crash at any point leaves at worst a stray tmp file; the object either does
not exist or is complete, because its data was flushed *before* the rename.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import BinaryIO, Callable, Iterator, Optional

from storage.safety import _fsync_dir

logger = logging.getLogger(__name__)

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_CHUNK = 1024 * 1024

# Verification results
OK = "ok"
MISSING = "missing"
WRONG_SIZE = "wrong_size"
CORRUPT = "corrupt"


class AssetError(Exception):
    """Base class for asset store problems."""


class InvalidAssetHash(AssetError, ValueError):
    """The string is not a lower-case 64-hex SHA-256."""


class AssetMissing(AssetError):
    def __init__(self, asset_hash: str):
        super().__init__(f"asset {asset_hash} is not in the store")
        self.asset_hash = asset_hash


class AssetCorrupt(AssetError):
    def __init__(self, asset_hash: str, reason: str):
        super().__init__(f"asset {asset_hash} is damaged: {reason}")
        self.asset_hash = asset_hash
        self.reason = reason


def check_hash(value: str) -> str:
    """Return ``value`` if it is a well-formed asset hash, else raise.

    Hashes become file names, so this is also the guard against path tricks.
    """
    if not isinstance(value, str) or not _HASH_RE.match(value):
        raise InvalidAssetHash(f"not a SHA-256 hex digest: {value!r}")
    return value


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class AssetStore:
    """Files-only asset store. See the module docstring for the protocol."""

    def __init__(
        self,
        root: Path,
        *,
        on_step: Optional[Callable[[str], None]] = None,
        rename_retries: int = 6,
        rename_backoff: float = 0.05,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.root = Path(root)
        self.objects_dir = self.root / "objects"
        self.tmp_dir = self.root / "tmp"
        self.cache_dir = self.root / "cache"
        self.hold_dir = self.root / "hold"
        self.quarantine_dir = self.root / "quarantine"
        #: Called with the step name at each protocol step. Tests raise from
        #: it to simulate a crash at exactly that point.
        self._on_step = on_step
        self._rename_retries = rename_retries
        self._rename_backoff = rename_backoff
        self._sleep = sleep

    # -- layout ---------------------------------------------------------------

    def ensure_layout(self) -> None:
        for folder in (self.objects_dir, self.tmp_dir, self.cache_dir, self.hold_dir, self.quarantine_dir):
            self._mkdirs_durable(folder)

    @staticmethod
    def _mkdirs_durable(path: Path) -> None:
        """``mkdir -p`` that also fsyncs the parent of every directory it had to
        create, so the new directory entries themselves survive power loss
        (fsyncing only the new directory would not persist its own name)."""
        missing = []
        probe = Path(path)
        while not probe.exists() and probe != probe.parent:
            missing.append(probe)
            probe = probe.parent
        for folder in reversed(missing):
            folder.mkdir(exist_ok=True)
            _fsync_dir(folder.parent)

    def path_for(self, asset_hash: str) -> Path:
        check_hash(asset_hash)
        return self.objects_dir / asset_hash[:2] / asset_hash

    def _step(self, name: str) -> None:
        if self._on_step is not None:
            self._on_step(name)

    # -- writing --------------------------------------------------------------

    def put_bytes(self, data: bytes) -> str:
        """Store ``data``; return its hash. Idempotent (dedupe)."""
        asset_hash = hash_bytes(data)
        self._step("hashed")
        if self._already_stored(asset_hash, len(data)):
            self._touch(asset_hash)
            return asset_hash
        tmp = self._new_tmp()
        with open(tmp, "wb") as handle:
            handle.write(data)
            self._flush_and_sync(handle)
        self._step("tmp_written")
        self._publish(tmp, asset_hash)
        return asset_hash

    def put_file(self, source: Path) -> str:
        """Store the contents of ``source``, streaming (the file is never held
        in memory). Hashes while copying to tmp. Returns the hash."""
        digest = hashlib.sha256()
        size = 0
        tmp = self._new_tmp()
        try:
            with open(source, "rb") as reader, open(tmp, "wb") as writer:
                for chunk in iter(lambda: reader.read(_CHUNK), b""):
                    digest.update(chunk)
                    size += len(chunk)
                    writer.write(chunk)
                self._flush_and_sync(writer)
        except BaseException:
            self._discard(tmp)
            raise
        asset_hash = digest.hexdigest()
        self._step("hashed")
        if self._already_stored(asset_hash, size):
            self._discard(tmp)
            self._touch(asset_hash)
            return asset_hash
        self._step("tmp_written")
        self._publish(tmp, asset_hash)
        return asset_hash

    def _touch(self, asset_hash: str) -> None:
        """Refresh the modified time of an object that was just asked for again, so
        garbage collection's grace period counts from now (best effort: a failure
        only means the object may look older than it is)."""
        try:
            os.utime(self.path_for(asset_hash))
        except OSError:
            pass

    def _already_stored(self, asset_hash: str, size: int) -> bool:
        """True only if a *valid* object is already there: right size and its
        contents rehash to its own name. Name plus size is not proof, because
        corruption can keep the length. Only "no such file" means "not stored";
        any other I/O error is raised rather than guessed at, so an unreadable
        object is never overwritten on a hunch."""
        self._step("exists_check")
        return self._check(self.path_for(asset_hash), asset_hash, expected_size=size, deep=True) == OK

    def _new_tmp(self) -> Path:
        self._mkdirs_durable(self.tmp_dir)
        return self.tmp_dir / f"{uuid.uuid4().hex}.part"

    @staticmethod
    def _flush_and_sync(handle: BinaryIO) -> None:
        handle.flush()
        os.fsync(handle.fileno())

    @staticmethod
    def _discard(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    def _publish(self, tmp: Path, asset_hash: str) -> None:
        """Publish a finished tmp file, retrying while another program
        (antivirus, indexer) briefly holds it. Never leaves a half object.

        An object already at the target is trusted only if it rehashes to its
        name (another writer may have won the race). Anything else there, a torn
        or same-size-but-corrupt file, is moved to quarantine, not overwritten,
        so the evidence survives, and then replaced by the verified tmp file.
        """
        target = self.path_for(asset_hash)
        self._mkdirs_durable(target.parent)
        if self._settle_existing(target, asset_hash):
            self._discard(tmp)
            return
        # ``replace`` is atomic, but it is not a no-clobber operation: two
        # writers which both saw a missing target can overwrite one another.
        # Linking the finished staging file is atomic *and* fails if another
        # writer got there first.  tmp and objects live under the same store
        # root, hence on the same filesystem.
        last: Optional[OSError] = None
        for attempt in range(self._rename_retries):
            try:
                os.link(tmp, target)
                break
            except FileExistsError:
                # The winner may have appeared after _settle_existing().  Do
                # not disturb it; accept it only after checking its contents.
                if self._check(target, asset_hash, deep=True) == OK:
                    self._discard(tmp)
                    return
                # A corrupt winner is preserved as evidence before trying to
                # publish our already-fsynced copy again.
                self.quarantine(asset_hash)
            except PermissionError as exc:
                last = exc
                self._sleep(self._rename_backoff * (2 ** attempt))
        else:
            if self._check(target, asset_hash, deep=True) == OK:
                self._discard(tmp)  # a concurrent writer won the race; same bytes
                return
            self._discard(tmp)
            raise AssetError(f"could not place asset {asset_hash} (file in use?): {last}") from last
        self._discard(tmp)
        self._step("renamed")
        _fsync_dir(target.parent)
        try:
            os.chmod(target, 0o444)
        except OSError:
            pass

    def _settle_existing(self, target: Path, asset_hash: str) -> bool:
        """Deal with whatever is already at ``target``. Returns True if a valid
        object is there (nothing left to write). Otherwise leaves the target
        free, after quarantining a bad object."""
        status = self._check(target, asset_hash, deep=True)
        if status == OK:
            return True
        if status != MISSING:
            self.quarantine(asset_hash)  # re-verifies; restores it if it has become valid
            return self._check(target, asset_hash, deep=True) == OK
        return False

    # -- reading and checking ----------------------------------------------------

    def exists(self, asset_hash: str) -> bool:
        return self.path_for(asset_hash).is_file()

    def size_of(self, asset_hash: str) -> Optional[int]:
        try:
            return self.path_for(asset_hash).stat().st_size
        except OSError:
            return None

    def read(self, asset_hash: str, *, verify: bool = True) -> bytes:
        """Return the bytes. With ``verify`` (default) they are checked against
        their own name, so damaged data is never handed to a caller."""
        path = self.path_for(asset_hash)
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise AssetMissing(asset_hash) from None
        if verify and hash_bytes(data) != asset_hash:
            raise AssetCorrupt(asset_hash, "contents do not match the hash in its name")
        return data

    def verify(self, asset_hash: str, *, expected_size: Optional[int] = None, deep: bool = False) -> str:
        """Check one asset. Fast mode compares existence and size; ``deep``
        rehashes the contents. Returns OK, MISSING, WRONG_SIZE or CORRUPT.
        Never changes or deletes anything. An I/O error other than "no such
        file" raises AssetError instead of being reported as MISSING."""
        return self._check(self.path_for(asset_hash), asset_hash, expected_size=expected_size, deep=deep)

    @staticmethod
    def _check(path: Path, asset_hash: str, *, expected_size: Optional[int] = None, deep: bool = False) -> str:
        try:
            size = path.stat().st_size
            if expected_size is not None and size != expected_size:
                return WRONG_SIZE
            if not deep:
                return OK
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(_CHUNK), b""):
                    digest.update(chunk)
        except FileNotFoundError:
            return MISSING
        except OSError as exc:
            raise AssetError(f"cannot read asset {asset_hash} ({path}): {exc}") from exc
        return OK if digest.hexdigest() == asset_hash else CORRUPT

    def iter_hashes(self) -> Iterator[str]:
        """Every well-formed object name in the store (no ordering promised)."""
        if not self.objects_dir.exists():
            return
        for shard in self.objects_dir.iterdir():
            if not shard.is_dir() or len(shard.name) != 2:
                continue
            for entry in shard.iterdir():
                if entry.is_file() and _HASH_RE.match(entry.name) and entry.name.startswith(shard.name):
                    yield entry.name

    # -- housekeeping ---------------------------------------------------------------

    def sweep_tmp(self, older_than: Optional[float] = None) -> int:
        """Delete leftover in-flight files. ``older_than`` is an mtime cutoff
        (seconds since the epoch); by default everything goes, which is right
        at start-up when no write can be in flight. Returns how many."""
        if not self.tmp_dir.exists():
            return 0
        removed = 0
        for leftover in self.tmp_dir.iterdir():
            # Only our own staging files; never anything else someone put here.
            if leftover.suffix != ".part" or not leftover.is_file():
                continue
            try:
                if older_than is not None and leftover.stat().st_mtime >= older_than:
                    continue
                leftover.unlink()
                removed += 1
            except OSError:
                logger.exception("Could not remove stale asset temp file %s", leftover)
        if removed:
            logger.info("Removed %d stale asset temp file(s) from %s", removed, self.tmp_dir)
        return removed

    def quarantine(self, asset_hash: str, *, force: bool = False) -> Optional[Path]:
        """Move a bad object aside (never delete it). Returns where it went, or
        None if nothing was moved. The note that references it is not touched:
        the caller shows a placeholder.

        Race safety: the file is first renamed away (atomic), and only then
        verified. If it turns out to be valid, because a concurrent writer
        replaced the bad object a moment ago, it is put back without clobbering
        anything and None is returned. ``force=True`` skips that check.
        """
        path = self.path_for(asset_hash)
        self._mkdirs_durable(self.quarantine_dir)
        moved = self.quarantine_dir / f"{asset_hash}.{uuid.uuid4().hex[:8]}"
        try:
            os.replace(path, moved)
        except FileNotFoundError:
            return None
        if not force and self._check(moved, asset_hash, deep=True) == OK:
            self._put_back(moved, path)
            return None
        logger.warning("Asset %s moved to quarantine: %s", asset_hash, moved)
        return moved

    @staticmethod
    def _put_back(moved: Path, path: Path) -> None:
        """Return a verified-good file to its place unless someone has already
        stored the object there (``os.link`` fails rather than overwrite)."""
        linked = False
        try:
            os.link(moved, path)
            linked = True
        except FileExistsError:
            pass  # a writer already restored it; our copy is a redundant duplicate
        except OSError:
            if path.exists():
                pass
            else:
                try:
                    os.replace(moved, path)
                    return
                except OSError:
                    logger.exception("Could not put %s back; left in quarantine", moved)
                    return
        try:
            moved.unlink()  # a verified-valid duplicate, safe to drop
        except PermissionError:
            # Published objects are deliberately read-only.  On Windows that
            # attribute follows the rename to quarantine and prevents unlink.
            # A successful link shares the attribute with ``path``, so restore
            # it after removing the old directory entry.
            try:
                os.chmod(moved, 0o644)
                moved.unlink()
                if linked:
                    os.chmod(path, 0o444)
            except OSError:
                logger.exception("Could not remove verified duplicate %s", moved)
        except OSError:
            logger.exception("Could not remove verified duplicate %s", moved)
