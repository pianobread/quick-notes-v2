"""Moves pictures out of note HTML into the asset store (plan 4.8, step 3).

Before: ``<img src="data:image/png;base64,....">`` inside ``content_html``
(copied into every revision and every snapshot). After:
``<img src="asset://sha256/<hash>" ...>`` and one deduplicated file.

This is the only step that rewrites existing user data, so it is built to be
boring and checkable:

* **Resumable and idempotent.** There is no progress file: a migrated note simply
  has no ``data:`` picture left, so running again continues where it stopped.
* **File first, database second.** A picture is stored (hashed, fsynced, renamed)
  and re-read in full before the note that refers to it is touched.
* **Verified by decoding.** An injected ``validate(bytes)`` (the app passes a Qt
  decoder; this module stays Qt-free) must accept the bytes. Anything it rejects
  stays inline, untouched, and is reported in ``left_inline``.
* **One short transaction per note or revision**, with a compare-and-swap: the row
  is rewritten only if its HTML is still exactly what was read. If the user
  edited meanwhile the target is retried from a fresh read. Not a user edit:
  ``modified_at`` is unchanged and no history entry is created.
* **Only the ``src`` values change.** Everything else in the HTML is kept byte for
  byte.
* **A snapshot first.** ``take_snapshot`` (see ``snapshot_hook``) is called once
  before the first rewrite; if it fails, nothing is changed. The hook pins the
  snapshot so retention cannot remove it.
* **Threads:** ``workers > 0`` stages files on a thread pool (files only). All
  database access stays on the calling thread.
"""
from __future__ import annotations

import base64
import binascii
import dataclasses
import logging
import re
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote_to_bytes

from storage.asset_inline import sniff_image_mime
from storage.asset_store import OK, AssetError, AssetStore
from storage.catalog import OWNER_NOTE, OWNER_REVISION
from storage.notes_repository import NotesRepository
from storage.refs import asset_uri
from storage.safety import create_snapshot, list_snapshots, pin_snapshot, pinned_snapshots

logger = logging.getLogger(__name__)

SNAPSHOT_LABEL = "prepictures"
_MARKER = "data:"
_MAX_RETRIES = 3

# ``src="data:..."`` (or single-quoted). Only the value is captured for replacement.
_SRC_DATA = re.compile(r"""(\bsrc\s*=\s*)(?P<q>["'])(?P<uri>data:[^"']*)(?P=q)""", re.IGNORECASE)

Validate = Callable[[bytes], bool]


@dataclasses.dataclass(frozen=True)
class Staged:
    hash: str
    size: int
    mime: Optional[str]


@dataclasses.dataclass(frozen=True)
class Skipped:
    reason: str


@dataclasses.dataclass
class MigrationResult:
    notes_migrated: int = 0
    revisions_migrated: int = 0
    pictures_stored: int = 0       # distinct pictures now in the store
    bytes_moved: int = 0
    left_inline: List[Tuple[str, int, str]] = dataclasses.field(default_factory=list)  # (kind, id, reason)
    errors: List[str] = dataclasses.field(default_factory=list)
    #: ``(kind, id)`` of every target that failed, so a caller running in slices can skip it
    failed: List[Tuple[str, int]] = dataclasses.field(default_factory=list)
    stopped: bool = False
    snapshot: Optional[str] = None

    @property
    def complete(self) -> bool:
        """Every target was handled and nothing went wrong. Pictures that are not
        decodable stay inline on purpose and do not make the run incomplete."""
        return not self.stopped and not self.errors

    def summary(self) -> str:
        return (
            f"{self.notes_migrated} note(s), {self.revisions_migrated} revision(s), "
            f"{self.pictures_stored} picture(s) stored, {len(self.left_inline)} left inline, "
            f"{len(self.errors)} error(s){', stopped early' if self.stopped else ''}"
        )


class MigrationAborted(Exception):
    """Nothing was changed (for example the safety snapshot could not be taken)."""


def decode_data_uri(uri: str) -> Tuple[Optional[str], bytes]:
    """(declared mime or None, bytes). Raises ValueError if the payload is not valid."""
    header, sep, payload = uri.partition(",")
    if not sep:
        raise ValueError("no payload")
    declared = header[5:].split(";")[0].strip().lower() or None
    if ";base64" in header.lower():
        try:
            data = base64.b64decode("".join(payload.split()) + "=" * (-len(payload) % 4), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"bad base64: {exc}") from exc
    else:
        data = unquote_to_bytes(payload)
    return declared, data


