"""Shared fixtures for the WYSIWYG editor tests.

Run with ``QT_QPA_PLATFORM=offscreen python -m pytest tests/wysiwyg`` from the
project root. Tests against the real engine need a RaTeX bridge built for the
current platform: set ``QUICK_NOTES_RATEX_DLL`` to it (or build
``native/ratex_bridge`` so that ``target/release`` holds it); they skip otherwise.
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = Path(__file__).parent / "fixtures"

from equations.wysiwyg import EditorModel  # noqa: E402
from equations.wysiwyg.fake_layout import FakeLayout  # noqa: E402


def _candidate_libs():
    env = os.environ.get("QUICK_NOTES_RATEX_DLL")
    if env:
        yield Path(env)
    rel = ROOT / "native" / "ratex_bridge" / "target" / "release"
    for name in ("quick_notes_ratex_bridge.dll", "libquick_notes_ratex_bridge.so",
                 "libquick_notes_ratex_bridge.dylib"):
        yield rel / name
    # last: the DLL the app ships (Windows); the real-engine tests skip
    # themselves while it is an old build without the layout export
    yield ROOT / "resources" / "native" / "quick_notes_ratex_bridge.dll"


def real_library():
    for p in _candidate_libs():
        if p.is_file():
            return p
    return None


@pytest.fixture(scope="session")
def real_dll():
    p = real_library()
    if p is None:
        pytest.skip("real RaTeX bridge not built (set QUICK_NOTES_RATEX_DLL)")
    os.environ["QUICK_NOTES_RATEX_DLL"] = str(p)   # non-Windows loads need the override
    try:
        from equations.ratex_bridge import RaTeXBridge
        bridge = RaTeXBridge(p)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"real RaTeX bridge could not be loaded: {exc}")
    if not bridge.supports_layout_json:
        pytest.skip("bridge has no ratex_layout_json (not the forked build)")
    return bridge


@pytest.fixture
def real_provider(real_dll):
    def provide(latex: str):
        return real_dll.layout_json(latex, display_mode=True, font_size=40.0, padding=10.0)
    return provide


@pytest.fixture
def fake_provider():
    return FakeLayout()


@pytest.fixture
def model(fake_provider):
    return EditorModel(fake_provider, "")


def make_model(provider, latex="", caret=None):
    m = EditorModel(provider, latex)
    if caret is not None:
        m.set_caret(caret)
    return m


def type_seq(m, seq):
    """Drive a model with a list of tokens: text, or <BS> <DEL> <L> <R>."""
    for s in seq:
        if s == "<BS>":
            m.backspace()
        elif s == "<DEL>":
            m.delete()
        elif s == "<L>":
            m.move(-1)
        elif s == "<R>":
            m.move(1)
        else:
            m.insert_text(s)
    return m


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(scope="session")
def resources_stub():
    """``equations/resources.py`` belongs to the host app and is not part of
    this overlay; if it is absent a minimal stand-in is installed (see
    ``resources_stub.py``)."""
    from .resources_stub import install
    return install()


@pytest.fixture(params=["fake", "real"])
def provider(request):
    """The same behavioural test runs against the fake layout and the real engine."""
    if request.param == "fake":
        return FakeLayout()
    return request.getfixturevalue("real_provider")
