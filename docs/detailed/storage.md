# Quick Notes: the storage subsystem (`storage/`, `models/`, parts of `app/`)

Everything that decides whether a user's notes survive: the SQLite database, the Trash and
version history, verified snapshots, crash/corruption recovery, off-site copies (folder or Google
Drive) and the import from the old data locations. No Qt in any of it except where noted, so it is
tested without a display.

Read this before touching anything that writes notes, or any code on the start-up / shutdown path.
The guiding rule of the whole subsystem: **never lose what the user typed, never silently replace a
store with an empty one, never modify an original while examining it.**

Last checked against the code: 20 Oct 2026 (build 6). Tests: `QT_QPA_PLATFORM=offscreen python -m
pytest -q` gives 592 passed, 137 skipped.

## At a glance

* **SQLite, one file per profile**, durable settings (`DELETE` journal, `synchronous=FULL`, exclusive lock). Only `storage/database.py` holds a connection.
* **Notes keep HTML and plain text.** Lists use light summaries, never the HTML.
* **Delete means Trash** for 30 days; **history** keeps earlier versions (5-minute minimum gap, pruned by age, 200 cap).
* **Verified snapshots** (`startup`, `shutdown`, `auto`, `manual`) are taken with SQLite's backup API, integrity-checked, stored xz-compressed (`.db.xz`) and kept with a manifest.
* **Start-up never silently starts empty.** Damaged, missing or shrunk stores are quarantined and the user chooses: restore, start empty, or quit.
* **Off-site copies** go to a folder or Google Drive (`drive.file` scope), verified after upload; failures never touch notes.
* **Old data locations** are imported copy-only, once.
* **Tests:** 592 pass / 137 skip; storage is fully testable without Qt or Windows.
* **Watch out for:** pictures stored inside note HTML, and the Windows-only parts that were never run (DPAPI, real Google sign-in).

## 1. Map of the files

| File | What it is |
|---|---|
| `models/note.py` | `Note` (id, `content_html`, `plain_text`, created/modified, `deleted_at`), `NoteSummary` (id + first 300 chars + modified, no HTML), `Revision`, `derive_display_name()`. Pure dataclasses, no Qt. |
| `storage/database.py` | `Database`: the only holder of a raw `sqlite3` connection; schema, migration, pragmas, `transaction()`, `quick_check()`; `StorageError`. |
| `storage/notes_repository.py` | `NotesRepository`: all note SQL (CRUD, search, Trash, history). `NoteNotFoundError`. |
| `storage/safety.py` | File inspection, quarantine, verified snapshots, pruning, `spill_note_html()`. |
| `storage/store.py` | `Store` = one profile folder: identity, clean-shutdown state, health evaluation, restore/empty-start actions, restore requests. |
| `storage/legacy_import.py` | Copy-only import of notes/settings from the pre-Phase-1 data folders. |
| `storage/offsite.py` | `Provider` interface, `FolderProvider`, `OffsiteConfig`, `OffsiteManager` (upload, retention, restore download). |
| `storage/gdrive.py` | `GoogleDriveProvider`, OAuth (loopback + PKCE), `TokenStore` (DPAPI). Stdlib only. |
| `app/startup.py` | `open_store()`: the start-up state machine (no UI; user choices come in through an `ask` callback). |
| `app/note_manager.py` | `NoteManager`: which note is open, save/delete, previous-note navigation. The only thing `ui/` talks to. |
| `app/application.py` | Wires it together: snapshot timer, shutdown, Data dialog, recovery prompt (`_ask_recovery`). |
| `utils/paths.py` | Where every file lives (section 2). |
| `utils/instance_guard.py`, `utils/activation.py` | One running copy per profile; a second launch brings the first to the front. |
| `utils/diagnostics.py` | One `STARTUP` log line and `diagnostics.json` per launch. |
| `ui/data_dialog.py` | Data, Trash and Backups window (still modal; see the UI doc). |

Layering: `ui` -> `app/note_manager` -> `storage/notes_repository` -> `storage/database`. Nothing
above `storage/` sees a connection or writes SQL.

## 2. Where the data lives

One self-contained **profile folder** per profile (`utils/paths.py`):

```
%USERPROFILE%\QuickNotes\                (NOT AppData: Store Python silently redirects AppData)
    root.json                            optional {"root": "D:\\somewhere"} to move everything
    google_client.json                   the user's own Google OAuth client (shared by profiles)
    profiles\prod\                       default profile; dev\ and test\ are separate stores
        identity.json                    store uuid, created time
        state.json                       clean_shutdown flag, last_good {notes, db_size, time}
        instance.lock                    single-instance lock
        legacy-import.json               which legacy sources were already imported
        offsite-state.json               what was uploaded, last error, needs_reconnect
        gdrive-state.json                cached Drive folder id
        restore-request.json             a restore to apply at next start
        diagnostics.json
        db\notes.db
        config\settings.json (+ .bak, .corrupt-<time>), offsite.json, google_token.json
        backups\   quarantine\   recovered\   logs\
```

