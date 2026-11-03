# Quick Notes: the equations subsystem (`equations/`, `native/`, `resources/native/`)

How an equation is stored, rendered, edited, copied and exported. LaTeX is the only canonical form;
one native engine (RaTeX, a Rust re-implementation of KaTeX) turns it into SVG, PDF or a layout tree.
Everything the user sees of equations is built on that.

Read this before changing how equations look, are typed, are saved in a note, or are exported. The
dialog window itself, the inline painting in the editor and the clipboard glue live in `ui/` and are
described in `detailed/ui.md`; this doc covers what they call.

Last checked against the code: 20 Oct 2026 (build 6). Tests: 592 passed / 137 skipped without the
native engine on Linux; with a Linux build of the bridge (section 9) 727 pass and 2 fail by design.

## At a glance

* **LaTeX is the only stored form.** A note holds `<img src="equation://v2/...">`; the payload is just the LaTeX plus which mode made it.
* **One engine, one door.** RaTeX (Rust, loaded as a DLL through `ctypes`) renders SVG, PDF and a layout tree; only `equations/renderer.py` may call it.
* **Vector painting.** The note editor paints equations as cached, tinted SVG at any size; bitmaps exist only for dialog previews.
* **Visual editor** (`equations/wysiwyg/`): Qt-free model and rules, caret and selection computed from RaTeX's box tree; invalid LaTeX keeps the last good render.
* **LaTeX mode** accepts real LaTeX plus `a/b` and `sqrt(x)`; both modes sit behind one toggle in `ui/equation_dialog.py`.
* **Without the engine** (not Windows, DLL missing) equations show a placeholder and the app still runs.
* **Tests:** 592 pass / 137 skip anywhere; 727 pass with the prebuilt Linux bridge in `dev_tools/lib`.
* **Watch out for:** a few leftover modules from the old two-editor design (section 10) and the double layout pass per keystroke (section 11).

## 1. The shape of it

```
                 typed in the equation dialog
   Visual mode (equations/wysiwyg)          LaTeX mode (ui/latex_line_edit + equations/latex.py)
            \                                    /
             +---------->  LaTeX string  <------+            stored as  equation://v2/<base64url json>
                              |                                         inside the note's HTML <img src>
                              v
                    equations/renderer.py        <- the one door to the engine
                              |
                    equations/ratex_bridge.py  (ctypes, resident DLL)
                              |
                quick_notes_ratex_bridge.dll   (Rust: ratex-parser / -layout / -svg / -pdf)
                    |             |                 |
                  SVG          PDF bytes        layout JSON (box tree + source ranges)
                    |             |                 |
   note editor / previews    PDF export      caret and selection in the visual editor
```

Nothing above `equations/renderer.py` may touch the DLL. Nothing in `equations/` imports `ui/`
(`resources.py` is the one module that knows Qt, to turn SVG into something paintable).

## 2. Map of the files

| File | Qt? | What it is |
|---|---|---|
| `model.py` | no | `equation://` URIs: `encode_equation_uri(latex, editor)`, `decode_equation_uri`, `find_equation_resource_names`. v2 = base64url of `{"version":2,"latex":...,"editor":...}` (editor is `basic` or `advanced`); v1 (old Matplotlib era, raw source) decodes through `latex.basic_syntax_to_latex`. Corrupt data returns `None`, never raises. |
| `renderer.py` | no | Public API: `render_svg`, `render_pdf`, `render_layout`, `is_available`, `layout_available`, `set_bridge_factory` (tests). Wraps every failure as `EquationRenderError`. `quiet=True` logs at DEBUG (live previews). |
| `ratex_bridge.py` | no | `RaTeXBridge`: loads the DLL once with `ctypes`, one lock around calls (Rust keeps its last error thread-locally), frees every buffer in a `finally`. `QUICK_NOTES_RATEX_DLL` overrides the path. Windows only unless that variable is set. |
| `resources.py` | yes | `equation_vector()` (tinted `QSvgRenderer`, used by the note editor, the visual editor and exports), `render_equation_image()` (bitmap, used by dialog previews), `render_error_placeholder()`, caches, `clear_preview_cache()`, `clear_cache()`. |
| `cache.py` | no | `EquationCache`: thread-safe LRU bounded by entries and optionally bytes (`max_bytes` + `cost`). `make_cache_key` = SHA-256 of the parts. |
| `latex.py` | no | LaTeX-mode friendly syntax -> LaTeX: `a/b`, `(a+b)/(c+d)`, `sqrt(x)`, `sqrt[3](x)`; extra spaces -> `\;`; strips `$..$`. Everything else passes through untouched. `is_representable_as_basic()`. |
| `basic_editor.py` | no | `convert()` and `validate()` for LaTeX mode (`ui/equation_dialog.py` imports `convert`). |
| `latex_editing.py` | no | Pure `(text, cursor)` helpers for the LaTeX-mode field: command completion, auto-closing brackets, bracket jumping. |
| `latex_commands.py` | no | The command names RaTeX actually implements (`COMMON_COMMANDS` first, then `OTHER_COMMANDS`), used for autocomplete and detection. Generated from RaTeX 0.1.14's registry; regenerate if the crate version changes. |
| `latex_detect.py` | no | Find math in pasted/selected text (`$..$`, `$$`, `\[..\]`, `\(..\)`, `\begin{equation}`, fenced blocks, bare LaTeX lines) with a confidence level; `wrap_latex()` is the reverse used when copying. A caller-supplied validator (RaTeX) decides, so a wrong guess stays plain text. |
| `pdf_export.py` | no | `render_equation_pdf_object(latex)` -> PDF bytes + size. Used by `pdfexport/assets.py`. |
| `advanced_editor.py` | no | `try_convert_to_basic()`. **Unused by the app** (tests only); see section 10. |
| `wysiwyg/` | mostly | The visual editor, section 5. |

