# Equations: brief

Full version: `../detailed/equations.md`. Code: `equations/`, `native/ratex_bridge/`, `resources/native/`, `ui/equation_dialog.py`, `ui/equation_session.py`, `ui/equation_panel.py`.

* **LaTeX is the only stored form**: `<img src="equation://v2/<base64 json>">` in the note HTML.
* **One engine, one door.** RaTeX (Rust, loaded as a DLL with `ctypes`) produces SVG, PDF and a layout tree. Only `equations/renderer.py` may call it.
* **The forked RaTeX** adds `ratex_layout_json` (box tree with source ranges) for the visual editor. Rust is build-time only.
* **Painting:** the note editor draws cached, tinted SVG as vectors at any size. Bitmaps exist only for dialog previews. All caches are byte-bounded.
* **Visual editor** (`equations/wysiwyg/`): Qt-free model and editing rules; caret and selection come from the box tree; invalid LaTeX keeps the last good render.
* **Editing in place** (`ui/equation_session.py`): clicking an equation in the note makes that one inline object paint the live editor (`EquationCanvas`); the note keeps the keyboard. One undo step per edit. Settings → Equations → "Edit equations in the note" turns it off (the window is used instead). A subtle outline marks the live equation; invalid LaTeX shows a tooltip. The note's own text caret is hidden by telling Qt the text control lost focus (not by width 0, which still draws a hairline at fractional display scaling).
* **Side panel** (`ui/equation_panel.py`): symbols and tools beside the note while an equation is live; never takes focus; closed with its ✕ it stays closed until Settings → "Show the symbol panel".
* **No dead keys:** Backspace/Delete always change the text or move the caret (`tests/wysiwyg/test_dead_keys.py`).
* **LaTeX mode** takes real LaTeX plus `a/b` and `sqrt(x)`. A toggle in one non-modal dialog switches modes.
* **Favourites** (re-orderable symbols with named separators) are saved in settings.
* **No engine** (not Windows, DLL missing): equations show a placeholder, the app keeps running.
* **Tests:** 774 pass (272 skipped) anywhere; set `QUICK_NOTES_RATEX_DLL` to `dev_tools/lib/libquick_notes_ratex_bridge.so` for 1044 pass and 2 expected failures. Only checked on Linux so far; Windows needs a hand check.
* **Watch out:** leftover modules from the old two-editor design; two Rust passes per keystroke (cheap).