Overrides, strongest first: `QUICKNOTES_DATA_DIR` (use exactly this folder), `root.json`,
`QUICKNOTES_PROFILE` (`prod` default). **To run the source tree next to the installed app set
`$env:QUICKNOTES_PROFILE = "dev"`** first; otherwise the guard just brings the installed app forward.

## 3. The database (`database.py`, `notes_repository.py`)

* **Tables**: `notes(id, content_html, plain_text, created_at, modified_at, deleted_at)` and
  `note_revisions(id, note_id, content_html, plain_text, saved_at, reason)`. Timestamps are UTC ISO strings.
* **Format 2** (`SCHEMA_VERSION = 2`, `PRAGMA user_version`) added `deleted_at` and the revisions
  table. The upgrade is additive and transactional. A build that only knows format 1 refuses a
  format 2 file, and this build refuses a newer one; going back means using a pre-upgrade backup.
  `PRAGMA application_id` is `0x514E4F54` ("QNOT"); a file belonging to another app is refused.
* **Pragmas** (durable single-owner defaults): `journal_mode=DELETE` (one file between writes, no
  `-wal`/`-shm` to lose), `synchronous=FULL`, `locking_mode=EXCLUSIVE` (SQLite itself refuses a
  second connection), `foreign_keys`, `cell_size_check`, `trusted_schema=OFF`. Tests that need two
  connections pass `journal_mode="WAL", exclusive=False`. (The class docstring and the Oct 15 audit
  still say WAL; the code does not use it by default.)
* **Transactions**: `Database.transaction()` is `BEGIN IMMEDIATE` ... commit, and rolls back on
  *any* exception (not only `sqlite3.Error`), so a domain error can never leave a write lock open.
  A failed `connect()` closes its connection.
* **Dual storage of a note**: rich text in `content_html` (what Qt wrote, pictures and
  `equation://` URIs included) and extracted text in `plain_text` (cheap `LIKE` search and titles).
  `NoteManager` computes `plain_text` with `utils.html_text.html_to_plain_text`.
* **The note list never loads HTML**: `get_summaries()` / `search_summaries()` select
  `substr(plain_text, 1, 300)` only. `get()`, `get_all()`, `search()` return full notes; use them
  only when HTML is really needed (export, open).
* **Display name** = literal first line of `plain_text` (not the first non-empty line), `Untitled`
  if blank, cut at 60 characters with an ellipsis.
* **Empty notes**: a blank note (no text and no `<img`) is erased, not trashed, and gets no history.
  `delete_empty_notes(exclude_ids)` must always exclude the open note. There is no purge-on-quit.
* **A note deleted underneath an edit** raises `NoteNotFoundError`; `NoteManager.save_current_note`
  catches it and re-creates the note from what the user typed.

### Trash and history (Phase 2)

* **Delete = move to Trash** (`deleted_at` set), kept 30 days (`TRASH_RETENTION`), then
  `purge_expired()` erases it; it runs at start and every 15-minute tick. Restore, "Delete now" and
  "Empty Trash" are `restore_from_trash`, `purge`, `empty_trash`. Every live-note query filters on
  `deleted_at IS NULL`.
* **History**: while editing, the *previous* text is stored in `note_revisions` at most every
  5 minutes (`REVISION_MIN_INTERVAL`) and only if the text changed. Reasons: `auto`, `deleted`,
  `before-restore`. Pruning (`_prune_revisions`): everything from the last 24 h, the newest per day
  for 30 days, the newest per month for a year, hard cap 200 per note. `deleted` and
  `before-restore` entries are exempt from the age rules (they are the safety net) but count
  toward the cap. Restoring a version first saves the text it replaces, so a restore is undoable.

## 4. Safety (`safety.py`, `store.py`)

Four jobs; none modifies an original database.

1. **Inspect** (`inspect_database_file`): reads the 100-byte header: SQLite magic, page size,
   declared page count vs file size (only trusted when change counter == version-valid-for), WAL
   sidecars. Catches a *truncated* file that SQLite would only call "malformed" later. A
   zero-length file is a valid new database.