Outside the package: `native/ratex_bridge/` (Rust source and build scripts), `resources/native/quick_notes_ratex_bridge.dll` (the shipped build), `ui/inline_images.py`, `ui/equation_dialog.py`, `ui/latex_line_edit.py`, `ui/equation_palette.py`, `ui/equation_clipboard.py`, `pdfexport/assets.py`, `demo/wysiwyg_demo.py`.

## 3. Storage in a note

An equation is an inline `<img src="equation://v2/...">` in `content_html`. The payload carries
only the LaTeX and an `editor` marker, never a rendering, so a note stays editable after any change to the renderer.

* `editor="advanced"` = made in Visual mode, `"basic"` = LaTeX mode. It only decides which mode a
  double-click reopens in; older or missing markers get a safe guess. Both modes store plain LaTeX.
* An explicit size is the `<img>` `width`/`height`; with none the equation follows
  **Settings > Equation font size** (points, like text). Qt does not export a font size for an image
  fragment, which is why size lives on the image. Vertical alignment is `middle` (older notes are migrated on load).
* Equation colour follows the text colour unless `equation_color` is set. Colour is applied to the
  SVG (`_recolor_svg`), not stored.

## 4. Rendering (`renderer.py`, `resources.py`)

* **Vector first.** The note editor never uses bitmaps for equations: `equation_vector(latex, color)`
  renders once at `REFERENCE_EM = 100` px with 2 px padding and the result is scaled to any size, so
  it is sharp at every text size and screen scale. `InlineImageHandler` (`ui/inline_images.py`) paints
  it directly. It must derive from `QPyTextObject`; a plain `QTextObjectInterface` subclass is silently rejected.
* **Recolouring** only rewrites paint attributes already present (`fill`, `stroke` that are not
  `none`). RaTeX draws glyphs as filled paths with `stroke="none"`; forcing a stroke (an earlier
  version) made every equation look bold.
* **Sizes in the SVG** come from the viewBox (1 unit = 1 logical px). Qt's `defaultSize()` would read RaTeX's `pt` width/height as 1.25 px.
* **Bitmaps** (`render_equation_image`) exist for the dialog previews only. Rendered at the screen's
  pixel density, so their size grows with display scale.
* **Caches (all process-lifetime, all bounded)**:
  vector 512 entries / 64 MB (cost = SVG length x 8, measured ~80 MB at 512 before the byte cap);
  preview images 512 / 32 MB, emptied when the equation dialog closes; failed keys 4096 entries
  (so a broken equation is not re-rendered and re-logged on every repaint). Keys are hashes of
  (kind, latex, colour, size, dpi, padding), so nothing needs manual invalidation.
* **Failure never crashes.** Unrenderable LaTeX returns `None` / the red "equation error" placeholder, and the source stays editable.
* **No engine** (not Windows and no override, or DLL missing): `is_available()` is false and equations show placeholders. `layout_available()` is false for an old DLL without `ratex_layout_json`; the dialog then disables Visual mode and offers LaTeX mode only.

## 5. The visual editor (`equations/wysiwyg/`)

