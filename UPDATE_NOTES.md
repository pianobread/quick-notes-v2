# Update notes (cumulative: Acrylic/Mica + equation window)

Copy these files over the project (same paths). `utils/win_compositor.py` is replaced by
`utils/win_backdrop.py` and can be deleted.

## Equation window
- Frameless, themed like the main window: same colours, opacity, Acrylic/Mica and corner radius.
  Drag it by its title strip; resize with the corner grip.
- NOT modal any more: the note window behind it can be moved and used. One window at a time
  (Ctrl+Shift+E again brings it forward). Loading/switching notes closes it without inserting.
- The hint moved to the bottom bar (one line, next to OK/Cancel; "?" shows the full list). An error
  message replaces the hint in the same row, so the layout never jumps.
- Size is remembered (separately with and without the symbol list); default is smaller (760x460 / 520x380).
- Visual/LaTeX choice is saved the moment you toggle it, even if you cancel. Editing an existing
  equation opens in the last-used mode.
- "Favorites" and "All symbols" each collapse (click the header); the state is remembered.

## Acrylic / Mica
See dev_tools/backdrop_spike.py (keys 1-5, or `--app mica` / `--app acrylic`) and the log line
"Window backdrop (MainWindow)" in logs\quicknotes.log.

## Not done yet
Hide shortcut for sub-windows, paste/copy of LaTeX, settings redesign (see the plan doc).