2. **Quarantine** (`quarantine_database_files`): copy the file and its `-wal/-shm/-journal` into
   `quarantine\<utc>-<reason>\` with a `manifest.json` (SHA-256 signature). An identical set that
   was already quarantined is reused, not duplicated. Originals are only removed by `Store.move_to_quarantine`, after an explicit user choice.
3. **Snapshots** (`create_snapshot`): refuses if the live database fails `integrity_check`
   (`SnapshotRefused`, so a damaged store can never rotate good backups out); copies with SQLite's
   online backup API to a `.tmp`, verifies integrity and note count on the copy, compresses it with
   xz (`storage/snapshot_files.py`, 4 MiB window so repeated history revisions and pictures dedupe),
   decodes the result again and uses it only if it reproduces the verified bytes exactly (otherwise
   the plain copy is kept: compression can never cost a backup), then writes
   `notes-<label>-<stamp>.db.xz` + `.json` manifest (label, created, note_count, sha256, size,
   `compression`, `raw_sha256`, `raw_size`) + `.assets` list. For a compressed snapshot `sha256`/`size`
   describe the stored file (what is checked before use and copied off-site) and `raw_*` the database
   inside it (what a restore must reproduce). Snapshots made before compression stay plain `.db` and
   are listed, pruned, restored and uploaded exactly as before; a manifest and file that disagree about
   compression are not listed. Sibling files are named with `snapshot_files.sibling` (never
   `with_suffix`, which would turn `.db.xz` into `.db`).
   `prune_snapshots` keeps 10 per label **and** always the newest 3 that contain notes, so empty
   snapshots never push real ones out. Labels in use: `startup`, `shutdown`, `auto`, `manual`,
   `preimport`, `remote`.
4. **Spill** (`spill_note_html`): when a save fails, the text is written (fsynced, atomically) to
   `recovered\note-<id>.html` so it is never only in memory.

`Store` adds the judgement layer:

* **Identity and history**: `identity.json` proves a store existed here. `has_history()` is true if
  that file or any snapshot exists.
* **Health before opening** (`evaluate_before_open`): `first_run` (no file, no history), `ok`,
  `damaged` (suspicious header/size), `missing_with_history`.
* **Health after opening** (`evaluate_after_open`): integrity check, then compares the note count
  with `state.json -> last_good`. `shrunk` = it held >= 3 and now holds 0, or held >= 6 and now holds
  less than half.
* **Clean shutdown flag**: `mark_started()` sets `clean_shutdown=False` and returns the previous value;
  `mark_clean_shutdown()` sets it true with the counts.
* **Restore**: `restore_snapshot` verifies the checksum, unpacks a compressed snapshot to a temp file
  and checks it against `raw_sha256`/`raw_size` (any failure leaves the current files untouched), then
  quarantines the current files and swaps the new one in with `os.replace`. A user-requested restore from the Data dialog is stored
  as `restore-request.json` and applied at the *next start*, while nothing has the database open
  (the request is deleted before it is applied, so a failure cannot loop).

## 5. Start-up and shutdown

`app/startup.py::open_store()` (no UI):

1. Copy legacy `settings.json` in if this profile has none.
2. Apply a pending `restore-request.json`.
3. Look at the files (read-only). Damaged / missing-with-history: quarantine a copy, then **ask the
   user** (`restore` newest verified snapshot, `empty`, or `quit`).
4. Open the database (up to 4 attempts), run the full integrity check and the shrunk check. `shrunk`
   also offers `continue`.
5. Import not-yet-imported legacy notes (a `preimport` snapshot is taken first if notes exist).
6. Take a `startup` snapshot, record known-good counts, `mark_started()`.

The user is never silently given an empty store when a previous one existed. Choices go through the
`ask` callback so `app/application.py::_ask_recovery` owns the dialog (it uses native `QMessageBox`
on purpose: no themed window exists yet).

While running: a 15-minute timer takes an `auto` snapshot **only if** `(count, max(modified_at))`
changed, then triggers an off-site sync and purges the expired Trash. On quit: `shutdown` snapshot,
off-site sync waiting at most 20 s, close the database, `mark_clean_shutdown`.

## 6. Importing from the old locations (`legacy_import.py`)

Before Phase 1 data lived in `%APPDATA%\QuickNotes`, which Store Python redirects to
`...\Packages\PythonSoftwareFoundation.Python.*\LocalCache\Roaming\QuickNotes`; both are read.
Rules: old locations are only read; a database is read from a temp **copy** (with its `-wal`) so
recovery cannot alter the original; notes are matched by `sha256(content_html)` plus `created_at` so
re-imports never duplicate; blank notes are skipped; a source whose files are unchanged since the
last import (signature stored in `legacy-import.json`) is skipped; a source with errors is retried
next start. `QUICKNOTES_LEGACY_DIRS` overrides the search list.

## 7. Off-site copies (`offsite.py`, `gdrive.py`)

A local backup does not survive a lost disk or a deleted profile, so verified snapshots are also
copied elsewhere. Config is `config\offsite.json` (`enabled`, `provider` = `folder` | `gdrive`,
`folder`, `keep` 3..365, default 30).

* **Rules**: only snapshots that already verified, only snapshots with notes, every upload
  verified again (SHA-256 for folders, Drive's MD5 for Drive), copy-only (remote copies are removed
  only by retention, and only files this app made), failures are recorded in `offsite-state.json`
  and retried, never raised. Snapshots already uploaded are tracked by sha256. A fresh destination
  receives at most the newest 3..10 local snapshots.
* **Retention**: keeps the newest `keep`; never removes the remote copy holding the most notes.
* **`OffsiteManager`**: `sync()` (non-blocking lock, never raises), `sync_in_background()`,
  `sync_blocking(20 s)` for quit, `fetch_into_backups(remote)` (download as a verified local
  `remote` snapshot; the restore then goes through `Store.request_restore`).
  `_update_state` holds an `RLock` because the sync thread and the Google sign-in thread both write the state.
* **`FolderProvider`**: any folder (Drive for desktop, OneDrive, USB). Copies to `.part`, fsyncs,
  verifies, renames, writes a `.json` manifest next to it.
* **`GoogleDriveProvider`**: scope `drive.file` only (sees only files it made), OAuth installed-app
  flow with loopback redirect and PKCE (`authorize()`, run on a worker thread), refresh token stored
  with Windows DPAPI (`TokenStore`; plain with mode 600 elsewhere), resumable upload verified against
  Drive's `md5Checksum`, up to 6 attempts with back-off on 429/5xx/rate-limit 403, one token refresh on 401,
  files kept in a Drive folder "Quick Notes Backups", tagged with `appProperties`,
  "removed" = moved to the Drive trash. `OffsiteAuthError` sets `needs_reconnect`, which the Backups tab shows.
* **User setup** for Drive (create an OAuth client, publish it "In production" so tokens do not expire
  after 7 days) is in `guides/google-drive-setup.md`. Backups are the (compressed) database, not encrypted by Quick Notes. Off-site manifests / Drive
  `appProperties` carry `compression`, `raw_sha256` and `raw_size`; a backup using a method this build does
  not know is skipped in listings and refused on fetch.

## 8. Recipes

* **Add a field to a note**: add the column in a `_migrate` step (additive, inside the transaction),
  bump `SCHEMA_VERSION`, update `_row_to_note`, and add a test in `tests/test_repository.py`. Remember
  old builds will then refuse the file.
* **Read notes for a list or a menu**: use summaries, not `get_all()`.
* **Add an off-site destination**: subclass `Provider` (`check/upload/list_backups/download/remove`),
  return it from `QuickNotesApp._make_provider`, extend `OffsiteConfig.provider`. Keep the
  verify-after-upload rule.
* **Write something that can fail on disk**: write to `<name>.tmp`, fsync, `os.replace` (see
  `_write_json_atomic` in `store.py`, duplicated in `offsite.py`).
* **A "my notes vanished" report**: ask for `diagnostics.json` (configured vs real path, redirect,
  header, truncation), `logs\quicknotes.log`, and look in `quarantine\`, `backups\` and `recovered\`.

## 9. Tests

`test_repository`, `test_transactions`, `test_trash_and_history`, `test_storage_safety`,
`test_startup_flow`, `test_offsite` (uses `tests/fake_google.py`, an in-process imitation of Google's
endpoints), `test_paths_and_diagnostics`, `test_instance_guard`, `test_activation`, `test_note_manager`,
`test_note_naming`, and the storage parts of `test_memory_and_stability`.

**Not covered / needs a real Windows check**: DPAPI token encryption, a real Google sign-in and
upload, a kill-the-process-in-Task-Manager start (no stale lock), launching the PyInstaller build
while the venv app runs, redirected-AppData cases (compare `diagnostics.json` from each launch type).

## 10. Known gaps

* No global note count/size limit. Compaction (`storage/maintenance.py`) is **manual**: Data > Backups > **Compact database** (shows the unused space) takes a
  `precompact` snapshot, then runs `VACUUM` on a worker thread while the dialog shows "Compacting...". It is never automatic, because the
  single exclusive connection is busy while it runs (editing waits for a few seconds). Safety: needs a verified snapshot, 64 KB+ of free
  pages, and free disk space in the database and temp folders; SQLite rolls a failed VACUUM back; integrity and note count are compared
  afterwards; it never raises. State: `last_vacuum_utc` in `state.json`. The log notes when the picture migration leaves free space behind.
* Pictures live inside `content_html`, so every autosave rewrites them (measured: ~13 ms to save a
  2 MB note, growing linearly). Moving pictures to their own table/files is the largest remaining
  storage change and needs a data migration.
* The Data dialog is still modal and its background jobs are module-level (`_ACTIVE_JOBS`) so a closed dialog cannot be signalled by a late job.
* Snapshots are whole-database copies (now xz-compressed, which mostly shrinks text and repeated history; pictures already
  stored as PNG/JPEG compress little until they move to the asset store). Existing plain snapshots are not rewritten; they age out
  by the normal pruning. Pinned snapshots (e.g. `prepictures`) stay plain until released.
