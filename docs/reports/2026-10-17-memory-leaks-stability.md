> **Archived note, not maintained:** snapshot of 17 Oct. Its findings are fixed except those in project/open-issues.md; see the table in project/history.md. Measured numbers remain a useful baseline.

# Notes App — Memory, Leaks & Stability Report

Oct 17, 2026 · @y

## Summary

The app's runaway memory growth is real, and I reproduced it myself: every dialog the app opens is never destroyed, so each open leaves its widgets in memory for good. The equation dialog cost about 4.6 MB per open in my runs (539.9 MB after 100 opens, from 84.6 MB), and a one-line `deleteLater()` flattened it to a 101 MB plateau.

- **Three leaks, one cause.** The equation dialog, the Settings window and the Data/Backups dialog all stay alive after closing. Your earlier audit found two of them; the Data dialog is new.
- **Caches are larger than they look.** At its size limit the equation vector cache holds about 80 MB, against 10–25 MB in the earlier audit. The dialog preview cache holds 33 MB at 100% display scale but 133 MB at 200% and 298 MB at 300%, because it scales with screen resolution.
- **One unbounded case remains.** Up to 24 decoded photos are kept at full size, 1.1 GB for 4000×3000 images in my stress test. The editor shrinks inserted pictures to 1800 px wide, which caps that at roughly 230–310 MB, but only on the insert path.
- **The native Rust engine did not leak** in anything I ran. Two unbounded-set worries from the earlier audit are smaller than claimed (the failed-equation set costs about 100 bytes per entry).
- **Autosave reloads every note's full HTML** each time it refreshes the list, which is the main scaling risk for image-heavy libraries.

* **CPU is light.** Idle is 0.11% of one core, and single actions take 67–280 ms. The costs worth fixing are the note-list rebuild on every autosave, the first render of equations in a note, and PDF export (80% Typst compiler). See the CPU heatmap.

All numbers are from Linux with Qt running headless, not your Windows machine. Growth per action and object counts should transfer; absolute baselines will differ (90 MB here, 65 MB in the earlier Windows run).

## How I measured

I ran the real app, not a model of it: `QuickNotesApp` on Linux with Qt's headless (offscreen) platform, Python 3.13, PySide6 6.12, and an empty throwaway data folder. I rebuilt the Rust RaTeX bridge from your vendored sources so equation rendering was the real engine, not a stub.

- **Memory** is the process's resident set size (RSS), read after a garbage collection and after Qt's deferred deletes ran. Each scenario ran in a fresh process.
- **Leak tests** opened and closed a dialog N times, once as shipped and once with `deleteLater()` called after it closed, and counted the Qt child objects alive.
- **Caches and scale** were filled to their limits with synthetic equations, 4000×3000 photos and 5,000 notes.
- **Tests:** your suite gave 585 passed and 2 failed. Both failures are caused by my Linux library override (they check the Windows DLL name and the non-Windows guard), so they are not app bugs.

**Not measured:** Windows-specific code (global hotkeys, acrylic blur, tray), Google Drive upload, PDF export, and real GDI/handle counts. Treat statements about those as code reading.

## Where startup memory goes

The app idles at 90 MB, and 44 MB of that is Python and Qt before any app code runs.

| Stage | Added (MB) | Running total (MB) |
| --- | --- | --- |
| Python interpreter | 11.9 | 11.9 |
| Import Qt (Core, Gui, Widgets, Svg) | 27.4 | 39.3 |
| Create `QApplication` | 4.7 | 44.0 |
| Import equation modules | 7.9 | 51.9 |
| Import UI, storage, PDF export | 13.4 | 65.3 |
| Build app: database, main window, tray | 17.3 | 82.6 |
| Show window | 2.2 | 84.8 |
| First equation (loads native engine) | 4.7 | 89.5 |
| First vector equation | 0.9 | 90.4 |

