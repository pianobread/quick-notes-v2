> **Archived note, not maintained:** Phase 0 storage safety (16 Oct); current behaviour is in detailed/storage.md.

# Phase 0 storage safety changes

Copy these files over the same paths in `quick_notes` (they keep your Windows line endings).
Your data folder is NOT moved in this phase, so your notes are found exactly as before.

## What changed
- `utils/diagnostics.py` (new): every launch logs one `STARTUP` line and writes `diagnostics.json`
  in the data folder: interpreter, Store-Python package identity, configured vs real (resolved) path,
  whether the folder is redirected, database size/header, whether the database looks truncated.
- `utils/instance_guard.py`, `utils/activation.py` (new) and `main.py`: one running copy per profile.
  A second launch brings the first window to the front and exits. Locks are released by the OS if the
  app dies (no stale locks). The guard is keyed by profile, not folder, so it also stops a launch that
  sees a different (redirected) folder.
- `storage/database.py`: transactions roll back on ANY exception (the leaked write lock is fixed);
  a failed connect closes its connection; `BEGIN IMMEDIATE`; `quick_check()` helper.
- `storage/notes_repository.py`, `app/note_manager.py`: a note deleted underneath is re-created from
  what you typed instead of failing to save; empty-note cleanup never deletes the open note.
- `app/application.py`: no global empty-note purge on quit; suspicious/unopenable database files are
  copied to `quarantine/` first (originals untouched); a verified snapshot is taken at startup and
  shutdown in `backups/` (keeps 10 per kind, never lets empty snapshots push out ones with notes).
- `app/settings.py`: an unreadable settings file is copied to `settings.json.corrupt-<time>` first;
  falls back to `settings.json.bak`, then defaults; saves are fsynced and keep a `.bak`.
- `utils/paths.py`: optional `QUICKNOTES_PROFILE` (default `prod`) and `QUICKNOTES_DATA_DIR`.
- `storage/safety.py` (new): file inspection, quarantine, verified snapshots.

## IMPORTANT for development
Running from the source tree while the installed app is open now just brings the installed app to
the front. To develop side by side, set the profile first (it uses its own data folder and its own
guard, so it can never touch production notes or settings):

    $env:QUICKNOTES_PROFILE = "dev"

## Checks to run on your Windows machine
1. Start the installed app, then start the source version: the installed window comes to the front.
2. Launch the PyInstaller build while the venv app runs: same result.
3. Open `diagnostics.json` in the data folder from each launch type. Compare `executable`,
   `package_identity`, `data_dir_probe.real_path` and `database.real_path`. This answers which
   Python each launch used and whether the folder is redirected.
4. Kill the app in Task Manager, then start it: it starts normally (no stale lock).
5. Look in `backups\` after a start and a clean quit: snapshots with `.json` manifests.
