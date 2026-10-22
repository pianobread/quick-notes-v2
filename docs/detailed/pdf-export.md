# Quick Notes: the PDF export subsystem (`pdfexport/`, `equations/pdf_export.py`)

Turns one or more notes into a PDF. Qt reads the note, Typst lays it out, RaTeX supplies the equations as vector artwork. Nothing in the package shows UI; `app/application.py` wires it to the note list and the keyboard.

Read this before changing how a note element (paragraph, list, table, picture, equation) appears on paper, the page setup, or the export menus.

Last checked against the code: 21 Oct 2026 (build 6). `tests/test_pdf_export.py` and `tests/test_equation_pdf_export.py`: 18 passed with `typst` installed (PySide6 6.x, Linux, offscreen, fake RaTeX bridge). User-facing how-to: `guides/pdf-export.md`.

## At a glance

* **Four stages:** `QTextDocument.setHtml` -> `NoteConverter` (Typst markup) -> `AssetStore` (equation PDFs, pictures) -> `compile_to_pdf` (Typst). `exporter.py` runs them in a temp folder.
* **Read the model, not the HTML.** Qt resolves every paragraph, list, run and table; the converter walks those objects.
* **All user text is a Typst string literal.** Raw markup from note text is impossible.
* **One scale factor per note:** `options.font_size / note body size`. Headings, A+/A-, equations and pictures follow it.
* **Equations:** RaTeX vector PDF per distinct LaTeX, embedded once; failures become red LaTeX source plus a warning.
* **Errors are exceptions of one family:** `PdfExportError` (and `TypstUnavailableError`). The UI turns them into a message box; the app never crashes over an export.
* **UI thread, wait cursor.** No progress, no cancel.
* **Needs a `QApplication`** to exist (text layout and image decoding), but works with the offscreen platform.

## 1. Map of the files

| File | What it is |
|---|---|
| `pdfexport/__init__.py` | Public API: `export_notes_to_pdf`, `export_notes_to_pdf_bytes`, `PdfExportOptions`, `PdfExportResult`, `PdfExportError`, `TypstUnavailableError`, `is_available`, `safe_filename`, `PAPER_LABELS`, `PAPER_SIZES_MM`. Everything outside imports from here (the settings schema also imports `pdfexport.options`). |
| `pdfexport/options.py` | `PdfExportOptions` (frozen dataclass): paper, margin, font size, base font, default equation size, editor body size, page numbers, language. `clamped()` enforces limits; `from_settings()` is duck-typed so the package never imports `app/`. |
| `pdfexport/exporter.py` | Orchestration: Typst preamble, one document for N notes, temp project folder, atomic file write, warning collection. `safe_filename()`. |
| `pdfexport/qt_to_typst.py` | `NoteConverter`: the whole note-to-markup translation (677 lines, the heart of the subsystem). |
| `pdfexport/assets.py` | `AssetStore`: renders each distinct equation once, stores picture bytes de-duplicated by SHA-1, reads a PDF's MediaBox. |
| `pdfexport/compiler.py` | `compile_to_pdf()`: `typst` Python package first, `typst` CLI second. `is_available()`. |
| `pdfexport/typst_text.py` | Tiny escaping and unit helpers: `string_literal`, `text_run`, `pt`, `em`, `font_list`, `rgb`. |
| `equations/pdf_export.py` | `render_equation_pdf_object(latex)` -> PDF bytes plus width/height (from a matching SVG render). The only equation-side code export uses. |
| `app/application.py` | `export_current_note_pdf`, `export_notes_pdf` (file/folder pickers, naming, wait cursor, completion dialog). |
| `ui/note_list.py`, `ui/main_window.py` | The Export menu, the context menu entries, the `Ctrl+Shift+P` shortcut and the signals `export_pdf_requested(list, bool)` and `export_current_pdf_requested`. |
| `app/settings.py`, `app/settings_schema.py` | `pdf_paper`, `pdf_font_size`, `pdf_margin_mm`, `pdf_page_numbers` (and their clamping and the "Export" settings category). |
| `tests/test_pdf_export.py`, `tests/test_equation_pdf_export.py` | Tests (section 9). |

