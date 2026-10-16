"""Filesystem locations for application data.

Phase 0 keeps the historical location (``%APPDATA%\\QuickNotes``) so existing
notes are found, and adds two explicit controls so that development and test
runs can be kept away from production data:

* ``QUICKNOTES_DATA_DIR``: use exactly this folder.
* ``QUICKNOTES_PROFILE``: ``prod`` (default), ``dev``, ``test`` ... A
  non-``prod`` profile without an explicit data dir gets its own folder
  (``QuickNotes-<profile>``) and its own single-instance guard.

Moving the production folder out of AppData is a later phase (it needs the
legacy-data import so nothing appears to vanish).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

APP_NAME = "QuickNotes"
PROFILE_ENV = "QUICKNOTES_PROFILE"
DATA_DIR_ENV = "QUICKNOTES_DATA_DIR"


def get_profile() -> str:
    raw = (os.environ.get(PROFILE_ENV) or "prod").strip().lower()
    cleaned = re.sub(r"[^a-z0-9_-]", "", raw)
    return cleaned or "prod"


def get_app_data_dir() -> Path:
    """Return the directory Quick Notes should store its data in."""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        app_dir = Path(override)
    else:
        profile = get_profile()
        folder = APP_NAME if profile == "prod" else f"{APP_NAME}-{profile}"
        if sys.platform == "win32":
            base = os.environ.get("APPDATA")
            if not base:
                base = str(Path.home() / "AppData" / "Roaming")
            app_dir = Path(base) / folder
        else:
            app_dir = Path.home() / f".{folder.lower()}"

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


def get_instance_lock_path() -> Path:
    return get_app_data_dir() / "instance.lock"


def get_backups_dir() -> Path:
    path = get_app_data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_quarantine_dir() -> Path:
    path = get_app_data_dir() / "quarantine"
    path.mkdir(parents=True, exist_ok=True)
    return path