By mapped library, the largest resident pieces are anonymous memory (Python objects, Qt buffers) at 19.8 MB, the PySide6 bindings at 12.2 MB, the C heap at 12.0 MB and Qt Gui at 7.8 MB. The RaTeX engine itself is only 4.1 MB resident, so it is not where the memory goes.

## Memory heatmap

&#91;embedded content: measured by me, Oct 2026 · Python 3.13, PySide6 6.12, headless Qt on Linux · harness scripts h2 to h6\]

The left column is what you lose permanently each time you use a feature, so it is the one to fix first. The right column is bounded memory that can still hurt: the photo cache is the largest single holder, and the equation vector cache is about 3 times bigger than the earlier audit estimated. A dash means the column does not apply.

## CPU heatmap

&#91;embedded content: measured by me, Oct 2026 · cProfile attribution scaled to the median of 5 unprofiled runs · harness h7\_cpu.py\]

The app is light on CPU when idle (0.11% of one core with the window open, 0.00% when hidden to the tray) and fast for single actions. The costs are in a few repeated paths. Each column is one scenario run in a fresh process; the column heading is its median wall time. Each cell is that time split by the subsystem the code belongs to, using a deterministic profile, with time inside Qt and library calls charged to the app code that called them.

- **Typing and autosave (82 ms for 100 keystrokes and 5 autosaves):** the main window and note list took 30 ms and storage 20 ms, so 60% of the time went to saving and then rebuilding the list of 500 notes. At 5,000 notes the list rebuild and two searches cost 279 ms, split about 119 ms list widgets and 85 ms SQLite.
- **Date formatting is a hidden cost.** `set_notes` formats a tooltip date for every note on every rebuild (`strftime`). That was 16% of the 5,000-note rebuild in the profile and 13% of the typing run. A cached or lazily built tooltip removes it.
- **Opening a note with 50 equations:** 247 ms the first time (about 5 ms per equation) and 112 ms once cached. First time, the equation cache and SVG code took 95 ms (largely recolouring and parsing each SVG), the RaTeX engine 41 ms and the editor's painting 69 ms. A warm open is dominated by painting the equations, 55 ms.
- **PDF export of one page with 20 equations:** 277 ms, of which 222 ms is the Typst compiler and 43 ms is RaTeX turning the 20 equations into vector PDFs (about 2 ms each). Your code adds almost nothing.
- **Equation dialogs:** opening the Visual dialog and typing 10 keys took 67 ms. The LaTeX dialog, with a preview render after every one of 27 keystrokes, took 89 ms. Building the dialog's UI (including the symbol palette) is the largest part of both, not rendering.
- **Startup** takes about 190 ms after the first run, 72% of it loading Qt and Python libraries, not app code.

Two cautions on reading it. These ran with Qt's headless platform on Linux, so on-screen painting and GPU work are not represented and the painting figures are only indicative. The profiler also slows Python-heavy code; the split is reliable, the absolute milliseconds are the unprofiled wall times in the column headings.

## Memory leaks

All three confirmed leaks have one cause: a dialog is created with a long-lived parent (the editor or the main window), shown with `exec()`, and never deleted. Qt keeps a child alive as long as its parent lives, so every open adds a full copy of the dialog's widgets.

| Leak | Where | Per open | Objects kept per open | After fix (`deleteLater()` once `exec()` returns) |
| --- | --- | --- | --- | --- |
| Equation dialog (both modes) | `ui/editor.py`, `_open_equation_dialog` | 4.6 MB | 166 | Flat at 101 MB after 100 opens, with no objects kept |
| Settings window | `app/application.py`, `open_settings` | 3.3 MB | 213 | Flat at 89 MB after 50 opens |
| Data / Backups dialog | `app/application.py`, `open_data_dialog` | 2.2 MB | 99 | Flat at 89 MB after 50 opens |

Two side effects I saw beyond memory:

