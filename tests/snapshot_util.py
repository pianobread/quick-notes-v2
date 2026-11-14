"""Test helper: open a snapshot's SQLite contents whether or not it is stored compressed."""
from __future__ import annotations

import lzma
import sqlite3
from pathlib import Path


def open_snapshot(info_or_path) -> sqlite3.Connection:
    """An in-memory connection holding the database inside the snapshot (plain ``.db`` or ``.db.xz``)."""
    path = Path(getattr(info_or_path, "path", info_or_path))
    data = path.read_bytes()
    if path.name.endswith(".xz"):
        data = lzma.decompress(data)
    conn = sqlite3.connect(":memory:")
    conn.deserialize(data)
    return conn
