"""Which build of Quick Notes this is.

Launching a second copy only brings the already-running one to the front (see
``utils/activation.py``), which is easy to mistake for the new build starting. Each running
copy therefore tells a later launch which build it is, and the launcher warns when they differ.

**Raise ``BUILD_NUMBER`` (and the label) with every shipped build.**
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

BUILD_NUMBER = 6
BUILD_LABEL = "update 6"


def app_folder() -> str:
    return str(Path(sys.argv[0] if getattr(sys, "frozen", False) else __file__).resolve().parent
               if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent)


def current() -> Dict[str, Any]:
    return {"number": BUILD_NUMBER, "label": BUILD_LABEL, "path": app_folder(), "pid": os.getpid()}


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
