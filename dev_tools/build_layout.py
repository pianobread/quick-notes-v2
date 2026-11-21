"""Assemble an installed Quick Notes folder the way the installer would, from the lock and the sources.

    build_layout.py --lock deps.lock.json --launcher QuickNotes.exe --out layout [--cache DIR] [--stamp build_info.json]

Result: ``<out>/app/QuickNotes.exe``, ``python3NN.dll`` and friends, ``site-packages/`` and ``src/``. CI runs
``layout/app/QuickNotes.exe --diagnose`` on it before anything is published, which proves that the files chosen by
``deps_lock.py`` are enough to start the app. Developers can use it to try the installed layout locally.

It uses the same file lists as the release (``make_release.app_entries``) and the same rules as the installer's
``ZipExtractor`` (only the listed files; a listed file missing from the download is an error).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_release as mr  # noqa: E402


def _download(url: str, cache: Optional[Path]) -> bytes:
    key = cache / hashlib.sha256(url.encode()).hexdigest() if cache else None   # same naming as deps_lock.py
    if key is not None and key.is_file():
        return key.read_bytes()
    if not url.startswith("https://"):
        raise mr.ReleaseError(f"refusing a non-https address: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "quicknotes-build-layout"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def install_upstream(pack: Dict[str, Any], data: bytes, app_root: Path) -> int:
    """Verify the download against the lock, then unpack only the kept files. Returns the number of files."""
    if len(data) != pack["size"] or hashlib.sha256(data).hexdigest() != pack["sha256"]:
        raise mr.ReleaseError(f"{pack['id']}: the download does not match the lock")
    dest = app_root / pack["installTo"]
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        missing = [k for k in pack["keep"] if k not in names]
        if missing:
            raise mr.ReleaseError(f"{pack['id']}: {len(missing)} listed file(s) are not in the download, e.g. {missing[0]}")
        for name in pack["keep"]:
            target = dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(name))
    return len(pack["keep"])


def build(lock_path: Path, launcher: Path, out: Path, repo_root: Path, cache: Optional[Path],
          stamp: Optional[Path]) -> None:
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    if out.exists():
        shutil.rmtree(out)
    # Our own files: written from the same entries the release packs are made of.
    staging = out / "app"
    if launcher.name != "QuickNotes.exe":
        raise mr.ReleaseError("the launcher must be named QuickNotes.exe")
    for e in mr.app_entries(launcher.parent, repo_root, lock):
        target = staging / e.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(e.data())
    for pack in lock["packs"]:
        n = install_upstream(pack, _download(pack["url"], cache), out)
        print(f"{pack['id']:10} {n} files -> {pack['installTo']}")
    if stamp is not None:
        shutil.copyfile(stamp, staging / "src" / "build_info.json")


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--lock", type=Path, required=True)
    ap.add_argument("--launcher", type=Path, required=True, help="QuickNotes.exe")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--stamp", type=Path)
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    a = ap.parse_args(argv)
    try:
        build(a.lock, a.launcher, a.out, a.repo, a.cache, a.stamp)
    except (mr.ReleaseError, OSError, ValueError, KeyError) as e:
        print(f"build_layout: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
