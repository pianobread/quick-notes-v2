# PDF export: brief

Full version: `../detailed/pdf-export.md`. User how-to: `../guides/pdf-export.md`. Code: `pdfexport/`, `equations/pdf_export.py`, the `export_*pdf*` methods in `app/application.py`.

* **Pipeline:** note HTML -> `QTextDocument` -> Typst markup -> Typst compiler -> PDF bytes. Qt is only used to *read* the note; Typst does all layout and pagination.
* **Nothing is parsed from HTML by hand.** `qt_to_typst.py` walks Qt's already-resolved paragraphs, lists, tables and runs, so it sees exactly what the editor shows.
* **User text is always a Typst string literal** (`#"..."`), never raw markup, so `* # $ _ @` in a note can never break the document. Keep it that way for every new element.
* **Equations** are RaTeX's vector PDFs, placed as images, one embedded copy per distinct LaTeX string per export. One that fails to render is shown as its red LaTeX source and listed in the completion dialog.
* **Sizes are scaled** by `pdf_font_size / the note's own body size`, so headings, A+/A- text, equations and pictures keep their proportions.
* **Entry points:** note-list Export menu (selected or all, combined or one file per note) and `Ctrl+Shift+P` (current note). Settings: paper, text size, margin, page numbers (category "Export").
* **No Qt widgets, no app layer** inside `pdfexport/`; it needs a `QApplication` to exist (text layout, image decoding) but never shows anything.
* **Runs on the UI thread** with a wait cursor. A big batch freezes the window for its duration.
* **Compiler:** the `typst` pip package, else a `typst` CLI (`QUICK_NOTES_TYPST` or PATH). Neither -> a clear "pip install typst" message, nothing crashes.
* **Tests:** `tests/test_pdf_export.py` (17 tests) and `tests/test_equation_pdf_export.py` run anywhere with a fake RaTeX bridge; the real DLL is not needed.
* **Watch out:** headings are detected by size and weight (exactly 20/16/14 pt and all bold), so a bold 14 pt paragraph becomes a heading; the export has never run against the real Windows DLL here.
