# Storage and asset redesign: progress log

Companion to `storage-asset-redesign.md` (the plan). Updated 27 Oct 2026.

Branches (local, not yet pushed; the session has no GitHub access to the repo): `storage-stage0-hardening`, then `storage-stage1-assetstore` on top of it. Full suite on Linux with PySide6 6.11.2 offscreen: 869 passed, 102 skipped (Windows/native-only).

## Stage 0: hazard fixes (done, committed locally)

| Plan item | What changed |
|---|---|
| 3.1 Blank-note rule | New `storage/content_rules.py` holds the only definition (`is_blank`, `has_embedded_object`, `sql_has_embedded_object`, marker list `<img`, `<object`, `<embed`, `<svg`, case-insensitive). Used by `NotesRepository._is_blank`, `delete_empty_notes` SQL, `NoteManager.is_current_note_empty`, and `legacy_import`. `application.py` only calls the manager, so it inherits the rule. A test proves the SQL and Python forms agree. |
| 3.4 Snapshot publication | Order is now: backup to temp, verify, fsync, manifest (temp, fsync, rename), then rename the `.db` into place. Listing needs both files, so a snapshot appears only at the last step. Directory fsync is best effort (skipped on Windows). `SnapshotInfo.created_utc` now equals the manifest value. |
| 3.4 Crash debris | `sweep_stale_snapshot_files` runs before each snapshot: removes `.notes-*.tmp`, journals, `*.json.tmp`, and manifests with no `.db` older than 10 minutes. A `.db` with no manifest is never deleted. Crash tested by failing the final rename. |
| 3.4 Restore | `restore_snapshot` fsyncs the copied file before the rename and clears a stale `.restore.tmp`. |
| 3.4 Docstring | `Database` no longer claims WAL. |
| 3.4 / 4.8 step 0 Pre-migration backup | `Database.needs_migration(path)` plus `create_snapshot_of_file`; `open_store` takes a `premigrate` snapshot before `connect()` when the file is older than `SCHEMA_VERSION`. Integrity failure routes to the normal damaged-store prompt (no upgrade runs). If the backup cannot be written, startup stops with a clear error and the file is untouched. |

### Bug found on Windows and fixed

The first Stage 0 version made every snapshot fail on Windows (22 test failures): `_fsync_file` opened the file read-only and Windows `os.fsync` needs a writable handle (EBADF). This was introduced by Stage 0, not by the earlier redesign. Fixed by opening `r+b`. Tests emulate the Windows rule on POSIX (`test_fsync_file_uses_a_writable_handle`, and the same check for asset writes). **Lesson for later stages: any new file-sync code must be re-run on Windows; Linux accepts things Windows rejects.**

## Stage 1: AssetStore and schema format 3 (done, committed locally)

- `storage/asset_store.py`: files only (a test asserts it never imports sqlite or `storage.database`, so it is safe from worker threads). Layout `objects/ab/<sha256>`, `tmp/`, `cache/`, `hold/`, `quarantine/`. `put_bytes` / `put_file` (streams, hashes while copying) follow protocol 4.4: hash, exists-check (dedupe, no rewrite), write tmp + flush + fsync, `os.replace` with back-off retry on `PermissionError`, fsync directory (best effort), set read-only. `read` verifies against the name; `verify` has fast (existence/size) and deep (rehash) modes; `quarantine` moves a bad file aside and never deletes; `sweep_tmp`; `iter_hashes`. Hashes are validated as 64 lower-case hex before becoming file names.
- Fault injection: an `on_step` hook fires at `hashed`, `exists_check`, `tmp_written`, `renamed`. Tests crash at each step (for `put_bytes` and `put_file`) and check the object is absent or complete and valid, never torn, and that a restart sweeps debris and can store the same bytes again.
- Schema 3, one additive transaction that rolls back wholly on failure (tested): tables `assets`, `asset_refs`, `component_manifests`, `component_drafts` as in plan 4.3 (CHECK constraints on `state` and `owner_type`); `notes.uuid` added, backfilled for every row including Trash, with a unique index (SQLite cannot add a UNIQUE column directly). New and imported notes get a UUID. An old build refuses the file as before. The Stage 0 `premigrate` snapshot covers the upgrade (tested: the snapshot is in the old format).
- `Store.assets_dir` and `utils.paths.get_assets_dir()` added. **Nothing uses the store yet**, as the plan intends ("empty and unused").

### Notes and limits

- `asset_refs.owner_id` is TEXT (note id, revision id, or manifest hash); the plan did not fix a type.
- Not in this stage: catalog writes (plan step 5, main thread, done with the first real use), `erased_assets` tombstones (belongs with GC), cache and hold management, startup wiring (tmp sweep, fast verify).
- A rename-race shortcut (identical object already present: accept, discard tmp) exists for the narrow Windows case where a competing writer re-locks the file between our chmod and rename. The test covers the general race, not that exact window.
- Still unverified: NTFS rename durability, antivirus locking, fsync cost. Please run the suite on Windows.

## Next

Stage 2: new component assets go through the store (catalog insert after the file is durable, manifest creation and hashing, `asset_refs` diff on save, startup tmp sweep and fast verify). This is the first use of the store from the app, so it is where the file-first/database-second ordering meets real saves. Open items 11 (encryption at rest) and 12 (Windows checks) can still wait, but 12 gets more important now.
