"""Windows compositor helpers – acrylic and Mica blur effects.

Both functions are no-ops on non-Windows platforms or when the required
API is unavailable, so callers can call them unconditionally and check the
return value only if they want to know whether the effect was applied.
"""
from __future__ import annotations

import ctypes
import logging
import sys

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────────────────────
# Shared types (only defined on Windows to avoid NameError at import time)
# ──────────────────────────────────────────────────────────────────────────────

if sys.platform == "win32":
    import ctypes.wintypes as _wt

    class _ACCENT_POLICY(ctypes.Structure):
        _fields_ = [
            ("AccentState", _wt.DWORD),
            ("AccentFlags", _wt.DWORD),
            ("GradientColor", _wt.DWORD),  # AABBGGRR (little-endian RGBA)
            ("AnimationId", _wt.DWORD),
        ]

    class _WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
        _fields_ = [
            ("Attribute", _wt.DWORD),
            ("Data", ctypes.c_void_p),
            ("SizeOfData", ctypes.c_size_t),
        ]

    _WCA_ACCENT_POLICY = 19
    _ACCENT_ENABLE_ACRYLICBLURBEHIND = 4

    _DWMWA_SYSTEMBACKDROP_TYPE = 38
    _DWMSBT_NONE = 0
    _DWMSBT_MAINWINDOW = 2       # Mica
    _DWMSBT_TRANSIENTWINDOW = 3  # Acrylic (Win 11 22H2+)


def apply_acrylic(hwnd: int, tint_rgba: int = 0x80000000) -> bool:
    """Enable the Acrylic blur-behind effect on *hwnd* (Windows 10 / 11).

    Tries the official Windows 11 22H2+ DWM backdrop API first, then falls
    back to the Windows 10 composition attribute.
    """
    if sys.platform != "win32":
        return False

    # 1. Try Windows 11 DWM TransientWindow (Acrylic) backdrop
    try:
        import ctypes.wintypes as wt
        dwmapi = ctypes.windll.dwmapi
        value = ctypes.c_int(_DWMSBT_TRANSIENTWINDOW)
        hr = dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd),
            _DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        if hr == 0:
            return True
    except Exception:
        pass

    # 2. Fall back to Windows 10 SetWindowCompositionAttribute
    try:
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32

        accent = _ACCENT_POLICY()
        accent.AccentState = _ACCENT_ENABLE_ACRYLICBLURBEHIND
        accent.AccentFlags = 2
        accent.GradientColor = tint_rgba & 0xFFFFFFFF

        data = _WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = _WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.byref(accent), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(accent)

        result = user32.SetWindowCompositionAttribute(
            wt.HWND(hwnd), ctypes.byref(data)
        )
        return bool(result)
    except Exception:
        logger.debug("apply_acrylic fallback failed", exc_info=True)
        return False


def apply_mica(hwnd: int) -> bool:
    """Enable the Mica backdrop on *hwnd* (Windows 11 22H2+ only)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes.wintypes as wt
        dwmapi = ctypes.windll.dwmapi
        value = ctypes.c_int(_DWMSBT_MAINWINDOW)
        hr = dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd),
            _DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        return hr == 0  # S_OK
    except Exception:
        logger.debug("apply_mica failed", exc_info=True)
        return False


def remove_compositor_effect(hwnd: int) -> None:
    """Restore plain translucent background (disable all compositor effects)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes.wintypes as wt
        dwmapi = ctypes.windll.dwmapi
        value = ctypes.c_int(_DWMSBT_NONE)
        dwmapi.DwmSetWindowAttribute(
            wt.HWND(hwnd), _DWMWA_SYSTEMBACKDROP_TYPE,
            ctypes.byref(value), ctypes.sizeof(value),
        )
    except Exception:
        pass
    try:
        import ctypes.wintypes as wt
        user32 = ctypes.windll.user32
        accent = _ACCENT_POLICY()
        accent.AccentState = 0  # ACCENT_DISABLED
        data = _WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = _WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.byref(accent), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(accent)
        user32.SetWindowCompositionAttribute(wt.HWND(hwnd), ctypes.byref(data))
    except Exception:
        pass
