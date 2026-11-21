"""``main.py --diagnose <file>``: say what this build is and what it can find, then exit.

Runs before Qt starts and before the instance guard is taken, so it is safe to run next to a
live copy. CI uses it to smoke-test the frozen exe (the freeze is not worth shipping if it
cannot see its own resources), and support can ask a user for the file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from utils import build_info, resources
from utils.paths import get_profile


def _imports(*names: str) -> Dict[str, Any]:
    """Whether each third-party module imports. CI fails the build when one does not: this is what proves the downloaded
    dependency files are complete."""
    import importlib

    out: Dict[str, Any] = {}
    for name in names:
        try:
            importlib.import_module(name)
            out[name] = True
        except Exception as e:  # any failure, including a missing DLL, means the install is incomplete
            out[name] = f"{type(e).__name__}: {e}"
    return out


def collect() -> Dict[str, Any]:
    # Imported here, not at module level: these pull in ctypes/subprocess helpers the
    # diagnose path should not depend on at import time.
    from equations.ratex_bridge import default_dll_path
    from utils.activation import activation_name
    from webhost.client import default_command

    return {
        "build": build_info.current(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "installed_layout": resources._frozen(),
        "imports": _imports("PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "typst"),
        "executable": sys.executable,
        "python": sys.version,
        "resources_dir": str(resources.resources_dir()),
        "found": {
            "ratex_dll": default_dll_path().is_file(),
            "webhost_exe": Path(default_command()[0]).is_file(),
            "web_index": resources.find("web", "index.html").is_file(),
        },
        "activation_pipe": activation_name(get_profile()),
    }


def diagnose(path: Path) -> None:
    data = collect()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        json.dump(data, out, indent=2)
        out.write("\n")


def run_cli(argv: List[str]) -> int:
    i = argv.index("--diagnose")
    if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
        print("usage: main.py --diagnose <output.json>", file=sys.stderr)
        return 2
    diagnose(Path(argv[i + 1]))
    return 0