Layering: `app/application` -> `pdfexport` -> (`equations`, `models`, Qt text classes). `pdfexport` imports `models.note.Note` and `equations`, never `app` or `ui`.

## 2. From click to file

```
Export menu / context menu / Ctrl+Shift+P
  NoteListPanel._on_export_pdf_clicked(separate)       selected notes, or ALL notes if none selected
  MainWindow.export_pdf_requested(ids, separate)
  QuickNotesApp.export_notes_pdf(ids, separate)
     get_notes_by_ids -> pdfexport.is_available() -> PdfExportOptions.from_settings(settings)
     file dialog (one combined .pdf)  or  folder dialog (one .pdf per note, "(2)" suffix on clashes)
     wait cursor ON
       for each target: pdfexport.export_notes_to_pdf(notes, path, options)
     wait cursor OFF
     ThemedMessageBox: "Exported ..." + up to 8 warnings + [Open] [Close]
```

* `Ctrl+Shift+P` is a `QShortcut` on the main window (`WidgetWithChildrenShortcut`), so it only works while the note window has focus. It calls `export_current_note_pdf`, which first runs `flush_pending_edits()` so unsaved typing is included, and refuses an empty note.
* `separate=True` only has an effect with more than one note (`separate and len(notes) > 1`). A single note always goes through the save-file dialog.
* `_selected_note_ids()` falls back to the list's current row when nothing is selected, so the Export menu exports that note. Only when there is no current row either does it export **all notes** (`_all_note_ids()`, list order). The context menu's "Export All Notes as PDF" appears only when nothing is selected.
* Order in a combined PDF is the order of the ids passed in: `NotesRepository.get_many()` returns notes in that order and silently drops ids that are deleted or missing. For a multi-selection that is Qt's selection order, which is not necessarily the order on screen.
* Typst-missing is checked in the app before any dialog is shown, so a user without Typst never sees a file picker.

## 3. The generated document

`exporter.build_typst_source()` returns one `main.typ`:

1. **Preamble** (`_preamble`): `#set document(title)`, `#set page(paper, margin, footer)`, `#set text(font list, size, lang, fill: black, fallback: true)`, paragraph leading 0.6em and spacing 0.5em, no justification, table inset 5pt, links blue and underlined, and `#show heading: it => it.body` with `#set text(size: body, weight: "regular")`. That last pair is deliberate: headings exist **only to create PDF bookmarks**. Their look (size, bold) comes from the character formatting the converter writes inside them.
2. **Footer** (if page numbers): `current / total`, 8.5 pt grey.
3. **Per note:** `#pagebreak()` between notes. When more than one note is exported, each note starts with an invisible top-level heading (`#place(hide(heading(level: 1)[...]))`) carrying the note's display name so the PDF outline lists notes, and the note's own headings are pushed one level deeper (`heading_offset=1`).
4. **Document title** is the single note's display name, else "Quick Notes".

A single note gets no wrapper heading, so its outline shows only its own headings (the end-to-end test asserts `["Title here"]`).

Font list: `base_font` (the editor font from settings, default Segoe UI) then `SANS_FALLBACK` = Segoe UI, Arial, Tahoma, Helvetica, DejaVu Sans, Liberation Sans. Typst's `fallback: true` handles missing glyphs (that is what makes Arabic work on Windows). Extra fonts dropped into `resources/fonts/` are picked up by `compiler.bundled_font_dirs()`. That folder does not exist in the current tree; create it to ship fonts.

## 4. Note to markup: `NoteConverter`

`convert(content_html, heading_offset)` makes a `QTextDocument`, sets the HTML, computes the scale, then walks `rootFrame()`. Frames recurse, `QTextTable` becomes a table, a block becomes one `#block(...)[...]`.

