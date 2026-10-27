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

### Code-review fixes (Codex review of Stage 1, all six accepted)

1. **Same name + same size is not proof of content** (High). Dedupe previously compared size only, so a same-length corrupt object was accepted and left in place. Now an existing object is trusted only if it rehashes to its name; otherwise it is moved to quarantine (kept as evidence) and replaced by the verified bytes. Cost: re-putting an existing asset rehashes it.
2. **Publish had the same hole** (High): `_same_size_present` removed. A winner in the race is accepted only if it verifies; a same-size corrupt winner is quarantined and replaced.
3. **Directory durability** (Medium): every directory the store creates (root, `objects/`, shard, `tmp/`, ...) gets its parent fsynced.
4. **I/O errors** (Medium): only `FileNotFoundError` means "not stored/missing". Any other `OSError` raises `AssetError` (also from `verify`), so an unreadable object is never overwritten on a guess.
5. **`sweep_tmp`** (Low) removes only regular `*.part` files.
6. **Quarantine race** (Low): `quarantine()` renames the file away first (atomic), then verifies the moved copy. A valid one is put back with `os.link` (which refuses to overwrite) and the redundant copy dropped; `force=True` skips the check. A reader can see the object as missing for that brief window.

Nine tests added; eight fail against the previous code (the ninth, "valid winner is kept", is a regression guard).

### Notes and limits

- `asset_refs.owner_id` is TEXT (note id, revision id, or manifest hash); the plan did not fix a type.
- Not in this stage: catalog writes (plan step 5, main thread, done with the first real use), `erased_assets` tombstones (belongs with GC), cache and hold management, startup wiring (tmp sweep, fast verify).
- A rename-race shortcut (identical object already present: accept, discard tmp) exists for the narrow Windows case where a competing writer re-locks the file between our chmod and rename. The test covers the general race, not that exact window.
- Still unverified: NTFS rename durability, antivirus locking, fsync cost. Please run the suite on Windows.

## Stage 2: first real use (done, committed on a local branch; 916 passed on Linux)

New modules, all under `storage/`:

| Module | Role |
|---|---|
| `refs.py` | Finds `asset://sha256/<hash>` and `component://v<n>/<hash>` in HTML. Deliberately over-inclusive (scans the whole text, any hex case, any version number): a miss would be the dangerous direction for a later GC. |
| `manifest.py` | Envelope only: `type`, `schema_version`, `text`, `blobs`. Canonical JSON, identified by its own SHA-256. Limits (creation only): 64 KiB per text field, 256 KiB per manifest, 32 text fields, 16 blobs. Reading a stored manifest never rejects or rewrites it; unknown type, newer version or extra envelope keys stay byte-for-byte (`usable` is False). |
| `catalog.py` | All SQL for assets, `asset_refs`, manifests, drafts. `register_asset` (INSERT OR IGNORE, after the file is durable), `put_manifest` (refuses unless every blob is registered `present`, one transaction), `sync_refs` diff, `rebuild_refs`, `owners_of` (follows one manifest step), drafts (`put_draft` replaces the slot and returns the superseded hash). Cursor-level helpers run inside the caller's transaction. |
| `components.py` | `ComponentService`, the file-first operations: `store_blob`, `store_blob_file`, `adopt` (register a file a worker stored, after a full rehash), `create_manifest`, `save_draft`, `read_draft`, `finish_draft`. |
| `asset_health.py` | Fast verify (existence and size). Missing marks `state='missing'`, damaged goes to quarantine and is marked, a returning file heals to `present`. Never deletes, never edits a note. `verify_note_references`, `check_drafts`. |

Wiring:

- `NotesRepository` `create`, `import_note`, `update`, `restore_revision` and revision inserts derive `asset_refs` inside the save transaction; revision pruning, `purge`, blank-note erase and `delete_empty_notes` remove the index rows and drafts of erased notes. A note that references an unknown manifest is saved as is (warning logged, never rewritten).
- `open_store` creates the `AssetStore` and `AssetCatalog` (returned on `StartupResult`, exposed as `app.asset_store` / `app.asset_catalog`), runs `ensure_layout` and `sweep_tmp`, and after an unclean or unknown previous exit fast-verifies assets created since `last_clean_shutdown_utc` (new key in `state.json`, written by `mark_clean_shutdown`; everything if absent). After a clean exit the scan is skipped. Pending drafts are reported in `StartupResult.pending_drafts` (with `available`). Any failure here is logged and never stops the app.

Tests (`tests/test_stage2_assets.py`, 38): extraction forms, blank rule for the new URIs, canonical hash, envelope rejections, unknown manifest kept, crash at each file step never leaves a committed reference, orphan file adopted, corrupt file refused, rollback leaves no manifest, refs follow create/update/revision/restore/purge, failed save keeps old refs, `rebuild_refs` reproduces the index, drafts, verify/quarantine/heal, start-up sweep, drafts and asset check. One mutation check done (removing the sync in `update` fails a test).

### Notes and limits (Stage 2)

- `asset_refs` holds manifest hashes for notes and revisions, and blob hashes for manifests (the table has no foreign keys).
- **Not wired:** the app UI does not create components yet (no component subsystem exists); the open-note verify (`verify_note_references`) exists but nothing calls it on note open yet. Draft blobs are **not** in `asset_refs`: **GC must add `component_drafts.native_hash` to its mark set.**
- Superseded draft objects are only reported by `put_draft` (returned hash); sweeping them after the 1-day grace belongs to GC.
- Still unverified on Windows: everything in Stage 0 to 2 that touches files. Run the full suite there first.

## Next

Picture migration (plan 4.8 step 3), then export/import bundle and PDF/clipboard resolvers, then GC and off-site asset copy. Before that, decide whether to call `verify_note_references` on note open. Open items 11 (encryption at rest) and 12 (Windows checks) remain open; 12 matters more now.
