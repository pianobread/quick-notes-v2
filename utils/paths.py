r"""Filesystem locations for Quick Notes data.

Layout (one self-contained *profile folder* per profile)::

    %USERPROFILE%\QuickNotes\
        root.json                 optional override: {"root": "D:\\somewhere"}
        profiles\
            prod\                 production (default profile)
                identity.json     store identity
                state.json        clean-shutdown flag, last known-good counts
                instance.lock     single-instance lock
                db\notes.db
                config\settings.json
                backups\          verified snapshots
                quarantine\       suspect files, copied intact
                recovered\        text that could not be saved
                logs\
            dev\ , test\          separate stores, separate locks

The root deliberately lives in the user profile, NOT under AppData: Microsoft
Store Python silently redirects AppData to a private per-package folder, which
split the data between launch modes and ties it to the Python package's life.

Overrides, strongest first:

* ``QUICKNOTES_DATA_DIR``: use exactly this folder as the profile folder.
* ``root.json`` inside ``%USERPROFILE%\QuickNotes``: move the whole root.
* ``QUICKNOTES_PROFILE``: ``prod`` (default), ``dev``, ``test`` ...
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

APP_NAME = "QuickNotes"
PROFILE_ENV = "QUICKNOTES_PROFILE"
DATA_DIR_ENV = "QUICKNOTES_DATA_DIR"
ROOT_OVERRIDE_FILE = "root.json"


def get_profile() -> str:
    raw = (os.environ.get(PROFILE_ENV) or "prod").strip().lower()
    cleaned = re.sub(r"[^a-z0-9_-]", "", raw)
    return cleaned or "prod"


def default_root() -> Path:
    """The fixed, well-known root (before any root.json override)."""
    return Path.home() / APP_NAME


def get_root_dir() -> Path:
    base = default_root()
    pointer = base / ROOT_OVERRIDE_FILE
    try:
        data = json.loads(pointer.read_text(encoding="utf-8"))
        target = Path(str(data["root"]))
        if target.is_absolute():
            return target
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return base


def get_app_data_dir() -> Path:
    """The profile folder: everything for one profile lives under it."""
    override = os.environ.get(DATA_DIR_ENV)
    app_dir = Path(override) if override else get_root_dir() / "profiles" / get_profile()
    app_dir.mkdir(parents=True, exist_ok=True)
    return app_dir


def _sub(name: str) -> Path:
    path = get_app_data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_database_path() -> Path:
    return _sub("db") / "notes.db"


def get_settings_path() -> Path:
    return _sub("config") / "settings.json"


def get_log_path() -> Path:
    return _sub("logs") / "quicknotes.log"


def get_instance_lock_path() -> Path:
    return get_app_data_dir() / "instance.lock"


def get_backups_dir() -> Path:
    return _sub("backups")


def get_classifier_dir() -> Path:
    """Highlight-model training: the review file (it holds note text), trained models and
    which one is active. See classify/training/."""
    return _sub("classifier")


def get_assets_dir() -> Path:
    """Root of the content-addressed asset store (see storage/asset_store.py)."""
    return _sub("assets")


def get_quarantine_dir() -> Path:
    return _sub("quarantine")


def get_recovered_dir() -> Path:
    return _sub("recovered")


def get_google_client_path() -> Path:
    """Where the user's own Google OAuth client file goes (shared by profiles)."""
    return get_root_dir() / "google_client.json"


def get_offsite_config_path() -> Path:
    return _sub("config") / "offsite.json"


def get_google_token_path() -> Path:
    return _sub("config") / "google_token.json"
