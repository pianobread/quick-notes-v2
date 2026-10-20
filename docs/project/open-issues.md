# Quick Notes: open issues and unchecked items

Merged from `HANDOFF.md`, the 17 Oct memory report, the 15 Oct audit, `UPDATE_NOTES.md` and the UI
doc, then **re-checked against the code on 20 Oct 2026 (build 6)**. Items already fixed are in
`project/history.md`, not here.

## Known broken

| Item | Detail | Where |
|---|---|---|
| Mica background style | Note and equation windows go opaque black when chosen. Left alone on purpose; Acrylic and solid work. | `ui/backdrop.py`, `utils/win_backdrop.py` |

## Not built yet

* Settings that need new app features: start with Windows, start hidden, always on top, hide on focus loss, line spacing, maximum text width. None exist in `app/settings.py`.
* Settings "Data & backup" page only opens the Data window; it shows no last-backup time.
* The Data, Trash and Backups dialog is still modal (a non-modal one could join `WindowGroup`).
* PDF export runs on the UI thread (wait cursor); a very large batch freezes the window briefly.
* Pictures live inside note HTML, so each autosave rewrites them. Moving them to their own table or files needs a data migration (largest remaining storage change).

## Needs a real Windows check

Nothing in the notes records these as verified by hand:

1. `Ctrl+Alt+P` with the equation window and Settings open: all hide, all return, the note is not deleted.
2. Copy a note with equations into Word, Slack, Notepad, ChatGPT; paste LaTeX from a chat app.
3. Acrylic opacity slider; drag-resize the note window, restart, size and position restored (also with several monitors).
4. Pop-up Acrylic: flicker, corners, screen edges, editor right-click menus, combo lists, both autocomplete lists.
5. The alpha constants over real Acrylic (`BUTTON_ALPHA`, `BUTTON_HOVER_ALPHA`, `FIELD_ALPHA`, `SURFACE_ALPHA`, `POPUP_FILL_ALPHA`, `POPUP_TINT_ALPHA`, `EDITOR_ALPHA`); never tuned on a real screen.
6. Hover-only horizontal scroll bars; the backup picker.
7. Storage: DPAPI token encryption, a real Google sign-in and upload, killing the app in Task Manager then starting it (no stale lock), launching the PyInstaller build while the venv app runs, comparing `diagnostics.json` between launch types.

## Small items

* Visual editor: paste of LaTeX now strips `$..$`, `\[..\]`, `\begin{equation}` through `extract_latex` (the HANDOFF says it only stripped delimiters); confirm it behaves as wanted for `align` and fenced blocks.
* Visual mode lays out every keystroke twice in Rust (layout and SVG). Measured cost is under half a millisecond, so low priority.
* Leftover modules from the two-editor design: `equations/advanced_editor.py`, `basic_editor.validate`, `latex.is_representable_as_basic` (only tests use them).
* Date tooltips in the note list are already lazy; no action.
* The unbounded growth risks from the memory report are closed; keep `tests/test_memory_and_stability.py` running before releases.
* `BUILD_NUMBER` in `utils/build_info.py` must be raised with every shipped build (a second launch only brings the old copy forward; the launcher warns when builds differ).
* Documentation gaps: PDF export, app shell/settings and shortcuts have no subsystem doc yet.
