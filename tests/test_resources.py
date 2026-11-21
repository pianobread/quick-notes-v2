"""utils.resources: where the DLL / web host / web files are looked for (dev tree vs installed)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from utils import resources

SOURCE = Path(resources.__file__).resolve().parent.parent / "resources"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv("QUICKNOTES_RESOURCES_DIR", raising=False)
    monkeypatch.delenv("QUICK_NOTES_RATEX_DLL", raising=False)
    monkeypatch.delenv("QUICK_NOTES_WEBHOST", raising=False)


def _freeze(monkeypatch, tmp_path, with_meipass=True):
    """Fake the installed layout: <tmp>/app/QuickNotes.exe with bundled data in app/_internal."""
    app = tmp_path / "app"
    (app / "_internal").mkdir(parents=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "QuickNotes.exe"))
    if with_meipass:
        monkeypatch.setattr(sys, "_MEIPASS", str(app / "_internal"), raising=False)
    return app


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def test_dev_layout_is_the_source_tree():
    assert resources.candidate_dirs() == [SOURCE]
    assert resources.find("native", "x.dll") == SOURCE / "native" / "x.dll"
    assert resources.resources_dir() == SOURCE


def test_frozen_candidate_order(monkeypatch, tmp_path):
    app = _freeze(monkeypatch, tmp_path)
    assert resources.candidate_dirs() == [
        tmp_path / "resources", app / "resources", app / "_internal" / "resources", SOURCE]


def test_env_wins_over_everything(monkeypatch, tmp_path):
    app = _freeze(monkeypatch, tmp_path)
    _touch(tmp_path / "resources" / "native" / "a.dll")
    env = tmp_path / "custom"
    _touch(env / "native" / "a.dll")
    monkeypatch.setenv("QUICKNOTES_RESOURCES_DIR", str(env))
    assert resources.candidate_dirs()[0] == env
    assert resources.find("native", "a.dll") == env / "native" / "a.dll"
    assert resources.resources_dir() == env


def test_installed_layout_wins_over_bundled(monkeypatch, tmp_path):
    app = _freeze(monkeypatch, tmp_path)
    installed = _touch(tmp_path / "resources" / "native" / "a.dll")
    _touch(app / "_internal" / "resources" / "native" / "a.dll")
    assert resources.find("native", "a.dll") == installed


def test_per_file_fallback_to_bundled(monkeypatch, tmp_path):
    app = _freeze(monkeypatch, tmp_path)
    _touch(tmp_path / "resources" / "native" / "a.dll")            # installed has only the dll
    icon = _touch(app / "_internal" / "resources" / "icons" / "b.svg")
    assert resources.find("native", "a.dll") == tmp_path / "resources" / "native" / "a.dll"
    assert resources.find("icons", "b.svg") == icon


def test_nothing_found_returns_preferred_default(monkeypatch, tmp_path):
    _freeze(monkeypatch, tmp_path)
    assert resources.find("native", "missing.dll") == tmp_path / "resources" / "native" / "missing.dll"
    assert resources.resources_dir() == SOURCE or resources.resources_dir().is_dir()


def test_resources_dir_prefers_first_existing_directory(monkeypatch, tmp_path):
    app = _freeze(monkeypatch, tmp_path)
    (app / "resources").mkdir()
    assert resources.resources_dir() == app / "resources"


def test_frozen_without_meipass_uses_internal_folder(monkeypatch, tmp_path):
    app = _freeze(monkeypatch, tmp_path, with_meipass=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert app / "_internal" / "resources" in resources.candidate_dirs()


def test_duplicates_are_removed(monkeypatch):
    monkeypatch.setenv("QUICKNOTES_RESOURCES_DIR", str(SOURCE))
    assert resources.candidate_dirs() == [SOURCE]


def test_call_sites_use_the_installed_layout(monkeypatch, tmp_path):
    from equations.ratex_bridge import default_dll_path
    from webhost.client import default_command
    from pdfexport.compiler import bundled_font_dirs

    _freeze(monkeypatch, tmp_path)
    dll = _touch(tmp_path / "resources" / "native" / "quick_notes_ratex_bridge.dll")
    exe = _touch(tmp_path / "resources" / "native" / "webhost" / "QuickNotes.WebHost.exe")
    web = _touch(tmp_path / "resources" / "web" / "index.html").parent
    fonts = tmp_path / "resources" / "fonts"
    fonts.mkdir()
    assert default_dll_path() == dll
    assert default_command()[:3] == [str(exe), "--web-root", str(web)]
    assert str(fonts) in bundled_font_dirs()


def test_call_site_env_overrides_keep_precedence(monkeypatch, tmp_path):
    from equations.ratex_bridge import default_dll_path
    from webhost.client import default_command

    _freeze(monkeypatch, tmp_path)
    _touch(tmp_path / "resources" / "native" / "quick_notes_ratex_bridge.dll")
    monkeypatch.setenv("QUICKNOTES_RESOURCES_DIR", str(tmp_path / "other"))
    monkeypatch.setenv("QUICK_NOTES_RATEX_DLL", "/custom.dll")
    monkeypatch.setenv("QUICK_NOTES_WEBHOST", "fake-host --x")
    assert default_dll_path() == Path("/custom.dll")
    assert default_command() == ["fake-host", "--x"]


def test_webhost_exe_and_web_root_resolve_independently(monkeypatch, tmp_path):
    from webhost.client import default_command

    _freeze(monkeypatch, tmp_path)
    exe = _touch(tmp_path / "resources" / "native" / "webhost" / "QuickNotes.WebHost.exe")
    cmd = default_command()          # no web folder installed anywhere
    assert cmd[0] == str(exe)
    assert cmd[2] == str(tmp_path / "resources" / "web")


def test_a_single_file_host_from_before_the_split_is_still_found(monkeypatch, tmp_path):
    from webhost.client import default_command

    _freeze(monkeypatch, tmp_path)
    old = _touch(tmp_path / "resources" / "native" / "QuickNotes.WebHost.exe")
    assert default_command()[0] == str(old)
    new = _touch(tmp_path / "resources" / "native" / "webhost" / "QuickNotes.WebHost.exe")
    assert default_command()[0] == str(new)


def test_launcher_layout_counts_as_installed(monkeypatch, tmp_path):
    """<install>/app/QuickNotes.exe running src/main.py (embeddable Python, not a freeze): resources are the sibling folder."""
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", str(app / "QuickNotes.exe"))
    assert resources._frozen() is True
    assert tmp_path / "resources" in resources.candidate_dirs()
