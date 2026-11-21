"""Which build of Quick Notes this is.

Launching a second copy only brings the already-running one to the front (see
``utils/activation.py``), which is easy to mistake for the new build starting. Each running
copy therefore tells a later launch which build it is, and the launcher warns when they differ.

CI stamps the number: the release workflow writes ``build_info.json`` (``number``, ``label``,
``branch``, ``commit``) into the project root (``app/src`` in an installed build, beside ``utils``), and it wins over
the constants below. **The constants are only
the fallback for a plain source checkout; raise them by hand there if you need to tell checkouts
apart.** A missing or malformed stamp is ignored, never an error.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

BUILD_NUMBER = 6
BUILD_LABEL = "update 6"
BUILD_BRANCH: Optional[str] = None
BUILD_COMMIT: Optional[str] = None

STAMP_PATH = Path(__file__).resolve().parent.parent / "build_info.json"


def load_stamp(path: Path) -> Optional[Dict[str, Any]]:
    """Read a CI build stamp. ``None`` for anything that is not a valid one.

    Valid means a JSON object with an int ``number`` >= 0 (``True`` is not a number) and a str
    ``label``; ``branch`` and ``commit`` are kept only when they are strings. This runs at import
    time, so it must never raise: a broken stamp must not stop the app from starting.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    number, label = data.get("number"), data.get("label")
    if isinstance(number, bool) or not isinstance(number, int) or number < 0:
        return None
    if not isinstance(label, str):
        return None
    stamp: Dict[str, Any] = {"number": number, "label": label}
    for key in ("branch", "commit"):
        if isinstance(data.get(key), str):
            stamp[key] = data[key]
    return stamp


_stamp = load_stamp(STAMP_PATH)
if _stamp:
    BUILD_NUMBER = _stamp["number"]
    BUILD_LABEL = _stamp["label"]
    BUILD_BRANCH = _stamp.get("branch")
    BUILD_COMMIT = _stamp.get("commit")


def app_folder() -> str:
    """The folder the running copy lives in (used to tell two installed copies apart)."""
    if getattr(sys, "frozen", False):
        return str(Path(sys.argv[0]).resolve().parent)
    return str(Path(__file__).resolve().parent.parent)


def current() -> Dict[str, Any]:
    info: Dict[str, Any] = {"number": BUILD_NUMBER, "label": BUILD_LABEL, "path": app_folder(), "pid": os.getpid()}
    if BUILD_BRANCH:
        info["branch"] = BUILD_BRANCH
    if BUILD_COMMIT:
        info["commit"] = BUILD_COMMIT
    return info


def _same_folder(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def mismatch_message(running: Optional[Dict[str, Any]], ours: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """What to tell the user when the copy that was already running is not this build.

    ``running`` is what the running copy reported, or ``None`` when it did not report anything
    (a build from before this check existed, so older than any that does). Returns ``None`` when
    it is the same build in the same folder: nothing to warn about.
    """
    ours = ours or current()
    here = f"this copy ({ours['label']}, in {ours['path']})"
    how_to = ("\n\nTo use this copy: right-click the Quick Notes icon in the system tray, choose "
              "\"Quit Quick Notes\", then start it again.")
    if not running:
        return ("Quick Notes was already running, so its window was brought forward instead of "
                f"starting {here}.\n\nThe running copy is an older build (it does not report a "
                "version)." + how_to)
    number = running.get("number")
    where = running.get("path") or "an unknown folder"
    label = running.get("label") or f"build {number}"
    if isinstance(number, int) and number == ours["number"] and _same_folder(where, ours["path"]):
        return None
    if isinstance(number, int) and number < ours["number"]:
        kind = "an older build"
    elif isinstance(number, int) and number > ours["number"]:
        kind = "a NEWER build"
    else:
        kind = "a different copy"
    return (f"Quick Notes was already running, so its window was brought forward instead of "
            f"starting {here}.\n\nThe running copy is {kind} ({label}, in {where})." + how_to)
