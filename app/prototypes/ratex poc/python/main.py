from __future__ import annotations

import ctypes
from ctypes import c_char_p, c_int, c_double, c_size_t, POINTER, c_ubyte
from pathlib import Path
import sys

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QPushButton,
    QTextEdit, QVBoxLayout, QWidget
)
from PySide6.QtSvgWidgets import QSvgWidget


ROOT = Path(__file__).resolve().parent.parent
DLL = ROOT / "ratex_bridge" / "target" / "release" / "quick_notes_ratex_bridge.dll"


class RaTeX:
    def __init__(self, dll_path: Path):
        self.lib = ctypes.CDLL(str(dll_path))

        self.lib.ratex_render_svg.argtypes = [
            c_char_p, c_int, c_double, c_double,
            POINTER(POINTER(c_ubyte)), POINTER(c_size_t)
        ]
        self.lib.ratex_render_svg.restype = c_int

        self.lib.ratex_render_pdf.argtypes = [
            c_char_p, c_int, c_double, c_double,
            POINTER(POINTER(c_ubyte)), POINTER(c_size_t)
        ]
        self.lib.ratex_render_pdf.restype = c_int

        self.lib.ratex_last_error.argtypes = []
        self.lib.ratex_last_error.restype = c_char_p

        self.lib.ratex_free_buffer.argtypes = [POINTER(c_ubyte), c_size_t]
        self.lib.ratex_free_buffer.restype = None

    def _error(self):
        raw = self.lib.ratex_last_error()
        return raw.decode("utf-8", errors="replace") if raw else "Unknown RaTeX error"

    def _call(self, fn, latex: str, display_mode=True, font_size=40.0, padding=10.0):
        data = POINTER(c_ubyte)()
        size = c_size_t()

        rc = fn(
            latex.encode("utf-8"),
            1 if display_mode else 0,
            font_size,
            padding,
            ctypes.byref(data),
            ctypes.byref(size),
        )

        if rc != 0:
            raise RuntimeError(self._error())

        try:
            return ctypes.string_at(data, size.value)
        finally:
            self.lib.ratex_free_buffer(data, size)

    def svg(self, latex: str) -> bytes:
        return self._call(self.lib.ratex_render_svg, latex)

    def pdf(self, latex: str) -> bytes:
        return self._call(self.lib.ratex_render_pdf, latex)


class Window(QMainWindow):
    def __init__(self, engine: RaTeX):
        super().__init__()
        self.engine = engine
        self.setWindowTitle("RaTeX Quick Notes Proof of Concept")
        self.resize(1000, 700)

        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)

        left = QVBoxLayout()
        right = QVBoxLayout()
        layout.addLayout(left, 1)
        layout.addLayout(right, 1)

        left.addWidget(QLabel("LaTeX"))
        self.editor = QTextEdit()
        self.editor.setPlainText(
            r"\frac{a^2+b}{\sqrt{x+1}}"
            "\n\n"
            r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}"
            "\n\n"
            r"\int_0^\infty e^{-x^2}\,dx = \frac{\sqrt{\pi}}{2}"
        )
        left.addWidget(self.editor)

        buttons = QHBoxLayout()
        self.render_button = QPushButton("Render SVG")
        self.pdf_button = QPushButton("Write PDF")
        buttons.addWidget(self.render_button)
        buttons.addWidget(self.pdf_button)
        left.addLayout(buttons)

        self.status = QLabel("Ready")
        left.addWidget(self.status)

        self.svg = QSvgWidget()
        right.addWidget(self.svg, 1)

        self.render_button.clicked.connect(self.render)
        self.pdf_button.clicked.connect(self.write_pdf)

        self.render()

    def render(self):
        # The POC treats each line as a separate formula and previews
        # the first non-empty formula. This deliberately tests the engine,
        # not a document layout system.
        formulas = [x.strip() for x in self.editor.toPlainText().splitlines() if x.strip()]
        latex = formulas[0] if formulas else "x"
        try:
            data = self.engine.svg(latex)
            self.svg.load(QByteArray(data))
            self.status.setText(f"Rendered: {latex}")
        except Exception as exc:
            self.status.setText(f"Error: {exc}")

    def write_pdf(self):
        formulas = [x.strip() for x in self.editor.toPlainText().splitlines() if x.strip()]
        latex = formulas[0] if formulas else "x"
        try:
            data = self.engine.pdf(latex)
            out = ROOT / "ratex_poc_equation.pdf"
            out.write_bytes(data)
            self.status.setText(f"Wrote {out.name} ({len(data):,} bytes)")
        except Exception as exc:
            self.status.setText(f"PDF error: {exc}")


def main():
    if not DLL.exists():
        print(f"Missing {DLL}")
        print("Build the Rust bridge first with:")
        print("  cd ratex_bridge")
        print("  cargo build --release")
        return 1

    app = QApplication(sys.argv)
    engine = RaTeX(DLL)
    window = Window(engine)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
