"""Filesystem locations for application data, following normal Windows
conventions (per-user %APPDATA%), with a sane fallback for other
platforms so the non-UI parts of the app can be developed and tested
anywhere.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "QuickNotes"


def get_app_data_dir() -> Path:
    """Return the directory Quick Notes should store its data in.

    On Windows this is %APPDATA%\\QuickNotes. On other platforms (used
    during development/testing) it falls back to ~/.quicknotes so the
    application logic can run without a Windows environment.
    """
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if not base:
            base = str(Path.home() / "AppData" / "Roaming")
        app_dir = Path(base) / APP_NAME
    else:
        app_dir = Path.home() / f".{APP_NAME.lower()}"

    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir


def get_database_path() -> Path:
    return get_app_data_dir() / "notes.db"


def get_settings_path() -> Path:
    return get_app_data_dir() / "settings.json"


def get_log_path() -> Path:
    logs_dir = get_app_data_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir / "quicknotes.log"
