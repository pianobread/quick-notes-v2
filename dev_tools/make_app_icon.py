"""Build the Quick Notes application icon files from the two SVG masters.

    python dev_tools/make_app_icon.py              # writes into resources/app-icon/
    python dev_tools/make_app_icon.py --out DIR    # somewhere else (a preview, a test)

Inputs (hand-drawn, edit these):
    resources/app-icon/quick-notes.svg        full artwork, used from 48 px up
    resources/app-icon/quick-notes-small.svg  simplified artwork, used for 16 to 32 px

Outputs:
    resources/app-icon/png/quick-notes-<size>.png   one PNG per size
    resources/app-icon/quick-notes.ico              all sizes in one file (PyInstaller, installer, shortcuts)

Why two drawings: the full one has thin lines and small parts that turn to mush in a 16 px tray icon,
so small sizes get a heavier, simpler drawing of the same idea.

Rendering uses Qt's own SVG renderer (already a dependency), so no Pillow. The .ico is written by hand
(PNG-compressed entries, supported by every Windows since Vista) so each size keeps its own artwork;
Pillow's ico writer would rescale one picture instead.
"""
from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path
from typing import Dict, List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
ICON_DIR = ROOT / "resources" / "app-icon"

SIZES = (16, 20, 24, 32, 48, 64, 128, 256)
SMALL_MAX = 32            # sizes up to this use the small drawing
FULL_SVG = "quick-notes.svg"
SMALL_SVG = "quick-notes-small.svg"
ICO_NAME = "quick-notes.ico"


def svg_for(size: int) -> str:
    return SMALL_SVG if size <= SMALL_MAX else FULL_SVG


def render_png(svg_path: Path, size: int) -> bytes:
    """One square, transparent PNG of ``svg_path`` at ``size`` x ``size`` pixels."""
    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        raise SystemExit(f"{svg_path} is not a valid SVG")
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buf, "PNG"):
        raise SystemExit(f"could not encode a {size} px PNG")
    buf.close()
    return bytes(data)


def build_ico(pngs: Dict[int, bytes]) -> bytes:
    """A Windows .ico holding the given PNGs (size -> bytes), smallest first."""
    sizes: List[int] = sorted(pngs)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = len(header) + 16 * len(sizes)
    entries = b""
    body = b""
    for s in sizes:
        data = pngs[s]
        dim = 0 if s >= 256 else s          # 0 means 256 in an ICONDIRENTRY
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(body))
        body += data
    return header + entries + body


def build(out_dir: Path, source_dir: Path = ICON_DIR) -> List[Path]:
    """Render every size into ``out_dir`` and return the files written."""
    for name in (FULL_SVG, SMALL_SVG):
        if not (source_dir / name).is_file():
            raise SystemExit(f"missing {source_dir / name}")
    png_dir = out_dir / "png"
    png_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []
    pngs: Dict[int, bytes] = {}
    for size in SIZES:
        data = render_png(source_dir / svg_for(size), size)
        pngs[size] = data
        path = png_dir / f"quick-notes-{size}.png"
        path.write_bytes(data)
        written.append(path)
    ico_path = out_dir / ICO_NAME
    ico_path.write_bytes(build_ico(pngs))
    written.append(ico_path)
    return written


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=ICON_DIR, help="output folder (default: resources/app-icon)")
    args = parser.parse_args(argv)
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    for path in build(args.out):
        print(f"wrote {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
