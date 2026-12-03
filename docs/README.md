
i will be taking a break for some time i got some other things on my hands and will be back in a while

on a side note i just realized how i never bothered having claude update the docs because i wanted to conserve my plan limit which already barely lasts 

# Quick Notes documentation

Checked against the code on 21 Oct 2026 (build 6); PDF export and app shell docs added 21 Oct. Baseline: `QT_QPA_PLATFORM=offscreen python -m pytest -q` gives 592 passed, 137 skipped.

```
docs/
  README.md             this index
  briefs/               one page per subsystem, read first
    ui.md  storage.md  equations.md  pdf-export.md  app-shell.md
  detailed/             the full reference for each subsystem
    ui.md  storage.md  equations.md  pdf-export.md  app-shell.md
  guides/               user and operator how-tos
    google-drive-setup.md  pdf-export.md  build-and-ci.md
  reports/              dated measurements and audits (snapshots)
    2026-10-15-technical-audit.md  2026-10-17-memory-leaks-stability.md
  project/              cross-cutting, kept current
    open-issues.md  history.md
  archive/              old loose notes, superseded, kept for the record
```

## The app in one paragraph

A Windows desktop notes app: Python and PySide6 (Qt 6), a frameless always-on-top note window with tray icon and global hotkeys, rich-text notes in SQLite, equations typed visually or as LaTeX and drawn by a native Rust engine (RaTeX), PDF export through Typst, and layered backups. `main.py` starts `app/application.py::QuickNotesApp`, the only module that knows every subsystem.

```
main.py -> app/application.py (QuickNotesApp)
              |-- ui/         windows, editor, dialogs       (PySide6)
              |-- app/        NoteManager, settings, startup, window group
              |-- storage/    repository, database, safety, offsite   (no Qt)
              |-- equations/  renderer, wysiwyg editor, caches
              |-- pdfexport/  Typst pipeline
              '-- shortcuts/, utils/
```

## Which doc to open

| You want | Open |
|---|---|
| Something looks wrong or black | `briefs/ui.md`, then `detailed/ui.md` |
| Notes vanished, backups, Trash, database format | `briefs/storage.md`, then `detailed/storage.md` |
| Equation will not render, visual editor, rebuild the DLL | `briefs/equations.md`, then `detailed/equations.md` |
| PDF looks wrong, a note element is missing in the PDF, add an export option | `briefs/pdf-export.md`, then `detailed/pdf-export.md` |
| Start-up, quit, second launch, settings file, hotkeys, tray, which note is open | `briefs/app-shell.md`, then `detailed/app-shell.md` |
| Set up Google Drive backup, how a user exports to PDF | `guides/` |
| What is still broken or unchecked | `project/open-issues.md` |
| Why something was done, what is fixed | `project/history.md`, `reports/` |

## Not documented yet

Nothing at subsystem level. Smaller gaps: `dev_tools/notes-app-perf-kit/` (measurement harnesses; has its own README), `native/ratex_bridge/` build steps beyond the equations doc, and `demo/`.

## Cleaning the project root

Once these folders are in the repo, these root files are covered and can be removed: `HANDOFF.md`, `PHASE0_NOTES.md`, `PHASE2_NOTES.md`, `UPDATE_NOTES.md`, `BACKDROP_UPDATE.md`, `EQUATION_IMPLEMENTATION_NOTES.md`, `new equation editor rough points.txt`, the two report files, `GOOGLE_DRIVE_SETUP.md`, `PDF_EXPORT_NOTES.md`, and `ui/README.md`. Keep `requirements*.txt` and the READMEs that sit beside code (`equations/wysiwyg/`, `native/ratex_bridge/`, `resources/`).

Unrelated clutter in the zip: `resources/native/quick_notes_ratex_bridge.dll.bak` (pre-fork build), all `target/` Rust build folders, the duplicate `prototypes/` and `app/prototypes/` trees.
