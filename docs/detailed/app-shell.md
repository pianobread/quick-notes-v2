# Quick Notes: the app shell (`main.py`, `app/`, `shortcuts/`, `utils/`, `ui/tray.py`)

The part of the program that is not a feature: how the process starts and ends, how it makes sure only one copy owns a profile, where files live, how settings are loaded, validated, saved and applied, how global hotkeys and the tray work, which note is open, and how the note window and its helper windows hide and show together.

Read this before changing start-up or shutdown order, adding a setting or a hotkey, adding a window that must hide with the note window, or touching `QuickNotesApp`.

Last checked against the code: 21 Oct 2026 (build 6). The shell's ten test files (`test_activation`, `test_global_shortcut`, `test_instance_guard`, `test_paths_and_diagnostics`, `test_settings`, `test_settings_window`, `test_startup_flow`, `test_window_group`, `test_main_window_geometry`, `test_note_manager`) give 91 passed when each file is run on its own, `QT_QPA_PLATFORM=offscreen`, Linux. Run together in one process they segfault (section 11).

Not covered here: the store's recovery logic (`storage/` and `app/startup.py`, see `detailed/storage.md`), window styling (`detailed/ui.md`), equations and PDF export (their own docs).

## At a glance

* **Start-up is a fixed sequence in `main.py`**; each step can end the process with a message. Order matters (section 2).
* **`QuickNotesApp` (`app/application.py`) is the single composition root.** Everything else knows only the layer below it.
* **Profiles:** `QUICKNOTES_PROFILE` (`prod` default, `dev`, `test`) selects a separate folder, lock, mutex and activation socket. `QUICKNOTES_DATA_DIR` overrides the folder outright.
* **Single instance per profile:** named mutex (Windows) plus an exclusive file lock. Fails closed: if it cannot decide, the app does not start.
* **Second launch** talks to the first over a local socket, which shows its window and reports its build number.
* **Settings:** one `Settings` dataclass, JSON on disk, clamped on every load and save, applied live by diffs.
* **Global hotkeys:** Windows `RegisterHotKey`; two of them; skipped on other platforms.
* **Window group:** the note window plus any registered non-modal helper windows hide and show as one.
* **Quit has exactly one path**, `QuickNotesApp.quit()`.
* **Logging:** rotating file in the profile; one `STARTUP` line and `diagnostics.json` per launch.

## 1. Map of the files

| File | What it is |
|---|---|
| `main.py` | `main()`: the start-up sequence, the exception hook, exit codes. |
| `app/application.py` | `QuickNotesApp`: builds and connects everything; note, export/import, settings, snapshot timer, quit, recovery dialog, Data dialog, off-site provider factory. |
| `app/settings.py` | `Settings` dataclass, `clamped()`, theme presets and `resolve_theme()`, `SettingsManager` (load ladder, atomic save). |
| `app/settings_schema.py` | `Field` rows describing every user-editable setting, `CATEGORIES`, `shortcut_conflicts()`. The Settings window is built from this. |
| `app/window_group.py` | `WindowGroup`: hide/show the note window with its helper windows. |
| `app/note_manager.py` | `NoteManager`: which note is open, save/delete, empty-note rules, JSON import. Qt-free. |
| `app/startup.py` | `open_store()` state machine (storage doc). |
| `shortcuts/global_shortcut.py` | `parse_shortcut()` and `GlobalShortcutManager` (Windows only). |
| `utils/paths.py` | Every file location; profile and data-dir overrides. |
| `utils/instance_guard.py` | `InstanceGuard`: mutex plus file lock; advisory `instance.json`. |
| `utils/activation.py` | `ActivationServer` and `ask_running_instance()`: the "show yourself" socket. |
| `utils/build_info.py` | `BUILD_NUMBER`, `BUILD_LABEL`, `mismatch_message()`. |
| `utils/logging_setup.py` | `configure_logging()`. |
| `utils/diagnostics.py` | Startup facts: run mode, redirect probe, package identity, database file report. |
| `ui/tray.py` | `TrayIcon`: show, new note, Data/Trash/Backups, quit. |
| `ui/main_window.py` | The note window: frameless, always on top, autosave debounce, geometry, local move shortcuts, `Ctrl+Shift+P`. |