### Scale

`_note_body_size()` decides the note's own body size, in this order: `<body style="font-size:..pt">` in the saved HTML (Qt writes it), else the most common run size weighted by characters, else `options.editor_text_size`. `scale = options.font_size / body size`. A note saved at 13 pt exported at 11 pt gives 0.846; a 20 pt heading becomes 16.9 pt.

Px to pt uses `72/96`. Sizes the editor stores in logical pixels (image sizes, left margins, indents of 40 px per step) are multiplied by `PX_TO_PT * scale`. One exception: a picture's explicit size is `px * PX_TO_PT` and the scale is applied once afterwards, through `_fit`.

### Blocks

| Note content | Typst output |
|---|---|
| Plain paragraph | `#block(...)[ ...runs... ]` |
| Empty paragraph | `#block(above: 0pt, below: 0pt, height: 1.1em)[]`, so blank lines keep their height |
| Heading | `#block(sticky: true, above: 0.9em, below: 0.4em)[#heading(level: n)[...]]` |
| List item | block with `set par(hanging-indent: ...)`, a fixed-width marker box then the text; nesting is an `inset` computed from the list's indent |
| Alignment | `set align(center/left/right)`; justify -> `set par(justify: true)`; the default side for the paragraph direction is omitted |
| RTL | `set text(dir: rtl)` when Qt says so or the first strongly directional character is R/AL (`is_rtl_text`); the inset moves to the right |
| Table | `#table(columns: (1fr,) * n, stroke, inset: 5pt, table.cell(colspan/rowspan)[...])`; stroke is a 0.5 pt grey line when the Qt table has a border, else none; spanned-over cells are skipped |

**Heading detection** (`_heading_level`): first Qt's own `headingLevel()` (HTML `<h1>`-`<h6>`); otherwise the paragraph counts as a heading only if every non-blank run has one font size that is exactly 20, 16 or 14 pt (after rounding to 0.1) and weight >= 600. Those three sizes are what the editor's Heading 1/2/3 buttons apply (`ui/editor.py::set_heading`). Checked: a paragraph that is only bold 14 pt text becomes level 3; bold 14 pt followed by plain text does not; non-bold 14 pt does not.

**Lists:** markers come from `list_marker()`: disc, circle, square as bullet characters, decimal, lower/upper alpha, lower/upper roman, with Qt's missing suffix replaced by ".". Numbers use `itemNumber + start`. Marker width grows with its length so "10." and "viii." line up.

