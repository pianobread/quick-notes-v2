"""The application icon: window, taskbar, tray and every dialog.

The artwork lives in ``resources/app-icon/`` (see the README there): one PNG per size, drawn separately
for small and large sizes, so Qt picks the right drawing for each place instead of scaling one picture.
The files are found through ``utils.resources`` so the same call works from a source checkout and from
the installed build (where the icons are bundled inside the app folder).

Loading is built from the PNGs, not the ``.ico``, so it does not depend on Qt's ``.ico`` image plugin
being present in a frozen build. A missing or unreadable folder returns ``None``; the caller keeps its
fallback icon, so a damaged install never leaves the app without one or stops it from starting.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from PySide6.QtGui import QIcon

from utils import resources

logger = logging.getLogger(__name__)

_NAME = re.compile(r"^quick-notes-(\d+)\.png$")


def load_app_icon() -> Optional[QIcon]:
    """The multi-size application icon, or ``None`` when its files are not there."""
    try:
        folder = resources.find("app-icon", "png")
        if not folder.is_dir():
            return None
        icon = QIcon()
        for path in sorted(folder.iterdir()):
            if _NAME.match(path.name):
                icon.addFile(str(path))
        return None if icon.isNull() else icon
    except OSError:
        logger.exception("Could not read the application icon files")
        return None
