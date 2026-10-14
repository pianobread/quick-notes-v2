"""Resident native RaTeX bridge (implementation plan section 3, 13, 17).

Loads ``quick_notes_ratex_bridge.dll`` once via ``ctypes`` and keeps it
loaded for the lifetime of the process -- there is no per-equation process
and no temporary files involved in normal rendering. Python only ever
deals with ``str -> bytes``; RaTeX/Rust internals never leak past this
module (``renderer.py`` is the public API the rest of Quick Notes should
use instead of importing this module directly).

This wraps exactly the small C ABI proven by the RaTeX POC and does not
change it::

    ratex_render_svg(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
    ratex_render_pdf(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
    ratex_last_error() -> const char*
    ratex_free_buffer(ptr, len)

The forked bridge adds one more function with the same shape (used by the
WYSIWYG equation editor, ``equations/wysiwyg``)::

    ratex_layout_json(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import POINTER, c_char_p, c_double, c_int, c_size_t, c_ubyte
from pathlib import Path
from typing import Optional

_DLL_NAME = "quick_notes_ratex_bridge.dll"
_DLL_ENV_OVERRIDE = "QUICK_NOTES_RATEX_DLL"


class RaTeXError(RuntimeError):
    """Base class for every error this module raises."""


class RaTeXUnavailableError(RaTeXError):
    """The native bridge could not be loaded at all (wrong platform, or the
    DLL is missing). This is different from a single equation failing to
    parse -- see `renderer.EquationRenderError` for that."""


def _project_root() -> Path:
    # equations/ratex_bridge.py -> project root is one level up.
    return Path(__file__).resolve().parent.parent


def default_dll_path() -> Path:
    """Where the bundled RaTeX bridge DLL is expected to live.

    Can be overridden with the QUICK_NOTES_RATEX_DLL environment variable,
    which is mainly useful for development/testing against a freshly built
    DLL without copying it into the resources tree.
    """
    override = os.environ.get(_DLL_ENV_OVERRIDE)
    if override:
        return Path(override)
    return _project_root() / "resources" / "native" / _DLL_NAME


class RaTeXBridge:
    """Thin, resident ctypes wrapper around the native RaTeX bridge DLL."""

    def __init__(self, dll_path: Optional[Path] = None):
        self._dll_path = Path(dll_path) if dll_path is not None else default_dll_path()
        self._call_lock = threading.Lock()
        self._lib = self._load()

    def _load(self):
        # The bundled bridge is a Windows DLL. A bridge built for another
        # platform (a .so / .dylib, e.g. for running the tests against the
        # real engine on Linux) can still be loaded explicitly through the
        # QUICK_NOTES_RATEX_DLL environment variable.
        if sys.platform != "win32" and not os.environ.get(_DLL_ENV_OVERRIDE):
            raise RaTeXUnavailableError(
                "The RaTeX native bridge is a Windows DLL; it is not "
                f"available on this platform ({sys.platform})."
            )
        if not self._dll_path.exists():
            raise RaTeXUnavailableError(
                f"RaTeX bridge DLL not found at {self._dll_path}. Build it "
                "with 'cargo build --release' (see resources/native/README.md)."
            )

        try:
            lib = ctypes.CDLL(str(self._dll_path))
        except OSError as exc:
            raise RaTeXUnavailableError(f"Could not load {self._dll_path}: {exc}") from exc

        lib.ratex_render_svg.argtypes = [
            c_char_p,
            c_int,
            c_double,
            c_double,
            POINTER(POINTER(c_ubyte)),
            POINTER(c_size_t),
        ]
        lib.ratex_render_svg.restype = c_int

        lib.ratex_render_pdf.argtypes = [
            c_char_p,
            c_int,
            c_double,
            c_double,
            POINTER(POINTER(c_ubyte)),
            POINTER(c_size_t),
        ]
        lib.ratex_render_pdf.restype = c_int

        # Added by the fork; an older DLL simply does not have it.
        self._has_layout_json = hasattr(lib, "ratex_layout_json")
        if self._has_layout_json:
            lib.ratex_layout_json.argtypes = [
                c_char_p,
                c_int,
                c_double,
                c_double,
                POINTER(POINTER(c_ubyte)),
                POINTER(c_size_t),
            ]
            lib.ratex_layout_json.restype = c_int

        lib.ratex_last_error.argtypes = []
        lib.ratex_last_error.restype = c_char_p

        lib.ratex_free_buffer.argtypes = [POINTER(c_ubyte), c_size_t]
        lib.ratex_free_buffer.restype = None

        return lib

    def _last_error(self) -> str:
        raw = self._lib.ratex_last_error()
        return raw.decode("utf-8", errors="replace") if raw else "Unknown RaTeX error"

    def _call(self, fn, latex: str, display_mode: bool, font_size: float, padding: float) -> bytes:
        data = POINTER(c_ubyte)()
        size = c_size_t()
        # The bridge stores its last error in thread-local storage on the
        # Rust side, so serialize calls from this wrapper to keep Python's
        # view of "the last error" consistent even if callers share one
        # RaTeXBridge instance across threads.
        with self._call_lock:
            rc = fn(
                latex.encode("utf-8"),
                1 if display_mode else 0,
                float(font_size),
                float(padding),
                ctypes.byref(data),
                ctypes.byref(size),
            )
            if rc != 0:
                raise RaTeXError(self._last_error())
            try:
                return ctypes.string_at(data, size.value)
            finally:
                self._lib.ratex_free_buffer(data, size)

    def render_svg(
        self,
        latex: str,
        *,
        display_mode: bool = True,
        font_size: float = 40.0,
        padding: float = 10.0,
    ) -> bytes:
        return self._call(self._lib.ratex_render_svg, latex, display_mode, font_size, padding)

    def render_pdf(
        self,
        latex: str,
        *,
        display_mode: bool = True,
        font_size: float = 40.0,
        padding: float = 10.0,
    ) -> bytes:
        return self._call(self._lib.ratex_render_pdf, latex, display_mode, font_size, padding)

    @property
    def supports_layout_json(self) -> bool:
        """Whether the loaded DLL exports ``ratex_layout_json`` (forked bridge)."""
        return bool(getattr(self, "_has_layout_json", False))

    def layout_json(
        self,
        latex: str,
        *,
        display_mode: bool = True,
        font_size: float = 40.0,
        padding: float = 10.0,
    ) -> bytes:
        """The positioned box tree of ``latex`` as UTF-8 JSON (see
        ``native/ratex_bridge/src/layout_json.rs`` for the schema)."""
        if not self.supports_layout_json:
            raise RaTeXUnavailableError(
                "This RaTeX bridge DLL does not export ratex_layout_json; "
                "rebuild it from the forked crates (native/ratex_bridge)."
            )
        return self._call(self._lib.ratex_layout_json, latex, display_mode, font_size, padding)
