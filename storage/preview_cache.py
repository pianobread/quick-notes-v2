"""The preview cache: regenerable pictures of components (storage plan 4.1b). Files only, no Qt, no SQL.

A component's picture is *derived* from its native document, so it is not part of the
manifest, not in the content-addressed store, not backed up, and never worth a hold
period: if it is missing it is drawn again. Files are named

    <store root>/cache/<native hash>.<renderer>.svg

so the lookup needs no database. ``renderer`` is the editor version that drew it
(``ketcher@3.18.0``); a lookup accepts a picture from any renderer and prefers the
newest, because an older picture is still a correct picture of the same document.
"""
from __future__ import annotations

import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Iterable, List, Optional

from storage.asset_store import check_hash

logger = logging.getLogger(__name__)

_RENDERER_RE = re.compile(r"[^A-Za-z0-9._@-]")
MAX_PREVIEW_BYTES = 8 * 1024 * 1024


def _safe_renderer(renderer: str) -> str:
    cleaned = _RENDERER_RE.sub("_", renderer or "")[:48].strip(".")
    return cleaned or "unknown"


class PreviewCache:
    def __init__(self, directory: Path, suffix: str = "svg"):
        self.dir = Path(directory)
        self.suffix = suffix

    def _files_for(self, native_hash: str) -> List[Path]:
        check_hash(native_hash)
        try:
            return [p for p in self.dir.glob(f"{native_hash}.*.{self.suffix}") if p.is_file()]
        except OSError:
            return []

    def get(self, native_hash: str) -> Optional[bytes]:
        """The newest cached picture for this document, or None."""
        files = self._files_for(native_hash)
        files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
        for path in files:
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if data:
                return data
        return None

    def put(self, native_hash: str, renderer: str, data: bytes) -> Path:
        """Write atomically (temp file, flush, fsync, rename). Raises ``ValueError`` for empty or huge data."""
        check_hash(native_hash)
        if not data or len(data) > MAX_PREVIEW_BYTES:
            raise ValueError("preview is empty or too large")
        self.dir.mkdir(parents=True, exist_ok=True)
        target = self.dir / f"{native_hash}.{_safe_renderer(renderer)}.{self.suffix}"
        tmp = self.dir / f".{uuid.uuid4().hex}.part"
        try:
            with open(tmp, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, target)
        finally:
            try:
                tmp.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logger.debug("could not remove %s", tmp)
        return target

    def sweep(self, keep_native_hashes: Iterable[str], min_age_seconds: float = 86400.0) -> int:
        """Delete pictures whose document is no longer referenced by any manifest, and stray temp
        files, when older than ``min_age_seconds``. Returns how many were removed. Never raises."""
        keep = {h.lower() for h in keep_native_hashes}
        removed = 0
        now = time.time()
        try:
            entries = list(self.dir.iterdir())
        except OSError:
            return 0
        for path in entries:
            try:
                if not path.is_file() or now - path.stat().st_mtime < min_age_seconds:
                    continue
                name = path.name
                stale_tmp = name.startswith(".") and name.endswith(".part")
                native = name.split(".", 1)[0].lower()
                if stale_tmp or (name.endswith(f".{self.suffix}") and native not in keep):
                    path.unlink()
                    removed += 1
            except OSError:
                logger.debug("preview sweep skipped %s", path, exc_info=True)
        return removed
