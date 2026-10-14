#!/usr/bin/env python3
"""Create ``vendor/ratex-parser`` and ``vendor/ratex-layout`` (the forked crates).

* downloads the pristine 0.1.14 crates from static.crates.io,
* verifies their SHA-256,
* unpacks them into ./vendor/<crate>/,
* applies ./ratex-fork.patch (source ranges + layout tree).

Usage:  python vendor_ratex.py [--force]

Needs ``git`` (``git apply`` works outside a repository) or GNU ``patch``.
The other seven ratex-* crates are not vendored; Cargo fetches them.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

VERSION = "0.1.14"
CRATES = {
    "ratex-parser": "079ec2e7ac6bc76137a6de093a173d1f901139a51318589ab9ce17139c21a6f0",
    "ratex-layout": "1792738e2e36683cd20de742296a5233759565efc8cd03831064a0ccfb1fe0f7",
}
HERE = Path(__file__).resolve().parent
VENDOR = HERE / "vendor"
PATCH = HERE / "ratex-fork.patch"
MARKER = VENDOR / ".ratex-fork-applied"


def fetch(name: str) -> bytes:
    url = f"https://static.crates.io/crates/{name}/{name}-{VERSION}.crate"
    print(f"download {url}")
    with urllib.request.urlopen(url, timeout=60) as resp:
        data = resp.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != CRATES[name]:
        raise SystemExit(f"SHA-256 mismatch for {name}: {digest} != {CRATES[name]}")
    return data


def unpack(name: str, data: bytes) -> None:
    dest = VENDOR / name
    if dest.exists():
        shutil.rmtree(dest)
    prefix = f"{name}-{VERSION}/"
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            if not member.name.startswith(prefix):
                raise SystemExit(f"unexpected path in {name}: {member.name}")
            rel = member.name[len(prefix):]
            if not rel or rel.startswith("/") or ".." in Path(rel).parts:
                continue
            target = dest / rel
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(tar.extractfile(member).read())
    # Cargo.lock inside a dependency is ignored by cargo, and not part of the patch.


def apply_patch() -> None:
    if shutil.which("git"):
        cmd = ["git", "apply", "-p1", "--whitespace=nowarn", str(PATCH)]
    elif shutil.which("patch"):
        cmd = ["patch", "-p1", "-i", str(PATCH)]
    else:
        raise SystemExit("neither 'git' nor 'patch' found on PATH")
    print("apply", " ".join(cmd))
    subprocess.run(cmd, cwd=VENDOR, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="re-download and re-apply")
    args = ap.parse_args()
    if MARKER.exists() and not args.force:
        print("vendor/ already contains the patched crates (use --force to redo).")
        return 0
    VENDOR.mkdir(exist_ok=True)
    for name in CRATES:
        unpack(name, fetch(name))
    apply_patch()
    MARKER.write_text(f"ratex-fork.patch applied to {', '.join(CRATES)} {VERSION}\n")
    print("done: vendor/ratex-parser and vendor/ratex-layout are patched.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
