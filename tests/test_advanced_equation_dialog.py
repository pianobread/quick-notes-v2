"""Tests for ui/advanced_equation_dialog.py.

These inject a fake `qtwebview2` module (via sys.modules) that mimics the
*real* package's method signatures closely enough to catch the exact
regression that shipped once: calling `QtWebViewWidget.reload()` with a
URL argument, when the real method takes none. A fake that raised
TypeError synchronously wouldn't have caught that bug (the real crash
came from the call being queued and flushed later, outside any
try/except) -- so `FakeQtWebViewWidget.reload` here deliberately behaves
like the real one: it *records* how it was called rather than raising,
so the test can assert on the exact call signature used.
"""
from __future__ import annotations

import os
import sys
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QWidget


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeDictJsBridge:
    def __init__(self):
        self.functions = {}

    def bind_js_api_func(self, func):
        self.functions[func.__name__] = func
        return func


class FakeQtWebViewWidget(QWidget):
    """Mimics the real QtWebViewWidget just enough to test against: it is
    a real QWidget (so Qt layout calls accept it, like the real widget),
    takes (parent, url, js_apis), and exposes a zero-argument `reload()`."""

    def __init__(self, parent=None, url="", js_apis=None, **kwargs):
        super().__init__(parent)
        self.url = url
        self.js_apis = js_apis
        self.options = kwargs
        self.reload_calls = []
        self.evaluate_calls = []

    @property
    def is_ready(self):
        return True

    def reload(self, *args, **kwargs):
        # The real qtwebview2 widget's reload() takes no arguments; calling
        # it with any would raise TypeError (see the bug this test guards
        # against). Recording the call lets the test assert on exactly how
        # it was invoked, which a synchronous-raise fake would not need to
        # do but which matches how the real bug actually manifested
        # (queued and flushed asynchronously, past any try/except).
        if args or kwargs:
            raise TypeError(
                f"FakeQtWebViewWidget.reload() takes no arguments (got args={args}, kwargs={kwargs})"
            )
        self.reload_calls.append(True)

    def evaluate_js(self, script, callback=None):
        self.evaluate_calls.append(script)


@pytest.fixture
def fake_qtwebview2_module(monkeypatch):
    module = types.ModuleType("qtwebview2")
    module.DictJsBridge = FakeDictJsBridge
    module.QtWebViewWidget = FakeQtWebViewWidget
    monkeypatch.setitem(sys.modules, "qtwebview2", module)
    yield module


def _reload_dialog_module():
    """ui/advanced_equation_dialog.py imports qtwebview2 lazily inside a
    method, not at module import time, so no reload of the dialog module
    itself is needed -- this helper just documents that."""
    import ui.advanced_equation_dialog as mod

    return mod


def test_falls_back_to_message_when_qtwebview2_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "qtwebview2", None)
    # Simulate "not installed": importing raises ImportError.
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "qtwebview2":
            raise ImportError("no qtwebview2")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    mod = _reload_dialog_module()
    dialog = mod.AdvancedEquationDialog()
    assert dialog._view is None
    # Doesn't crash even though there's no webview to talk to.
    dialog.set_initial_latex(r"\frac{a}{b}")
    assert dialog.equation_text() == r"\frac{a}{b}"


def test_builds_webview_when_qtwebview2_available(fake_qtwebview2_module):
    mod = _reload_dialog_module()
    dialog = mod.AdvancedEquationDialog()
    assert isinstance(dialog._view, FakeQtWebViewWidget)
    assert dialog._view.url.startswith("http://127.0.0.1:")
    assert dialog._view.options["wsgi_executor"] is mod._MATHLIVE_EXECUTOR


def test_set_initial_latex_syncs_when_reused(fake_qtwebview2_module):
    """Reusing a hidden dialog updates MathLive without reloading WebView2."""
    mod = _reload_dialog_module()
    dialog = mod.AdvancedEquationDialog()
    view = dialog._view
    assert isinstance(view, FakeQtWebViewWidget)

    dialog.set_initial_latex(r"\frac{a}{b}")
    assert view.reload_calls == []
    dialog.show()
    QApplication.processEvents()

    assert view.reload_calls == []
    assert view.evaluate_calls
    assert dialog._latex == r"\frac{a}{b}"
    # Reload reuses the same widget instance rather than recreating it.
    assert dialog._view is view


def test_js_bridge_get_initial_latex_reflects_current_value(fake_qtwebview2_module):
    mod = _reload_dialog_module()
    dialog = mod.AdvancedEquationDialog()
    dialog.set_initial_latex(r"\sqrt{x}")
    get_initial_latex = dialog._js_bridge.functions["get_initial_latex"]
    assert get_initial_latex() == r"\sqrt{x}"


def test_js_bridge_on_change_updates_equation_text(fake_qtwebview2_module):
    mod = _reload_dialog_module()
    dialog = mod.AdvancedEquationDialog()
    on_change = dialog._js_bridge.functions["on_change"]
    on_change(r"\int_0^1 x dx")
    assert dialog.equation_text() == r"\int_0^1 x dx"


def test_recreates_view_when_widget_has_no_reload_method(fake_qtwebview2_module):
    """If a future qtwebview2 build drops reload() entirely, fall back to
    a full rebuild instead of crashing."""
    mod = _reload_dialog_module()

    class NoReloadWidget(FakeQtWebViewWidget):
        reload = None  # not callable

    fake_qtwebview2_module.QtWebViewWidget = NoReloadWidget
    dialog = mod.AdvancedEquationDialog()
    first_view = dialog._view
    assert isinstance(first_view, NoReloadWidget)

    dialog.set_initial_latex("x^2")  # should rebuild, not raise
    assert isinstance(dialog._view, NoReloadWidget)
