"""Windows taskbar visibility controls.

The Quick Notes application registers the toggle through its existing
GlobalShortcutManager. This module owns only the Windows shell interaction.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from typing import Any

logger = logging.getLogger(__name__)

_SW_HIDE = 0
_SW_SHOW = 5
_PRIMARY_TASKBAR = "Shell_TrayWnd"
_SECONDARY_TASKBAR = "Shell_SecondaryTrayWnd"
_hidden_by_this_process = False


def _load_user32() -> Any:
    """Load user32 and declare the APIs used by the taskbar helpers."""
    if sys.platform != "win32":
        raise RuntimeError("Taskbar visibility controls are only supported on Windows.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )
    user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    user32.FindWindowW.restype = wintypes.HWND
    user32.EnumWindows.argtypes = (enum_proc, wintypes.LPARAM)
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.ShowWindow.restype = wintypes.BOOL
    return user32


def _taskbar_windows(user32: Any) -> list[Any]:
    """Return the primary and all secondary taskbar window handles."""
    handles: list[Any] = []
    primary = user32.FindWindowW(_PRIMARY_TASKBAR, None)
    if primary:
        handles.append(primary)

    callback_type = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    def collect(hwnd: Any, _lparam: int) -> bool:
        class_name = ctypes.create_unicode_buffer(128)
        if user32.GetClassNameW(hwnd, class_name, len(class_name)):
            if class_name.value in (_PRIMARY_TASKBAR, _SECONDARY_TASKBAR) and hwnd not in handles:
                handles.append(hwnd)
        return True

    callback = callback_type(collect)
    user32.EnumWindows(callback, 0)
    return handles


def toggle_taskbar_visibility(*, user32: Any = None) -> bool:
    """Toggle the Windows taskbar on every display.

    Returns False when Windows is unavailable or no taskbar window could be
    found. Visibility is read from the primary taskbar on every invocation,
    so this also recovers if Explorer recreates its taskbar windows.
    """
    global _hidden_by_this_process

    if sys.platform != "win32":
        logger.warning("Taskbar visibility toggle is only available on Windows.")
        return False

    try:
        api = user32 if user32 is not None else _load_user32()
        handles = _taskbar_windows(api)
        if not handles:
            logger.warning("Could not find a Windows taskbar window.")
            return False

        primary = api.FindWindowW(_PRIMARY_TASKBAR, None)
        state_handle = primary if primary else handles[0]
        show = not bool(api.IsWindowVisible(state_handle))
        command = _SW_SHOW if show else _SW_HIDE
        for hwnd in handles:
            api.ShowWindow(hwnd, command)

        _hidden_by_this_process = not show
        logger.info("Windows taskbar %s.", "shown" if show else "hidden")
        return True
    except Exception:  # noqa: BLE001 - a system utility must not crash Quick Notes
        logger.exception("Could not toggle Windows taskbar visibility.")
        return False


def restore_taskbar_visibility(*, user32: Any = None) -> bool:
    """Show the taskbar on normal shutdown only when this process hid it."""
    global _hidden_by_this_process

    if not _hidden_by_this_process:
        return True
    if sys.platform != "win32":
        logger.warning("Could not restore the taskbar outside Windows.")
        return False

    try:
        api = user32 if user32 is not None else _load_user32()
        handles = _taskbar_windows(api)
        if not handles:
            logger.warning("Could not find a Windows taskbar window to restore.")
            return False
        for hwnd in handles:
            api.ShowWindow(hwnd, _SW_SHOW)
        _hidden_by_this_process = False
        logger.info("Restored the Windows taskbar during shutdown.")
        return True
    except Exception:  # noqa: BLE001 - a system utility must not block app shutdown
        logger.exception("Could not restore Windows taskbar visibility.")
        return False
