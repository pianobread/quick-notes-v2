"""Turn CI build artifacts into one immutable, per-build GitHub release.

Used by ``.github/workflows/release.yml`` (stdlib only, Python 3.10+). The installer and the updater
(``setup/``) read what this writes, so ``manifest.json`` below is a contract: do not rename or
restructure its fields without bumping ``FORMAT`` and teaching ``setup/`` about both.

    make_release.py slug BRANCH
    make_release.py stamp --number N --branch B --commit SHA --out FILE
    make_release.py assemble --built DIR --out DIR --repo owner/name --branch B --build N --commit SHA
    make_release.py prune --keep N [--branches-file FILE] < releases.json

Why one release per build (``build-<branch-slug>-<N>``) and not the old rolling ``prebuilt-<branch>``:
the updater has to offer *versions*, newest first, per branch. A rolling release has exactly one.
Why per-pack zips: a build that only touched the web editor should not make users download
the whole app again (see ``inputsHash``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

FORMAT = 1
MARKER_PREFIX = "<!-- quicknotes-release: "
MARKER_RE = re.compile(r"^<!-- quicknotes-release: (\{.*\}) -->$")

GROUPS = {"editors": {"title": "Chemistry and diagram editors", "default": True}}

# id, title, source dir (under --built), installTo, mode, required, group
PACKS = [
    {"id": "core", "title": "Quick Notes", "source": "app", "installTo": "app", "mode": "folder",
     "required": True, "group": None, "must_contain": "QuickNotes.exe"},
    {"id": "equations", "title": "Equation engine", "source": "ratex-dll", "installTo": "resources/native",
     "mode": "files", "required": True, "group": None, "must_contain": "quick_notes_ratex_bridge.dll"},
    {"id": "host", "title": "Web editor host", "source": "webhost-exe", "installTo": "resources/native",
     "mode": "files", "required": False, "group": "editors", "must_contain": "QuickNotes.WebHost.exe"},
    {"id": "web", "title": "Chemistry and diagram editors", "source": "webui-dist", "installTo": "resources/web",
     "mode": "folder", "required": False, "group": "editors", "must_contain": "index.html"},
    {"id": "updater", "title": "Quick Notes updater", "source": "updater", "installTo": "updater",
     "mode": "files", "required": True, "group": None, "must_contain": "QuickNotesUpdater.exe"},
]

#: What each pack is built from (repo-relative) and the toolchain it is built with. A change
#: to either changes ``inputsHash``; the updater skips packs whose hash did not change.
INPUT_PATHS = {
    "core": ["main.py", "app", "ui", "storage", "equations", "models", "pdfexport", "shortcuts", "utils",
            "webhost", "requirements.txt", "packaging", "resources/icons"],
    "equations": ["native/ratex_bridge"],
    "host": ["native/webhost"],
    "web": ["webui"],
    "updater": ["setup"],
}
TOOLCHAIN = {
    "core": "python-3.12 pyside6-6.11.2 pyinstaller",
    "equations": "rust-1.97.0",
    "host": "dotnet-8",
    "web": "node-20",
    "updater": "dotnet-8",
}

REQUIREMENTS = [{"id": "vcredist", "needs": ["core"]}, {"id": "webview2", "needs": ["host"]}]
#: Files the installer ships next to itself; copied unchanged into the release.
INSTALLER_FILES = ("QuickNotesSetup.exe", "installer.config.json")
ZIP_TIME = (1980, 1, 1, 0, 0, 0)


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


def stamp(number: int, branch: str, commit: str, out: Path) -> None:
    write_json(out, {"number": number, "label": f"{branch} build {number}", "branch": branch, "commit": commit})


# -- zips ---------------------------------------------------------------------------------------

def _files_under(src: Path) -> List[Path]:
    root = src.resolve()
    out = []
    for p in sorted(src.rglob("*")):
        if p.is_symlink():
            raise ReleaseError(f"refusing to include a symlink: {p}")
        if p.is_dir():
            continue
        if root not in p.resolve().parents:
            raise ReleaseError(f"path escapes the source folder: {p}")
        out.append(p)
    return out


def make_zip(src: Path, target: Path) -> int:
    """Deterministic zip of ``src``'s contents at the zip root. Returns the uncompressed size."""
    total = 0
    entries = sorted((p.relative_to(src).as_posix(), p) for p in _files_under(src))
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name, p in entries:
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            data = p.read_bytes()
            total += len(data)
            zf.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return total


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# -- inputs hash ----------------------------------------------------------------------------------