`WysiwygEquationEditor(QWidget)`: click in rendered maths, place a caret, type. No web view
(the old MathLive/WebView2 editor and its settings are gone). It draws the equation with the same
cached vector pipeline and paints caret, selection and empty-slot placeholders on top, using the box
tree from `ratex_layout_json`.

```python
ed = WysiwygEquationEditor(latex=r"\frac{a}{b}")
ed.latexChanged.connect(print)   # also: caretMoved, editingFinished, cancelled, renderFailed
```

| File | Role (Qt-free unless noted) |
|---|---|
| `layout.py` | `parse_layout(json) -> LayoutDoc/LayoutNode`; `remap_ranges`. Coordinates are em of the root font size, y down, origin top-left without padding: `px = em * font_size + padding`. |
| `structure.py` | Turns boxes into *places a caret can be*: slots (numerator, radicand, script, group, matrix cell, `\left..\right` body, text, ...), items (atoms and structures), positions, hit-testing, selection, line breaks, vertical movement. |
| `editing.py` | Pure edit rules (text + caret + structure in, text + caret out): `type_char`, `make_fraction`, `make_script`, `make_root_word`, structural `backspace` / `delete_forward`, `make_newline`, root index add/remove. Without a structure (text does not parse) they degrade to plain-text editing. |
| `model.py` | `EditorModel`: text, caret/selection, undo/redo, last good layout, `stale` flag, completion, snippets, matrix and root operations. Talks to the engine only through `layout_provider(latex) -> json`. |
| `matrix.py` | Matrix environments on the *source*: `MATRIX_KINDS` (p/b/B/v/V/plain/cases), split into rows and cells, add/delete row/column, change delimiter, `template()`. |
| `catalog.py` | Everything insertable from a list: `Entry(latex, label, category, caret, preview, aliases)`, `by_category()`, `search()` (favourites first). Feeds the symbol palette and the popup that opens on `\`. |
| `symbols.py` | The `\alpha`-style table and structural words; `completions(prefix)`, `is_valid_command`. |
| `favorites.py` | The user's ordered favourites + named separators (`[{"sep": "Greek"}, {"id": "\\alpha"}]`), `DEFAULT_FAVORITES`, `insert/move/remove`, `normalize` (unknown ids dropped so a catalogue change never breaks an old settings file). Saved in settings as `equation_favorites`. |
| (templates) | The user's own LaTeX snippets `[{"name", "latex", "alias"}]` (settings: `equation_templates`; `‸` or the first `{}` marks the caret). `catalog.set_user_templates()` adds them to the catalogue under "My templates", so they appear in the `\` list (by alias or name; Space after `\alias` inserts) and in the All symbols list, and can be dragged into favourites. Created with "+ Template" in the symbol list, edited or deleted by right-click (`ui/equation_template_dialog.py`). |
| `icons.py` (Qt) | Draws catalogue entries as icons. |
| `fake_layout.py` | Pure-Python stand-in for the engine (a LaTeX subset, same JSON schema). Tests and `demo` only. |
| `widget.py` (Qt) | The widget: painting, mouse, keyboard, completion popup, its own horizontal scroll bar (not a scroll area: `_scroll_x` shifts the draw origin). |

### How a keystroke works

1. `widget.keyPressEvent` -> `EditorModel.insert_text(ch, typed=True)` -> `editing.type_char`.
2. Typing rewrites structure: `/` wraps the operand to the left (or the selection) into
   `\frac{operand}{}` with the caret in the denominator; `^` / `_` attach a script slot; `sqrt` and
   `cbrt` typed as words become `\sqrt{}` / `\sqrt[3]{}`; `\alp` + Tab/Enter completes. A typed
   space is written `\;` so it shows at once (plain space only inside `\text{}` and right after a
   complete command, where it just ends the command). `{` / `}` type the brace glyphs `\{` / `\}`,
   except after `^` / `_` (a group) and after a structure command such as `\frac` (its slots).
3. The model lays out a **render text** in which every empty slot holds `\phantom{0}` (otherwise an
   empty `\frac{}{}` collapses to nothing and cannot be clicked). All source ranges are mapped back
   (`remap_ranges`), so everything above the model sees offsets into the real text.
4. The structure is rebuilt from the layout; the widget repaints from the cached vector.
5. Invalid LaTeX never raises: the last good layout stays, `stale` is set, edits degrade to plain
   text until the text is valid again, the dialog shows a red hint and disables OK. A command being
   typed (`\fr`) is shown as text, not as an error.

### Keys

Arrows walk the structure; Up/Down move between numerator/denominator, matrix rows and lines;
Home/End stay in the current slot/line; Backspace/Delete remove empty structures and unwrap others
(a power can be deleted from its base and vice versa); **Enter** = new line (inside a fraction it
breaks after it; in a matrix it moves down, then adds a row); Tab / Shift+Tab move between matrix
cells; **Ctrl+Enter** = done; Esc closes the completion list, then cancels; Ctrl+Z / Y undo/redo;
Ctrl+C/X/V copy/cut/paste (pasted `$..$`, `\[..\]`, `\begin{equation}` are stripped to bare LaTeX).

## 6. The two modes in the dialog (`ui/equation_dialog.py`)

A toggle at the top chooses **Visual** (`WysiwygEquationEditor`) or **LaTeX** (`LatexLineEdit` +
live debounced preview). The equation carries over when switching; the choice is saved immediately
(`equation_last_mode`: `visual` or `text`) even if the dialog is cancelled. The dialog hands back one
LaTeX string and `editor_kind` (`"advanced"` for Visual, `"basic"` for LaTeX). It is non-modal,
frameless and themed; only one open at a time (Ctrl+Shift+E again raises it); loading another note
closes it without inserting. Sizes are remembered per symbol-list state. The symbol list (favourites
with separators, collapsible; all symbols) works in both modes. Settings fields:
`equation_font_size`, `equation_color`, `equation_favorites`, `equation_templates`, `equation_last_mode`,
`equation_palette_open`, `equation_dialog_size(_compact)`, `equation_fav_collapsed`,
`equation_all_collapsed`, `latex_paste_mode`, `latex_copy_format`.

## 7. Paste, copy and PDF

* **Paste** (`ui/equation_clipboard.py` + `latex_detect.py`): LaTeX in pasted text is converted to
  equations in one undo step when RaTeX accepts it (`latex_paste_mode` auto / ask / never; a chip
  offers "Keep as text"; bare LaTeX lines are only offered via the chip). Ctrl+Shift+V pastes plain text.
* **Copy**: text with the LaTeX written per `latex_copy_format` (`dollar`, `paren`, `bare` or `fenced`), HTML
  with pictures, a lossless Quick Notes format and, for a single equation, an image. Right-click:
  Copy equation as LaTeX / Markdown / Image, Save equation as SVG / PNG (`ui/image_export.py`, `resources.equation_svg`: black, vector, padded 0.1 em; PNG about 1600 px wide), Convert to equation. Ctrl+Shift+E with selected text opens the dialog prefilled.
* **PDF**: `pdfexport/assets.py` asks `equations.pdf_export` for one vector PDF per distinct
  equation, sized like the editor sizes it, and Typst places them as images. An equation RaTeX
  cannot render is exported as its LaTeX source and reported in the completion dialog. See `guides/pdf-export.md`.

## 8. The native bridge (`native/ratex_bridge/`, `resources/native/`)

`quick_notes_ratex_bridge.dll` is a small C-ABI wrapper (loaded by `ratex_bridge.py` only):

| Export | Purpose |
|---|---|
| `ratex_render_svg`, `ratex_render_pdf` (latex, display, font_size, padding, &ptr, &len; return 0 or 1) | unchanged from the proof of concept |
| `ratex_layout_json(...)` | added by the fork: schema-v1 box tree with **character** source ranges |
| `ratex_last_error()`, `ratex_free_buffer(ptr, len)` | error text (thread-local), buffer release |

* **The fork** patches two crates, `ratex-parser` and `ratex-layout` 0.1.14 (`ratex-fork.patch`):
  every node gets a source range (macro output maps to the macro call), and layout keeps the
  positioned boxes. They are not committed pristine; `vendor_ratex.py` downloads them from
  `static.crates.io`, verifies SHA-256, unpacks to `vendor/` and applies the patch, then
  `[patch.crates-io]` redirects. SVG/PDF output was byte-identical to pristine on 4,293 equations.
* **Build** (build-time only; users never need Rust): pinned `rustc 1.97.0`. Windows:
  `powershell -ExecutionPolicy Bypass -File native\ratex_bridge\build_windows.ps1` (runs the tests,
  builds, validates the JSON, copies the DLL here keeping a `.bak`). Linux/macOS for tests:
  `python3 vendor_ratex.py && cargo build --release`. `tools/` has `check_layout_json.py` and `svg_regression.py`.
* **Memory safety**: Rust allocates a `Box<[u8]>`, hands out `Box::into_raw`, Python copies with
  `string_at` and calls `ratex_free_buffer` in a `finally`; panics are caught at the boundary. No leak in any measurement (22,000 renders).
* **Known limitations** of the layout tree: macro output is opaque to the editor; `\left`/`\right`
  and matrix syntax have no range of their own (derived on the Python side); `\frac12` has an
  ambiguous boundary offset; display style only; RaTeX drops a matrix row whose last cell is empty
  (`a&\\c&`), which `model._empty_cell_offsets` works around.
* The shipped DLL exports `ratex_layout_json` (checked). `quick_notes_ratex_bridge.dll.bak` is the
  pre-fork build without it and is safe to delete.

## 9. Testing

* `QT_QPA_PLATFORM=offscreen python -m pytest -q`. The equation tests use an injectable fake bridge
  (`tests/equation_fakes.py`) and `FakeLayout`, so most run anywhere; tests that need the real engine skip.
* **Real engine on Linux**: `dev_tools/lib/libquick_notes_ratex_bridge.so` (SHA-256 beside it) is a prebuilt
  Linux bridge. `QUICK_NOTES_RATEX_DLL=$PWD/dev_tools/lib/libquick_notes_ratex_bridge.so QT_QPA_PLATFORM=offscreen python -m pytest -q`
  gives 727 passed, 2 failed. The 2 (`test_default_dll_path_points_at_resources_native`,
  `test_bridge_construction_fails_clearly_on_non_windows`) assert the Windows DLL name and the
  non-Windows guard and fail only because of the override.
* `tests/wysiwyg/` runs every behaviour against both `FakeLayout` and the real engine; `fixtures/samples.jsonl` is real `layout_dump` output. `test_editing_fixes.py` is the regression list for the editor's old rough edges (section 11).
* Demo (Windows, real DLL): `python demo\wysiwyg_demo.py [LATEX] [--dll PATH] [--selftest]`.

## 10. Recipes and gotchas

* **Add a symbol or template to the list**: add an `Entry` in `catalog.py` (`_add` / `_tpl` /
  `_symbols`); `test_every_catalogue_entry_renders_and_places_its_caret` will check it renders and the caret lands.
* **Add a typing rule**: `editing.type_char`; it must work with and without a structure.
* **Change what the engine is called with**: only `renderer.py`; keep the `quiet` flag on previews.
* **After changing `native/ratex_bridge/src` or the patch**, rebuild the DLL *and* the Linux `.so`
  used by the tests, run `tools/svg_regression.py`, and update the DLL's SHA-256.
* **Do not** forget `QPyTextObject` for inline objects, or forget that `Appearance` changes do not
  restyle hand-drawn widgets (override `on_appearance_changed`).
* `equations/advanced_editor.py`, `equations/basic_editor.validate`, `latex.is_representable_as_basic`
  are leftovers from the two-editor design ("basic" vs "advanced" as separate dialogs). The app now
  has one dialog with two modes and never asks whether an equation can go back to basic. Safe to delete with their tests when convenient.

## 11. Known gaps

* **Double pass in Visual mode**: each valid keystroke parses/lays out the same LaTeX twice in Rust
  (`ratex_layout_json` for geometry, `ratex_render_svg` for pixels). A combined export would halve
  the native cost. Measured on Windows: 0.13 to 0.44 ms layout, 0.41 ms per keystroke, so this is
  tidy-up, not a bottleneck. For long equations the JSON-to-dataclass step (`layout._node`) costs more than the Rust layout.
* **First render of a note with many equations**: ~5 ms per equation cold (SVG recolour and parse dominate), ~2 ms warm (painting).
* Macro-produced output, `\frac12` ambiguity and the other items in section 8 limit what the visual editor can do structurally.
* The 9-point wish list in the old `new equation editor rough points.txt` is **done** (power/base deletion,
  matrices, `\text` anywhere, cube/nth roots, feedback while typing `\`, new lines and their caret,
  themed input, mode toggle, configurable favourites with separators); each has a regression test in
  `tests/wysiwyg/test_editing_fixes.py` or `test_invalid.py`.
* Flagged as not yet checked by hand on Windows (HANDOFF, Oct 19): copying a note with equations into
  Word / Slack / Notepad / ChatGPT and pasting LaTeX from a chat app. `Mica` is still broken for every window.
  (The Oct 15 audit did run the real DLL and the visual editor on Windows 11, so engine loading and layout export are known to work there.)
