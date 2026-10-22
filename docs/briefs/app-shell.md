# App shell: brief

Full version: `../detailed/app-shell.md`. Code: `main.py`, `app/` (`application.py`, `settings.py`, `settings_schema.py`, `window_group.py`, `note_manager.py`), `shortcuts/`, `utils/` (`paths`, `instance_guard`, `activation`, `build_info`, `logging_setup`, `diagnostics`), `ui/tray.py`.

The shell is everything that makes the subsystems one program: process start-up and exit, one copy per profile, the settings file, global hotkeys, the tray, which note is open, and the window group. Storage internals are in `storage.md`; window looks are in `ui.md`.

* **`main.py` order:** logging -> exception hook -> `STARTUP` diagnostics -> `QApplication` -> `InstanceGuard` -> `QuickNotesApp` -> `ActivationServer` -> `start()` -> `exec()`. Guard released in a `finally`.
* **`QuickNotesApp` is the only module that knows every layer.** It opens the store, loads settings, builds the window, tray, hotkeys and timers, and connects signals. New cross-subsystem wiring goes here, not in `ui/` or `storage/`.
* **One copy per profile** (named mutex + file lock, both released by the OS on death). A second launch asks the first to show itself over a local socket; if the builds differ the user is told (`BUILD_NUMBER` in `utils/build_info.py` must be raised on every shipped build).
* **Settings** are one `Settings` dataclass saved as `config/settings.json` (atomic write, `.bak`, corrupt copies kept). Adding a setting = a field, a clamp in `clamped()`, and (if user-editable) a row in `settings_schema.py`. Unknown keys in the file are dropped on load.
* **Settings apply live:** the Settings window emits only the changed keys; `apply_setting_changes` merges, clamps, saves, re-applies to the window and re-binds hotkeys if needed.
* **Global hotkeys are Windows-only** (`RegisterHotKey` through a Qt native event filter). On other platforms they are skipped silently. Defaults: `Ctrl+Alt+N` new note, `Ctrl+Alt+P` show/hide. A failed registration only shows a warning.
* **Show/hide goes through `WindowGroup`**, which hides and restores the note window and its non-modal helpers (equation editor, Settings) together. A modal dialog is raised, never hidden.
* **Autosave** is a 600 ms debounce in `MainWindow`; `flush_pending_edits()` must be called before anything that switches, hides, exports or quits.
* **Quit is only through the tray menu** (or the Data dialog's quit request); closing the window hides it. `quit()` takes the shutdown snapshot, waits up to 20 s for the off-site copy, closes the database and marks a clean shutdown.
* **Logs and diagnostics:** `logs/quicknotes.log` (1 MB x 4 files), one `STARTUP` JSON line and `diagnostics.json` per launch.
* **Tests:** the shell's tests pass on Linux offscreen (about 90 tests across 10 files); the hotkey, mutex and tray behaviour on real Windows has never been run here.
* **Watch out:** the hotkey rebind drops the old key before trying the new one; `NoteManager` still carries unused previous-note navigation; running several Qt test files in one pytest process can segfault (see detailed doc).
