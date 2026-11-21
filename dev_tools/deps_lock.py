"""Work out which third-party files Quick Notes needs, and pin where to download them from.

PyInstaller is used here **only as a detector**. CI still freezes the app once (``dist/QuickNotes/_internal``); this
script reads which files PyInstaller decided it needs from PySide6, shiboken6 and typst, finds the same files in the
pinned PyPI wheels, and writes ``deps.lock.json``: for every dependency its upstream URL, SHA-256, size and the list of
files to install. Nothing of the frozen build is shipped. The installer downloads the wheels from PyPI itself and
unpacks only the listed files, so releases carry our source and never a copy of Qt.

    deps_lock.py --frozen dist/QuickNotes --out deps.lock.json [--cache DIR]
                 [--constraints packaging/constraints.txt] [--upstream packaging/upstream.json]

Trust: a wheel's SHA-256 is checked against the digest PyPI publishes for it, then recorded in the lock, which goes into
the signed release manifest; the installer accepts only bytes that match it. The Python embeddable zip comes from
python.org, which publishes no digest through an API, so its hash is recorded when the lock is made (see
``packaging/README.md``).

Stdlib only, Python 3.10+.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

FORMAT = 1
SITE_PACKAGES = "app/site-packages"
PYTHON_INSTALL_TO = "app"

#: Files of the embeddable Python that are not installed: the launcher replaces the exes, and ``app`` ships its own ``._pth``.
PYTHON_SKIP = re.compile(r"^(python|pythonw)\.exe$|^python\d+\._pth$", re.IGNORECASE)
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class LockError(Exception):
    pass


# -- pure helpers (unit-tested) ---------------------------------------------------------------------------------

def normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_constraints(text: str) -> Dict[str, str]:
    """``Name==1.2.3`` lines of a pip constraints file."""
    out: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([A-Za-z0-9.+!_-]+)$", line)
        if m:
            out[normalize_name(m.group(1))] = m.group(2)
    return out


def safe_member(name: str) -> bool:
    """The same rules the installer applies (``PathSafety.CheckRelative``), so a bad name fails here, not on a user's PC."""
    if not name or name.startswith(("/", "\\")) or ":" in name or "\0" in name:
        return False
    for part in re.split(r"[/\\]", name):
        if part in ("", ".", "..") or part.endswith((".", " ")):
            return False
        if part.split(".")[0].upper() in _RESERVED:
            return False
    return True


def pick_wheel(release_files: Iterable[Dict[str, Any]], project: str, version: str) -> Dict[str, Any]:
    """The Windows x64 wheel of a PyPI release (``urls`` of ``/pypi/<name>/<version>/json``).

    abi3 wheels are preferred (one file for every Python 3.x); free-threaded (``cp3xxt``) builds are never chosen."""
    cands = []
    for f in release_files:
        fn = f.get("filename", "")
        if f.get("packagetype") != "bdist_wheel" or not fn.endswith("-win_amd64.whl"):
            continue
        if re.search(r"-cp\d+t-", fn):
            continue
        cands.append((0 if "-abi3-" in fn else 1, fn, f))
    if not cands:
        raise LockError(f"{project} {version} has no Windows x64 wheel on PyPI")
    cands.sort(key=lambda c: (c[0], c[1]))
    f = cands[0][2]
    return {"filename": f["filename"], "url": f["url"], "sha256": f["digests"]["sha256"].lower(), "size": int(f["size"])}


def collected_files(frozen_dir: Path) -> Set[str]:
    """Paths (relative to ``_internal``) of every file PyInstaller collected."""
    root = Path(frozen_dir) / "_internal"
    if not root.is_dir():
        raise LockError(f"{root} not found: pass the PyInstaller one-folder output (dist/QuickNotes)")
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def wheel_keep(members: Dict[str, int], collected: Set[str]) -> Tuple[List[str], List[str]]:
    """Which wheel members to install, and which collected files are not in the wheel.

    A member is installed when PyInstaller collected it (binaries, plugins, data: what the app really uses) or when it is a
    Python file of the package (PyInstaller compiles those into the exe, so they are not on disk in its output). Metadata,
    stubs, headers and tooling scripts are left out."""
    tops = {m.split("/", 1)[0] for m in members if "/" in m and not m.split("/", 1)[0].endswith(".dist-info")}
    keep = []
    for name in sorted(members):
        top = name.split("/", 1)[0]
        if top not in tops or name.endswith("/"):
            continue
        if name in collected or (name.endswith(".py") and "/scripts/" not in name):
            keep.append(name)
    unmatched = sorted(f for f in collected if f.split("/", 1)[0] in tops and f not in members)
    return keep, unmatched


def python_keep(members: Iterable[str]) -> List[str]:
    return sorted(m for m in members if not m.endswith("/") and not PYTHON_SKIP.match(m))


def python_dll(members: Iterable[str]) -> str:
    dlls = [m for m in members if re.fullmatch(r"python3\d+\.dll", m, re.IGNORECASE)]
    if len(dlls) != 1:
        raise LockError(f"expected exactly one python3NN.dll in the embeddable zip, found {dlls}")
    return dlls[0]


