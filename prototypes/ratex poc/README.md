# RaTeX + PySide6 Proof of Concept

This is a deliberately small proof of concept for the architecture proposed for Quick Notes:

    Basic / Advanced editor
              |
              v
            LaTeX
              |
              v
        resident RaTeX DLL
          /          \
         v            v
       SVG           PDF

The Rust DLL embeds RaTeX's KaTeX-compatible fonts, so no TeX installation,
WebView, Node.js, or external font directory is required.

## What this POC proves

- Python can load RaTeX as a native DLL with `ctypes`.
- The same loaded engine can render LaTeX to SVG and PDF.
- SVG is self-contained and vector-based.
- PDF is generated directly by RaTeX's PDF backend.
- The DLL remains loaded between renders, so this is not one-process-per-equation.
- Matrices, fractions, roots, integrals, superscripts, etc. can go through the
  same rendering path.

## Requirements

Windows x64
- Rust toolchain
- Python 3.12+
- PySide6

Install Python dependency:

    py -m pip install PySide6

Build the native bridge:

    cd ratex_bridge
    cargo build --release

Run:

    cd ..
    py python\main.py

The first non-empty line is previewed in the SVG widget. "Write PDF" writes
`ratex_poc_equation.pdf` beside this README.

## Important

This is a renderer/integration POC, not the Quick Notes equation editor.

It intentionally does NOT:
- modify Quick Notes;
- implement MathLive;
- implement equation persistence;
- implement document pagination;
- replace Matplotlib;
- attempt to create a custom AST.

The stored equation representation we would use in Quick Notes can simply remain
LaTeX. MathLive can edit it; RaTeX can render it.

## Why the Rust bridge exists

RaTeX already exposes a C ABI for parsing/layout, but SVG/PDF serialization is
provided by the `ratex-svg` and `ratex-pdf` crates. For Quick Notes, a tiny
`cdylib` wrapper gives Python one resident native library with exactly the two
operations we care about:

    ratex_render_svg(...)
    ratex_render_pdf(...)

The wrapper embeds the KaTeX fonts through RaTeX's `embed-fonts` features.

## Version

POC pins RaTeX 0.1.14.

RaTeX's upstream project currently documents >99.5% KaTeX syntax coverage,
native SVG and vector PDF output, and prebuilt Windows CLI releases. The POC
uses the crates directly instead of the CLI so the renderer can stay resident
in memory.
