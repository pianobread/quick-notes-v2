"""The application icon: the built files are complete and current, the loader is safe, and the
packaging points at files that exist."""
from __future__ import annotations

import inspect
import os
import re
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "dev_tools"))

import make_app_icon as tool  # noqa: E402
from ui import app_icon  # noqa: E402

ICON_DIR = ROOT / "resources" / "app-icon"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(scope="module", autouse=True)
def _qapp():
    yield QApplication.instance() or QApplication([])


def _png_size_and_type(data: bytes):
    assert data[:8] == PNG_SIGNATURE
    width, height = struct.unpack(">II", data[16:24])
    return width, height, data[25]          # colour type 6 = RGBA


# -- the built files -----------------------------------------------------------

def test_every_size_has_a_png_of_exactly_that_size_with_alpha():
    for size in tool.SIZES:
        data = (ICON_DIR / "png" / f"quick-notes-{size}.png").read_bytes()
        assert _png_size_and_type(data) == (size, size, 6), size


def test_ico_lists_every_size_and_each_entry_is_the_matching_png():
    blob = (ICON_DIR / tool.ICO_NAME).read_bytes()
    reserved, kind, count = struct.unpack("<HHH", blob[:6])
    assert (reserved, kind) == (0, 1)
    assert count == len(tool.SIZES)
    seen = []
    for i in range(count):
        width, height, _c, _r, planes, bits, length, offset = struct.unpack("<BBBBHHII", blob[6 + 16 * i:22 + 16 * i])
        size = width or 256                  # 0 means 256
        assert (height or 256) == size
        assert (planes, bits) == (1, 32)
        data = blob[offset:offset + length]
        assert len(data) == length
        assert _png_size_and_type(data)[:2] == (size, size)
        seen.append(size)
    assert seen == sorted(tool.SIZES)


def test_the_ico_builder_keeps_each_sizes_own_artwork():
    one = tool.build_ico({16: PNG_SIGNATURE + b"a" * 20, 256: PNG_SIGNATURE + b"b" * 30})
    assert struct.unpack("<H", one[4:6])[0] == 2
    assert one[6] == 16 and one[22] == 0         # 256 is stored as 0


def test_small_sizes_use_the_small_drawing_and_large_sizes_the_full_one():
    assert {tool.svg_for(s) for s in tool.SIZES if s <= 32} == {tool.SMALL_SVG}
    assert {tool.svg_for(s) for s in tool.SIZES if s > 32} == {tool.FULL_SVG}


def _largest_channel_difference(a: QImage, b: QImage) -> int:
    """The biggest difference in any colour channel of any pixel (0 to 255). A mean over the whole image
    would hide a small part, such as the cursor, changing colour."""
    a = a.convertToFormat(QImage.Format.Format_ARGB32)
    b = b.convertToFormat(QImage.Format.Format_ARGB32)
    assert a.size() == b.size()
    return max(abs(x - y) for x, y in zip(bytes(a.constBits()), bytes(b.constBits())))


@pytest.mark.parametrize("size", [32, 256])
def test_committed_pngs_match_the_svgs(size):
    """Editing an SVG without re-running dev_tools/make_app_icon.py is caught here. The tolerance only
    absorbs anti-aliasing differences between Qt versions, never a changed shape or colour."""
    committed = QImage(str(ICON_DIR / "png" / f"quick-notes-{size}.png"))
    fresh = QImage.fromData(tool.render_png(ICON_DIR / tool.svg_for(size), size))
    assert _largest_channel_difference(committed, fresh) <= 48


# -- the drawings ----------------------------------------------------------------

@pytest.mark.parametrize("name", [tool.FULL_SVG, tool.SMALL_SVG])
def test_svgs_use_only_what_qt_draws_faithfully(name):
    text = (ICON_DIR / name).read_text(encoding="utf-8")
    root = ElementTree.fromstring(text)
    assert root.attrib["viewBox"] == "0 0 256 256"
    forbidden = {"filter", "mask", "clipPath", "image", "text", "style", "foreignObject", "pattern"}
    tags = {el.tag.split("}")[-1] for el in root.iter()}
    assert not tags & forbidden, tags & forbidden
    assert "currentColor" not in text            # an app icon has its own colours, unlike resources/icons


# -- the loader ----------------------------------------------------------------

def test_loader_returns_an_icon_with_the_small_and_large_sizes():
    icon = app_icon.load_app_icon()
    assert icon is not None and not icon.isNull()
    sizes = {s.width() for s in icon.availableSizes()}
    assert {16, 32, 256} <= sizes


def test_loader_returns_none_when_the_folder_is_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(app_icon.resources, "find", lambda *parts: tmp_path / "nowhere")
    assert app_icon.load_app_icon() is None


def test_loader_ignores_unrelated_files_and_never_raises(monkeypatch, tmp_path):
    (tmp_path / "notes.txt").write_text("not an icon")
    (tmp_path / "quick-notes-big.png").write_bytes(b"x")     # name does not match the size pattern
    monkeypatch.setattr(app_icon.resources, "find", lambda *parts: tmp_path)
    assert app_icon.load_app_icon() is None


def test_the_app_asks_for_the_icon_before_the_stock_one():
    from app.application import QuickNotesApp
    source = inspect.getsource(QuickNotesApp.__init__)
    assert source.index("load_app_icon()") < source.index("standardIcon")


# -- packaging ---------------------------------------------------------------------

def test_the_freeze_bundles_the_icon_folder_and_embeds_the_ico():
    spec = (ROOT / "packaging" / "QuickNotes.spec").read_text(encoding="utf-8")
    assert "'app-icon'" in spec
    assert re.search(r"icon\s*=\s*exe_icon", spec)


@pytest.mark.parametrize("project", [
    "setup/src/Installer/QuickNotes.Setup.csproj",
    "setup/src/Updater/QuickNotes.Updater.csproj",
])
def test_installer_and_updater_point_at_an_ico_that_exists(project):
    path = ROOT / project
    match = re.search(r"<ApplicationIcon>(.+?)</ApplicationIcon>", path.read_text(encoding="utf-8"))
    assert match, f"{project} has no ApplicationIcon"
    assert (path.parent / match.group(1)).resolve().is_file()