Also here but documented elsewhere: `utils/win_backdrop.py` (UI doc), `utils/html_text.py` (HTML to plain text, used by `NoteManager`).

## 2. Start-up sequence (`main.py::main`)

```
configure_logging()                 file handler on the profile's logs folder (creates the profile folders)
install_exception_hook()            sys.excepthook: log CRITICAL, polite QMessageBox
log_startup_info(logger)            STARTUP line + diagnostics.json, BEFORE any file is touched
QApplication(...)                   name "Quick Notes", organisation "QuickNotes"
InstanceGuard(profile, lock).acquire()
   InstanceGuardError        -> message, exit 1 (fails closed)
   not acquired              -> ask_running_instance(): answered -> maybe build-mismatch warning, exit 0
                                                       not answered -> "already running but not responding", exit 0
try:
   QuickNotesApp(app)
      StartupAborted         -> exit 0   (user chose Quit at a recovery prompt; nothing changed)
      StorageError           -> exit 1   (already shown to the user and logged)
   ActivationServer(profile, quick_notes.show_window).start()
   quick_notes.start()               tray.show, register hotkeys, show and focus the window
   return app.exec()
finally: guard.release()
```

What `QuickNotesApp.__init__` does, in order: `open_store()` (may ask the user to recover; legacy import only for profile `prod`), build `SettingsManager` and load settings (a fallback is only logged), start the 15-minute snapshot timer, create `NotesRepository` and `NoteManager`, create the off-site manager, purge Trash older than 30 days, start a background off-site sync, build `MainWindow`, `TrayIcon` and `WindowGroup`, connect signals, open the most recent note (or create one).

Things that follow from this order:

* The database is opened **before** settings are loaded, so legacy settings can be copied into a fresh store first.
* The recovery prompt (`_ask_recovery`) runs inside the constructor, **before** `ActivationServer.start()`. During that time a second launch finds the guard taken but nobody answering, and shows "already running but not responding" instead of bringing the prompt forward.
* `QMessageBox` (not `ui.message_box`) is used for anything shown before the main window exists, because there is no theme and no parent yet.
* Exit code 0 for "nothing to do" outcomes, 1 for failures that stopped the app.
* `app.setQuitOnLastWindowClosed(False)`: the tray keeps the process alive.

## 3. Profiles, paths and files (`utils/paths.py`)

