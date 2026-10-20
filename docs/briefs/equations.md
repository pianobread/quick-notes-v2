# Equations: brief

Full version: `../detailed/equations.md`. Code: `equations/`, `native/ratex_bridge/`, `resources/native/`, `ui/equation_dialog.py`.

* **LaTeX is the only stored form**: `<img src="equation://v2/<base64 json>">` in the note HTML.
* **One engine, one door.** RaTeX (Rust, loaded as a DLL with `ctypes`) produces SVG, PDF and a layout tree. Only `equations/renderer.py` may call it.
* **The forked RaTeX** adds `ratex_layout_json` (box tree with source ranges) for the visual editor. Rust is build-time only.
* **Painting:** the note editor draws cached, tinted SVG as vectors at any size. Bitmaps exist only for dialog previews. All caches are byte-bounded.
* **Visual editor** (`equations/wysiwyg/`): Qt-free model and editing rules; caret and selection come from the box tree; invalid LaTeX keeps the last good render.
* **LaTeX mode** takes real LaTeX plus `a/b` and `sqrt(x)`. A toggle in one non-modal dialog switches modes.
* **Favourites** (re-orderable symbols with named separators) are saved in settings.
* **No engine** (not Windows, DLL missing): equations show a placeholder, the app keeps running.
* **Tests:** 592 pass anywhere; set `QUICK_NOTES_RATEX_DLL` to `dev_tools/lib/libquick_notes_ratex_bridge.so` for 727 pass and 2 expected failures.
* **Watch out:** leftover modules from the old two-editor design; two Rust passes per keystroke (cheap).
