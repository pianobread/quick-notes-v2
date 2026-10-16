"""Startup diagnostics: record which files this process really uses.

The data-loss investigation could not be closed because the app never
logged which physical database each launch opened. Logging the configured
path is not enough on Windows: Microsoft Store Python redirects AppData
writes to a private ``LocalCache`` copy, so two processes can log the same
path and open different files. This module records the facts that tell
those cases apart.
"""
from __future__ import annotations

import json
import logging
import os
import platform
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from storage.safety import inspect_database_file
from utils import paths

logger = logging.getLogger(__name__)

APP_VERSION = os.environ.get("QUICKNOTES_VERSION", "unversioned")

_APPMODEL_ERROR_NO_PACKAGE = 15700
_ERROR_INSUFFICIENT_BUFFER = 122


def run_mode() -> str:
    if getattr(sys, "frozen", False):
        return "frozen"
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        return "venv"
    return "plain-python"


def package_full_name() -> Optional[str]:
    """Windows package identity of this process, or None if it has none.

    A process with package identity (Microsoft Store Python) gets its
    AppData writes redirected.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        length = ctypes.c_uint32(0)
        rc = kernel32.GetCurrentPackageFullName(ctypes.byref(length), None)
        if rc == _APPMODEL_ERROR_NO_PACKAGE:
            return None
        if rc == _ERROR_INSUFFICIENT_BUFFER:
            buf = ctypes.create_unicode_buffer(length.value)
            rc = kernel32.GetCurrentPackageFullName(ctypes.byref(length), buf)
            if rc == 0:
                return buf.value
        return f"unknown (rc={rc})"
    except Exception as exc:  # noqa: BLE001 - diagnostics must never crash startup
        return f"error: {exc}"


def redirect_probe(directory: Path) -> Dict[str, Any]:
    """Write a probe file and compare the path we asked for with the path
    Windows resolves it to. A difference means the folder is redirected."""
    probe = Path(directory) / f".probe-{os.getpid()}.tmp"
    result: Dict[str, Any] = {"probe_path": str(probe)}
    try:
        probe.write_text("probe", encoding="utf-8")
        resolved = os.path.realpath(probe)
        result["real_path"] = resolved

        def norm(p: str) -> str:
            p = os.path.normcase(os.path.abspath(p))
            return p[4:] if p.startswith("\\\\?\\") else p

        result["redirected"] = norm(resolved) != norm(str(probe))
    except OSError as exc:
        result["error"] = str(exc)
        result["redirected"] = None
    finally:
        try:
            probe.unlink()
        except OSError:
            pass
    return result


def _file_facts(path: Path) -> Dict[str, Any]:
    try:
        st = path.stat()
        return {
            "path": str(path),
            "real_path": os.path.realpath(path),
            "size": st.st_size,
            "modified": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(st.st_mtime)),
        }
    except FileNotFoundError:
        return {"path": str(path), "exists": False}
    except OSError as exc:
        return {"path": str(path), "error": str(exc)}


def collect_startup_info() -> Dict[str, Any]:
    data_dir = paths.get_app_data_dir()
    db_path = paths.get_database_path()
    settings_path = paths.get_settings_path()
    base_prefix = str(getattr(sys, "base_prefix", sys.prefix))
    package = package_full_name()
    info: Dict[str, Any] = {
        "app_version": APP_VERSION,
        "run_mode": run_mode(),
        "profile": paths.get_profile(),
        "pid": os.getpid(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
        "executable": sys.executable,
        "base_prefix": base_prefix,
        "store_python_suspected": "WindowsApps" in base_prefix
        or "PythonSoftwareFoundation" in base_prefix
        or "PythonSoftwareFoundation" in sys.executable,
        "package_identity": package,
        "cwd": os.getcwd(),
        "env_APPDATA": os.environ.get("APPDATA"),
        "env_data_dir_override": os.environ.get(paths.DATA_DIR_ENV),
        "data_dir": str(data_dir),
        "data_dir_probe": redirect_probe(data_dir),
        "database": _file_facts(db_path),
        "settings": _file_facts(settings_path),
        "main_module": os.path.abspath(sys.modules["__main__"].__file__)
        if getattr(sys.modules.get("__main__"), "__file__", None)
        else None,
    }
    try:
        info["database_file_report"] = inspect_database_file(db_path).as_dict()
    except Exception as exc:  # noqa: BLE001
        info["database_file_report"] = {"error": str(exc)}
    return info


def log_startup_info(log: Optional[logging.Logger] = None) -> Dict[str, Any]:
    """Log one structured STARTUP line and refresh ``diagnostics.json``."""
    log = log or logger
    try:
        info = collect_startup_info()
    except Exception:  # noqa: BLE001
        log.exception("Could not collect startup diagnostics")
        return {}

    log.info("STARTUP %s", json.dumps(info, default=str, sort_keys=True))
    probe = info.get("data_dir_probe", {})
    if probe.get("redirected"):
        log.warning(
            "The data folder is REDIRECTED: %s resolves to %s. Different launch "
            "types may be using different physical files.",
            probe.get("probe_path"),
            probe.get("real_path"),
        )
    if info.get("package_identity"):
        log.warning("This process has a Windows package identity: %s", info["package_identity"])
    report = info.get("database_file_report", {})
    for problem in report.get("problems", []) or []:
        log.warning("Database file check: %s", problem)

    try:
        (Path(info["data_dir"]) / "diagnostics.json").write_text(
            json.dumps(info, indent=2, default=str, sort_keys=True), encoding="utf-8"
        )
    except OSError:
        log.debug("Could not write diagnostics.json", exc_info=True)
    return info
