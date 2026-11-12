# resources/

| Folder | What it holds |
|---|---|
| `app-icon/` | The application icon (window, taskbar, tray, `QuickNotes.exe`, installer). Details below. |
| `icons/` | One SVG per toolbar and title-bar button; see `icons/README.md`. |
| `native/` | The equation engine DLL and the web host; see `native/README.md`. Fetched, not committed. |

## The application icon (`app-icon/`)

A frosted note with text lines and a typing cursor; a square root (equations) and a benzene ring
(chemistry) break out of two corners. Blue, matching the app's accent family.

Two hand-drawn masters, because the full drawing has thin parts that turn to mush at tray size:

| File | Used for |
|---|---|
| `quick-notes.svg` | 48 px and larger |
| `quick-notes-small.svg` | 16, 20, 24 and 32 px (heavier, simpler) |
| `png/quick-notes-<size>.png` | built: one PNG per size, what the app loads |
| `quick-notes.ico` | built: every size in one file, for `QuickNotes.exe`, the installer and the updater |

**To change it:** edit the SVG(s), then run

    python dev_tools/make_app_icon.py

and commit the SVGs together with the rebuilt PNGs and `.ico`. `tests/test_app_icon.py` fails if the PNGs no
longer match the SVGs.

Keep the drawings **Qt-safe**: shapes, linear gradients and opacity only. No filters, masks, clip paths, text
or `<style>`, because Qt's SVG renderer does not draw those faithfully (a test enforces this). Unlike the
button icons in `icons/`, an app icon uses fixed colours, never `currentColor`.

**How it is used:** `ui/app_icon.py::load_app_icon()` builds a `QIcon` from the PNGs (found through
`utils/resources.py`, so it works from a source checkout and from the installed build). It falls back to
Qt's stock icon if the files are missing. `packaging/QuickNotes.spec` bundles the folder and embeds the
`.ico` in the exe; `setup/src/Installer` and `setup/src/Updater` use the same `.ico` as their
`ApplicationIcon`.
