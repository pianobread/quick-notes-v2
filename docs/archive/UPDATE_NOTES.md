> **Archived note, not maintained:** cumulative update notes (19 Oct); see project/history.md.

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

## Update 3 (this session)
Mica was left alone on purpose.

- **Equation window**: the zip you sent still had the OLD modal `ui/equation_dialog.py`, so it was rebuilt:
  frameless/themed, non-modal, one-line bottom hint bar (`?` = full key list, errors replace the hint
  in the same slot), size remembered per list state, mode saved on toggle, collapsible sections saved.
  `NoteEditor` keeps the insert position as a cursor; loading another note closes the window.
- **Acrylic**: "Window opacity" now drives the Acrylic tint. The separate Backdrop tint box is gone.
- **Hide shortcut**: `app/window_group.py`. The note window, equation window and Settings hide and
  return together. An open equation window protects the empty note from being deleted. A modal dialog
  is raised instead of hidden.
- **Main window**: size and position are saved (debounced) and restored (only if still on a screen);
  applying other settings no longer resets the size.
- **LaTeX paste/copy**: `equations/latex_detect.py`, `ui/equation_clipboard.py`. Paste converts
  `$..$ $$..$$ \[..\] \(..\) \begin{equation|align|..} ```latex [\ .. \]` (RaTeX-checked) in one undo step,
  chip offers Keep as text; bare LaTeX lines are offered via the chip only. Ctrl+Shift+V = plain.
  Copy writes text with LaTeX, HTML with pictures, a lossless Quick Notes format and (single equation) an image.
  Right-click: Copy equation as LaTeX / Markdown / Image, Convert to equation. Ctrl+Shift+E with selected
  text opens the window prefilled. New settings `latex_paste_mode`, `latex_copy_format`.
- **Settings window**: rebuilt (`ui/settings_window.py`, `app/settings_schema.py`): categories, search,
  live apply, Revert all, Reset page, theme tiles + preview, custom theme import/export, shortcut conflict
  check. `shortcut_previous_note` renamed `shortcut_toggle_window` (old files migrate).
