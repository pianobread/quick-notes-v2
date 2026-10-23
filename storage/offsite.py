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


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def snapshot_meta(snapshot: SnapshotInfo) -> Dict[str, Any]:
    return {
        "label": snapshot.label,
        "created_utc": snapshot.created_utc,
        "note_count": snapshot.note_count,
        "sha256": snapshot.sha256,
        "size": snapshot.size,
    }


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

class Provider:
    """Interface every destination implements."""

    kind = "base"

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

    def __init__(self, folder: Path):
        self.folder = Path(folder)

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
            _write_json_atomic(target.with_suffix(".json"), meta)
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
        )

    def list_backups(self) -> List[RemoteBackup]:
        out: List[RemoteBackup] = []
        if not self.folder.exists():
            return out
        for manifest in self.folder.glob("notes-*.json"):
            db_file = manifest.with_suffix(".db")
            meta = _read_json(manifest)
            if db_file.exists() and meta.get("sha256"):
                out.append(self._backup_from(db_file, meta))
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
        for path in (self.folder / backup.name, (self.folder / backup.name).with_suffix(".json")):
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

    def __init__(self, profile_dir: Path, backups_dir: Path, config_path: Path, provider_factory):
        """``provider_factory(config) -> Provider | None``."""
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
            provider.upload(snap.path, snap.path.name, snapshot_meta(snap))
            done[snap.sha256] = snap.path.name
            self._update_state(uploaded=done)
            count += 1
            logger.info("Off-site copy of %s done", snap.path.name)
        return count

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
        name = f"notes-remote-{stamp}Z.db"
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
        if _sha256(dest) != meta["sha256"]:
            dest.unlink()
            raise OffsiteError("The downloaded backup does not match its checksum.")
        _write_json_atomic(dest.with_suffix(".json"), meta)
        for snap in list_snapshots(self.backups_dir):
            if snap.path == dest:
                return snap
        raise OffsiteError("The downloaded backup could not be registered.")
