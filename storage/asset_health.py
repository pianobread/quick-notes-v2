"""Start-up checks of the asset store against the catalog (plan 4.7). No SQL.

Fast verification only: existence and size. A bad or missing object is
**marked, and a damaged file is moved to quarantine; nothing is deleted and no
note is edited.** The note keeps its reference and shows a placeholder; the
state in the catalog is how the UI and a later off-site fetch learn about it.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Iterable, List, Optional

from storage.asset_store import CORRUPT, MISSING, OK, WRONG_SIZE, AssetError, AssetStore
from storage.catalog import (
    STATE_MISSING,
    STATE_PRESENT,
    STATE_QUARANTINED,
    AssetCatalog,
    AssetRow,
    DraftInfo,
)

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class VerifyReport:
    checked: int = 0
    ok: int = 0
    missing: List[str] = dataclasses.field(default_factory=list)
    quarantined: List[str] = dataclasses.field(default_factory=list)
    #: Objects that could not be read for a reason other than "no such file".
    errors: List[str] = dataclasses.field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not (self.missing or self.quarantined or self.errors)

    def summary(self) -> str:
        return (
            f"checked {self.checked}: {self.ok} ok, {len(self.missing)} missing, "
            f"{len(self.quarantined)} quarantined, {len(self.errors)} unreadable"
        )


def verify_assets(catalog: AssetCatalog, store: AssetStore, rows: Iterable[AssetRow]) -> VerifyReport:
    """Fast-check ``rows`` and record what is found. Never raises for a single
    bad object; an unreadable one is reported and left as it is."""
    report = VerifyReport()
    for row in rows:
        report.checked += 1
        try:
            status = store.verify(row.hash, expected_size=row.size)
            if status in (WRONG_SIZE, CORRUPT):
                # quarantine() re-verifies the moved file and puts a valid one back.
                moved = store.quarantine(row.hash)
                if moved is not None:
                    status = "quarantined"
                else:
                    status = store.verify(row.hash, expected_size=row.size)
        except AssetError as exc:
            logger.error("Cannot check asset %s: %s", row.hash, exc)
            report.errors.append(row.hash)
            continue
        if status == OK:
            report.ok += 1
            if row.state != STATE_PRESENT:
                catalog.set_asset_state(row.hash, STATE_PRESENT)  # it is back
        elif status == "quarantined":
            report.quarantined.append(row.hash)
            if row.state != STATE_QUARANTINED:
                catalog.set_asset_state(row.hash, STATE_QUARANTINED)
        else:
            report.missing.append(row.hash)
            if row.state != STATE_MISSING:
                catalog.set_asset_state(row.hash, STATE_MISSING)
            logger.error("Asset %s is missing from the store; notes keep their reference", row.hash)
    return report


def verify_hashes(catalog: AssetCatalog, store: AssetStore, hashes: Iterable[str]) -> VerifyReport:
    """Fast-check specific hashes (for example the references of the note being
    opened). Hashes the catalog does not know are skipped: they may be
    manifest hashes, or assets this device never had."""
    rows: List[AssetRow] = []
    for asset_hash in sorted(set(hashes)):
        row = catalog.get_asset(asset_hash)
        if row is not None:
            rows.append(row)
    return verify_assets(catalog, store, rows)


def verify_note_references(catalog: AssetCatalog, store: AssetStore, note_id: int) -> VerifyReport:
    """Fast-check every blob and asset that note ``note_id`` shows, following its
    manifests one level. Used when a note is opened."""
    direct = catalog.refs_of("note", note_id)
    wanted = set(direct)
    for ref in direct:
        wanted |= catalog.refs_of("manifest", ref)
    return verify_hashes(catalog, store, wanted)


def check_drafts(catalog: AssetCatalog, store: AssetStore) -> List["PendingDraft"]:
    """Drafts left in the database: each means an editor closed abnormally
    (a normal finish deletes the row). ``available`` says whether the
    checkpoint file can still be read, so the app can offer
    "Recover unsaved diagram"."""
    pending = []
    for draft in catalog.list_drafts():
        try:
            available = store.verify(draft.native_hash) == OK
        except AssetError:
            available = False
        pending.append(PendingDraft(draft, available))
    return pending


@dataclasses.dataclass(frozen=True)
class PendingDraft:
    draft: DraftInfo
    available: bool
