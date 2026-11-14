"""Snapshot file names and compression. Pure file work: no SQLite, no app imports.

A snapshot is a manifest (``notes-<label>-<stamp>.json``), an asset list
(``.assets``) and a data file that is either the plain SQLite copy (``.db``, how
snapshots were made before compression) or an xz-compressed one (``.db.xz``).
``with_suffix`` cannot be used on the data file (it would turn ``.db.xz`` into
``.db``), so every sibling name is derived here.

For a compressed snapshot the manifest's ``sha256`` and ``size`` describe the file
as stored (what is copied off-site and checked before use), and ``raw_sha256`` /
``raw_size`` describe the SQLite file inside it (what a restore must reproduce).
"""
from __future__ import annotations

import hashlib
import lzma
import os
from pathlib import Path
from typing import Optional, Tuple

#: Value of the manifest's ``compression`` field.
XZ = "xz"
SUPPORTED = (XZ,)

SUFFIX_RAW = ".db"
SUFFIX_XZ = ".db.xz"

#: Dictionary size matters more than speed here: history revisions repeat the same
#: text and pictures, and a bigger window finds the repeats (preset 4 = 4 MiB window).
XZ_PRESET = 4
_CHUNK = 1 << 20


class SnapshotCompressionError(ValueError):
    """A compressed snapshot could not be written or does not decode cleanly."""


def base_path(path: Path) -> Path:
    """``notes-x-1.db.xz`` / ``notes-x-1.db`` / ``notes-x-1.json`` -> ``notes-x-1``."""
    name = path.name
    for suffix in (SUFFIX_XZ, SUFFIX_RAW, ".json", ".assets"):
        if name.endswith(suffix):
            return path.with_name(name[: -len(suffix)])
    return path


def sibling(path: Path, extension: str) -> Path:
    """The file next to ``path`` with the same base name and ``extension`` (``.json``,
    ``.assets``, ``.db`` or ``.db.xz``)."""
    base = base_path(path)
    return base.with_name(base.name + extension)


def data_file_for(path: Path) -> Optional[Path]:
    """The existing data file (compressed preferred) belonging to a manifest, asset
    list or data file path, or None if there is none."""
    for suffix in (SUFFIX_XZ, SUFFIX_RAW):
        candidate = sibling(path, suffix)
        if candidate.exists():
            return candidate
    return None


def compression_of(data_file: Path) -> Optional[str]:
    """What the file name says about how the data file is stored."""
    return XZ if data_file.name.endswith(SUFFIX_XZ) else None


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compress_file(src: Path, dst: Path, preset: int = XZ_PRESET) -> None:
    """Write an xz copy of ``src`` to ``dst`` (streamed, flushed to disk)."""
    try:
        compressor = lzma.LZMACompressor(format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=preset)
        with open(src, "rb") as reader, open(dst, "wb") as writer:
            for chunk in iter(lambda: reader.read(_CHUNK), b""):
                writer.write(compressor.compress(chunk))
            writer.write(compressor.flush())
            writer.flush()
            os.fsync(writer.fileno())
    except lzma.LZMAError as exc:
        raise SnapshotCompressionError(f"could not compress {src.name}: {exc}") from exc


def _decode(src: Path, sink) -> Tuple[str, int]:
    """Stream-decode ``src``; ``sink(bytes)`` receives the output. Returns the SHA-256
    and size of the decoded data. A truncated stream, a bad check or trailing garbage
    raises ``SnapshotCompressionError``."""
    digest = hashlib.sha256()
    size = 0
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ)
    try:
        with open(src, "rb") as reader:
            for chunk in iter(lambda: reader.read(_CHUNK), b""):
                if decoder.eof:
                    raise SnapshotCompressionError(f"{src.name} has data after the end of the compressed stream")
                out = decoder.decompress(chunk)
                if out:
                    digest.update(out)
                    size += len(out)
                    sink(out)
    except (lzma.LZMAError, EOFError) as exc:
        raise SnapshotCompressionError(f"{src.name} is not a valid compressed snapshot: {exc}") from exc
    if not decoder.eof:
        raise SnapshotCompressionError(f"{src.name} is truncated")
    return digest.hexdigest(), size


def decompressed_digest(src: Path) -> Tuple[str, int]:
    """SHA-256 and size of what ``src`` decodes to, without writing it anywhere."""
    return _decode(src, lambda _data: None)


def decompress_file(src: Path, dst: Path) -> Tuple[str, int]:
    """Decode ``src`` into ``dst`` (flushed to disk). Returns the SHA-256 and size of
    the output so the caller can compare them with the manifest."""
    try:
        with open(dst, "wb") as writer:
            result = _decode(src, writer.write)
            writer.flush()
            os.fsync(writer.fileno())
        return result
    except SnapshotCompressionError:
        try:
            dst.unlink()
        except OSError:
            pass
        raise
