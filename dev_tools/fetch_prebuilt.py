"""Download the prebuilt native files into ``resources/`` so a fresh clone runs.

The repo holds the sources of the RaTeX DLL, the web host and the chemistry editor bundle; the
GitHub workflow ``.github/workflows/build.yml`` builds them and attaches them to a rolling release
``prebuilt-<branch>``. This script fetches that zip:

    python dev_tools/fetch_prebuilt.py              # branch you are on, else main
    python dev_tools/fetch_prebuilt.py --force      # replace what is already there
    python dev_tools/fetch_prebuilt.py --branch main --repo owner/name

Installs ``resources/native/quick_notes_ratex_bridge.dll``, ``resources/native/QuickNotes.WebHost.exe``
and ``resources/web/``. Needs the ``gh`` CLI for a private repo (``gh auth login``); a public one
works with plain Python.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
RESOURCES = ROOT / "resources"
ASSET = "quicknotes-prebuilt.zip"
#: What the zip may contain; anything else is ignored (and a path that escapes is an error).
ALLOWED = ("native/quick_notes_ratex_bridge.dll", "native/QuickNotes.WebHost.exe", "web/")
REQUIRED = (RESOURCES / "native" / "QuickNotes.WebHost.exe", RESOURCES / "web" / "index.html")


def _git(*args: str) -> Optional[str]:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip() or None


def default_repo() -> Optional[str]:
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", _git("remote", "get-url", "origin") or "")
    return match.group(1) if match else None


def tag_for(branch: str) -> str:
    return "prebuilt-" + branch.replace("/", "-")


def _download_with_gh(repo: str, tag: str, folder: Path) -> Optional[Path]:
    if not shutil.which("gh"):
        return None
    done = subprocess.run(["gh", "release", "download", tag, "-R", repo, "-p", ASSET, "-D", str(folder), "--clobber"],
                          capture_output=True, text=True)
    return folder / ASSET if done.returncode == 0 else None


def _download_public(repo: str, tag: str, folder: Path) -> Optional[Path]:
    url = f"https://github.com/{repo}/releases/download/{tag}/{ASSET}"
    target = folder / ASSET
    try:
        with urllib.request.urlopen(url, timeout=60) as reply, open(target, "wb") as out:
            shutil.copyfileobj(reply, out)
    except (urllib.error.URLError, OSError):
        return None
    return target


def download(repo: str, branches: list, folder: Path) -> Optional[Path]:
    for branch in branches:
        tag = tag_for(branch)
        for fetch in (_download_with_gh, _download_public):
            zip_path = fetch(repo, tag, folder)
            if zip_path is not None:
                print(f"downloaded {tag}")
                return zip_path
    return None


def install(zip_path: Path, resources: Path = RESOURCES) -> list:
    """Unpack the zip into ``resources`` (the web folder is replaced as a whole). Returns what was written."""
    written = []
    with zipfile.ZipFile(zip_path) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/")]
        for name in names:
            if Path(name).is_absolute() or ".." in Path(name).parts:
                raise ValueError(f"unsafe path in the zip: {name}")
        wanted = [n for n in names if n.startswith(ALLOWED)]
        if any(n.startswith("web/") for n in wanted) and (resources / "web").exists():
            shutil.rmtree(resources / "web")
        for name in wanted:
            target = resources / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            written.append(name)
    return written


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
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = download(repo, list(dict.fromkeys(branches)), Path(tmp))
        if zip_path is None:
            print(f"no prebuilt release found for {repo} ({', '.join(tag_for(b) for b in branches)}).\n"
                  "Has the 'Build binaries' workflow run yet (Actions tab)? For a private repo run `gh auth login`.\n"
                  "Or build locally: native\\ratex_bridge\\build_windows.ps1 and build_webhost.ps1.", file=sys.stderr)
            return 1
        written = install(zip_path)
    print(f"installed {len(written)} files into {RESOURCES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