- **Later opens get slower.** 50 Settings opens took 32 s as shipped and 5 s with the fix, so the leak also slows the app.
- **Sub-dialogs follow the same pattern.** `CustomPresetDialog` (Settings) and the backup picker (Data dialog) are parented to their dialog and never deleted. Deleting the parent dialog frees them, so they only pile up within one long-open dialog. I read this in the code and did not measure it.

The leaked amount on your Windows machine was 2.4 MB per equation open in the earlier audit and 4.6 MB in mine, so expect the same straight-line growth at a different slope.

**Caution before applying the fix to the Data dialog.** Its background jobs (`_Job`) are QObjects parented to the dialog and emit from plain threads. If the dialog is deleted while a backup or restore job is still running, the signal fires on a deleted object. I read this in the code and did not test it. Wait for running jobs, or detach them from the dialog, before deleting it.

**Checked and not leaking:**

- The native RaTeX engine. Over 22,000 render and parse-failure calls, memory stayed flat once the caches were full.
- The note list. Rebuilding it 100 times with 2,000 notes levelled off at 94.5 MB after warm-up.
- Switching notes. 200 switches added 0.3 MB.
- The vector, image and picture caches. All three are bounded and evict oldest-first; the problem is their size, not an unbounded count.

**Smaller than the earlier audit claimed:** the failed-equation set (`_failed_keys`) costs about 100 bytes per entry, so 20,000 broken equations cost 1.9 MB. It has no limit, but it is a low-priority item, not a medium one.

## Bugs and risks

The dialog leaks above are the only crash-class problem I could demonstrate. The rest are performance cliffs and edge cases. "Verified" means I ran it; "code reading" means I found it in the source but did not run it.

| # | Severity | Problem | Where | Status |
| --- | --- | --- | --- | --- |
| 1 | High | Every autosave reloads the full HTML of every note to rebuild the list. With 60 notes of 2 MB each that took 316 ms per save and pushed memory up by about 127 MB for a moment. | `storage/notes_repository.py` `get_all` (`SELECT *`), called from `_refresh_note_list` after each save | Verified |
| 2 | High | Rebuilding the whole note list on each autosave costs 137 ms with 5,000 notes, so typing stutters in a big library. | `app/application.py`, `ui/note_list.py` `set_notes` | Verified |
| 3 | Medium | Inline pictures can show the wrong image. The cache key for long picture URIs samples eight 48-character slices and the tail, so about 79% of the data is ignored. Two different pictures of equal length with identical samples share a key. Unlikely, but nothing detects it. | `ui/inline_images.py` `_cache_key` | Verified on the key function; real-world odds low |
| 4 | Medium | Photos wider than the 1800 px insert limit (pasted or imported HTML) are cached at full size, up to 24 at once. | `ui/inline_images.py` `_MAX_DECODED`; limit enforced only in `ui/editor.py` insert | Cache size verified; bypass is code reading |
| 5 | Medium | The equation preview cache fills with one entry per distinct preview string typed in the dialog (66 KB at 100% display scale, 265 KB at 200%) and keeps them for the whole session. | `ui/equation_dialog.py` calls `render_equation_image` | Entry size verified; typing pattern is code reading |
| 6 | Medium | Off-site backup state is updated by read, change, write with no lock, from both the background sync thread and the Google sign-in thread. A simultaneous update can lose a flag such as `needs_reconnect`. | `storage/offsite.py` `_update_state` | Code reading |
| 7 | Medium | Deleting the Data dialog while a `_Job` thread is running would emit on a deleted object. This matters once the leak fix is applied. | `ui/data_dialog.py` `_Job` | Code reading |
| 8 | Low | Running `pytest` from the project root fails at collection because the `prototypes/` copies repeat test file names (587 collected, 1 error). The earlier audit reported the same. | `prototypes/`, `app/prototypes/` | Verified |
| 9 | Low | The dialog tests replace `exec()` with a fake and never check that the dialog is destroyed, so they could not catch the leaks. | `tests/test_equation_dialog.py` line 233 | Verified |
| 10 | Low | The failed-equation set has no size limit (about 100 bytes per entry). | `equations/resources.py` `_failed_keys` | Verified |

