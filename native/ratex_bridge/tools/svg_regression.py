#!/usr/bin/env python3
"""Prove that the fork does not change rendering.

Builds ``svg_dump`` twice -- against the pristine crates.io ratex 0.1.14 and
against the forked crates in ../vendor -- renders every line of a corpus in
display and text style with both, and compares the SVG byte for byte.

    python tools/svg_regression.py [corpus.txt]

Exit status 0 = identical output for every equation (parse errors included).
"""
from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE = HERE.parent

BASELINE_TOML = """[package]
name = "baseline-svg-dump"
version = "0.1.0"
edition = "2021"
[[bin]]
name = "svg_dump"
path = "svg_dump.rs"
[dependencies]
ratex-parser = "=0.1.14"
ratex-layout = "=0.1.14"
ratex-svg = { version = "=0.1.14", features = ["standalone", "embed-fonts"] }
ratex-types = "=0.1.14"
"""


def run(cmd, **kw):
    print("+", " ".join(map(str, cmd)))
    subprocess.run(cmd, check=True, **kw)


def main() -> int:
    corpus = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "corpus.txt").resolve()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        base = tmp / "baseline"
        base.mkdir()
        (base / "Cargo.toml").write_text(BASELINE_TOML)
        shutil.copy(BRIDGE / "src" / "bin" / "svg_dump.rs", base / "svg_dump.rs")
        base_env = {**os.environ, "CARGO_TARGET_DIR": str(base / "target")}
        run(["cargo", "build", "--release"], cwd=base, env=base_env)
        run(["cargo", "build", "--release", "--bin", "svg_dump"], cwd=BRIDGE)
        exe = "svg_dump.exe" if os.name == "nt" else "svg_dump"
        base_exe = base / "target" / "release" / exe
        target = Path(os.environ.get("CARGO_TARGET_DIR", BRIDGE / "target"))
        fork_exe = target / "release" / exe
        run([str(base_exe), str(corpus), str(tmp / "out_base")])
        run([str(fork_exe), str(corpus), str(tmp / "out_fork")])
        cmp = filecmp.dircmp(tmp / "out_base", tmp / "out_fork")
        files = sorted(os.listdir(tmp / "out_base"))
        diff = [f for f in files if not filecmp.cmp(tmp / "out_base" / f, tmp / "out_fork" / f, shallow=False)]
        missing = set(cmp.left_only) | set(cmp.right_only)
        print(f"{len(files)} outputs compared, {len(diff)} differ, {len(missing)} missing")
        for f in diff[:20]:
            print("DIFF", f)
        return 1 if diff or missing else 0


if __name__ == "__main__":
    sys.exit(main())
