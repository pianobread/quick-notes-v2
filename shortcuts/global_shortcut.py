"""Native Windows global keyboard shortcuts.

PySide6 has no cross-platform global hotkey API (QShortcut only fires
while the app has focus), so on Windows real OS-level hotkeys are
registered via RegisterHotKey and observed through Qt's native event
filter hook. This needs no elevated/administrator privileges, and both
shortcuts keep working while another application has focus (spec
section 3).
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import wintypes
from typing import Callable, Dict, Tuple

from PySide6.QtCore import QAbstractNativeEventFilter

logger = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312

_MODIFIER_NAMES = {
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "alt": MOD_ALT,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
}

# Virtual-key codes for keys that aren't simply ord(letter/digit) - those
# match their uppercase ASCII value directly on Windows.
_NAMED_VK = {
    "space": 0x20,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "escape": 0x1B,
    "esc": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},  # F1..F12 -> 0x70..0x7B
}


class ShortcutParseError(ValueError):
    pass


def parse_shortcut(shortcut: str) -> Tuple[int, int]:
    """Parse a "Ctrl+Alt+N" style string into (modifiers, virtual_key)."""
    parts = [p.strip() for p in shortcut.split("+") if p.strip()]
    if not parts:
        raise ShortcutParseError(f"Empty shortcut: {shortcut!r}")

    modifiers = 0
    key_part = None
    for part in parts:
        lowered = part.lower()
        if lowered in _MODIFIER_NAMES:
            modifiers |= _MODIFIER_NAMES[lowered]
        elif key_part is None:
            key_part = part
        else:
            raise ShortcutParseError(f"Too many non-modifier keys in {shortcut!r}")

    if key_part is None:
        raise ShortcutParseError(f"No key specified in {shortcut!r}")

    key_lower = key_part.lower()
    if key_lower in _NAMED_VK:
        vk = _NAMED_VK[key_lower]
    elif len(key_part) == 1 and key_part.isalnum():
        vk = ord(key_part.upper())
    else:
        raise ShortcutParseError(f"Unsupported key {key_part!r} in {shortcut!r}")

    return modifiers, vk


class GlobalShortcutManager(QAbstractNativeEventFilter):
    """Registers global hotkeys for a single top-level window and
    dispatches WM_HOTKEY messages to Python callbacks.

    Usage::

        manager = GlobalShortcutManager(int(window.winId()))
        qt_app.installNativeEventFilter(manager)
        manager.register("new_note", "Ctrl+Alt+N", on_new_note)
        ...
        manager.unregister_all()
    """

    def __init__(self, hwnd: int):
        super().__init__()
        if sys.platform != "win32":
            raise RuntimeError("Global shortcuts are only supported on Windows.")
        self._hwnd = hwnd
        self._user32 = ctypes.windll.user32
        self._callbacks: Dict[int, Callable[[], None]] = {}
        self._next_id = 1
        self._ids_by_name: Dict[str, int] = {}
        self._last_trigger_times: Dict[int, float] = {}

    def register(self, name: str, shortcut: str, callback: Callable[[], None]) -> bool:
        """Register (or re-register) a named global shortcut.

        Returns False (and logs a warning) if the shortcut could not be
        registered, e.g. because another application already owns that
        key combination. This must never crash the app (spec section 15).
        """
        self.unregister(name)

        try:
            modifiers, vk = parse_shortcut(shortcut)
        except ShortcutParseError:
            logger.exception("Invalid shortcut definition %r for %r", shortcut, name)
            return False

        hotkey_id = self._next_id
        self._next_id += 1

        ok = self._user32.RegisterHotKey(
            wintypes.HWND(self._hwnd),
            hotkey_id,
            wintypes.UINT(modifiers | MOD_NOREPEAT),
            wintypes.UINT(vk),
        )
        if not ok:
            logger.warning(
                "Could not register global shortcut %r (%s) - it may already be "
                "in use by another application.",
                shortcut,
                name,
            )
            return False

        self._callbacks[hotkey_id] = callback
        self._ids_by_name[name] = hotkey_id
        return True

    def unregister(self, name: str) -> None:
        hotkey_id = self._ids_by_name.pop(name, None)
        if hotkey_id is None:
            return
        self._user32.UnregisterHotKey(wintypes.HWND(self._hwnd), hotkey_id)
        self._callbacks.pop(hotkey_id, None)

    def unregister_all(self) -> None:
        for name in list(self._ids_by_name):
            self.unregister(name)

    # -- QAbstractNativeEventFilter --------------------------------------

    def nativeEventFilter(self, event_type, message):
        if event_type != b"windows_generic_MSG":
            return False, 0

        msg = wintypes.MSG.from_address(int(message))
        if msg.message == WM_HOTKEY:
            now = time.monotonic()
            last_time = self._last_trigger_times.get(msg.wParam, 0.0)
            if now - last_time < 0.3:
                return True, 0
            self._last_trigger_times[msg.wParam] = now

            callback = self._callbacks.get(msg.wParam)
            if callback is not None:
                try:
                    callback()
                except Exception:
                    logger.exception("Error handling global shortcut callback")
            return True, 0
        return False, 0