Two more came out of the CPU runs. **Date formatting on every list rebuild** (Low): `ui/note_list.py` `set_notes` formats a tooltip date per note each time, about 13–16% of list rebuild time; verified in the profile. **Log noise** (Low): typing LaTeX in the dialog logs one warning per keystroke while the text is still incomplete (15 warnings for one short equation), which fills the log file; verified.

**Not checked:** the earlier audit reports one failing test on Windows (a path-separator comparison) and two parses per keystroke in the visual equation editor. I could not reproduce either here (Linux; I did not profile keystrokes). Treat them as unverified.

**Housekeeping in the zip:** it contains Rust build output (`target/` folders with a built DLL), a 6.7 MB `quick_notes_ratex_bridge.dll.bak`, and two copies of the prototypes folders. None affects behaviour, but they inflate the 33 MB archive.

## Future improvements

Do the first row now; it removes the only growth that scales with how long the app runs. The rest are ordered by payoff per hour of work.

| Order | Change | Why | Effort |
| --- | --- | --- | --- |
| 1 | Delete dialogs when they close: call `deleteLater()` after `exec()` (or set `WA_DeleteOnClose`) for the equation, Settings and Data dialogs, ideally through one shared helper. For the Data dialog, wait for or detach running jobs first. | Removes 2–5 MB per open and the slowdown that comes with it. Measured plateau: 101 MB / 89 MB. | Under an hour, plus the Data dialog job handling |
| 2 | Add a lifetime test: open each dialog 20 times with the real `exec()` path and assert the editor's child count and memory growth stay flat. | The current tests fake `exec()`, so this bug class can return unnoticed. My `h2_dialogs.py` harness is a starting point. | Half a day |
| 3 | Make the note list light: query only id, title and modified time, and update just the saved row after an autosave instead of rebuilding the list. | Removes the 316 ms saves and the 127 MB spike on image-heavy libraries, and the 137 ms stutter at 5,000 notes. | Half a day to a day |
| 4 | Size caches by bytes, not entry counts: for example 64 MB for decoded photos, 64 MB for the equation vector cache, 32 MB for dialog previews. Clear the preview cache when the equation dialog closes. | Counts hide the real cost: 512 previews range from 33 MB to 298 MB depending on screen scale, and 24 photos can reach over 1 GB. | Half a day |
| 5 | Replace the sampled picture key with a real content hash (for example `blake2b`), computed once per picture. | Removes the wrong-image risk and costs one hash per decoded picture. | A few hours |
| 6 | Take a lock in `OffsiteManager._update_state` (or merge updates through one writer). | Stops lost updates between the sync and sign-in threads. | An hour |
| 7 | Keep pictures out of the note HTML (store them as files or rows and reference them by id). | Today the whole note, pictures included, is serialised and saved on every autosave. A 2 MB note took 15 ms to serialise and 13 ms to save here, which is fine now but grows linearly with pictures. | Several days, needs a data migration |
| 8 | Housekeeping: add `testpaths = tests` in `pytest.ini`, delete the duplicate `prototypes/` copies, the `target/` folders and the `.dll.bak`, and add them to `.gitignore`. | Root `pytest` works again and the project is a third smaller. | An hour |
| 9 | Keep a small memory check in the repo (startup RSS, per-open growth, cache sizes) and run it before releases. | Gives you a verified baseline instead of an old report. I can package my scripts for this. | Half a day |

To compare against Windows, run the same harness there: the per-open growth and object counts should match mine, and the baseline will differ.

## Sources

- Measurements: my own runs on the supplied `notes-app` zip, harness scripts `h1`–`h6` (startup, dialog lifetime, caches, pictures, scale, list refresh), 17 Oct 2026.
- Comparison: `technical_audit_and_architecture_report.md`, included in the zip (dated 15 Oct 2026, run on Windows 11).
