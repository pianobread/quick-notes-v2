# PDF export

Notes can be exported as PDF (selected or all notes, combined or one file per
note) from the note list's **Export** menu / right-click menu, or with
**Ctrl+Shift+P** for the note you are editing. Paper size, text size, margins
and page numbers are under Settings.

## Pipeline

    note HTML --QTextDocument--> Typst markup        pdfexport/qt_to_typst.py
    equation LaTeX --RaTeX--> vector PDF (asset)     pdfexport/assets.py
    Typst compiles markup + assets --> PDF           pdfexport/compiler.py
    orchestration, preamble, combined docs           pdfexport/exporter.py

* Equations are RaTeX's own vector PDFs, placed as images (as in the
  prototype), sized exactly like the editor sizes them (default equation size
  or the note's explicit size), each distinct equation embedded once.
* All user text is written as Typst string literals, so `* # $ _ @` etc.
  can never be read as Typst syntax.
* Sizes are scaled by `PDF text size / note body size`, so headings, A+/A-
  text, equations and pictures keep their proportions.
* Handled: bold/italic/underline/strike, sub/superscript, links, inline code,
  highlight, fonts, headings (also PDF bookmarks), bullet/numbered lists,
  checkboxes, alignment, indentation, RTL paragraphs (detected from the first
  strong character), pictures, tables. Light text colours meant for a dark
  editor are dropped so they don't vanish on white paper.
* An equation RaTeX can't render is shown as its LaTeX source and reported in
  the completion dialog.

## Typst

`typst` (pip) is used as a library; a `typst` CLI on PATH (or
`QUICK_NOTES_TYPST`) is the fallback. Extra fonts placed in `resources/fonts/`
are picked up automatically. Fonts not installed fall back along
Segoe UI -> Arial -> Tahoma -> DejaVu Sans, which also covers Arabic on Windows.

## Not done / worth knowing

* Export runs on the UI thread (wait cursor); very large batches will freeze
  the window briefly.
* Verified here with a stand-in for the RaTeX DLL that returns the prototype's
  real RaTeX PDF; the real DLL itself is Windows-only and wasn't run.
* Tests: `tests/test_pdf_export.py`.