def inputs_hash(pack: str, repo_root: Path) -> str:
    paths = INPUT_PATHS[pack]
    try:
        done = subprocess.run(["git", "ls-files", "-s", "--", *paths], cwd=repo_root,
                              capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as e:
        raise ReleaseError(f"cannot hash the inputs of pack '{pack}': git failed in {repo_root}: {e}") from e
    lines = []
    for raw in done.stdout.splitlines():
        meta, _, path = raw.partition("\t")
        fields = meta.split()
        if len(fields) < 3 or not path:
            continue
        lines.append((path, fields[1]))
    if not lines:
        raise ReleaseError(f"no tracked files for pack '{pack}' under {paths}; refusing a constant hash")
    h = hashlib.sha256()
    for path, blob in sorted(lines):
        h.update(f"{path}\0{blob}\n".encode("utf-8"))
    h.update(f"toolchain\0{TOOLCHAIN[pack]}\n".encode("utf-8"))
    return h.hexdigest()


# -- assemble --------------------------------------------------------------------------------------

def assemble(built: Path, out: Path, repo: str, branch: str, build: int, commit: str,
             built_at: Optional[str] = None, repo_root: Optional[Path] = None) -> Dict[str, Any]:
    repo_root = repo_root or Path(__file__).resolve().parent.parent
    built_at = built_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for name in INSTALLER_FILES:
        if not (built / "installer" / name).is_file():
            raise ReleaseError(f"missing input: {built / 'installer' / name}")
    for c in PACKS:
        src = built / c["source"]
        if not src.is_dir():
            raise ReleaseError(f"missing input folder for pack '{c['id']}': {src}")
        if not (src / c["must_contain"]).is_file():
            raise ReleaseError(f"'{c['id']}' pack is incomplete: {c['must_contain']} not found in {src}")
    out.mkdir(parents=True, exist_ok=True)

    items = []
    for c in PACKS:
        zip_name = f"{c['id']}-{build}.zip"
        installed = make_zip(built / c["source"], out / zip_name)
        item: Dict[str, Any] = {
            "id": c["id"], "title": c["title"], "file": zip_name,
            "size": (out / zip_name).stat().st_size, "sha256": sha256_file(out / zip_name),
            "installedSize": installed, "inputsHash": inputs_hash(c["id"], repo_root),
            "installTo": c["installTo"], "mode": c["mode"], "required": c["required"],
        }
        if c["group"]:
            item["group"] = c["group"]
        items.append(item)

    manifest = {
        "format": FORMAT, "repository": repo, "branch": branch, "build": build, "commit": commit,
        "builtAt": built_at, "label": f"{branch} build {build}", "groups": GROUPS,
        "packs": items, "requirements": REQUIREMENTS,
    }
    write_json(out / "manifest.json", manifest)
    for name in INSTALLER_FILES:
        (out / name).write_bytes((built / "installer" / name).read_bytes())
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
            f"| Pack | Download |\n|---|---|\n{rows}\n\n"
            "Install with `QuickNotesSetup.exe`; update with the Quick Notes updater.\n")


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


# -- cli ---------------------------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("slug"); p.add_argument("branch")
    p = sub.add_parser("stamp")
    p.add_argument("--number", type=int, required=True); p.add_argument("--branch", required=True)
    p.add_argument("--commit", required=True); p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("assemble")
    p.add_argument("--built", type=Path, required=True); p.add_argument("--out", type=Path, required=True)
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
        elif a.cmd == "assemble":
            assemble(a.built, a.out, a.repo, a.branch, a.build, a.commit, a.built_at, a.repo_root)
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