def content_id(entry: Dict[str, Any]) -> str:
    """Identity of a dependency pack: changes only when the download or the chosen files change."""
    blob = json.dumps({k: entry[k] for k in ("url", "sha256", "keep", "installTo")}, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# -- building the lock ------------------------------------------------------------------------------------------

def _entry(pack: str, title: str, url: str, sha: str, size: int, keep: List[str], installed: int, install_to: str):
    bad = [k for k in keep if not safe_member(k)]
    if bad:
        raise LockError(f"{pack}: unsafe file names the installer would refuse, e.g. {bad[:3]}")
    if not keep:
        raise LockError(f"{pack}: nothing to install")
    return {"id": pack, "title": title, "url": url, "sha256": sha, "size": size, "installedSize": installed,
            "keep": keep, "installTo": install_to, "mode": "files", "required": True}


def build_lock(frozen_dir: Path, constraints_text: str, upstream: Dict[str, Any],
               fetch_json: Callable[[str], Any], fetch_bytes: Callable[[str], bytes]) -> Dict[str, Any]:
    pins = parse_constraints(constraints_text)
    collected = collected_files(frozen_dir)
    packs: List[Dict[str, Any]] = []
    unmatched: Dict[str, List[str]] = {}

    py = upstream["python"]
    data = fetch_bytes(py["url"])
    z = zipfile.ZipFile(io.BytesIO(data))
    sizes = {i.filename: i.file_size for i in z.infolist()}
    dll = python_dll(sizes)
    keep = python_keep(sizes)
    packs.append(_entry("python", f"Python {py['version']}", py["url"], hashlib.sha256(data).hexdigest(), len(data),
                        keep, sum(sizes[k] for k in keep), PYTHON_INSTALL_TO))

    for w in upstream["wheels"]:
        version = pins.get(normalize_name(w["project"]))
        if not version:
            raise LockError(f"{w['project']} is not pinned in the constraints file")
        meta = pick_wheel(fetch_json(f"https://pypi.org/pypi/{w['project']}/{version}/json")["urls"], w["project"], version)
        data = fetch_bytes(meta["url"])
        digest = hashlib.sha256(data).hexdigest()
        if digest != meta["sha256"] or len(data) != meta["size"]:
            raise LockError(f"{meta['filename']}: the download does not match the digest PyPI publishes")
        zi = zipfile.ZipFile(io.BytesIO(data))
        sizes = {i.filename: i.file_size for i in zi.infolist()}
        keep, miss = wheel_keep(sizes, collected)
        if miss:
            unmatched[w["pack"]] = miss
        packs.append(_entry(w["pack"], f"{w['title']} {version}", meta["url"], digest, len(data), keep,
                            sum(sizes[k] for k in keep), SITE_PACKAGES))
    for p in packs:
        p["contentId"] = content_id(p)
    return {"format": FORMAT, "pythonDll": dll, "pythonVersion": py["version"], "packs": packs,
            "unmatched": unmatched}


# -- command line -----------------------------------------------------------------------------------------------

def _http_bytes(cache: Optional[Path]) -> Callable[[str], bytes]:
    def fetch(url: str) -> bytes:
        if not url.startswith("https://"):
            raise LockError(f"refusing a non-https address: {url}")
        key = cache / hashlib.sha256(url.encode()).hexdigest() if cache else None
        if key is not None and key.is_file():
            return key.read_bytes()
        req = urllib.request.Request(url, headers={"User-Agent": "quicknotes-deps-lock"})
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
        if key is not None:
            cache.mkdir(parents=True, exist_ok=True)  # type: ignore[union-attr]
            key.write_bytes(data)
        return data
    return fetch


def _http_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "quicknotes-deps-lock"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def main(argv: Optional[List[str]] = None) -> int:
    root = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--frozen", type=Path, required=True, help="PyInstaller one-folder output (dist/QuickNotes)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--cache", type=Path, help="folder for downloads (build_layout.py reuses them)")
    ap.add_argument("--constraints", type=Path, default=root / "packaging" / "constraints.txt")
    ap.add_argument("--upstream", type=Path, default=root / "packaging" / "upstream.json")
    a = ap.parse_args(argv)
    try:
        lock = build_lock(a.frozen, a.constraints.read_text(encoding="utf-8"),
                          json.loads(a.upstream.read_text(encoding="utf-8")), _http_json, _http_bytes(a.cache))
    except (LockError, OSError, ValueError, KeyError) as e:
        print(f"deps_lock: {e}", file=sys.stderr)
        return 1
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(lock, f, indent=2)
        f.write("\n")
    for p in lock["packs"]:
        print(f"{p['id']:10} download {p['size'] / 1048576:6.1f} MB   install {p['installedSize'] / 1048576:6.1f} MB"
              f"   {len(p['keep'])} files")
    for pack, files in lock["unmatched"].items():
        print(f"WARNING {pack}: PyInstaller collected {len(files)} file(s) that are not in the wheel, e.g. {files[:3]}",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
