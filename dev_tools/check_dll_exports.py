"""Fail if the RaTeX bridge DLL lacks one of the functions ``equations/ratex_bridge.py`` loads.

    python dev_tools/check_dll_exports.py resources/native/quick_notes_ratex_bridge.dll

A plain byte search is enough: export names are stored as ASCII in the export table. Used by the
build workflow so a DLL built without the forked layout export is never published.
"""
from __future__ import annotations

import sys
from pathlib import Path

REQUIRED = (b"ratex_render_svg", b"ratex_render_pdf", b"ratex_layout_json", b"ratex_last_error", b"ratex_free_buffer")


def missing_exports(data: bytes) -> list:
    return [name.decode() for name in REQUIRED if name not in data]


def main(argv: list) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    missing = missing_exports(Path(argv[1]).read_bytes())
    if missing:
        print("missing exports: " + ", ".join(missing), file=sys.stderr)
        return 1
    print("all exports present")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
