import sys
from pathlib import Path

import pytest

from equations.ratex_bridge import RaTeXBridge, RaTeXUnavailableError, default_dll_path


def test_default_dll_path_points_at_resources_native():
    path = default_dll_path()
    assert path.name == "quick_notes_ratex_bridge.dll"
    assert path.parent.name == "native"


def test_env_override_is_respected(monkeypatch):
    monkeypatch.setenv("QUICK_NOTES_RATEX_DLL", "/some/custom/path.dll")
    assert default_dll_path() == Path("/some/custom/path.dll")


@pytest.mark.skipif(sys.platform == "win32", reason="this checks the non-Windows guard")
def test_bridge_construction_fails_clearly_on_non_windows():
    with pytest.raises(RaTeXUnavailableError):
        RaTeXBridge()


def test_missing_dll_raises_unavailable_error(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    missing = tmp_path / "does_not_exist.dll"
    with pytest.raises(RaTeXUnavailableError):
        RaTeXBridge(dll_path=missing)