Default root `%USERPROFILE%\QuickNotes` (not AppData, see `project/history.md`). Per profile: `profiles\<profile>\` holding `db\notes.db`, `config\settings.json`, `config\offsite.json`, `config\google_token.json`, `backups\`, `quarantine\`, `recovered\`, `logs\quicknotes.log`, `instance.lock`, `instance.json`, `identity.json`, `state.json`, `diagnostics.json`. `google_client.json` sits in the root, shared by profiles. Full table in `detailed/storage.md` section 2.

Resolution order, strongest first: `QUICKNOTES_DATA_DIR` (exactly this folder is the profile folder), `root.json` in the default root (`{"root": "D:\\x"}`, must be an absolute path), then `QUICKNOTES_PROFILE` (lower-cased, anything outside `a-z 0-9 _ -` is stripped, empty gives `prod`).

Every getter creates its folder on first use. `get_profile()` is the single place the profile name is read; the mutex name, activation socket and legacy-import switch all derive from it.

Other environment variables: `QUICKNOTES_VERSION` (shown in diagnostics, default "unversioned"), `QUICK_NOTES_RATEX_DLL` (equations), `QUICK_NOTES_TYPST` (PDF export).

## 4. One copy per profile

`InstanceGuard` has two layers; both are released by the operating system if the process dies, so there is no stale lock to clean up.

1. **Named mutex** `Local\QuickNotes.<profile>` (Windows only). Keyed by profile name, not folder, so it still excludes a launch that sees a different physical folder (Store Python's redirected AppData).
2. **Exclusive file lock** on `instance.lock` (`msvcrt.locking` on Windows, `fcntl.flock` elsewhere), non-blocking.

`acquire()` returns False when someone else holds either layer, and raises `InstanceGuardError` for anything else (cannot create the mutex, cannot open or lock the file). `main()` treats that as fatal on purpose: an unprotected second writer is how data was lost before. `instance.json` (pid, start time, executable, frozen flag) is advisory only and is used just to name the other process in the "not responding" message.

**Activation** (`utils/activation.py`): the first instance runs a `QLocalServer` named `QuickNotes-<profile>-<sha1(user)[:8]>`. A second launch connects, sends `show`, and reads `ok <json>`; the first instance calls `show_window` and replies with `build_info.current()` (number, label, folder, pid). `ask_running_instance()` returns `(answered, info)`; `info` is `None` for a very old build that answers just `ok`. `main()` then calls `build_info.mismatch_message()`: it returns text when the running copy has a different number, or the same number in a different folder, or no info, and `None` when it is the same build in the same folder.

**Raise `BUILD_NUMBER` and `BUILD_LABEL` with every shipped build.** If you forget, the launcher cannot tell a stale copy from the new one and users will think the update did not take.

Not run on real Windows: the mutex layer, launching the PyInstaller build while the venv build runs, killing the app in Task Manager and restarting (`project/open-issues.md`).

## 5. Settings

### The dataclass

`app/settings.py::Settings` is a plain dataclass with defaults. Groups: global shortcuts, local move-window shortcuts and step, window (opacity, size, remembered position, corner radius, backdrop tint), appearance (mode, background style, text size, font, colour overrides), equation preferences (size, colour, favourites, last mode, palette and dialog state, paste and copy modes), PDF export, and `custom_presets`.

`clamped()` returns a validated copy: numbers into range, choices checked against allowed values (unknown `appearance_mode` falls back to `system`, unknown `background_style` to `solid`), window position and sizes sanitised, favourites filtered to well-formed items. Every load and every save passes through it, so the in-memory settings are always valid.

Not clamped: shortcut strings, font name, colour strings, `custom_presets` contents. Bad values there are handled where they are used.

### Loading and saving (`SettingsManager`)

* **Load ladder:** `settings.json` -> `settings.json.bak` -> defaults. An unreadable file is first copied to `settings.json.corrupt-<timestamp>`, so a later save cannot erase the evidence. `source` records where the values came from (`missing`, `file`, `backup`, `defaults`) and `load_warning` says what happened; `QuickNotesApp` logs it.
* **Parse:** keys not in the dataclass are ignored; missing keys take the defaults; `shortcut_previous_note` is migrated to `shortcut_toggle_window`. Because unknown keys are dropped, the next save removes anything a newer build wrote that this build does not know.
* **Save:** write `settings.tmp`, flush and `fsync`, copy the current good file to `.bak` (only if it still parses, so a bad file never replaces a good backup), then replace atomically. A save failure raises `OSError` after logging; callers wrap it (see below).

### Applying changes

```
Settings window  --settings_changed({key: value, ...})-->  QuickNotesApp.apply_setting_changes
   dataclasses.replace(self.settings, **changes).clamped()
   settings_manager.save(...)            failure is logged, the live change is kept
   self.settings = new
   window.apply_settings(new)             font, sizes, equations, appearance, move shortcuts
   if a shortcut key changed: _apply_shortcut_bindings()