def snapshot_hook(database, backups_dir: Path) -> Callable[[], str]:
    """A ``take_snapshot`` that reuses an already pinned ``prepictures`` snapshot
    (a resumed run must not replace the one holding the original pictures) or
    takes and pins a new one. Returns the snapshot file name."""

    def take() -> str:
        pinned = set(pinned_snapshots(backups_dir))
        for snap in list_snapshots(backups_dir):
            if snap.label == SNAPSHOT_LABEL and snap.path.name in pinned:
                return snap.path.name
        info = create_snapshot(database, backups_dir, SNAPSHOT_LABEL)
        pin_snapshot(backups_dir, info.path.name)
        return info.path.name

    return take


class PictureMigration:
    def __init__(
        self,
        repository: NotesRepository,
        store: AssetStore,
        validate: Validate,
        *,
        take_snapshot: Optional[Callable[[], str]] = None,
        include_revisions: bool = True,
        workers: int = 0,
    ):
        self._repo = repository
        self._store = store
        self._validate = validate
        self._take_snapshot = take_snapshot
        self._include_revisions = include_revisions
        self._workers = max(0, int(workers))

    # -- pure helpers ------------------------------------------------------------

    @staticmethod
    def find_pictures(html: str) -> List["re.Match[str]"]:
        return list(_SRC_DATA.finditer(html)) if _MARKER in html.lower() else []

    def pending(self) -> Dict[str, int]:
        """How many notes and revisions still hold an inline ``data:`` picture."""
        out = {}
        for kind in (OWNER_NOTE, OWNER_REVISION):
            ids = self._repo.migration_candidates(kind, _MARKER)
            out[kind] = sum(1 for i in ids if self.find_pictures(self._repo.migration_read_html(kind, i) or ""))
        return out

    # -- staging: files only, safe on a worker thread ----------------------------------

    def stage(self, uri: str):
        """Decode, validate and store one picture; returns ``Staged`` or ``Skipped``.
        Touches files only."""
        try:
            declared, data = decode_data_uri(uri)
        except ValueError as exc:
            return Skipped(str(exc))
        if not data:
            return Skipped("empty picture")
        try:
            if not self._validate(data):
                return Skipped("not a picture this build can decode")
        except Exception as exc:  # noqa: BLE001 - a decoder crash must not stop the run
            return Skipped(f"decoder failed: {exc}")
        try:
            asset_hash = self._store.put_bytes(data)
            # Read it back in full: the reference is only switched to a file proven
            # to hold exactly these bytes.
            if self._store.verify(asset_hash, expected_size=len(data), deep=True) != OK:
                return Skipped("stored copy did not verify")
        except (AssetError, OSError) as exc:
            return Skipped(f"could not store: {exc}")
        mime = declared if declared and declared.startswith("image/") else sniff_image_mime(data)
        return Staged(asset_hash, len(data), mime)

    # -- the run ---------------------------------------------------------------------------

    def run(
        self,
        *,
        should_stop: Optional[Callable[[], bool]] = None,
        progress: Optional[Callable[[int, int], None]] = None,
        exclude: Optional[Callable[[str, int], bool]] = None,
    ) -> MigrationResult:
        """Migrate every remaining target. ``exclude(kind, id)`` leaves a target alone
        this time (for example the note open in the editor, or one a previous slice
        already left inline or failed on), so a caller that runs in time slices makes
        progress instead of meeting the same targets again."""
        result = MigrationResult()
        targets: List[Tuple[str, int]] = []
        for kind in (OWNER_NOTE, OWNER_REVISION) if self._include_revisions else (OWNER_NOTE,):
            targets += [
                (kind, i) for i in self._repo.migration_candidates(kind, _MARKER)
                if exclude is None or not exclude(kind, i)
            ]
        if not targets:
            return result

        # Nothing is rewritten before a safety snapshot exists.
        if self._take_snapshot is not None and any(self._has_pictures(k, i) for k, i in targets):
            try:
                result.snapshot = self._take_snapshot()
            except Exception as exc:  # noqa: BLE001
                logger.exception("Safety snapshot before picture migration failed")
                raise MigrationAborted(f"Could not take a safety snapshot first ({exc}); nothing was changed.") from exc

        distinct: set = set()
        pool = ThreadPoolExecutor(max_workers=self._workers) if self._workers else None
        try:
            lookahead = max(1, self._workers * 2)
            queue: List[Tuple[str, int, str, list, Dict[str, Future]]] = []
            cursor = 0
            done = 0
            while cursor < len(targets) or queue:
                while cursor < len(targets) and len(queue) < (lookahead if pool else 1):
                    kind, target_id = targets[cursor]
                    cursor += 1
                    html = self._repo.migration_read_html(kind, target_id)
                    if html is None:
                        done += 1
                        continue
                    found = self.find_pictures(html)
                    futures = {}
                    if pool:
                        for uri in {m.group("uri") for m in found}:
                            futures[uri] = pool.submit(self.stage, uri)
                    queue.append((kind, target_id, html, found, futures))
                if not queue:
                    break
                if should_stop is not None and should_stop():
                    result.stopped = True
                    for _k, _i, _h, _f, futs in queue:
                        for fut in futs.values():
                            fut.cancel()
                    break
                kind, target_id, html, found, futures = queue.pop(0)
                self._handle(kind, target_id, html, found, futures, result, distinct)
                done += 1
                if progress is not None:
                    progress(done, len(targets))
        finally:
            if pool:
                pool.shutdown(wait=True)
        result.pictures_stored = len(distinct)
        return result

    def _has_pictures(self, kind: str, target_id: int) -> bool:
        return bool(self.find_pictures(self._repo.migration_read_html(kind, target_id) or ""))

    def _handle(self, kind, target_id, html, found, futures, result: MigrationResult, distinct: set) -> None:
        for attempt in range(_MAX_RETRIES):
            if not found:
                return
            staged: Dict[str, object] = {}
            for uri in {m.group("uri") for m in found}:
                if uri not in staged:
                    fut = futures.get(uri) if attempt == 0 else None
                    staged[uri] = fut.result() if fut is not None else self.stage(uri)
            new_html, assets = self._rewrite(html, found, staged)
            for uri, outcome in staged.items():
                if isinstance(outcome, Skipped):
                    entry = (kind, target_id, outcome.reason)
                    if entry not in result.left_inline:
                        result.left_inline.append(entry)
            if not assets:
                return
            try:
                outcome = self._repo.migration_rewrite(kind, target_id, html, new_html, assets)
            except Exception as exc:  # noqa: BLE001 - one failure must not stop the others
                logger.exception("Picture migration failed for %s %s", kind, target_id)
                result.errors.append(f"{kind} {target_id}: {exc}")
                result.failed.append((kind, target_id))
                return
            if outcome == "gone":
                return
            if outcome == "stale":
                html = self._repo.migration_read_html(kind, target_id)
                if html is None:
                    return
                found = self.find_pictures(html)
                continue
            # done: read it back and check what is now stored
            if self._repo.migration_read_html(kind, target_id) != new_html:
                result.errors.append(f"{kind} {target_id}: content did not read back as written")
                result.failed.append((kind, target_id))
                return
            for asset_hash, size, _mime in assets:
                if self._store.verify(asset_hash, expected_size=size) != OK:
                    result.errors.append(f"{kind} {target_id}: asset {asset_hash} failed its after-check")
                    result.failed.append((kind, target_id))
                distinct.add(asset_hash)
                result.bytes_moved += size
            if kind == OWNER_NOTE:
                result.notes_migrated += 1
            else:
                result.revisions_migrated += 1
            return
        result.errors.append(f"{kind} {target_id}: kept changing during migration; will be retried next run")
        result.failed.append((kind, target_id))

    @staticmethod
    def _rewrite(html: str, found, staged) -> Tuple[str, List[Tuple[str, int, Optional[str]]]]:
        out: List[str] = []
        last = 0
        assets: Dict[str, Tuple[str, int, Optional[str]]] = {}
        for match in found:
            outcome = staged[match.group("uri")]
            if not isinstance(outcome, Staged):
                continue
            start, end = match.span("uri")
            out.append(html[last:start])
            out.append(asset_uri(outcome.hash))
            last = end
            assets[outcome.hash] = (outcome.hash, outcome.size, outcome.mime)
        out.append(html[last:])
        return "".join(out), list(assets.values())
