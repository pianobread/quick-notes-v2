"""Where the app's non-Python resources (native DLL, web host, web files) live.

In a source checkout they are in ``<project>/resources``. In an installed build the
installer downloads them as separate components into ``<install>/resources``, a SIBLING of the
``app`` folder that holds ``QuickNotes.exe``, so they can be updated without replacing the app.
The icons are part of the app's own source tree (``app/src/resources``), found by the source-checkout rule below.
(Older PyInstaller builds bundled them under ``sys._MEIPASS/resources``; that lookup stays.)

Every lookup goes through ``find()`` so each file is resolved independently: a missing web
component never hides a present DLL. Nothing here imports Qt.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import List

ENV_RESOURCES_DIR = "QUICKNOTES_RESOURCES_DIR"


def _frozen() -> bool:
    """True when running from an installed build: the PyInstaller freeze, or ``<install>/app/QuickNotes.exe`` (the launcher
    that starts the Python beside it and runs ``app/src/main.py``)."""
    return bool(getattr(sys, "frozen", False)) or Path(sys.executable).name.lower() == "quicknotes.exe"


def _source_resources() -> Path:
    return Path(__file__).resolve().parent.parent / "resources"


def _preferred_default() -> Path:
    """Where resources are expected when nothing exists yet (used for error messages)."""
    if _frozen():
        return Path(sys.executable).parent.parent / "resources"
    return _source_resources()


def candidate_dirs() -> List[Path]:
    """Resource folders to search, best first, without duplicates."""
    out: List[Path] = []
    env = os.environ.get(ENV_RESOURCES_DIR)
    if env:
        out.append(Path(env))
    if _frozen():
        exe_dir = Path(sys.executable).parent
        out.append(exe_dir.parent / "resources")   # installed layout: <install>/app + <install>/resources
        out.append(exe_dir / "resources")
        meipass = getattr(sys, "_MEIPASS", None)
        out.append((Path(meipass) if meipass else exe_dir / "_internal") / "resources")
    out.append(_source_resources())
    seen = set()
    unique: List[Path] = []
    for p in out:
        key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def resources_dir() -> Path:
    """The first candidate that is a directory, else the preferred default."""
    for cand in candidate_dirs():
        if cand.is_dir():
            return cand
    return _preferred_default()


def find(*parts: str) -> Path:
    """``<resources>/<parts>`` from the first candidate where it exists; when none has it, the
    path under the preferred default so error messages still point somewhere sensible."""
    for cand in candidate_dirs():
        path = cand.joinpath(*parts)
        if path.exists():
            return path
    return _preferred_default().joinpath(*parts)