```

The Settings window sends only the keys that changed (debounced), so something that changed meanwhile, such as the window position, is not overwritten. Other writers follow the same pattern with their own keys: `save_window_geometry` (called 500 ms after the last move or resize; skipped if nothing changed) and `save_equation_prefs` (maps the editor's dict keys to `equation_*` fields). **Never save a whole stale `Settings` object**; replace only your keys.

`MainWindow.apply_settings` resizes only when the *settings* width or height differs from the last value it applied, so re-applying unrelated settings does not undo a drag-resize.

### Adding a setting

1. Add the field (with a default) to `Settings`.
2. Add its validation to `Settings.clamped()`.
3. If users edit it, add a `Field` row in `settings_schema.py` (category, kind, limits). The Settings window, "Reset page" (reads defaults from `Settings()`) and search come from that table.
4. Apply it: `MainWindow.apply_settings` for window-level effects, or read it from `QuickNotesApp.settings` at the point of use (PDF export builds its options this way).
5. Add a test in `tests/test_settings.py` if it has validation.

Settings that are remembered rather than edited (window geometry, equation dialog sizes, favourites) are deliberately not in the schema.

Known gaps (`project/open-issues.md`): start with Windows, start hidden, always on top toggle, hide on focus loss, line spacing, maximum text width are not implemented; the "Data & backup" page only opens the Data window.

## 6. Global hotkeys (`shortcuts/global_shortcut.py`)

* **Only on Windows.** `QuickNotesApp._register_shortcuts()` returns early elsewhere and logs it. `GlobalShortcutManager` raises if constructed on another platform.
* **Mechanism:** `RegisterHotKey` on the note window's native handle with `MOD_NOREPEAT`; `WM_HOTKEY` arrives through a `QAbstractNativeEventFilter` installed on the `QApplication`. No elevation needed. The manager is created in `start()`, once the window has a handle.
* **Strings:** `parse_shortcut("Ctrl+Alt+N")` gives `(modifiers, virtual key)`. Modifiers: Ctrl/Control, Alt, Shift, Win/Meta. Keys: a single letter or digit, F1 to F12, and the names space, tab, enter/return, escape/esc, backspace, delete, insert, home, end, pageup, pagedown, up, down, left, right. Anything else (punctuation, numpad) raises `ShortcutParseError`; `register()` logs it and returns False.
* **Bindings:** `new_note` (`Ctrl+Alt+N`) -> `create_new_note`; `toggle_window` (`Ctrl+Alt+P`) -> `handle_toggle_window_shortcut`. Strings come from settings; the Settings window produces them with `QKeySequence.toString()`, so a key it can record but `parse_shortcut` cannot parse is accepted in Settings and then fails at registration.
* **Failure is never fatal.** `register()` returns False if the combination is taken or unparseable; `_apply_shortcut_bindings` collects the failures and shows one warning listing them.
* **Rebinding:** `register(name, ...)` unregisters the name's current hotkey *first*. So if the new combination cannot be registered, the user ends up with **no** hotkey for that action until they pick another (the warning says so only indirectly). It re-registers both actions whenever either shortcut changes.
* **Debounce:** a repeat of the same hotkey within 0.3 s is swallowed.
* **Exceptions** in a callback are caught and logged; the hotkey stays registered.
* `quit()` calls `unregister_all()`.

Local (window-focused) shortcuts are separate: `Meta+Up/Down/Left/Right` move the note window by `window_move_step` pixels and are plain `QShortcut`s on `MainWindow` whose keys are set from settings (empty disables). `Ctrl+Shift+P` exports the current note as PDF. `move_by()` keeps at least 40 px of the window on the screen.

Settings window rules (`ui/settings_window.py` and `settings_schema.shortcut_conflicts`): the two global shortcuts cannot be empty; any two shortcuts that are equal are refused with "Already used by ..."; empty ones never clash.

## 7. The window group (`app/window_group.py`)

The note window and its helpers (the equation editor, the Settings window) are separate top-level windows. `WindowGroup(main, show_main)`:

* `register(window)`: adds a helper (ignored if it is the main window or already present) and forgets it when it is destroyed. The note editor emits `equation_dialog_opened`, which `QuickNotesApp` connects to `register`; `open_settings` registers the Settings window.
* `hide_all()`: remembers which members are visible, hides them, then hides the main window.
* `show_all()`: shows the main window (via `MainWindow.show_and_focus`), re-shows exactly the remembered members, and gives focus to the last of them.
* `raise_modal_if_any()`: if `QApplication.activeModalWidget()` exists, raise it and return True.

**Only non-modal windows may be members.** `hide()` on a dialog running under `exec()` ends its event loop and rejects it, throwing away what the user typed. That is why the Data dialog (still modal) is not registered, and why the toggle handler calls `raise_modal_if_any()` first and returns without hiding.

`handle_toggle_window_shortcut` (the show/hide hotkey) does, in order: raise a modal and stop; if the note window is visible, flush edits, delete the current note if it is empty (unless the equation window is open, because it inserts into that note), reopen the most recent note, then `hide_all()`; if it is hidden, `show_all()`. `hide_window()` (the window's close button, Alt+F4, `closeEvent`) flushes and hides without the empty-note clean-up.

The tray's "Show", a second launch (`ActivationServer`) and `create_new_note` all call `show_all()`.

## 8. Which note is open (`app/note_manager.py`)

`NoteManager` is the only thing `QuickNotesApp` uses for note logic; it holds `current_note` and delegates SQL to `NotesRepository`. It is Qt-free.

* `create_note`, `open_note`, `save_current_note`, `delete_note(s)`, `get_notes_by_ids`, `get_note_summaries`, `search_note_summaries`, `import_notes`.
* **`save_current_note` never drops text.** With no open note it creates one; if the open note vanished (`NoteNotFoundError`) it creates a new note with the content.
* **Empty notes** (`is_current_note_empty`): no text after trimming and no `<img` in the HTML. Rules in force:
  * New note while the current one is empty: reuse it (clear the editor, no new row).
  * Opening another note while the current one is empty: the empty one is deleted.
  * Hide-by-hotkey and quit delete an empty current note.
  * **At start-up** `clean_empty_notes()` runs with no note open, so it removes **every** saved empty note. It is a hard `DELETE` in `NotesRepository.delete_empty_notes`, not a move to Trash (nothing worth keeping is lost, but it is not recoverable either).
  * There is deliberately no purge on quit beyond the session's own blank note.
* **Autosave path:** the editor's `content_changed` restarts a 600 ms timer in `MainWindow`; on expiry `content_edited(html)` goes to `QuickNotesApp.save_current_note`. On a `StorageError` the HTML is spilled to `recovered/` (`storage.safety.spill_note_html`) and the user is warned once per failure streak. On success only the changed row is updated in the list (`update_note_in_list`), a full rebuild happens only if the open note's id changed.
* `flush_pending_edits()` stops the timer and saves immediately. It is called before: opening or creating a note, hiding, exporting, opening the Data dialog, hotkey hide, and quit. Any new code that switches notes or reads the stored note must call it first.
* **Unused code:** `compute_previous_note`, `navigate_to_previous_note`, `is_showing_previous_note`, the `_anchor_note_id` bookkeeping and the long class docstring describe the old "previous note" hotkey. The hotkey became show/hide (`shortcut_previous_note` -> `shortcut_toggle_window`), and nothing outside `tests/test_note_manager.py` calls them. Safe to remove together with that test; until then do not assume the docstring describes the current hotkey.
* `get_notes_by_ids` returns notes in the order of the ids given and silently omits missing or trashed ones.

## 9. Other things `QuickNotesApp` owns

* **JSON export/import** (`export_notes`, `import_notes`): a `{"quick_notes_export_version": 1, "exported_at", "notes": [{content_html, created_at, modified_at}]}` file; import skips entries without HTML. `_safe_filename` in `application.py` duplicates `pdfexport.safe_filename` with slightly different rules (the PDF one also strips control characters); either could call the other.
* **PDF export:** see `detailed/pdf-export.md`.
* **Snapshots:** 15-minute `QTimer`; `_periodic_snapshot` only snapshots when the `(note count, newest modified_at)` signature changed, then triggers a background off-site sync and purges expired Trash. `_take_snapshot` never raises.
* **Off-site and Drive:** `_make_provider` builds a folder or Google Drive provider; `connect_drive` runs on a worker thread. Details in the storage doc.
* **Recovery dialog:** `_ask_recovery` shows the choices the start-up machine offers (restore, start empty with a confirmation, keep current, quit); closing or Escape means Quit.
* **Data dialog:** `open_data_dialog` flushes edits, sets always-on-top, runs through `run_modal` (so it is deleted afterwards), and reloads the list or the current note if the dialog changed data.
* **Error display:** `_show_transient_error` uses the themed `ui.message_box.warning`.

### Quit (`QuickNotesApp.quit`, the only exit)

1. `flush_pending_edits()`; delete the current note if it is empty.
2. Unregister hotkeys; stop the snapshot timer.
3. `_take_snapshot("shutdown")`.
4. `offsite.sync_blocking(20.0)`: waits at most 20 s; failures are only recorded.
5. Close the database; `store.mark_clean_shutdown(notes, size)`.
6. Hide the tray icon; `qt_app.quit()`; then `main()`'s `finally` releases the guard.

Reached from the tray menu and from the Data dialog's `quit_requested`. There is no `aboutToQuit` handler and no handling of Windows log-off or shutdown in the code; whether the session-end path does a clean shutdown was not tested and is worth checking on Windows (an unclean exit is detected and logged at the next start, and the verified `startup` and `auto` snapshots protect the data).

## 10. Tray (`ui/tray.py`)

`TrayIcon` menu: Show Quick Notes, New Note, Data, Trash & Backups..., Quit Quick Notes. A single or double click on the icon emits `show_requested`. The menu has no parent window, so it takes the stylesheet from `appearance_manager()` and follows its `changed` signal. The icon is a stock Qt icon (`SP_FileDialogDetailedView`); there is no custom icon asset.

## 11. Logging, diagnostics, errors

* **`configure_logging`**: `RotatingFileHandler` on `logs/quicknotes.log`, 1,000,000 bytes, 3 backups, level INFO, one handler on the root logger, idempotent. No console handler.
* **Exception hook:** unhandled exceptions are logged at CRITICAL with the traceback and shown as a polite message; if even the message box fails the traceback is printed. It does not exit the program. Qt slots that raise inside the event loop go through this hook too.
* **`log_startup_info`** runs before any data file is opened (so even a crash during open is explained). It logs `STARTUP <json>` and rewrites `diagnostics.json` in the profile folder. Contents: version, run mode (`frozen`, `venv`, `plain-python`), profile, pid, Python, SQLite, platform, executable, base prefix, a Store-Python guess, the Windows package identity, working directory, `APPDATA`, the data folder and a **redirect probe** (writes a file and compares requested with real path), file facts for the database and settings, and `inspect_database_file()`'s report. It warns when the folder is redirected, when the process has package identity, or when the database file looks wrong. Failures here are logged and swallowed; diagnostics must never stop start-up.
* **"Notes vanished" or "wrong notes" report:** ask for `diagnostics.json` and the log; compare `data_dir`, `real_path` and `run_mode` between launch types.

## 12. Gotchas and design decisions

* **Do not read settings through a stale object.** Use `self.settings` on `QuickNotesApp` or the signal payload; only replace the keys you own.
* **The Settings window works on a copy** and sends diffs, so its live preview never writes to disk until `apply_setting_changes`.
* **Windows-only code paths are untested here:** the mutex, `RegisterHotKey`, the native event filter, Acrylic, DPAPI. Linux tests cover parsing, the file lock, activation sockets, and the logic around them.
* **A new top-level window** that should hide with the note window must be non-modal, call `windows.register(window)`, and be themed (see `ui.md`). A modal dialog must go through `run_modal`.
* **Anything shown before `MainWindow` exists** must use plain `QMessageBox`.
* **Two places know the profile name:** `utils/paths.get_profile()` and `main.py` (which passes it to the guard and activation). Both read the same function; do not read the environment variable elsewhere.
* **Rebind loses the old hotkey on failure** (section 6). A safer version would register the new key first, then unregister the old one.
* **Hotkey key set is narrower than what the Settings window can record** (section 6).
* **`Settings` unknown-key loss:** downgrading to an older build and saving silently drops newer settings.
* **Second launch during the recovery prompt** looks like a hang (section 2).
* **Unclean exits:** killing the process leaves no stale lock (the OS releases both layers), so the next start is clean; `unclean_previous_exit` is logged.

## 13. Tests

| File | Covers |
|---|---|
| `test_settings.py` (9) | Defaults, round trip, corrupt file fallback and preservation, `.bak` ladder, out-of-range clamping, unknown fields. |
| `test_settings_window.py` (17) | Pages built from the schema, live apply, shortcut conflicts, reset page, presets. |
| `test_global_shortcut.py` (7) | `parse_shortcut` only (the Windows manager is not exercised). |
| `test_instance_guard.py` (5) | Second guard refused then allowed after release, another process refused, lock freed when the holder dies, fails closed on an unusable path, advisory info file. |
| `test_activation.py` (5) | Second launch brings the first forward, no server means not answered, per-profile names, build report, mismatch message. |
| `test_paths_and_diagnostics.py` (10) | Profile and data-dir resolution, redirect probe, startup info. |
| `test_startup_flow.py` (18) | The `open_store` state machine (storage doc). |
| `test_window_group.py` (5) | Hide and restore only what was visible, closed helpers not resurrected, idempotent register, modal raised not hidden. |
| `test_main_window_geometry.py` (6) | Debounced geometry commit, position restore only on a visible screen. |
| `test_note_manager.py` (9) | CRUD, empty-note rules, the unused previous-note navigation. |

**Test-running caveat:** running these ten files in one pytest process crashed with a segmentation fault inside `test_main_window_geometry.py::test_resize_is_committed_after_a_pause_with_position` on this machine (Linux, Python 3.13, offscreen Qt). Each file passes alone. `HANDOFF.md` records a related segfault at interpreter exit under offscreen Qt. Treat a segfault in a combined run as a Qt teardown and ordering problem, not as proof of a regression: rerun the file by itself before investigating.

## 14. Where to start for common changes

| You want to | Start in |
|---|---|
| Add or change a setting | `app/settings.py`, `app/settings_schema.py`, `MainWindow.apply_settings` |
| Add a global hotkey | `QuickNotesApp._apply_shortcut_bindings`, the setting and schema row, `shortcut_keys` in `apply_setting_changes` |
| Make a new window hide with the note window | `WindowGroup.register`; keep it non-modal |
| Change start-up or exit behaviour | `main.py`; shutdown in `QuickNotesApp.quit` |
| Change what a second launch does | `utils/activation.py`, `main.py`, `build_info.py` |
| Change where data lives | `utils/paths.py` (and the storage doc's file table) |
| Change empty-note behaviour | `NoteManager.is_current_note_empty`, `clean_empty_notes`, `handle_toggle_window_shortcut` |
| Add a tray entry | `ui/tray.py` signal, connect in `QuickNotesApp._connect_signals` |
| Investigate a bad launch | `diagnostics.json`, the `STARTUP` log line, `utils/diagnostics.py` |
