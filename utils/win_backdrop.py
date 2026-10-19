"""Windows window backdrops: Acrylic and Mica.

Why this module exists (it replaces ``win_compositor.py``)
---------------------------------------------------------
The two effects need *different kinds of window*, and the old code treated
them as one:

* **Acrylic** is done with the composition-attribute API
  (``SetWindowCompositionAttribute`` + ``ACCENT_ENABLE_ACRYLICBLURBEHIND``).
  It works with the per-pixel-alpha ("translucent") window Qt makes for
  ``WA_TranslucentBackground`` and lets us choose the tint colour and strength.
* **Mica** is the official DWM system backdrop
  (``DWMWA_SYSTEMBACKDROP_TYPE``). DWM only draws it into a window that is
  *not* a Qt translucent (layered) window, and only where the frame has been
  extended into the client area (``DwmExtendFrameIntoClientArea``, margins -1).
  It has no custom tint: it is the system material, light or dark.

The old code asked DWM for its "acrylic" backdrop on a translucent window; DWM
accepted the call (so the accent fallback never ran) but drew nothing except
its own 1 px border.

Every function is a no-op that returns ``False`` off Windows, and each Windows
call is logged with its HRESULT so a failure shows up in the log instead of
being silent.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from typing import List, Optional

logger = logging.getLogger(__name__)

# DwmSetWindowAttribute attributes
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_SYSTEMBACKDROP_TYPE = 38

DWMSBT_NONE = 1            # "auto" in the documentation; 1 turns the backdrop off
DWMSBT_MAINWINDOW = 2      # Mica
DWMSBT_TRANSIENTWINDOW = 3  # system Acrylic (not used by default, see apply())
DWMSBT_TABBEDWINDOW = 4    # Mica Alt

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2

DWMWA_COLOR_NONE = 0xFFFFFFFE

WCA_ACCENT_POLICY = 19
ACCENT_DISABLED = 0
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4

#: Windows 10 1803 introduced the acrylic accent; 22621 (Windows 11 22H2) the
#: official system backdrop attribute used for Mica.
MIN_BUILD_ACRYLIC = 17134
MIN_BUILD_MICA = 22621

STYLES = ("solid", "acrylic", "mica")


def is_windows() -> bool:
    return sys.platform == "win32"


def windows_build() -> int:
    """The Windows build number (0 when not on Windows)."""
    if not is_windows():
        return 0
    try:
        return int(sys.getwindowsversion().build)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return 0


def capabilities(build: Optional[int] = None) -> dict:
    """Which background styles this Windows version can show."""
    b = windows_build() if build is None else build
    return {"solid": True, "acrylic": b >= MIN_BUILD_ACRYLIC, "mica": b >= MIN_BUILD_MICA}


def supported_styles(build: Optional[int] = None) -> List[str]:
    caps = capabilities(build)
    return [s for s in STYLES if caps[s]]


def needs_translucent_window(style: str) -> bool:
    """Acrylic and plain translucency need Qt's per-pixel-alpha window; Mica needs
    a normal (non-layered) one."""
    return style != "mica"


# ---- thin wrappers over the Win32 calls (replaced by fakes in the tests) ------------
if is_windows():  # pragma: no cover - exercised on Windows only
    import ctypes.wintypes as _wt

    class _ACCENT_POLICY(ctypes.Structure):
        _fields_ = [("AccentState", _wt.DWORD), ("AccentFlags", _wt.DWORD),
                    ("GradientColor", _wt.DWORD), ("AnimationId", _wt.DWORD)]

    class _WCAD(ctypes.Structure):
        _fields_ = [("Attribute", _wt.DWORD), ("Data", ctypes.c_void_p), ("SizeOfData", ctypes.c_size_t)]

    class _MARGINS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_int), ("r", ctypes.c_int), ("t", ctypes.c_int), ("b", ctypes.c_int)]

    def _dwm_set_attribute(hwnd: int, attribute: int, value: int) -> int:
        fn = ctypes.windll.dwmapi.DwmSetWindowAttribute
        fn.argtypes = [ctypes.c_void_p, _wt.DWORD, ctypes.c_void_p, _wt.DWORD]
        fn.restype = ctypes.c_long
        v = ctypes.c_uint(value & 0xFFFFFFFF)
        return int(fn(ctypes.c_void_p(hwnd), attribute, ctypes.byref(v), ctypes.sizeof(v)))

    def _dwm_extend_frame(hwnd: int, margin: int) -> int:
        fn = ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = ctypes.c_long
        m = _MARGINS(margin, margin, margin, margin)
        return int(fn(ctypes.c_void_p(hwnd), ctypes.byref(m)))

    def _set_accent(hwnd: int, state: int, flags: int, gradient: int) -> int:
        accent = _ACCENT_POLICY()
        accent.AccentState = state
        accent.AccentFlags = flags
        accent.GradientColor = gradient & 0xFFFFFFFF
        data = _WCAD()
        data.Attribute = WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.byref(accent), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(accent)
        fn = ctypes.windll.user32.SetWindowCompositionAttribute
        fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        fn.restype = ctypes.c_int
        # BOOL: non-zero means success; report 0 for success like an HRESULT
        return 0 if fn(ctypes.c_void_p(hwnd), ctypes.byref(data)) else -1
else:
    def _dwm_set_attribute(hwnd: int, attribute: int, value: int) -> int:
        return -1

    def _dwm_extend_frame(hwnd: int, margin: int) -> int:
        return -1

    def _set_accent(hwnd: int, state: int, flags: int, gradient: int) -> int:
        return -1


def tint_to_gradient(r: int, g: int, b: int, alpha: int) -> int:
    """Pack a colour into the ``AABBGGRR`` value the accent policy expects."""
    a = max(0, min(255, int(alpha)))
    return (a << 24) | ((b & 0xFF) << 16) | ((g & 0xFF) << 8) | (r & 0xFF)


class BackdropResult:
    """What an :func:`apply` call did, one line per Win32 call (for logs/diagnostics)."""

    def __init__(self, style: str) -> None:
        self.style = style
        self.steps: List[str] = []
        self.ok = False

    def step(self, name: str, hr: int) -> bool:
        good = hr == 0
        self.steps.append(f"{name}: {'ok' if good else f'failed (0x{hr & 0xFFFFFFFF:08X})'}")
        return good

    def __str__(self) -> str:
        return f"{self.style}: {'applied' if self.ok else 'NOT applied'} [{'; '.join(self.steps)}]"


def clear(hwnd: int, build: Optional[int] = None) -> None:
    """Remove any effect from ``hwnd`` (best effort, silent)."""
    if not is_windows():
        return
    b = windows_build() if build is None else build
    _set_accent(hwnd, ACCENT_DISABLED, 0, 0)
    if b >= MIN_BUILD_MICA:
        _dwm_set_attribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE)
        _dwm_extend_frame(hwnd, 0)


def apply(
    hwnd: int,
    style: str,
    *,
    dark: bool,
    tint_rgba: tuple = (30, 30, 30, 140),
    build: Optional[int] = None,
) -> BackdropResult:
    """Put ``style`` on the window ``hwnd``.

    * ``solid``  - remove any effect.
    * ``acrylic`` - accent-policy acrylic tinted ``tint_rgba`` (``r, g, b, alpha``).
      Needs a Qt translucent window.
    * ``mica``   - DWM Mica. Needs a NON-translucent window; ``tint_rgba`` is ignored.

    Returns a :class:`BackdropResult`; ``result.ok`` says whether the effect was set.
    The caller paints a plain background when it is not.
    """
    result = BackdropResult(style)
    if not is_windows() or not hwnd:
        result.steps.append("not on Windows")
        return result
    b = windows_build() if build is None else build
    clear(hwnd, b)
    if style == "solid":
        result.ok = True
        return result

    # Dark/light material and no DWM border, for both effects (Windows 11 only; harmless elsewhere).
    result.step("dark mode", _dwm_set_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0))
    if b >= 22000:
        result.step("border off", _dwm_set_attribute(hwnd, DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE))

    if style == "acrylic":
        if b < MIN_BUILD_ACRYLIC:
            result.steps.append(f"build {b} too old for acrylic")
            return result
        grad = tint_to_gradient(*tint_rgba)
        # flags 2 = "the gradient colour is valid"
        result.ok = result.step("acrylic accent", _set_accent(hwnd, ACCENT_ENABLE_ACRYLICBLURBEHIND, 2, grad))
        return result

    if style == "mica":
        if b < MIN_BUILD_MICA:
            result.steps.append(f"build {b} too old for mica")
            return result
        extended = result.step("extend frame", _dwm_extend_frame(hwnd, -1))
        result.step("round corners", _dwm_set_attribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND))
        backdrop = result.step("mica backdrop", _dwm_set_attribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW))
        result.ok = extended and backdrop
        return result

    result.steps.append(f"unknown style {style!r}")
    return result
