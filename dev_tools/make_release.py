"""Turn CI build artifacts into one immutable, per-build GitHub release, building only what changed.

Used by ``.github/workflows/build.yml`` (stdlib only, Python 3.10+). The installer and the updater
(``setup/``) read what this writes, so ``manifest.json`` below is a contract: do not rename or
restructure its fields without bumping ``FORMAT`` and teaching ``setup/`` about both.

    make_release.py slug BRANCH
    make_release.py stamp --number N --branch B --commit SHA --out FILE
    make_release.py candidates --branch B [--limit N] < releases.json        which releases' manifests to look at
    make_release.py plan --branch B --manifests DIR --out plan.json [--github-output FILE]
    make_release.py assemble --built DIR [--reuse DIR] --out DIR --repo owner/name --branch B --build N --commit SHA
    make_release.py prune --keep N [--branches-file FILE] < releases.json

Two ideas keep updates small and CI quick.

**Third-party code is not re-hosted.** The ``app`` pack is our own source tree (a few MB) plus the tiny ``QuickNotes.exe``
launcher. Python, Qt (PySide6, shiboken6) and typst are *upstream packs*: the manifest records the address of the python.org
or PyPI file, its SHA-256 and the list of files the app really uses (``dev_tools/deps_lock.py`` finds them with PyInstaller),
and the installer downloads and unpacks exactly those. Nothing of them is stored in a release. The build number is the
``stamp`` pack, kept out of everything else because it changes every build. The web host is still split in ``host`` and
``host-runtime``. A library pack's ``inputsHash`` is a hash of its *content* (for an upstream pack: address, hash and file
list), so it changes only when a library really changed; ``app`` and ``host`` mix their libraries' hashes in.

**A unit is built once per distinct input.** Each CI job is a *unit* with a key hashed from its sources, its tests, its
toolchain and this tooling. ``plan`` compares the keys with the ``units`` recorded in earlier releases' manifests. A unit
some release already built is not built again: its packs are copied from that release into the new one (``--reuse``), so a
merge of an already-built branch compiles nothing and old releases can be pruned without breaking newer ones.

Why one release per build (``build-<branch-slug>-<N>``): the updater has to offer *versions*, newest first, per branch.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

FORMAT = 1
MARKER_PREFIX = "<!-- quicknotes-release: "
MARKER_RE = re.compile(r"^<!-- quicknotes-release: (\{.*\}) -->$")

GROUPS = {"editors": {"title": "Chemistry and diagram editors", "default": True}}

# -- units: what CI builds -------------------------------------------------------------------------------

#: What the ``app`` pack ships, installed under ``app/src`` (git-tracked files only; see ``source_entries``).
SOURCE_PATHS = ["main.py", "app", "ui", "storage", "equations", "models", "pdfexport", "shortcuts", "utils", "webhost",
                "resources/icons"]
#: Folders and files inside SOURCE_PATHS that are not part of the running program.
SOURCE_SKIP_DIRS = {"tests", "prototypes", "__pycache__"}

APP_SOURCES = ["main.py", "app", "ui", "storage", "equations", "models", "pdfexport", "shortcuts", "utils",
               "webhost", "requirements.txt", "packaging", "resources/icons"]

#: Files whose change must rebuild every unit: how the outputs are built and split.
TOOLING = ["dev_tools/make_release.py", "dev_tools/deps_lock.py", "dev_tools/build_layout.py", ".github/workflows/build.yml"]

#: Per unit: what its CI job reads (tests included: a test-only change must run them) and the toolchain it runs on.
UNITS: Dict[str, Dict[str, Any]] = {
    "ratex": {"paths": ["native/ratex_bridge", "dev_tools/check_dll_exports.py"], "toolchain": "rust-1.97.0 windows"},
    "web": {"paths": ["webui"], "toolchain": "node-20 vite"},
    "host": {"paths": ["native/webhost"], "toolchain": "dotnet-8.0 win-x64 self-contained"},
    "app": {"paths": APP_SOURCES, "toolchain": "python-3.12.10 embeddable pypi-wheels gcc-launcher"},
    "setup": {"paths": ["setup"], "toolchain": "dotnet-8.0 win-x64 self-contained"},
    # Tests only: nothing is built, but a passing run is recorded so the same inputs are not tested twice.
    "pytests": {"paths": APP_SOURCES + ["tests", "dev_tools", "setup/tests/Setup.Tests/Fixtures"],
                "toolchain": "python-3.12 pytest"},
}

#: CI artifact folders (under ``--built``) each unit uploads. A unit with none of them present was not built this time.
ARTIFACTS = {"ratex": ["ratex-dll"], "web": ["webui-dist"], "host": ["webhost"], "app": ["app"],
             "setup": ["updater", "installer"]}

# -- packs: what users download ---------------------------------------------------------------------------
#
# ``hash``: "content" = hash of the files (changes only when they do); "source" = hash of the pack's own sources
# (``PACK_INPUTS``) mixed with the content hashes of ``deps``.
PACKS: List[Dict[str, Any]] = [
    {"id": "app", "title": "Quick Notes", "unit": "app", "installTo": "app", "mode": "files", "required": True,
     "group": None, "must_contain": "QuickNotes.exe", "hash": "source", "deps": ["python", "pyside6", "shiboken6", "typst"]},
    {"id": "stamp", "title": "Build information", "unit": None, "installTo": "app/src", "mode": "files",
     "required": True, "group": None, "must_contain": "build_info.json", "hash": "content", "deps": []},
    # Upstream packs: described by deps.lock.json (dev_tools/deps_lock.py); no file in the release.
    {"id": "python", "title": "Python runtime", "unit": "app", "installTo": "app", "mode": "files", "required": True,
     "group": None, "must_contain": None, "hash": "content", "deps": [], "upstream": True},
    {"id": "pyside6", "title": "Qt (PySide6)", "unit": "app", "installTo": "app/site-packages", "mode": "files",
     "required": True, "group": None, "must_contain": None, "hash": "content", "deps": [], "upstream": True},
    {"id": "shiboken6", "title": "Qt bindings (shiboken6)", "unit": "app", "installTo": "app/site-packages",
     "mode": "files", "required": True, "group": None, "must_contain": None, "hash": "content", "deps": [],
     "upstream": True},
    {"id": "typst", "title": "PDF layout engine (Typst)", "unit": "app", "installTo": "app/site-packages",
     "mode": "files", "required": True, "group": None, "must_contain": None, "hash": "content", "deps": [],
     "upstream": True},
    {"id": "equations", "title": "Equation engine", "unit": "ratex", "installTo": "resources/native", "mode": "files",
     "required": True, "group": None, "must_contain": "quick_notes_ratex_bridge.dll", "hash": "source", "deps": []},
    {"id": "host", "title": "Web editor host", "unit": "host", "installTo": "resources/native/webhost", "mode": "files",
     "required": False, "group": "editors", "must_contain": "QuickNotes.WebHost.exe", "hash": "source",
     "deps": ["host-runtime"]},
    {"id": "host-runtime", "title": "Web editor host libraries", "unit": "host", "installTo": "resources/native/webhost",
     "mode": "files", "required": False, "group": "editors", "must_contain": None, "hash": "content", "deps": []},
    {"id": "web", "title": "Chemistry and diagram editors", "unit": "web", "installTo": "resources/web", "mode": "folder",
     "required": False, "group": "editors", "must_contain": "index.html", "hash": "source", "deps": []},
    {"id": "updater", "title": "Quick Notes updater", "unit": "setup", "installTo": "updater", "mode": "files",
     "required": True, "group": None, "must_contain": "QuickNotesUpdater.exe", "hash": "source", "deps": []},
]
PACK_BY_ID = {p["id"]: p for p in PACKS}


def unit_packs(unit: str) -> List[str]:
    return [p["id"] for p in PACKS if p["unit"] == unit]


#: What a pack's own ``inputsHash`` is computed from (repo-relative), minus what cannot change what users get.
PACK_INPUTS: Dict[str, Dict[str, List[str]]] = {
    "app": {"paths": APP_SOURCES, "ignore": []},
    "equations": {"paths": ["native/ratex_bridge"],
                  "ignore": ["native/ratex_bridge/tests/", "native/ratex_bridge/tools/"]},
    "host": {"paths": ["native/webhost"], "ignore": ["native/webhost/tests/"]},
    "web": {"paths": ["webui"], "ignore": ["webui/test/"]},
    "updater": {"paths": ["setup/src/Updater", "setup/src/Setup.Core", "setup/src/Shared", "setup/Directory.Build.props"],
                "ignore": []},
}

REQUIREMENTS = [{"id": "vcredist", "needs": ["app"]}, {"id": "webview2", "needs": ["host"]}]
#: Files the installer ships next to itself; copied unchanged into the release.
INSTALLER_FILES = ("QuickNotesSetup.exe", "installer.config.json")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
PACK_FILE_RE = re.compile(r"^[a-z0-9-]+-\d+\.zip$")


class ReleaseError(Exception):
    pass


# -- slug / stamp -----------------------------------------------------------------------------

def slug(branch: str) -> str:
    s = re.sub(r"[^a-z0-9.]+", "-", branch.lower()).strip("-")
    s = s[:40].strip("-")
    return s or "branch"


def tag_for(branch: str, build: int) -> str:
    return f"build-{slug(branch)}-{build}"


def write_json(path: Path, data: Any) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        json.dump(data, out, indent=2, ensure_ascii=False)
        out.write("\n")


def stamp_bytes(number: int, branch: str, commit: str) -> bytes:
    text = json.dumps({"number": number, "label": f"{branch} build {number}", "branch": branch, "commit": commit},
                      indent=2, ensure_ascii=False) + "\n"
    return text.encode("utf-8")


def stamp(number: int, branch: str, commit: str, out: Path) -> None:
    Path(out).write_bytes(stamp_bytes(number, branch, commit))


# -- files and zips -------------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_zip(data: bytes) -> bytes:
    """The same entries in a fixed order with fixed times. PyInstaller writes ``base_library.zip`` with its entries in a
    different order every run, so without this the byte-identical Python runtime would look changed every build."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as dst:
        for name in sorted(i.filename for i in src.infolist()):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            dst.writestr(info, src.read(name), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return out.getvalue()


class Entry:
    """One file of a pack: its path inside the pack and where its bytes come from (a file, or ``blob``)."""
    __slots__ = ("name", "path", "blob")

    def __init__(self, name: str, path: Optional[Path] = None, blob: Optional[bytes] = None):
        self.name, self.path, self.blob = name, path, blob

    @property
    def _normalized(self) -> bool:
        return self.name == "base_library.zip" or self.name.endswith("/base_library.zip")

    def data(self) -> bytes:
        data = self.blob if self.blob is not None else self.path.read_bytes()  # type: ignore[union-attr]
        return normalize_zip(data) if self._normalized else data

    def digest(self) -> str:
        if self.blob is None and not self._normalized:
            return sha256_file(self.path)  # type: ignore[arg-type]
        return hashlib.sha256(self.data()).hexdigest()


def list_entries(src: Path) -> List[Entry]:
    root = src.resolve()
    out = []
    for p in sorted(src.rglob("*")):
        if p.is_symlink():
            raise ReleaseError(f"refusing to include a symlink: {p}")
        if p.is_dir():
            continue
        if root not in p.resolve().parents:
            raise ReleaseError(f"path escapes the source folder: {p}")
        out.append(Entry(p.relative_to(src).as_posix(), p))
    return out


def make_zip(entries: List[Entry], target: Path) -> int:
    """Deterministic zip of the entries at the zip root. Returns the uncompressed size."""
    total = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for e in sorted(entries, key=lambda e: e.name):
            info = zipfile.ZipInfo(e.name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            data = e.data()
            total += len(data)
            zf.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return total


def content_hash(entries: Iterable[Entry]) -> str:
    h = hashlib.sha256()
    for e in sorted(entries, key=lambda e: e.name):
        h.update(f"{e.name}\0{e.digest()}\n".encode("utf-8"))
    return h.hexdigest()


def combine(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()


# -- splitting the build outputs into packs -----------------------------------------------------------------

def source_entries(repo_root: Path) -> List[Entry]:
    """The program's own files, as installed under ``app/src``: every git-tracked file below SOURCE_PATHS except tests,
    prototypes and caches. Tracked files only, so a stray local file never ships."""
    out = []
    for path, _blob in _tracked(SOURCE_PATHS, repo_root, "the app sources"):
        parts = path.split("/")
        if SOURCE_SKIP_DIRS.intersection(parts[:-1]) or path.endswith(".pyc"):
            continue
        full = repo_root / path
        if full.is_symlink():
            raise ReleaseError(f"refusing to include a symlink: {path}")
        out.append(Entry("src/" + path, full))
    return out


def read_lock(folder: Path) -> Dict[str, Any]:
    f = folder / "deps.lock.json"
    if not f.is_file():
        raise ReleaseError(f"{f} is missing: the app build must run dev_tools/deps_lock.py")
    lock = json.loads(f.read_text(encoding="utf-8"))
    have = {p["id"] for p in lock.get("packs", [])}
    want = {p["id"] for p in PACKS if p.get("upstream")}
    if have != want:
        raise ReleaseError(f"deps.lock.json has packs {sorted(have)}, the release expects {sorted(want)}")
    return lock


def pth_text(python_dll: str) -> str:
    """Search path of the embeddable Python (it ignores PYTHONPATH when this file exists)."""
    stem = python_dll.rsplit(".", 1)[0]
    return f"{stem}.zip\n.\nsite-packages\nsrc\n"


def app_entries(built_app: Path, repo_root: Path, lock: Dict[str, Any]) -> List[Entry]:
    exe = built_app / "QuickNotes.exe"
    if not exe.is_file():
        raise ReleaseError(f"the launcher {exe} is missing")
    stem = lock["pythonDll"].rsplit(".", 1)[0]
    entries = [Entry("QuickNotes.exe", exe), Entry(f"{stem}._pth", blob=pth_text(lock["pythonDll"]).encode("ascii"))]
    entries += source_entries(repo_root)
    return entries


def host_pack_of(rel: str) -> Optional[str]:
    if rel.endswith(".pdb"):
        return None
    if "/" not in rel and rel.startswith(("QuickNotes.WebHost.", "WebHost.Core.")):
        return "host"
    return "host-runtime"


def split(entries: List[Entry], pack_of) -> Dict[str, List[Entry]]:
    out: Dict[str, List[Entry]] = {}
    for e in entries:
        pack = pack_of(e.name)
        if pack is not None:
            out.setdefault(pack, []).append(e)
    return out


def collect(unit: str, built: Path, repo_root: Optional[Path] = None) -> Dict[str, List[Entry]]:
    """The packs a freshly built unit yields, as lists of files."""
    d = {name: built / name for name in ARTIFACTS[unit]}
    if unit == "ratex":
        return {"equations": list_entries(d["ratex-dll"])}
    if unit == "web":
        return {"web": list_entries(d["webui-dist"])}
    if unit == "host":
        return split(list_entries(d["webhost"]), host_pack_of)
    if unit == "app":
        root = repo_root or Path(__file__).resolve().parent.parent
        return {"app": app_entries(d["app"], root, read_lock(d["app"]))}
    if unit == "setup":
        return {"updater": list_entries(d["updater"])}
    raise ReleaseError(f"unknown unit '{unit}'")


# -- hashes of the inputs ---------------------------------------------------------------------------------

def _tracked(paths: List[str], repo_root: Path, what: str) -> List[Tuple[str, str]]:
    try:
        done = subprocess.run(["git", "ls-files", "-s", "--", *paths], cwd=repo_root,
                              capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        raise ReleaseError(f"cannot hash the inputs of {what}: git failed in {repo_root}: {e}") from e
    lines = []
    for raw in done.stdout.splitlines():
        meta, _, path = raw.partition("\t")
        fields = meta.split()
        if len(fields) < 3 or not path or path.endswith(".md"):   # prose never changes what is built
            continue
        lines.append((path, fields[1]))
    return lines


def _hash_files(lines: List[Tuple[str, str]], toolchain: str) -> str:
    h = hashlib.sha256()
    for path, blob in sorted(lines):
        h.update(f"{path}\0{blob}\n".encode("utf-8"))
    h.update(f"toolchain\0{toolchain}\n".encode("utf-8"))
    return h.hexdigest()


def unit_key(unit: str, repo_root: Path) -> str:
    """Identifies everything a unit's CI job depends on. Equal keys mean an earlier build of it is still valid."""
    spec = UNITS[unit]
    lines = _tracked(spec["paths"] + TOOLING, repo_root, f"unit '{unit}'")
    if not any(p not in TOOLING for p, _ in lines):
        raise ReleaseError(f"no tracked files for unit '{unit}' under {spec['paths']}; refusing a constant key")
    return _hash_files(lines, spec["toolchain"])


def pack_inputs_hash(pack: str, repo_root: Path) -> str:
    """Hash of the sources a pack is built from; narrower than the unit key (no tests, no docs, no installer)."""
    spec = PACK_INPUTS[pack]
    unit = PACK_BY_ID[pack]["unit"]
    lines = [(p, b) for p, b in _tracked(spec["paths"], repo_root, f"pack '{pack}'")
             if not p.startswith(tuple(spec["ignore"]))]
    if not lines:
        raise ReleaseError(f"no tracked files for pack '{pack}' under {spec['paths']}; refusing a constant hash")
    return _hash_files(lines, UNITS[unit]["toolchain"])


def pack_hash(pack: str, content: Dict[str, str], repo_root: Path) -> str:
    p = PACK_BY_ID[pack]
    if p["hash"] == "content":
        return content[pack]
    return combine(pack, pack_inputs_hash(pack, repo_root), *(content[d] for d in p["deps"]))


# -- assemble --------------------------------------------------------------------------------------

def _pack_item(pack_id: str, file: str, size: int, sha: str, installed: int, inputs: str) -> Dict[str, Any]:
    p = PACK_BY_ID[pack_id]
    item: Dict[str, Any] = {
        "id": pack_id, "title": p["title"], "file": file, "size": size, "sha256": sha, "installedSize": installed,
        "inputsHash": inputs, "installTo": p["installTo"], "mode": p["mode"], "required": p["required"],
    }
    if p["group"]:
        item["group"] = p["group"]
    return item


def _upstream_item(lock_pack: Dict[str, Any]) -> Dict[str, Any]:
    item = _pack_item(lock_pack["id"], "", lock_pack["size"], lock_pack["sha256"], lock_pack["installedSize"],
                      lock_pack["contentId"])
    del item["file"]                       # not a release asset
    item["url"] = lock_pack["url"]
    item["keep"] = lock_pack["keep"]
    return item


def _built_state(built: Path, unit: str) -> str:
    present = [(built / n).is_dir() for n in ARTIFACTS[unit]]
    if all(present):
        return "built"
    if any(present):
        missing = ", ".join(n for n in ARTIFACTS[unit] if not (built / n).is_dir())
        raise ReleaseError(f"unit '{unit}' is incomplete: missing {missing} in {built}")
    return "absent"


def _fresh_unit(unit: str, built: Path, out: Path, build: int, repo_root: Path,
                extra: Optional[Dict[str, List[Entry]]] = None) -> List[Dict[str, Any]]:
    packs = collect(unit, built, repo_root)
    if extra:
        packs.update(extra)
    lock = read_lock(built / "app") if unit == "app" else None
    upstream = {p["id"]: p for p in lock["packs"]} if lock else {}
    for pid in unit_packs(unit):
        if pid in upstream:
            continue
        if not packs.get(pid):
            raise ReleaseError(f"'{pid}' pack is empty: nothing in the '{unit}' build belongs to it")
        need = PACK_BY_ID[pid]["must_contain"]
        if need and need not in {e.name.rsplit("/", 1)[-1] for e in packs[pid]}:
            raise ReleaseError(f"'{pid}' pack is incomplete: {need} not found in the '{unit}' build")
    content = {pid: content_hash(es) for pid, es in packs.items() if PACK_BY_ID[pid]["hash"] == "content"}
    content.update({pid: p["contentId"] for pid, p in upstream.items()})
    items = []
    for pid in unit_packs(unit):
        if pid in upstream:
            items.append(_upstream_item(upstream[pid]))
            continue
        name = f"{pid}-{build}.zip"
        installed = make_zip(packs[pid], out / name)
        items.append(_pack_item(pid, name, (out / name).stat().st_size, sha256_file(out / name), installed,
                                pack_hash(pid, content, repo_root)))
    return items


def _reused_unit(unit: str, reuse: Optional[Path], out: Path) -> List[Dict[str, Any]]:
    src = (reuse / unit) if reuse else None
    if src is None or not (src / "manifest.json").is_file():
        raise ReleaseError(f"unit '{unit}' was not built and there is nothing to reuse"
                           + (f" (expected {src}/manifest.json)" if src else " (no --reuse folder)"))
    old = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
    have = {p.get("id"): p for p in old.get("packs", []) if isinstance(p, dict)}
    items = []
    for pid in unit_packs(unit):
        o = have.get(pid)
        if o is None:
            raise ReleaseError(f"unit '{unit}': the release to reuse has no '{pid}' pack")
        if "url" in o:                     # an upstream pack has no file to copy: the manifest entry is all there is
            items.append(dict(o))
            continue
        name = o["file"]
        if not PACK_FILE_RE.match(name) or not (src / name).is_file():
            raise ReleaseError(f"unit '{unit}': cannot reuse '{name}'")
        if sha256_file(src / name) != o["sha256"]:
            raise ReleaseError(f"unit '{unit}': '{name}' does not match the checksum its manifest recorded")
        shutil.copyfile(src / name, out / name)
        items.append(_pack_item(pid, name, (out / name).stat().st_size, o["sha256"], o["installedSize"], o["inputsHash"]))
    return items


def assemble(built: Path, out: Path, repo: str, branch: str, build: int, commit: str,
             built_at: Optional[str] = None, repo_root: Optional[Path] = None,
             reuse: Optional[Path] = None) -> Dict[str, Any]:
    repo_root = repo_root or Path(__file__).resolve().parent.parent
    built_at = built_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    keys = {u: unit_key(u, repo_root) for u in UNITS}
    out.mkdir(parents=True, exist_ok=True)

    by_pack: Dict[str, Dict[str, Any]] = {}
    fresh_installer = _built_state(built, "setup") == "built"
    for unit in ARTIFACTS:
        if _built_state(built, unit) == "built":
            items = _fresh_unit(unit, built, out, build, repo_root)
        else:
            items = _reused_unit(unit, reuse, out)
        for item in items:
            by_pack[item["id"]] = item

    # The build number changes every build, so it is a pack of its own.
    stamp_entry = Entry("build_info.json", blob=stamp_bytes(build, branch, commit))
    name = f"stamp-{build}.zip"
    installed = make_zip([stamp_entry], out / name)
    by_pack["stamp"] = _pack_item("stamp", name, (out / name).stat().st_size, sha256_file(out / name), installed,
                                  content_hash([stamp_entry]))

    installer_src = (built / "installer") if fresh_installer else ((reuse / "setup") if reuse else None)
    for fname in INSTALLER_FILES:
        if installer_src is None or not (installer_src / fname).is_file():
            raise ReleaseError(f"missing input: the installer file {fname} (looked in {installer_src})")
        (out / fname).write_bytes((installer_src / fname).read_bytes())

    manifest = {
        "format": FORMAT, "repository": repo, "branch": branch, "build": build, "commit": commit,
        "builtAt": built_at, "label": f"{branch} build {build}", "groups": GROUPS,
        "packs": [by_pack[p["id"]] for p in PACKS], "requirements": REQUIREMENTS, "units": keys,
    }
    write_json(out / "manifest.json", manifest)
    (out / "release-notes.md").write_text(release_notes(manifest), encoding="utf-8", newline="\n")
    (out / "tag.txt").write_text(tag_for(branch, build), encoding="utf-8", newline="\n")
    return manifest


def marker_line(branch: str, build: int, commit: str) -> str:
    body = json.dumps({"format": FORMAT, "branch": branch, "build": build, "commit": commit},
                      separators=(",", ":"), ensure_ascii=True)
    return f"{MARKER_PREFIX}{body} -->"


def release_notes(m: Dict[str, Any]) -> str:
    rows = "\n".join(f"| {c['title']} | {c['size'] / 1048576:.1f} MB |" for c in m["packs"])
    return (f"{marker_line(m['branch'], m['build'], m['commit'])}\n\n"
            f"**{m['label']}** on `{m['branch']}`, commit `{m['commit'][:9]}`, built {m['builtAt']}.\n\n"
            f"| Pack | Size |\n|---|---|\n{rows}\n\n"
            "Install with `QuickNotesSetup.exe`; update with the Quick Notes updater, which downloads only the packs "
            "that changed.\n")


# -- plan: which units need building --------------------------------------------------------------------

def candidates(releases: Iterable[Dict[str, Any]], branch: str, limit: int = 20) -> List[str]:
    """Tags of the releases whose manifests are worth reading: this branch's first, then the newest of the others."""
    managed = []
    for r in releases:
        marker = parse_marker(r.get("body"))
        if marker and r.get("tag_name") and not r.get("draft"):
            managed.append((marker["branch"] != branch, -marker["build"], r["tag_name"]))
    managed.sort()
    return [tag for _, _, tag in managed[:limit]]


def plan(manifests: List[Dict[str, Any]], branch: str, repo_root: Path) -> Dict[str, Any]:
    """Decide, per unit, whether CI has to build it, and whether the release is worth publishing at all.

    ``manifests`` are earlier builds' manifests. A unit whose key some earlier build recorded is reused from it (this
    branch's builds are preferred, then the newest of the others)."""
    keys = {u: unit_key(u, repo_root) for u in UNITS}
    usable = [m for m in manifests if isinstance(m, dict) and isinstance(m.get("units"), dict)
              and isinstance(m.get("build"), int) and isinstance(m.get("branch"), str)]
    usable.sort(key=lambda m: (m["branch"] != branch, -m["build"]))
    units: Dict[str, Dict[str, Any]] = {}
    for unit, key in keys.items():
        source = next((m for m in usable if m["units"].get(unit) == key), None)
        entry: Dict[str, Any] = {"build": source is None, "reuse": None, "files": []}
        if source is not None and unit in ARTIFACTS:
            by_id = {p.get("id"): p for p in source.get("packs", []) if isinstance(p, dict)}
            entry["reuse"] = tag_for(source["branch"], source["build"])
            entry["files"] = [by_id[pid]["file"] for pid in unit_packs(unit) if pid in by_id and "file" in by_id[pid]]
            if unit == "setup":
                entry["files"] += list(INSTALLER_FILES)
        elif source is not None:
            entry["reuse"] = tag_for(source["branch"], source["build"])
        units[unit] = entry
    same_branch = [m for m in usable if m["branch"] == branch]
    head = max(same_branch, key=lambda m: m["build"]) if same_branch else None
    publish = head is None or any(head["units"].get(u) != keys[u] for u in keys)
    return {"keys": keys, "units": units, "publish": publish,
            "baseline": tag_for(head["branch"], head["build"]) if head else None}


# -- prune -------------------------------------------------------------------------------------------

def parse_marker(body: Optional[str]) -> Optional[Dict[str, Any]]:
    if not body:
        return None
    first = body.lstrip("﻿").splitlines()[0] if body.strip() else ""
    m = MARKER_RE.match(first.strip())
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None
    if (not isinstance(data, dict) or not isinstance(data.get("branch"), str)
            or isinstance(data.get("build"), bool) or not isinstance(data.get("build"), int)):
        return None
    return data


def select_prunable(releases: Iterable[Dict[str, Any]], keep: int,
                    existing_branches: Optional[Iterable[str]] = None) -> List[str]:
    managed: Dict[str, List] = {}
    for r in releases:
        marker = parse_marker(r.get("body"))
        if marker and r.get("tag_name"):
            managed.setdefault(marker["branch"], []).append((marker["build"], r["tag_name"]))
    alive = None if existing_branches is None else set(existing_branches)
    doomed: List[str] = []
    for branch, rels in managed.items():
        rels.sort(key=lambda x: x[0], reverse=True)
        if alive is not None and branch not in alive:
            doomed.extend(t for _, t in rels)
        else:
            doomed.extend(t for _, t in rels[keep:])
    return doomed


def parse_pages(text: str) -> List[Dict[str, Any]]:
    """``gh api --paginate`` prints one JSON array per page, back to back."""
    dec, i, out = json.JSONDecoder(), 0, []
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            return out
        page, i = dec.raw_decode(text, i)
        if isinstance(page, list):
            out.extend(x for x in page if isinstance(x, dict))


def load_manifests(folder: Path) -> List[Dict[str, Any]]:
    out = []
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            out.append(data)
    return out


# -- cli ---------------------------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("slug"); p.add_argument("branch")
    p = sub.add_parser("stamp")
    p.add_argument("--number", type=int, required=True); p.add_argument("--branch", required=True)
    p.add_argument("--commit", required=True); p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("candidates")
    p.add_argument("--branch", required=True); p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("plan")
    p.add_argument("--branch", required=True); p.add_argument("--manifests", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True); p.add_argument("--repo-root", type=Path)
    p.add_argument("--github-output", type=Path)
    p.add_argument("--force-publish", action="store_true")
    p = sub.add_parser("assemble")
    p.add_argument("--built", type=Path, required=True); p.add_argument("--out", type=Path, required=True)
    p.add_argument("--reuse", type=Path)
    p.add_argument("--repo", required=True); p.add_argument("--branch", required=True)
    p.add_argument("--build", type=int, required=True); p.add_argument("--commit", required=True)
    p.add_argument("--built-at"); p.add_argument("--repo-root", type=Path)
    p = sub.add_parser("prune")
    p.add_argument("--keep", type=int, required=True); p.add_argument("--branches-file", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "slug":
            print(slug(a.branch))
        elif a.cmd == "stamp":
            stamp(a.number, a.branch, a.commit, a.out)
        elif a.cmd == "candidates":
            for tag in candidates(parse_pages(sys.stdin.read()), a.branch, a.limit):
                print(tag)
        elif a.cmd == "plan":
            root = a.repo_root or Path(__file__).resolve().parent.parent
            result = plan(load_manifests(a.manifests), a.branch, root)
            if a.force_publish:
                result["publish"] = True
            write_json(a.out, result)
            lines = [f"build_{u}={'true' if v['build'] else 'false'}" for u, v in result["units"].items()]
            lines.append(f"publish={'true' if result['publish'] else 'false'}")
            print("\n".join(lines))
            for u, v in result["units"].items():
                print(f"  {u:8} {'BUILD' if v['build'] else 'reuse ' + str(v['reuse'])}", file=sys.stderr)
            if a.github_output:
                with open(a.github_output, "a", encoding="utf-8", newline="\n") as f:
                    f.write("\n".join(lines) + "\n")
        elif a.cmd == "assemble":
            assemble(a.built, a.out, a.repo, a.branch, a.build, a.commit, a.built_at, a.repo_root, a.reuse)
            print(tag_for(a.branch, a.build))
        else:
            branches = None
            if a.branches_file:
                branches = [l.strip() for l in a.branches_file.read_text(encoding="utf-8").splitlines() if l.strip()]
            for tag in select_prunable(parse_pages(sys.stdin.read()), a.keep, branches):
                print(tag)
    except ReleaseError as e:
        print(f"make_release: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
