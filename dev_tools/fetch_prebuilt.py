"""Download the prebuilt native files into ``resources/`` so a fresh clone runs.

The repo holds the sources of the RaTeX DLL, the web host and the chemistry editor bundle; the GitHub workflow
``.github/workflows/build.yml`` builds them and publishes every build as a release ``build-<branch>-<N>`` whose
``manifest.json`` lists the packs. This script takes the newest build of your branch (else main) and unpacks the packs
that belong in ``resources/``:

    python dev_tools/fetch_prebuilt.py              # branch you are on, else main
    python dev_tools/fetch_prebuilt.py --force      # replace what is already there
    python dev_tools/fetch_prebuilt.py --branch main --repo owner/name

Installs ``resources/native/quick_notes_ratex_bridge.dll``, the web host folder ``resources/native/webhost/`` and
``resources/web/``. Needs the ``gh`` CLI for a private repo (``gh auth login``); a public one works with plain Python.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "resources"
#: The packs that live under ``resources/`` (the rest is the app itself, which you run from source).
WANTED = ("equations", "host", "host-runtime", "web")
REQUIRED = (RESOURCES / "native" / "webhost" / "QuickNotes.WebHost.exe", RESOURCES / "web" / "index.html")
MARKER_RE = re.compile(r"^<!-- quicknotes-release: (\{.*\}) -->$")


def _git(*args: str) -> Optional[str]:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip() or None


def default_repo() -> Optional[str]:
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", _git("remote", "get-url", "origin") or "")
    return match.group(1) if match else None


def newest_tag(releases: List[Dict[str, Any]], branch: str) -> Optional[str]:
    best = None
    for r in releases:
        if r.get("draft") or not r.get("tag_name"):
            continue
        first = (r.get("body") or "").strip().splitlines()[:1]
        m = MARKER_RE.match(first[0].strip()) if first else None
        if not m:
            continue
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        if data.get("branch") == branch and isinstance(data.get("build"), int) and (best is None or data["build"] > best[0]):
            best = (data["build"], r["tag_name"])
    return best[1] if best else None


# -- network (replaceable in tests) --------------------------------------------------------------

def _list_releases(repo: str) -> List[Dict[str, Any]]:
    if shutil.which("gh"):
        done = subprocess.run(["gh", "api", "--paginate", f"repos/{repo}/releases?per_page=100"],
                              capture_output=True, text=True)
        if done.returncode == 0:
            dec, i, out = json.JSONDecoder(), 0, []
            text = done.stdout
            while i < len(text):
                while i < len(text) and text[i].isspace():
                    i += 1
                if i >= len(text):
                    break
                page, i = dec.raw_decode(text, i)
                out.extend(x for x in page if isinstance(x, dict))
            return out
    try:
        with urllib.request.urlopen(f"https://api.github.com/repos/{repo}/releases?per_page=100", timeout=60) as r:
            return [x for x in json.load(r) if isinstance(x, dict)]
    except (urllib.error.URLError, OSError, ValueError):
        return []


def _download(repo: str, tag: str, name: str, folder: Path) -> Optional[Path]:
    if shutil.which("gh"):
        done = subprocess.run(["gh", "release", "download", tag, "-R", repo, "-p", name, "-D", str(folder), "--clobber"],
                              capture_output=True, text=True)
        if done.returncode == 0:
            return folder / name
    target = folder / name
    try:
        with urllib.request.urlopen(f"https://github.com/{repo}/releases/download/{tag}/{name}", timeout=120) as reply, \
                open(target, "wb") as out:
            shutil.copyfileobj(reply, out)
    except (urllib.error.URLError, OSError):
        return None
    return target


# -- install -------------------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def install_pack(zip_path: Path, install_to: str, mode: str, resources: Path = RESOURCES) -> List[str]:
    """Unpack one pack into ``resources`` (``install_to`` is install-folder relative, like ``resources/web``)."""
    parts = Path(install_to).parts
    if not parts or parts[0] != "resources" or ".." in parts:
        raise ValueError(f"unexpected install location: {install_to}")
    target = resources.joinpath(*parts[1:])
    if mode == "folder" and target.exists():
        shutil.rmtree(target)
    written = []
    with zipfile.ZipFile(zip_path) as archive:
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError(f"unsafe path in the zip: {name}")
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            written.append(str(dest.relative_to(resources)))
    return written


def fetch(repo: str, branches: List[str], resources: Path = RESOURCES,
          list_releases: Callable = _list_releases, download: Callable = _download) -> Optional[str]:
    """Install the wanted packs of the newest build; returns its tag, or ``None`` when there is none."""
    releases = list_releases(repo)
    for branch in branches:
        tag = newest_tag(releases, branch)
        if tag is None:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest_path = download(repo, tag, "manifest.json", folder)
            if manifest_path is None:
                continue
            manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
            packs = {p["id"]: p for p in manifest.get("packs", [])}
            staged = []
            for pid in WANTED:
                p = packs.get(pid)
                if p is None:
                    raise ValueError(f"{tag} has no '{pid}' pack")
                z = download(repo, tag, p["file"], folder)
                if z is None or _sha256(Path(z)) != p["sha256"]:
                    raise ValueError(f"could not download {p['file']} intact")
                staged.append((Path(z), p))
            legacy = resources / "native" / "QuickNotes.WebHost.exe"
            if legacy.exists():
                legacy.unlink()   # a pre-split single-file host; it would shadow nothing but it is dead weight
            for z, p in staged:
                install_pack(z, p["installTo"], p["mode"], resources)
        print(f"installed {tag}")
        return tag
    return None


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", help="owner/name (default: from the git remote 'origin')")
    parser.add_argument("--branch", help="whose build to take (default: the current branch, then main)")
    parser.add_argument("--force", action="store_true", help="download even if the files are already there")
    args = parser.parse_args(argv)

    if not args.force and all(p.exists() for p in REQUIRED):
        print("resources/ already has the web host and the web bundle (use --force to replace them)")
        return 0
    repo = args.repo or default_repo()
    if not repo:
        print("cannot tell the GitHub repository; pass --repo owner/name", file=sys.stderr)
        return 2
    branches = [args.branch] if args.branch else [b for b in (_git("rev-parse", "--abbrev-ref", "HEAD"), "main") if b and b != "HEAD"]
    try:
        tag = fetch(repo, list(dict.fromkeys(branches)))
    except (ValueError, OSError, zipfile.BadZipFile) as e:
        print(f"fetch_prebuilt: {e}", file=sys.stderr)
        return 1
    if tag is None:
        print(f"no build release found for {repo} (branches: {', '.join(branches)}).\n"
              "Has the 'Build binaries' workflow run yet (Actions tab)? For a private repo run `gh auth login`.\n"
              "Or build locally: native\\ratex_bridge\\build_windows.ps1 and build_webhost.ps1.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
