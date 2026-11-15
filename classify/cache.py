"""Byte-bounded caches keyed by block content, so results survive inserts and deletes
(they never depend on a block's position in the note)."""
from __future__ import annotations

import hashlib
from collections import OrderedDict
from typing import Generic, Hashable, Optional, TypeVar

from classify.features import format_features
from classify.types import BlockInfo

V = TypeVar("V")


def text_key(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8"), digest_size=16).hexdigest()


def block_key(block: BlockInfo, *, use_position: bool) -> str:
    """Key for a block's label result: text hash plus format hash. Position features
    (relative position, first, last) are part of the key only for engines that use them."""
    feats = format_features(block)
    if not use_position:
        feats = feats[:7] + feats[10:]        # drop rel_pos, is_first, is_last
    fmt = ",".join(f"{v:.3f}" for v in feats)
    if block.bold_ranges:                      # span engines place spans by bold phrase
        fmt += "|" + ",".join(f"{a}-{b}" for a, b in block.bold_ranges)
    return text_key(block.text) + ":" + hashlib.blake2b(fmt.encode(), digest_size=8).hexdigest()


class BoundedCache(Generic[V]):
    """LRU cache bounded by an estimated byte size, not an item count."""

    def __init__(self, max_bytes: int = 4 * 1024 * 1024):
        self._max = max(int(max_bytes), 1)
        self._items: "OrderedDict[Hashable, tuple[V, int]]" = OrderedDict()
        self._bytes = 0

    def __len__(self) -> int:
        return len(self._items)

    @property
    def size_bytes(self) -> int:
        return self._bytes

    def get(self, key: Hashable) -> Optional[V]:
        entry = self._items.get(key)
        if entry is None:
            return None
        self._items.move_to_end(key)
        return entry[0]

    def put(self, key: Hashable, value: V, size: int) -> None:
        size = max(int(size), 1)
        old = self._items.pop(key, None)
        if old is not None:
            self._bytes -= old[1]
        if size > self._max:
            return
        self._items[key] = (value, size)
        self._bytes += size
        while self._bytes > self._max and self._items:
            _, (_, evicted) = self._items.popitem(last=False)
            self._bytes -= evicted

    def clear(self) -> None:
        self._items.clear()
        self._bytes = 0
