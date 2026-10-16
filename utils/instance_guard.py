"""Single-instance ownership of a Quick Notes profile.

Two independent layers, both released by the OS automatically if the
process dies (so there is no such thing as a stale lock):

1. A per-profile named mutex (Windows) in the session namespace. It is keyed
   by profile name, *not* by folder, so it still excludes a second launch
   that sees a different physical data folder (for example Store Python's
   redirected AppData view versus a normal process).
2. An exclusive OS lock on ``instance.lock`` inside the data folder, which
   also excludes launches from other sessions that reach the same folder.

The guard fails closed: any error other than "someone else holds it" raises
``InstanceGuardError`` instead of letting the app run unprotected.
"""
from __future__ import annotations

import errno
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_ERROR_ALREADY_EXISTS = 183
_CONTENTION_ERRNOS = {errno.EACCES, errno.EAGAIN, getattr(errno, "EDEADLK", -1), getattr(errno, "EDEADLOCK", -1)}


class InstanceGuardError(RuntimeError):
    """The guard could not be acquired for a reason other than contention."""


def mutex_name(profile: str) -> str:
    return f"Local\\QuickNotes.{profile}"


class InstanceGuard:
    def __init__(self, profile: str, lock_path: Path):
        self.profile = profile
        self.lock_path = Path(lock_path)
        self.info_path = self.lock_path.with_name("instance.json")
        self._mutex_handle: Optional[int] = None
        self._lock_file = None
        self.held = False

    # -- layer 1: named mutex ------------------------------------------------

    def _acquire_mutex(self) -> bool:
        if sys.platform != "win32":
            return True
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, 0, mutex_name(self.profile))
        err = ctypes.get_last_error()
        if not handle:
            raise InstanceGuardError(f"Could not create the instance mutex (error {err}).")
        if err == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self._mutex_handle = handle
        return True

    def _release_mutex(self) -> None:
        if self._mutex_handle is None or sys.platform != "win32":
            return
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(self._mutex_handle)
        self._mutex_handle = None

    # -- layer 2: OS file lock -------------------------------------------------

    def _acquire_file_lock(self) -> bool:
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(self.lock_path, "a+b")
        except OSError as exc:
            raise InstanceGuardError(f"Could not open the lock file {self.lock_path}: {exc}") from exc

        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in _CONTENTION_ERRNOS:
                return False
            raise InstanceGuardError(f"Could not lock {self.lock_path}: {exc}") from exc
        self._lock_file = handle
        return True

    def _release_file_lock(self) -> None:
        handle, self._lock_file = self._lock_file, None
        if handle is None:
            return
        try:
            handle.seek(0)
            if sys.platform == "win32":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            logger.debug("Unlock failed (process exit will release it)", exc_info=True)
        finally:
            handle.close()

    # -- public API ----------------------------------------------------------

    def acquire(self) -> bool:
        """True if this process now owns the profile; False if another
        process already does. Raises ``InstanceGuardError`` on anything odd."""
        if self.held:
            return True
        if not self._acquire_mutex():
            logger.info("Another Quick Notes instance holds the session guard (%s)", mutex_name(self.profile))
            return False
        try:
            if not self._acquire_file_lock():
                logger.info("Another Quick Notes instance holds %s", self.lock_path)
                self._release_mutex()
                return False
        except BaseException:
            self._release_mutex()
            raise
        self.held = True
        self._write_info()
        return True

    def release(self) -> None:
        if not self.held:
            return
        self.held = False
        self._release_file_lock()
        self._release_mutex()
        try:
            self.info_path.unlink()
        except OSError:
            pass

    def __enter__(self) -> "InstanceGuard":
        if not self.acquire():
            raise InstanceGuardError("Another instance owns this profile.")
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    # -- advisory info (never used to make decisions) --------------------------

    def _write_info(self) -> None:
        info = {
            "pid": os.getpid(),
            "profile": self.profile,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "executable": sys.executable,
            "frozen": bool(getattr(sys, "frozen", False)),
        }
        try:
            self.info_path.write_text(json.dumps(info, indent=2), encoding="utf-8")
        except OSError:
            logger.debug("Could not write %s", self.info_path, exc_info=True)

    def read_info(self) -> Dict[str, Any]:
        try:
            return json.loads(self.info_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
