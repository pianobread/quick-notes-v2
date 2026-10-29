"""Cleaning up asset copies at an off-site destination (storage plan 4.5, "remote
retention by the same union rule"). **Files only**: safe on a worker thread; it uses
no database. The caller passes ``keep_local``, the hashes the live data and the
local backups need, computed on the main thread.

An off-site asset is **kept** if any of these needs it:

* any asset list of any backup that is still off-site (each list is checked against
  the checksum and count recorded in that backup's manifest; a backup whose list is
  missing or damaged **refuses the whole run**, because not knowing is not
  permission);
* anything in ``keep_local``.

Everything else older than the grace period (default 14 days, by the remote file's
modified time) is **moved** to ``assets-hold/<yyyymmdd>/`` at the destination, never
deleted. A held copy that is needed again is put back. Holds older than 30 days are
erased, after one more check that nothing needs them.

Circuit breakers (run refused, nothing touched): a destination that cannot be listed,
an unreadable backup list, no backups at all while the destination holds more than
``min_allowed`` assets, or more than ``max_fraction`` of the assets (and more than
``min_allowed``) would be held at once. ``dry_run`` (the default) only reports.
"""
from __future__ import annotations

import dataclasses
import logging
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Set

from storage.asset_backup import AssetListError, parse_asset_list
from storage.offsite import OffsiteError, Provider

logger = logging.getLogger(__name__)

_DAY = "%Y%m%d"


@dataclasses.dataclass
class RemoteGcOptions:
    dry_run: bool = True
    grace: timedelta = timedelta(days=14)
    hold_keep: timedelta = timedelta(days=30)
    max_fraction: float = 0.25
    min_allowed: int = 10
    now: Optional[datetime] = None


@dataclasses.dataclass
class RemoteGcReport:
    dry_run: bool
    refused: Optional[str] = None
    objects: int = 0
    kept: int = 0
    held: List[str] = dataclasses.field(default_factory=list)
    rescued: List[str] = dataclasses.field(default_factory=list)
    holds_erased: List[str] = dataclasses.field(default_factory=list)
    errors: List[str] = dataclasses.field(default_factory=list)

    def summary(self) -> str:
        mode = "dry run" if self.dry_run else "run"
        if self.refused:
            return f"Off-site asset cleanup {mode} refused: {self.refused}"
        return (
            f"Off-site asset cleanup {mode}: {self.objects} files, {self.kept} needed; "
            f"{len(self.held)} to hold, {len(self.rescued)} rescued, {len(self.holds_erased)} holds erased"
        )


def _remote_needs(provider: Provider) -> Set[str]:
    """Union of the asset lists of every backup still at the destination. Raises
    ``AssetListError`` / ``OffsiteError`` when that cannot be known."""
    needed: Set[str] = set()
    backups = provider.list_backups()
    with tempfile.TemporaryDirectory(prefix="qn-remote-lists-") as scratch:
        for backup in backups:
            if not backup.assets:
                continue                      # an old backup: holds its pictures inline
            dest = Path(scratch) / f"{backup.name}.assets"
            provider.download_asset_list(backup, dest)
            try:
                raw = dest.read_bytes()
            except OSError as exc:
                raise AssetListError(f"asset list of {backup.name} cannot be read: {exc}") from exc
            items = parse_asset_list(raw, backup.name, backup.assets.get("sha256"), backup.assets.get("count"))
            needed |= {item.hash for item in items}
    return needed


def sweep_remote_assets(provider: Provider, keep_local: Set[str], options: Optional[RemoteGcOptions] = None) -> RemoteGcReport:
    options = options or RemoteGcOptions()
    report = RemoteGcReport(dry_run=options.dry_run)
    now = options.now or datetime.now(timezone.utc)
    if not provider.supports_assets or not provider.supports_asset_cleanup:
        report.refused = "this destination cannot hold or clean up assets"
        return report
    try:
        needed = _remote_needs(provider)
        has_backups = bool(provider.list_backups())
        objects = provider.list_remote_assets()
        held = provider.list_held()
    except (AssetListError, OffsiteError, OSError) as exc:
        report.refused = str(exc)
        return report
    keep = set(needed) | set(keep_local)
    report.objects = len(objects)
    report.kept = sum(1 for h, _m, _s in objects if h in keep)
    if not has_backups and len(objects) > options.min_allowed:
        report.refused = f"no backups at the destination but {len(objects)} asset files: it looks wrong, so nothing was touched"
        return report

    candidates = []
    for asset_hash, mtime, _size in objects:
        if asset_hash in keep:
            continue
        modified = datetime.fromtimestamp(mtime, timezone.utc)
        if now - modified >= options.grace:
            candidates.append(asset_hash)
    limit = max(options.min_allowed, int(options.max_fraction * len(objects)))
    if len(candidates) > limit:
        report.refused = (
            f"{len(candidates)} of {len(objects)} off-site files would be held at once (limit {limit}); "
            "something looks wrong, so nothing was touched"
        )
        return report

    rescue = [(day, h) for day, h in held if h in keep]
    expired = []
    for day, h in held:
        if h in keep:
            continue
        try:
            when = datetime.strptime(day, _DAY).replace(tzinfo=timezone.utc)
        except ValueError:
            continue                          # not ours: never touched
        if now - when >= options.hold_keep:
            expired.append((day, h))

    report.held = candidates
    report.rescued = [h for _d, h in rescue]
    report.holds_erased = [h for _d, h in expired]
    if options.dry_run:
        return report

    today = now.strftime(_DAY)
    report.held, report.rescued, report.holds_erased = [], [], []
    for day, h in rescue:
        try:
            if provider.restore_held(day, h):
                report.rescued.append(h)
        except OffsiteError as exc:
            report.errors.append(str(exc))
    for h in candidates:
        try:
            provider.hold_asset(h, today)
            report.held.append(h)
        except OffsiteError as exc:
            report.errors.append(str(exc))
    for day, h in expired:
        try:
            provider.erase_held(day, h)
            report.holds_erased.append(h)
        except OffsiteError as exc:
            report.errors.append(str(exc))
    if report.held or report.rescued or report.holds_erased:
        logger.info(report.summary())
    return report
