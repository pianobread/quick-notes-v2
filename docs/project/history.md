# Quick Notes: change history and resolved findings

Condensed from `PHASE0_NOTES.md`, `PHASE2_NOTES.md`, `UPDATE_NOTES.md`, `BACKDROP_UPDATE.md`,
`HANDOFF.md`, `EQUATION_IMPLEMENTATION_NOTES.md`, and the 15 Oct audit and 17 Oct memory report.
Dates are file dates, so approximate. Current behaviour is in the subsystem docs; this file is for "why".

## Timeline

| About | Change |
|---|---|
| 13 Oct | PDF export (Typst): note HTML to Typst markup, equations as RaTeX vector PDFs. |
| 14 Oct | Equation rewrite: LaTeX as the single stored form, shared RaTeX engine, render caches, `equation://v2` URIs (v1 migrated on read), Matplotlib removed. MathLive in WebView2 replaced by the native visual editor on a forked RaTeX that exports a layout tree. Fixes: equations were bold (stroke forced on glyphs), pixelated (bitmap scaling; now painted as vectors), pictures pixelated (stored up to 1800 px); extra spaces become `\;`. |
| 15 Oct | Full audit on Windows 11 (leaks, performance, test gaps). |
| 16 Oct | **Phase 0, storage safety:** diagnostics, one instance per profile, durable single-owner SQLite settings, transactions roll back on any exception, deleted-underneath notes are re-created, no purge-on-quit, quarantine and verified snapshots at start and quit, settings corruption recovery, profiles (`QUICKNOTES_PROFILE`). |
| 17 Oct | **Phase 2:** Trash (30 days), note history, database format 2, restore at next start, off-site copy to a folder or Google Drive. Memory, leaks and stability report. |
| 18 Oct | Acrylic rewritten (accent-policy acrylic on a translucent window), Mica left broken, opacity is background alpha only, themed frameless dialogs, settings rebuilt (categories, search, live apply, theme tiles and preview). |
| 19 Oct | Update 3: non-modal themed equation window; `WindowGroup` hides and shows note, equation and Settings together; window size and position saved; LaTeX paste/copy and detection; `shortcut_previous_note` became `shortcut_toggle_window`. |
| 20 Oct | Reliability fixes from the reports (below); build 6. |

## Findings from the two reports, and what became of them

| Finding | Status | Evidence in the code |
|---|---|---|
| Equation dialog never destroyed (4.6 MB per open) | Fixed | `ui/dialog_lifetime.run_modal`; equation dialog is non-modal and cleaned in `NoteEditor._on_equation_dialog_finished` |
| Settings window and Data dialog leaked | Fixed | `run_modal` in `app/application.py`; Settings is deleted on close |
| Sub-dialogs (custom preset, backup picker) kept alive | Fixed | `run_modal` in `settings_window.py`, `data_dialog.py` |
| Data dialog jobs could signal a deleted object | Fixed | `_Job` has no parent and lives in `_ACTIVE_JOBS`; test `test_data_dialog_job_finishing_after_close_touches_nothing` |
| Autosave reloaded every note's HTML | Fixed | `get_summaries()`, `NoteListPanel.update_note` (saved row moves without a rebuild) |
| Note list rebuild cost at 5,000 notes; date formatting per row | Fixed | lazy tooltip in `ui/note_list.py` |
| Wrong picture could be shown (sampled cache key) | Fixed | `_cache_key` hashes the whole URI with blake2b |
| Decoded photos cached at full size, up to 1.1 GB | Fixed | 64 MB byte budget and 1800 px reduction in `InlineImageHandler` |
| Dialog preview cache grew per distinct string | Fixed | 32 MB byte cap, `clear_preview_cache()` on dialog close |
| Equation vector cache bigger than estimated (80 MB) | Fixed | 64 MB byte cap with a cost function |
| `_failed_keys` unbounded | Fixed | bounded `EquationCache` (4,096) |
| Off-site state lost concurrent updates | Fixed | `RLock` in `OffsiteManager._update_state`; test added |
| Log flooded by half-typed LaTeX | Fixed | `quiet=True` on previews |
| `pytest` at the root failed collecting duplicate prototype tests | Fixed | `pytest.ini` `testpaths = tests` |
| No test that dialogs are destroyed | Fixed | `tests/test_memory_and_stability.py` |
| Windows path assertion in `test_equation_ratex_bridge.py` | Unverified | Audit said it fails on Windows; not rechecked here. With the Linux override two tests in that file fail for a different, expected reason |
| Two RaTeX passes per keystroke | Open, low | see `project/open-issues.md` |
| Pictures stored inside note HTML | Open | see `project/open-issues.md` |

Measured baselines worth keeping (headless Linux, 17 Oct): idle 90 MB; 0.11% of one core idle; startup about 190 ms after
the first run; opening a note with 50 equations 247 ms cold and 112 ms warm; PDF export of one page with
20 equations 277 ms (222 ms is the Typst compiler). On Windows (15 Oct): 0.41 ms per visual-editor keystroke,
catalogue search 0.23 ms, SQLite operations under 0.1 ms.

## Decisions worth remembering

* The data root is `%USERPROFILE%\QuickNotes`, not AppData, because Store Python silently redirects AppData.
* SQLite uses a rollback journal (`DELETE`), not WAL, so the database is a single file that is easy to snapshot.
* The Rust bridge's SVG/PDF interface was deliberately not changed; colour is applied by re-tinting the SVG in Python.
* Mica stays disabled in practice until a non-translucent-window approach is found.
* Rust is build-time only; users never need it.