**Checkboxes:** a first text character of ballot-box glyphs (the editor's checkbox lists) is replaced by a *drawn* box (stroke, with two lines for a tick), not a font glyph, so it cannot depend on fonts.

### Runs (`_style`)

Character formatting becomes nested Typst calls in a fixed order: `#text(size, weight, style, font, fill)` -> `#highlight` (background, or the grey code tint for monospace fonts) -> `#strike` -> `#underline` (not for links) -> `#super` / `#sub` -> `#link`.

* **Size** is written only when it differs from the PDF body size by more than 0.05 pt.
* **Font** is written only when the run's family differs from `base_font`; `font_stack()` appends fallbacks by guessed category (mono, serif, sans) from name lists in the module.
* **Colour:** a solid foreground is kept unless it is nearly white (luma >= 0.85) or fully transparent. This is how dark-theme text stays visible on white paper. Link text keeps the preamble's blue.
* **Translucent backgrounds** are flattened onto white (`_flatten_over_white`).
* **Tabs** become `#h(2em)`, soft line breaks (U+2028) become `#linebreak()`, object replacement characters are dropped.

### Pictures and equations

* **Equations** (`equation://v2/...` image sources, decoded with `equations.model.decode_equation_uri`): `AssetStore.equation(latex)`; size is the explicit width/height in the HTML if the user resized it, otherwise the asset's reference size scaled by `equation_font_size / REFERENCE_EM` (100) and the note scale. Placed as `#box(baseline: 50% - 0.3em, image(...))`, which centres the equation on the text line the way the editor does.
* **Pictures:** `data:` URIs (how the editor stores them) are decoded; other names are tried as file paths or file URLs. PNG, JPEG, GIF, WebP and SVG pass through unchanged (type sniffed from the bytes, not the name); anything else is re-encoded to PNG with `QImage`. Unreadable or unsupported pictures become a boxed "[picture]" placeholder plus a warning.
* **Fit:** `_fit()` only ever shrinks an object, to the text width and 90 % of the text height, so nothing overflows a page.

## 5. Equations in detail (`assets.py`, `equations/pdf_export.py`)

* `AssetStore.equation()` strips the LaTeX, returns the cached result for a repeated string, otherwise calls `render_equation_pdf_object(latex, font_size=REFERENCE_EM, padding=REFERENCE_PADDING)`.
* `render_equation_pdf_object` calls `renderer.render_pdf` **and** `renderer.render_svg` with identical parameters. The SVG is rendered only to read its width and height, which avoids a PDF parser. Both go through `equations/renderer.py` (the one door to the Rust engine), so the exported equation is the same layout as the screen.
* `assets.py` then reads the PDF's own MediaBox (`pdf_page_size`, a regex over the first 200 kB; works because RaTeX writes plain objects). If the PDF's aspect ratio differs from the SVG's by more than 2 %, the width is recomputed from the PDF so the image is never stretched.
* Files are named `assets/eq-N.pdf` and `assets/img-N.ext`. The same equation in ten notes of one export is stored and embedded once. Pictures dedupe by SHA-1 of the bytes.
* `EquationRenderError` and any other exception are caught per equation: it is recorded in `failed_equations`, a warning is added, and the LaTeX is printed as red monospace text in a pale-red box. One bad equation never aborts the export. (The RaTeX renderer still logs the failure at ERROR; export does not pass `quiet=True`.)
* If the engine is unavailable (not Windows, DLL missing) every equation falls back to source, and the completion dialog says so.

## 6. Compiling (`compiler.py`)

* Preferred: `typst.compile(main, root=project_dir, font_paths=..., format="pdf")`. The Typst root is the temp folder, so the document can only read files that were written into it.
* Fallback: the CLI from `QUICK_NOTES_TYPST` (must be an existing file) or `PATH`, run with a 120 s timeout and `CREATE_NO_WINDOW` on Windows.
* The result must start with `%PDF`.
* Neither available -> `TypstUnavailableError` with an install message. `is_available()` is what the app checks first.
* Packaging: the PyInstaller spec uses `collect_all('typst')`; remove that and a frozen build loses the compiler. `requirements.txt` pins `typst>=0.14`.

`exporter.export_notes_to_pdf` writes to `<name>.pdf.tmp` and renames, so a failed export never leaves a half-written PDF. Typst's compile error text is surfaced to the user, so a markup bug shows as "Typst could not build the PDF" with the Typst message.

## 7. Settings

| Setting (`app/settings.py`) | Default | Limits | Notes |
|---|---|---|---|
| `pdf_paper` | `a4` | `a4`, `a5`, `us-letter`, `us-legal` | Keys are Typst paper names, passed straight to `#set page(paper:)`. Unknown values fall back to `a4`. |
| `pdf_font_size` | 11 pt | 7 to 24 | Body size on paper; everything else scales from it. |
| `pdf_margin_mm` | 20 | 5 to 50 | |
| `pdf_page_numbers` | true | | |

Other settings read by `from_settings()`: `editor_font` (base font), `equation_font_size` (default 16), `text_size` (13, used only when the note carries no body size). Limits live in **two places** (`options.py` constants and `Settings.clamped()`) and must be changed together. The settings window shows these four under the "Export" category (`settings_schema.py`).

## 8. Gotchas and design decisions

* **Why walk `QTextDocument`:** the saved HTML is Qt's own dialect; re-parsing it would be fragile. Do not replace this with an HTML parser.
* **Why string literals:** a string is never interpreted by Typst and avoids smart quotes. `text_run` and `string_literal` are the only ways text should enter the markup. A new element that interpolates user text any other way is a bug.
* **Headings are bookmarks only.** Their appearance is character formatting. If you restyle headings through `#show heading`, you will double-apply sizes.
* **Heading detection is a heuristic** tied to the editor's three sizes. Change the editor's heading sizes and `_HEADING_SIZES` together. Consequence today: a user who makes a whole paragraph bold 14, 16 or 20 pt gets a bookmark for it.
* **Scale and `_fit` interact:** explicit equation sizes are scaled; picture sizes are scaled and then fitted. A very large picture is shrunk to page width, never enlarged.
* **No page-break control** inside notes: Typst breaks wherever the content falls. Headings are `sticky` so they do not end a page alone. Tables follow Typst's default and may split across pages.
* **Fonts differ by machine.** Without `resources/fonts/`, output depends on installed fonts (and Typst's embedded fallbacks). Compare PDFs from two machines before assuming a layout bug.
* **Blocking:** the export loop runs on the UI thread; the wait cursor is restored in every exit path. Listed in `project/open-issues.md`. If you move work to a thread, the Typst compile is the safe candidate (about 80 % of the measured 277 ms for a one-page, 20-equation note, see `project/history.md`); the converter uses Qt text and image classes and was never tried off the GUI thread.
* **Warnings** are de-duplicated by text, and the dialog shows at most 8.
* **`export_notes_to_pdf_bytes` rejects an empty list** with `PdfExportError("There are no notes to export.")`; an empty *note* produces a valid, nearly blank PDF.
* **Not covered:** nested tables get no special handling beyond recursion; images inside table cells use the same code path; text columns, headers and footers other than page numbers, a table of contents, and custom page breaks do not exist.

## 9. Tests

`tests/test_pdf_export.py` (17 tests) swaps in `PdfFakeBridge` through `renderer.set_bridge_factory`: a copy of the shared `FakeRaTeXBridge` whose `render_pdf` returns a tiny valid PDF that Typst can really import, and which raises for `\badcommand`. They cover escaping, units and fonts, RTL and list markers, MediaBox parsing, character formatting, shared equation assets, equation fallback, explicit equation size, picture re-encoding, headings/lists/checkboxes/alignment, scaling, dropping pale text, and (marked `needs_typst`, using `pypdf`) real PDFs: text, bookmarks, combined export with one page per note, empty input. `tests/test_equation_pdf_export.py` checks `render_equation_pdf_object`.

Run: `QT_QPA_PLATFORM=offscreen python -m pytest -q tests/test_pdf_export.py tests/test_equation_pdf_export.py` (needs `PySide6 typst`; `pypdf` for the bookmark tests). They are skipped, not failed, when Typst or pypdf is absent. Nothing here exercises the real RaTeX DLL, the file dialogs or the completion dialog.

## 10. Where to start for common changes

| You want to | Start in |
|---|---|
| Support a new inline format (e.g. a new highlight) | `NoteConverter._style` |
| Change how a block type looks | `NoteConverter._block` (and `_table`) |
| Add a paper size | `options.PAPER_SIZES_MM` and `PAPER_LABELS`; also the clamping in `Settings.clamped()` |
| Add a new export option | `options.py` field, `from_settings`, `Settings` field and clamp, `settings_schema.py` field, preamble in `exporter.py` |
| Change equation sizing or alignment | `NoteConverter._equation`, `assets.py` |
| Change the page furniture (footer, title) | `exporter._preamble` |
| Add an export entry point | the `NoteListPanel` / `MainWindow` signals and `QuickNotesApp.export_notes_pdf` |
| Make it non-blocking | `QuickNotesApp.export_notes_pdf` (move only `compile_to_pdf`) |
