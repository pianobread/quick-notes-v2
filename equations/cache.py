"""In-memory equation render cache (implementation plan section 8).

Do not re-render the same equation repeatedly if nothing about it has
changed. Cache keys are built from the LaTeX string plus every
presentation parameter that affects the rendered output (colour, size,
DPI, ...), so a change to any of them is naturally a cache miss -- there
is nothing to invalidate by hand, and this is never part of the
equation's persistent representation (that stays pure LaTeX; see
``model.py``).

Entries live only for the lifetime of the process.
"""
from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from typing import Any, Generic, Optional, TypeVar

T = TypeVar("T")


def make_cache_key(*parts: Any) -> str:
    """Build a stable cache key out of an ordered set of parts.

    Using a hash (rather than e.g. a tuple) keeps cache keys a fixed,
    small size regardless of how long the LaTeX source is.
    """
    digest = hashlib.sha256()
    for part in parts:
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


class EquationCache(Generic[T]):
    """A tiny thread-safe LRU cache, sized for "however many distinct
    equations reasonably appear in the notes someone has open," not for
    persistent/large-scale caching."""

    def __init__(self, max_entries: int = 512):
        self._max_entries = max(1, max_entries)
        self._store: "OrderedDict[str, T]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[T]:
        with self._lock:
            if key not in self._store:
                return None
            value = self._store.pop(key)
            self._store[key] = value  # mark as most-recently-used
            return value

    def set(self, key: str, value: T) -> None:
        with self._lock:
            if key in self._store:
                self._store.pop(key)
            self._store[key] = value
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)
