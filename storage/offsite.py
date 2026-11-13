"""Off-site copies of verified snapshots.

A local backup protects against a bad write. It does not protect against a
lost disk, a reinstall, or a deleted profile folder. This module copies the
already-verified local snapshots somewhere else:

* ``FolderProvider``: any folder. Point it at the Google Drive for desktop
  folder, OneDrive, Dropbox or a USB drive and that service syncs it.
* ``GoogleDriveProvider`` (storage/gdrive.py): talks to Google Drive directly.

Rules, all deliberate:

* Only snapshots that already passed verification are uploaded, and every
  upload is verified again (SHA-256 for folders, MD5 reported by Drive).
* An off-site failure never affects notes or the running app. It is recorded
  and shown, and retried on the next run.
* Uploads are copy-only. Old remote copies are removed only by the retention
  rule, and only files this app created.
* Snapshots with no notes are never uploaded, so an empty store can never
  push real backups out of the retention window.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from storage.asset_backup import AssetListError, RecoveryReport, list_checksum_ok, read_asset_list, recover_assets
from storage.asset_store import OK as ASSET_OK, AssetError, AssetStore, check_hash
from storage import snapshot_files
from storage.safety import SnapshotInfo, _sha256, list_snapshots

logger = logging.getLogger(__name__)

CONFIG_NAME = "offsite.json"
STATE_NAME = "offsite-state.json"
DEFAULT_KEEP = 30


class OffsiteError(Exception):
    """An off-site operation failed (will be retried later)."""


class OffsiteAuthError(OffsiteError):
    """The account must be connected again (token revoked or expired)."""


@dataclasses.dataclass
class RemoteBackup:
    id: str
    name: str
    size: int
    sha256: str
    note_count: int
    label: str
    created_utc: str
    #: ``{"count", "sha256"}`` of the asset list stored beside it (None: no list,
    #: either an old snapshot or a destination that cannot hold assets).
    assets: Optional[Dict[str, Any]] = None
    #: How many needed assets could not be uploaded with it (0 = complete).
    assets_missing: int = 0
    #: ``"xz"`` if the stored file is compressed; ``sha256`` / ``size`` then describe the
    #: stored file and ``raw_sha256`` / ``raw_size`` the database inside it.
    compression: Optional[str] = None
    raw_sha256: Optional[str] = None
    raw_size: Optional[int] = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json_atomic(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _compression_field(value: Any) -> Optional[str]:
    """The ``compression`` value of a manifest, or None for a plain backup. A method this
    build does not know (a newer build wrote it) is refused rather than guessed at."""
    if not value:
        return None
    if value not in snapshot_files.SUPPORTED:
        raise OffsiteError(f"This backup uses a compression method ({value}) this version does not understand.")
    return str(value)


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def snapshot_meta(snapshot: SnapshotInfo) -> Dict[str, Any]:
    meta: Dict[str, Any] = {
        "label": snapshot.label,
        "created_utc": snapshot.created_utc,
        "note_count": snapshot.note_count,
        "sha256": snapshot.sha256,
        "size": snapshot.size,
    }
    if snapshot.assets_path is not None:
        meta["assets"] = {"count": snapshot.asset_count, "sha256": snapshot.assets_sha256}
    if snapshot.compression:
        meta.update(
            {"compression": snapshot.compression, "raw_sha256": snapshot.raw_sha256, "raw_size": snapshot.raw_size}
        )
    return meta


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

class Provider:
    """Interface every destination implements."""

    kind = "base"
    #: True if this destination can also hold asset files (pictures, component data).
    supports_assets = False

    # -- assets (only when ``supports_assets``) ---------------------------------

    def has_asset(self, asset_hash: str, size: Optional[int]) -> bool:
        raise NotImplementedError

    def upload_asset(self, local: Path, asset_hash: str) -> None:
        """Copy and verify one asset. Raises OffsiteError on any mismatch."""
        raise NotImplementedError

    def download_asset(self, asset_hash: str, dest: Path) -> None:
        """Write the remote object to ``dest``; raises if absent or damaged."""
        raise NotImplementedError

    def download_asset_list(self, backup: "RemoteBackup", dest: Path) -> None:
        raise NotImplementedError

    #: True if the destination can also clean up asset files nothing needs any more
    #: (``list_remote_assets`` and the hold methods below).
    supports_asset_cleanup = False

    def list_remote_assets(self) -> List[tuple]:
        """``(hash, modified time as epoch seconds, size)`` of every stored asset."""
        raise NotImplementedError

    def hold_asset(self, asset_hash: str, day: str) -> None:
        """Move an asset aside into the hold area for ``day`` (``YYYYMMDD``); never deletes."""
        raise NotImplementedError

    def list_held(self) -> List[tuple]:
        """``(day, hash)`` of every held asset."""
        raise NotImplementedError

    def restore_held(self, day: str, asset_hash: str) -> bool:
        raise NotImplementedError

    def erase_held(self, day: str, asset_hash: str) -> None:
        raise NotImplementedError

    def describe(self) -> str:  # shown in the UI
        raise NotImplementedError

    def check(self) -> None:
        """Raise OffsiteError if the destination cannot be used right now."""
        raise NotImplementedError

    def upload(self, local: Path, name: str, meta: Dict[str, Any]) -> RemoteBackup:
        raise NotImplementedError

    def list_backups(self) -> List[RemoteBackup]:
        raise NotImplementedError

    def download(self, backup: RemoteBackup, dest: Path) -> None:
        """Write the backup to ``dest`` and verify it. Raises on any mismatch."""
        raise NotImplementedError

    def remove(self, backup: RemoteBackup) -> None:
        raise NotImplementedError


class FolderProvider(Provider):
    kind = "folder"
    supports_assets = True

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    # -- assets: <folder>/assets/ab/<hash>, copy-only, verified ---------------------

    def _asset_path(self, asset_hash: str) -> Path:
        check_hash(asset_hash)
        return self.folder / "assets" / asset_hash[:2] / asset_hash

    def has_asset(self, asset_hash: str, size: Optional[int]) -> bool:
        """Present with the right size. (A same-size damaged copy is not detected
        here; ``verify_remote_asset`` rehashes.)"""
        try:
            actual = self._asset_path(asset_hash).stat().st_size
        except OSError:
            return False
        return size is None or actual == size

    def verify_remote_asset(self, asset_hash: str) -> bool:
        try:
            return _sha256(self._asset_path(asset_hash)) == asset_hash
        except OSError:
            return False

    def upload_asset(self, local: Path, asset_hash: str) -> None:
        target = self._asset_path(asset_hash)
        tmp = target.with_name(f".{asset_hash}.part")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local, tmp)
            with open(tmp, "r+b") as handle:     # Windows: fsync needs a writable handle
                os.fsync(handle.fileno())
            if _sha256(tmp) != asset_hash:       # what arrived must be what its name says
                raise OffsiteError(f"Copy of asset {asset_hash} did not verify; it was discarded.")
            os.replace(tmp, target)
        except OSError as exc:
            raise OffsiteError(f"Could not copy asset {asset_hash} to {self.folder}: {exc}") from exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def download_asset(self, asset_hash: str, dest: Path) -> None:
        src = self._asset_path(asset_hash)
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(src, dest)
            if _sha256(dest) != asset_hash:
                raise OffsiteError(f"Off-site copy of asset {asset_hash} is damaged.")
        except OSError as exc:
            raise OffsiteError(f"Could not read asset {asset_hash} from {self.folder}: {exc}") from exc

    # -- asset cleanup: unused objects are held, never deleted outright -----------------

    supports_asset_cleanup = True

    @property
    def _hold_root(self) -> Path:
        return self.folder / "assets-hold"

    def list_remote_assets(self) -> List[tuple]:
        out: List[tuple] = []
        root = self.folder / "assets"
        if not root.exists():
            return out
        for shard in root.iterdir():
            if not shard.is_dir() or len(shard.name) != 2:
                continue
            for entry in shard.iterdir():
                try:
                    check_hash(entry.name)
                except ValueError:
                    continue            # a .part file or anything that is not ours
                if entry.name.startswith(shard.name) and entry.is_file():
                    st = entry.stat()
                    out.append((entry.name, st.st_mtime, st.st_size))
        return out

    def hold_asset(self, asset_hash: str, day: str) -> None:
        target = self._hold_root / day / asset_hash
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(self._asset_path(asset_hash), target)
        except OSError as exc:
            raise OffsiteError(f"Could not set aside asset {asset_hash}: {exc}") from exc

    def list_held(self) -> List[tuple]:
        out: List[tuple] = []
        if not self._hold_root.exists():
            return out
        for folder in self._hold_root.iterdir():
            if folder.is_dir():
                for entry in folder.iterdir():
                    try:
                        check_hash(entry.name)
                    except ValueError:
                        continue
                    if entry.is_file():
                        out.append((folder.name, entry.name))
        return out

    def restore_held(self, day: str, asset_hash: str) -> bool:
        held = self._hold_root / day / asset_hash
        target = self._asset_path(asset_hash)
        try:
            if target.exists():
                return False
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(held, target)
            return True
        except OSError as exc:
            raise OffsiteError(f"Could not restore asset {asset_hash}: {exc}") from exc

    def erase_held(self, day: str, asset_hash: str) -> None:
        folder = self._hold_root / day
        try:
            (folder / asset_hash).unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise OffsiteError(f"Could not erase held asset {asset_hash}: {exc}") from exc
        try:
            folder.rmdir()
        except OSError:
            pass

    def download_asset_list(self, backup: "RemoteBackup", dest: Path) -> None:
        src = snapshot_files.sibling(self.folder / backup.name, ".assets")
        try:
            shutil.copyfile(src, dest)
        except OSError as exc:
            raise OffsiteError(f"Could not read the asset list of {backup.name}: {exc}") from exc

    def describe(self) -> str:
        return f"Folder: {self.folder}"

    def check(self) -> None:
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            probe = self.folder / ".quicknotes-write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise OffsiteError(f"Cannot write to {self.folder}: {exc}") from exc

    def upload(self, local: Path, name: str, meta: Dict[str, Any]) -> RemoteBackup:
        self.check()
        target = self.folder / name
        tmp = self.folder / f".{name}.part"
        try:
            shutil.copyfile(local, tmp)
            with open(tmp, "r+b") as handle:   # Windows: fsync needs a writable handle
                os.fsync(handle.fileno())
            expected = meta.get("sha256") or _sha256(local)
            if _sha256(tmp) != expected:
                raise OffsiteError(f"Copy of {name} did not verify; it was discarded.")
            os.replace(tmp, target)
            listing = snapshot_files.sibling(Path(local), ".assets")
            if meta.get("assets") and listing.exists():
                # Before the manifest, which is what makes the backup visible.
                shutil.copyfile(listing, snapshot_files.sibling(target, ".assets"))
            _write_json_atomic(snapshot_files.sibling(target, ".json"), meta)
        except OSError as exc:
            raise OffsiteError(f"Could not copy {name} to {self.folder}: {exc}") from exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        return self._backup_from(target, meta)

    @staticmethod
    def _backup_from(db_file: Path, meta: Dict[str, Any]) -> RemoteBackup:
        return RemoteBackup(
            id=db_file.name,
            name=db_file.name,
            size=int(meta.get("size") or db_file.stat().st_size),
            sha256=str(meta.get("sha256", "")),
            note_count=int(meta.get("note_count", 0)),
            label=str(meta.get("label", "")),
            created_utc=str(meta.get("created_utc", "")),
            assets=meta.get("assets") if isinstance(meta.get("assets"), dict) else None,
            assets_missing=int(meta.get("assets_missing", 0) or 0),
            compression=_compression_field(meta.get("compression")),
            raw_sha256=str(meta["raw_sha256"]) if meta.get("raw_sha256") else None,
            raw_size=int(meta["raw_size"]) if meta.get("raw_size") else None,
        )

    def list_backups(self) -> List[RemoteBackup]:
        out: List[RemoteBackup] = []
        if not self.folder.exists():
            return out
        for manifest in self.folder.glob("notes-*.json"):
            db_file = snapshot_files.data_file_for(manifest)
            meta = _read_json(manifest)
            if db_file is None or not meta.get("sha256"):
                continue
            try:
                out.append(self._backup_from(db_file, meta))
            except (OffsiteError, ValueError, KeyError):
                logger.warning("Ignoring off-site backup %s: its manifest cannot be understood", manifest.name)
        out.sort(key=lambda b: (b.created_utc, b.name), reverse=True)
        return out

    def download(self, backup: RemoteBackup, dest: Path) -> None:
        src = self.folder / backup.name
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        try:
            shutil.copyfile(src, tmp)
            if backup.sha256 and _sha256(tmp) != backup.sha256:
                raise OffsiteError(f"{backup.name} is damaged (checksum mismatch).")
            os.replace(tmp, dest)
        except OSError as exc:
            raise OffsiteError(f"Could not read {backup.name}: {exc}") from exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def remove(self, backup: RemoteBackup) -> None:
        base = self.folder / backup.name
        for path in (base, snapshot_files.sibling(base, ".json"), snapshot_files.sibling(base, ".assets")):
            try:
                path.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Configuration and state
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class OffsiteConfig:
    enabled: bool = False
    provider: str = "folder"  # "folder" | "gdrive"
    folder: str = ""
    keep: int = DEFAULT_KEEP

    @classmethod
    def load(cls, path: Path) -> "OffsiteConfig":
        data = _read_json(path)
        cfg = cls()
        cfg.enabled = bool(data.get("enabled", False))
        cfg.provider = data.get("provider") if data.get("provider") in ("folder", "gdrive") else "folder"
        cfg.folder = str(data.get("folder", ""))
        try:
            cfg.keep = max(3, min(365, int(data.get("keep", DEFAULT_KEEP))))
        except (TypeError, ValueError):
            cfg.keep = DEFAULT_KEEP
        return cfg

    def save(self, path: Path) -> None:
        _write_json_atomic(path, dataclasses.asdict(self))


class OffsiteManager:
    """Uploads new verified snapshots and applies retention."""

    def __init__(
        self,
        profile_dir: Path,
        backups_dir: Path,
        config_path: Path,
        provider_factory,
        asset_store: Optional[AssetStore] = None,
    ):
        """``provider_factory(config) -> Provider | None``. With an ``asset_store``,
        the asset files a snapshot needs are uploaded (and verified) **before** the
        snapshot itself, so a remote snapshot never refers to an asset the
        destination lacks."""
        self.asset_store = asset_store
        self.profile_dir = Path(profile_dir)
        self.backups_dir = Path(backups_dir)
        self.config_path = Path(config_path)
        self.state_path = self.profile_dir / STATE_NAME
        self._factory = provider_factory
        self._lock = threading.Lock()
        # Serialises read-modify-write of the state file: the sync thread and the
        # Google sign-in thread both update it, and an unlocked update could
        # overwrite a flag (e.g. needs_reconnect) the other had just set.
        self._state_lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None

    # -- config / state ----------------------------------------------------

    def config(self) -> OffsiteConfig:
        return OffsiteConfig.load(self.config_path)

    def state(self) -> Dict[str, Any]:
        return _read_json(self.state_path)

    def _update_state(self, **changes: Any) -> None:
        with self._state_lock:
            state = self.state()
            state.update(changes)
            try:
                _write_json_atomic(self.state_path, state)
            except OSError:
                logger.exception("Could not write %s", self.state_path)

    def status_text(self) -> str:
        cfg = self.config()
        if not cfg.enabled:
            return "Off-site backup is off."
        state = self.state()
        parts = []
        if state.get("last_success_utc"):
            parts.append(f"Last copy: {state['last_success_utc'][:19].replace('T', ' ')} UTC")
        if state.get("last_error"):
            parts.append(f"Problem: {state['last_error']}")
        if state.get("assets_warning"):
            parts.append(f"Warning: {state['assets_warning']}")
        return " | ".join(parts) or "Enabled; nothing copied yet."

    # -- syncing ---------------------------------------------------------------

    def sync(self) -> int:
        """Upload what is not yet off-site. Returns the number uploaded.
        Never raises: problems are recorded in the state file."""
        if not self._lock.acquire(blocking=False):
            return 0  # a sync is already running
        try:
            cfg = self.config()
            if not cfg.enabled:
                return 0
            try:
                provider = self._factory(cfg)
                if provider is None:
                    raise OffsiteError("Off-site backup is not set up completely.")
                provider.check()
                uploaded = self._upload_new(provider, cfg)
                self._apply_retention(provider, cfg)
            except OffsiteAuthError as exc:
                logger.warning("Off-site backup needs reconnecting: %s", exc)
                self._update_state(last_error=str(exc), needs_reconnect=True, last_error_utc=_utc_now())
                return 0
            except OffsiteError as exc:
                logger.warning("Off-site backup failed: %s", exc)
                self._update_state(last_error=str(exc), last_error_utc=_utc_now())
                return 0
            except Exception as exc:  # noqa: BLE001 - must never reach the user as a crash
                logger.exception("Unexpected off-site backup error")
                self._update_state(last_error=f"Unexpected error: {exc}", last_error_utc=_utc_now())
                return 0
            self._update_state(last_error=None, needs_reconnect=False, last_success_utc=_utc_now())
            return uploaded
        finally:
            self._lock.release()

    def _upload_new(self, provider: Provider, cfg: OffsiteConfig) -> int:
        state = self.state()
        done: Dict[str, str] = dict(state.get("uploaded", {}))  # sha256 -> name
        count = 0
        # Oldest first so the newest ends up last; skip duplicates and empty stores.
        pending = [
            s for s in reversed(list_snapshots(self.backups_dir))
            if s.note_count > 0 and s.sha256 not in done
        ]
        # Do not flood a fresh destination with every old local snapshot.
        pending = pending[-max(3, min(cfg.keep, 10)):]
        for snap in pending:
            if _sha256(snap.path) != snap.sha256:
                logger.warning("Skipping %s: it no longer matches its manifest", snap.path.name)
                continue
            meta = snapshot_meta(snap)
            absent = self._upload_assets_for(provider, snap)
            if absent:
                meta["assets_missing"] = len(absent)  # honest: this backup is missing pictures
            provider.upload(snap.path, snap.path.name, meta)
            done[snap.sha256] = snap.path.name
            self._update_state(uploaded=done)
            count += 1
            logger.info("Off-site copy of %s done", snap.path.name)
        return count

    def _upload_assets_for(self, provider: Provider, snap: SnapshotInfo) -> List[str]:
        """Upload what ``snap`` needs and the destination lacks. Returns the hashes
        that could **not** be provided (missing or damaged locally, or the
        destination cannot hold assets). Records a visible warning in the state
        instead of failing: a database backup without its pictures is still far
        better than no backup, but it must never look complete."""
        try:
            needed = read_asset_list(snap)
        except AssetListError as exc:
            self._update_state(assets_warning=str(exc))
            return ["<asset list unreadable>"]
        if not needed:
            self._update_state(assets_warning=None)
            return []
        if not provider.supports_assets or self.asset_store is None:
            self._update_state(
                assets_warning=f"{len(needed)} picture/component file(s) are NOT backed up off-site "
                f"({'this destination cannot hold them' if self.asset_store else 'asset store not attached'})."
            )
            return [item.hash for item in needed]
        absent: List[str] = []
        for item in needed:
            if provider.has_asset(item.hash, item.size):
                continue
            try:
                status = self.asset_store.verify(item.hash, expected_size=item.size, deep=True)
            except AssetError:
                status = "unreadable"
            if status != ASSET_OK:
                absent.append(item.hash)   # never upload a file that is not what its name says
                continue
            provider.upload_asset(self.asset_store.path_for(item.hash), item.hash)
        self._update_state(
            assets_warning=(f"{len(absent)} file(s) needed by {snap.path.name} are missing or damaged locally "
                            "and were not backed up." if absent else None)
        )
        return absent

    def _apply_retention(self, provider: Provider, cfg: OffsiteConfig) -> None:
        remote = provider.list_backups()  # newest first
        if len(remote) <= cfg.keep:
            return
        # Never remove the backup holding the most notes, however old it is.
        richest = max(remote, key=lambda b: (b.note_count, b.created_utc))
        for old in remote[cfg.keep:]:
            if old.id == richest.id:
                continue
            provider.remove(old)
            logger.info("Removed old off-site copy %s", old.name)

    # -- background use ---------------------------------------------------------

    def sync_in_background(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self.sync, name="offsite-sync", daemon=True)
        self._thread.start()

    def sync_blocking(self, timeout: float = 20.0) -> None:
        """Used at quit: wait a little, never hang the shutdown."""
        self.sync_in_background()
        if self._thread is not None:
            self._thread.join(timeout)

    # -- restoring --------------------------------------------------------------

    def fetch_into_backups(self, backup: RemoteBackup) -> SnapshotInfo:
        """Download a remote backup as a verified local snapshot (with manifest)."""
        provider = self._factory(self.config())
        if provider is None:
            raise OffsiteError("Off-site backup is not set up.")
        stamp = backup.created_utc[:19].replace("-", "").replace(":", "").replace("T", "T") or "00000000T000000"
        compression = _compression_field(backup.compression)
        if compression and not backup.raw_sha256:
            raise OffsiteError("This off-site backup is compressed but has no checksum for its contents.")
        suffix = snapshot_files.SUFFIX_XZ if compression else snapshot_files.SUFFIX_RAW
        name = f"notes-remote-{stamp}Z{suffix}"
        dest = self.backups_dir / name
        provider.download(backup, dest)
        meta = {
            "label": "remote",
            "created_utc": backup.created_utc,
            "note_count": backup.note_count,
            "sha256": backup.sha256 or _sha256(dest),
            "size": dest.stat().st_size,
            "source": provider.describe(),
        }
        if compression:
            meta.update({"compression": compression, "raw_sha256": backup.raw_sha256, "raw_size": backup.raw_size})
        if _sha256(dest) != meta["sha256"]:
            dest.unlink()
            raise OffsiteError("The downloaded backup does not match its checksum.")
        if backup.assets and provider.supports_assets:
            listing = snapshot_files.sibling(dest, ".assets")
            try:
                provider.download_asset_list(backup, listing)
                if not list_checksum_ok(listing.read_bytes(), backup.assets.get("sha256")):
                    raise OffsiteError("The asset list of the backup does not match its checksum.")
            except OffsiteError:
                for leftover in (listing, dest):
                    try:
                        leftover.unlink()
                    except OSError:
                        pass
                raise
            meta["assets"] = dict(backup.assets)
        _write_json_atomic(snapshot_files.sibling(dest, ".json"), meta)
        for snap in list_snapshots(self.backups_dir):
            if snap.path == dest:
                return snap
        raise OffsiteError("The downloaded backup could not be registered.")

    def cleanup_remote_assets(self, keep_local, *, dry_run: bool = True):
        """Remove off-site asset copies that no remaining off-site backup and nothing
        on this computer needs (see ``storage.offsite_gc``). ``keep_local`` is the set of
        hashes the live data and local backups need, computed on the main thread by the
        caller: this runs on a worker and touches **files only**. Never raises; skipped
        if a sync is running. Returns the report, or None if it did not run."""
        from storage.offsite_gc import RemoteGcOptions, sweep_remote_assets
        if not self._lock.acquire(blocking=False):
            return None
        try:
            cfg = self.config()
            if not cfg.enabled:
                return None
            provider = self._factory(cfg)
            if provider is None or not provider.supports_asset_cleanup:
                return None
            report = sweep_remote_assets(provider, set(keep_local), RemoteGcOptions(dry_run=dry_run))
            self._update_state(last_asset_cleanup=report.summary(), last_asset_cleanup_utc=_utc_now())
            return report
        except Exception as exc:  # noqa: BLE001 - housekeeping must never break anything
            logger.exception("Off-site asset cleanup failed")
            self._update_state(last_asset_cleanup=f"failed: {exc}", last_asset_cleanup_utc=_utc_now())
            return None
        finally:
            self._lock.release()

    def recover_assets(self, hashes: List[str]) -> RecoveryReport:
        """Fetch missing or damaged assets from the off-site copy. Files only, so it
        may run on a worker thread; the caller then re-verifies and updates the
        catalog on the main thread. Objects that fail verification never enter the store."""
        provider = self._factory(self.config())
        if self.asset_store is None or provider is None or not provider.supports_assets:
            report = RecoveryReport()
            report.failed = {h: "no off-site copy that holds assets" for h in hashes}
            return report
        return recover_assets(self.asset_store, list(hashes), provider.download_asset)
