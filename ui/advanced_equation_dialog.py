"""Advanced equation editor: MathLive running inside WebView2
(implementation plan section 6, 14).

This dialog never renders mathematics itself and never talks to RaTeX --
it only lets the user edit visually with MathLive and hands back a LaTeX
string. RaTeX (via ``equations.renderer``) is the only thing that ever
turns LaTeX into pixels, exactly like the basic editor.

Communication with the page uses the ``qtwebview2`` JS bridge
(``window.qtwebview.api.*``) in both directions:

* Python -> JS: the page calls ``get_initial_latex()`` on load/reopen to
  fetch the equation being edited.
* JS -> Python: MathLive calls ``on_change(latex)`` on every edit, so this
  dialog always has the current value without needing to evaluate
  arbitrary JavaScript to "read it back".

This means the dialog works the same way whether its WebView2 instance is
freshly created or being reused (see ``NoteEditor``/``WebViewLifecycleManager``,
implementation plan section 14) -- only ``set_initial_latex`` differs, and
it degrades gracefully (by reloading the page) if the underlying widget
doesn't expose a public "navigate" method under one of the common names.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

logger = logging.getLogger(__name__)

_MATHLIVE_INDEX = Path(__file__).resolve().parent.parent / "resources" / "mathlive" / "index.html"

# qtwebview2 has changed its exact widget API across pre-release versions
# (see resources/mathlive/README.md); probing a short list of plausible
# method names keeps this dialog working across those without depending on
# one specific pre-release build.
_RELOAD_METHOD_NAMES = ("load", "setUrl", "set_url", "navigate", "reload")


class AdvancedEquationDialog(QDialog):
    """Dialog hosting a MathLive equation editor inside WebView2.

    Falls back to a friendly explanatory message (instead of crashing) if
    the optional ``qtwebview2`` package, the bundled MathLive assets, or
    the WebView2 runtime itself isn't available -- this is a Windows-only
    editor; the basic equation editor always remains usable regardless.
    """

    def __init__(self, parent=None, lifecycle=None):
        super().__init__(parent)
        self.setWindowTitle("Insert Equation (Advanced)")
        self.setModal(True)
        self.resize(640, 420)

        self._latex = ""
        self._lifecycle = lifecycle
        self._view = None
        self._js_bridge = None

        layout = QVBoxLayout(self)
        self._build_webview(layout)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # -- construction -------------------------------------------------------

    def _build_webview(self, layout: QVBoxLayout) -> None:
        if not _MATHLIVE_INDEX.exists():
            layout.addWidget(
                QLabel(
                    "MathLive assets were not found. Reinstall Quick Notes, "
                    "or use the basic equation editor instead."
                )
            )
            return

        try:
            from qtwebview2 import DictJsBridge, QtWebViewWidget
        except ImportError:
            logger.info("qtwebview2 is not installed; advanced editor unavailable")
            layout.addWidget(
                QLabel(
                    "The advanced equation editor needs the optional "
                    "'qtwebview2' package and the WebView2 runtime (Windows "
                    "only). Use the basic equation editor instead."
                )
            )
            return

        js_bridge = DictJsBridge()

        @js_bridge.bind_js_api_func
        def get_initial_latex():
            return self._latex

        @js_bridge.bind_js_api_func
        def on_change(latex):
            if isinstance(latex, str):
                self._latex = latex

        self._js_bridge = js_bridge  # keep a reference alive for the widget's lifetime

        try:
            self._view = QtWebViewWidget(
                parent=self,
                url=_MATHLIVE_INDEX.as_uri(),
                js_apis=js_bridge,
            )
        except Exception:
            logger.exception("Could not create the WebView2 advanced editor")
            layout.addWidget(
                QLabel(
                    "Couldn't start the advanced equation editor (the "
                    "WebView2 runtime may be missing). Use the basic "
                    "equation editor instead."
                )
            )
            self._view = None
            return

        layout.addWidget(self._view, 1)

    # -- public API -----------------------------------------------------------

    def set_initial_latex(self, latex: str) -> None:
        """Prepare the dialog to edit ``latex`` (empty string for a new
        equation). Safe to call on a dialog that is being reused."""
        self._latex = latex or ""
        if self._view is None:
            return
        # The page re-reads the initial value from `get_initial_latex()`
        # on load, so refreshing it for a reused WebView2 instance just
        # means reloading the (already-cached-locally) page.
        self._reload_view()

    def _reload_view(self) -> None:
        if self._view is None:
            return
        url = _MATHLIVE_INDEX.as_uri()
        for method_name in _RELOAD_METHOD_NAMES:
            method = getattr(self._view, method_name, None)
            if callable(method):
                try:
                    method(url)
                    return
                except TypeError:
                    try:
                        method()  # e.g. a no-arg reload()
                        return
                    except Exception:
                        continue
                except Exception:
                    continue
        logger.warning(
            "qtwebview2 widget exposes none of %s; the advanced editor may "
            "show a stale equation until Quick Notes is restarted",
            _RELOAD_METHOD_NAMES,
        )

    def equation_text(self) -> str:
        return (self._latex or "").strip()

    def closeEvent(self, event) -> None:
        if self._lifecycle is not None:
            self._lifecycle.notify_used()
        super().closeEvent(event)
