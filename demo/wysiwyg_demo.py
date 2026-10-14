r"""Interactive demo of the WYSIWYG equation editor, using the real RaTeX DLL.

Windows (from the project root, after building the DLL with
``native\ratex_bridge\build_windows.ps1``)::

    python demo\wysiwyg_demo.py
    python demo\wysiwyg_demo.py "\frac{a}{b}+\sqrt{x}"
    python demo\wysiwyg_demo.py --dll C:\path\to\quick_notes_ratex_bridge.dll

Linux / macOS work too if you built the bridge for that platform and pass
``--dll`` (or set QUICK_NOTES_RATEX_DLL).

Try:  ``a/b``  ``x^2``  ``x_i``  ``sqrt``  ``\alp`` + Tab  (two spaces -> \;)
      click anywhere, drag to select, arrows / Home / End, Up / Down between
      numerator and denominator, Backspace/Delete on empty structures,
      Ctrl+Z / Ctrl+Y, Ctrl+C / Ctrl+V, double-click to select an item.

``--selftest`` runs a few scripted edits headlessly and exits non-zero on failure
(useful to check a freshly built DLL: ``set QT_QPA_PLATFORM=offscreen``).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("latex", nargs="?", default=r"x^{2}+\frac{a}{b}")
    ap.add_argument("--dll", help="path to the forked RaTeX bridge (default: resources/native or QUICK_NOTES_RATEX_DLL)")
    ap.add_argument("--selftest", action="store_true", help="scripted headless check, then exit")
    ap.add_argument("--point-size", type=float, default=28.0)
    args = ap.parse_args(argv)

    if args.dll:
        os.environ["QUICK_NOTES_RATEX_DLL"] = args.dll
    if args.selftest:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from equations import renderer
    from equations.ratex_bridge import RaTeXBridge, RaTeXUnavailableError

    try:
        bridge = RaTeXBridge()
    except (RaTeXUnavailableError, OSError) as exc:
        print(f"Cannot load the RaTeX bridge: {exc}", file=sys.stderr)
        return 2
    if not bridge.supports_layout_json:
        print("This DLL has no ratex_layout_json export: rebuild it from the forked crates "
              "(native/ratex_bridge/build_windows.ps1).", file=sys.stderr)
        return 2
    renderer.set_bridge_factory(lambda: bridge)

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

    from equations.wysiwyg import WysiwygEquationEditor

    app = QApplication.instance() or QApplication(sys.argv)
    win = QWidget()
    win.setWindowTitle("Quick Notes - WYSIWYG equation editor demo")
    lay = QVBoxLayout(win)
    editor = WysiwygEquationEditor(latex=args.latex, font_point_size=args.point_size)
    editor.setMinimumHeight(160)
    out = QLabel()
    out.setTextInteractionFlags(Qt.TextSelectableByMouse)
    out.setStyleSheet("font-family: Consolas, monospace; padding: 6px;")
    status = QLabel()
    status.setStyleSheet("color: #b00020; padding: 2px 6px;")

    def refresh_text(*_):
        out.setText("LaTeX: " + editor.latex())

    def on_fail(msg):
        status.setText("invalid LaTeX (showing last good render): " + msg[:120])

    editor.latexChanged.connect(refresh_text)
    editor.latexChanged.connect(lambda _t: status.setText("") if not editor.model.stale else None)
    editor.renderFailed.connect(on_fail)
    editor.editingFinished.connect(lambda: print("editingFinished:", editor.latex()))
    editor.cancelled.connect(lambda: print("cancelled"))
    refresh_text()
    lay.addWidget(editor, 1)
    lay.addWidget(out)
    lay.addWidget(status)
    win.resize(720, 320)
    win.show()
    editor.setFocus()

    if args.selftest:
        return _selftest(editor, app)
    return app.exec()


def _selftest(editor, app) -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    failures = []

    def check(label, got, want):
        ok = got == want
        print(f"{'ok  ' if ok else 'FAIL'} {label}: {got!r}" + ("" if ok else f" (wanted {want!r})"))
        if not ok:
            failures.append(label)

    editor.set_latex("")
    QTest.keyClicks(editor, "a/b")
    check("a/b", editor.latex(), r"\frac{a}{b}")
    editor.set_latex("")
    QTest.keyClicks(editor, "x^2")
    QTest.keyClick(editor, Qt.Key_Right)
    QTest.keyClicks(editor, "+1")
    check("x^2 then Right +1", editor.latex(), r"x^{2}+1")
    editor.set_latex("")
    QTest.keyClicks(editor, "sqrt")
    check("sqrt", editor.latex(), r"\sqrt{}")
    editor.set_latex("")
    QTest.keyClicks(editor, "\\alpha")
    check("\\alpha", editor.latex(), r"\alpha")
    editor.set_latex("")
    QTest.keyClicks(editor, "a  b")
    check("two spaces", editor.latex(), r"a \;b")
    editor.set_latex("x")
    QTest.keyClicks(editor, "\\bad")
    check("invalid keeps last render", (editor.model.stale, editor.model.render_text), (True, "x"))
    pix = editor.grab()
    check("paints while invalid", pix.isNull(), False)
    print("selftest:", "FAILED" if failures else "passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
