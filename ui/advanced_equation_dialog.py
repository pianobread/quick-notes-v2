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

The dialog is reused while its owning note editor is alive. Reopening it
updates the existing MathLive field directly; the WebView page is never
reloaded, which avoids hidden native-surface lifecycle problems.

IMPORTANT: qtwebview2 (a pre-release package) queues calls made before the
native WebView is ready and flushes them later, *outside* of the call
frame that made them -- so a ``TypeError`` from calling a method with the
wrong number of arguments cannot be caught with a local try/except; it
surfaces later as an unhandled exception on a different stack and takes
the whole app down with it (this crashed a previous version of this
dialog, which speculatively called ``reload(url)``). The lesson: never
guess at a qtwebview2 method's signature and lean on try/except to sort
it out -- only call methods this module knows the real signature of.
"""
from __future__ import annotations

import logging
import json
from concurrent.futures import ThreadPoolExecutor
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Optional

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

logger = logging.getLogger(__name__)

_MATHLIVE_INDEX = Path(__file__).resolve().parent.parent / "resources" / "mathlive" / "index.html"
_MATHLIVE_EXECUTOR = ThreadPoolExecutor(max_workers=4)
_MATHLIVE_SERVER = None
_MATHLIVE_SERVER_THREAD = None


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        return


def _mathlive_url() -> str:
    """Return the shared local origin for bundled MathLive resources."""
    global _MATHLIVE_SERVER, _MATHLIVE_SERVER_THREAD
    if _MATHLIVE_SERVER is None:
        handler = lambda *args, **kwargs: _QuietStaticHandler(
            *args, directory=str(_MATHLIVE_INDEX.parent), **kwargs
        )
        _MATHLIVE_SERVER = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        _MATHLIVE_SERVER_THREAD = Thread(
            target=_MATHLIVE_SERVER.serve_forever,
            name="quick-notes-mathlive-server",
            daemon=True,
        )
        _MATHLIVE_SERVER_THREAD.start()
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(_stop_mathlive_server)
    return f"http://127.0.0.1:{_MATHLIVE_SERVER.server_port}/index.html"


def _stop_mathlive_server() -> None:
    global _MATHLIVE_SERVER, _MATHLIVE_SERVER_THREAD
    if _MATHLIVE_SERVER is not None:
        _MATHLIVE_SERVER.shutdown()
        _MATHLIVE_SERVER.server_close()
        _MATHLIVE_SERVER = None
    _MATHLIVE_SERVER_THREAD = None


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
        self._sync_latex_on_show = False

        self._layout = QVBoxLayout(self)
        self._build_webview()  # inserted at the top of the layout

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._layout.addWidget(buttons)

    # -- construction -------------------------------------------------------

    def _build_webview(self) -> None:
        """(Re)build the webview area as the first row of the layout, so
        it always ends up above the OK/Cancel buttons regardless of
        whether this runs from __init__ or from a later rebuild."""
        if not _MATHLIVE_INDEX.exists():
            self._set_content_widget(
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
            self._set_content_widget(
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
            view = QtWebViewWidget(
                parent=self,
                url=_mathlive_url(),
                js_apis=js_bridge,
                wsgi_executor=_MATHLIVE_EXECUTOR,
            )
        except Exception:
            logger.exception("Could not create the WebView2 advanced editor")
            self._set_content_widget(
                QLabel(
                    "Couldn't start the advanced equation editor (the "
                    "WebView2 runtime may be missing). Use the basic "
                    "equation editor instead."
                )
            )
            return

        self._set_content_widget(view)
        try:
            view.signals.page_loaded.connect(self._on_page_loaded)
        except AttributeError:
            pass

    def _set_content_widget(self, widget: QWidget) -> None:
        """Replace whatever is currently in the top row of the layout
        (the webview, or an explanatory QLabel) with `widget`."""
        old = self._view if self._view is not None else getattr(self, "_placeholder", None)
        if old is not None:
            self._layout.removeWidget(old)
            old.deleteLater()

        if isinstance(widget, QLabel):
            self._view = None
            self._placeholder = widget
        else:
            self._view = widget
            self._placeholder = None

        self._layout.insertWidget(0, widget, 1)

    # -- public API -----------------------------------------------------------

    def set_initial_latex(self, latex: str) -> None:
        """Prepare the dialog to edit ``latex`` (empty string for a new
        equation). Safe to call on a dialog that is being reused."""
        self._latex = latex or ""
        if self._view is None:
            return
        if not self._view.is_ready:
            return
        if not self.isVisible():
            self._sync_latex_on_show = True
            return
        self._sync_latex_to_page()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._sync_latex_on_show:
            self._sync_latex_on_show = False
            QTimer.singleShot(0, self._sync_latex_to_page)

    def _on_page_loaded(self, *_args) -> None:
        if self.isVisible():
            self._sync_latex_to_page()

    def _sync_latex_to_page(self) -> None:
        if self._view is None or not self._view.is_ready:
            return
        value = json.dumps(self._latex)
        self._view.evaluate_js(
            "(function() { var mf = document.getElementById('mf'); "
            f"if (mf) mf.setValue({value}, {{silenceNotifications: true}}); }})()"
        )

    def equation_text(self) -> str:
        return (self._latex or "").strip()

    def accept(self) -> None:
        self._finish(QDialog.DialogCode.Accepted)

    def reject(self) -> None:
        self._finish(QDialog.DialogCode.Rejected)

    def _finish(self, result: QDialog.DialogCode) -> None:
        if not self.isVisible():
            return
        self.hide()
        self.finished.emit(int(result))

    def dispose_webview(self) -> None:
        """Release qtwebview2's native objects before deleting this dialog."""
        view = self._view
        self._view = None
        self._js_bridge = None
        if view is None:
            return
        teardown = getattr(view, "_teardown_webview", None)
        if callable(teardown):
            teardown()
        view.deleteLater()

    def closeEvent(self, event) -> None:
        if self._lifecycle is not None:
            self._lifecycle.notify_used()
        super().closeEvent(event)
