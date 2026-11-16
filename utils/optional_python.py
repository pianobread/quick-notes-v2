"""Python libraries that ship as an optional component, not inside the app (the "ml" pack).

numpy, onnxruntime and tokenizers are needed only by the highlight model and its training screen. Like the
chemistry editor they are an optional download: the installer / updater puts them in ``<install>/resources/ml``
(see ``dev_tools/make_release.py``, pack ``ml``) and the app adds that folder to ``sys.path`` before importing them.
Nothing in the app depends on them: without the folder the highlights use the simple rules.

The folder is a plain ``pip install --target`` tree plus a small ``ml.json`` that says which Python it was built for.
Native extensions only load into the same interpreter ABI, so a folder built for another Python is ignored rather than
imported and crashing. Nothing here imports Qt, numpy or anything heavy.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils import resources

PACK_DIR = "ml"
MARKER = "ml.json"
ENV_DIR = "QUICKNOTES_ML_DIR"


def python_tag(version=None) -> str:
    v = version or sys.version_info
    return f"cp{v[0]}{v[1]}"


def read_marker(folder: Path) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads((folder / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def compatible(folder: Path, version=None, platform: Optional[str] = None) -> bool:
    """True when ``folder`` holds a pack built for this Python and platform."""
    m = read_marker(folder)
    if not m or m.get("python") != python_tag(version):
        return False
    return m.get("platform") in (None, platform or sys.platform)


def candidates() -> List[Path]:
    out: List[Path] = []
    env = os.environ.get(ENV_DIR)
    if env:
        out.append(Path(env))
    out.extend(c / PACK_DIR for c in resources.candidate_dirs())
    return out


def find_pack() -> Optional[Path]:
    for c in candidates():
        if c.is_dir() and compatible(c):
            return c
    return None


def activate() -> Optional[Path]:
    """Put the pack on ``sys.path`` (once) and return its folder, or None when it is not installed.

    It goes at the END of the path so a library the app itself carries (a source checkout with numpy installed) wins;
    the pack only fills a gap."""
    folder = find_pack()
    if folder is None:
        return None
    entry = str(folder)
    if entry not in sys.path:
        sys.path.append(entry)
        try:
            import importlib
            importlib.invalidate_caches()
        except Exception:  # noqa: BLE001
            pass
    return folder


def describe() -> Dict[str, Any]:
    """For ``--diagnose``: where the pack is and what it holds."""
    folder = find_pack()
    return {"folder": str(folder) if folder else None, "marker": read_marker(folder) if folder else None}
