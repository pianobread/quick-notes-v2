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

## Stage 3: picture migration engine and resolvers (done, committed on top of Stage 2; 938 passed on Linux)

**The engine exists and is tested, but is deliberately not switched on in the app** (see "Before enabling" below).

- `storage/picture_migration.py`: `PictureMigration(repository, store, validate, take_snapshot=, include_revisions=True, workers=0).run(should_stop=, progress=)`. Moves `<img src="data:...">` out of notes (Trash included) and revisions into the store, replacing only the `src` value with `asset://sha256/<hash>`.
  - Resumable and idempotent with no progress file: a migrated note has no `data:` picture left, so a rerun continues.
  - Each picture is decoded and validated (injected `validate`; the app passes `app/picture_validation.qt_can_decode`), stored, fsynced and re-read in full **before** the note is touched. Undecodable pictures stay inline and are listed in `left_inline`.
  - One short transaction per target with a compare-and-swap (`NotesRepository.migration_rewrite`): written only if the HTML is still exactly what was read, else it re-reads and retries (user edits win). `modified_at` unchanged, no history entry. Read-back check after each commit.
  - A snapshot is taken first by `snapshot_hook(database, backups_dir)` (label `prepictures`, **pinned**, reused on resume); if it fails nothing is changed (`MigrationAborted`).
  - `workers > 0` stages files on a thread pool (files only); all SQL stays on the calling thread.
- `storage/safety.py`: `pin_snapshot` / `unpin_snapshot` / `pinned_snapshots` (`pins.json` in the backups folder); `prune_snapshots` never removes a pinned snapshot. This is the "exempt from pruning" rule the plan asked for. **Nothing unpins automatically**: release it by hand once pictures are backed up (see below).
- `storage/asset_inline.py`: `inline_asset_uris(html, reader)` turns `asset://` back into `data:` URIs; unresolvable references are left as they are. Used by: PDF export (`asset_reader=` on `export_notes_to_pdf*`), the JSON export (stays self-contained until the bundle format), the history preview in the Data dialog, and copy from the editor to other programs (the app's own clipboard format keeps the references).
- `ui/inline_images.py` + `NoteEditor.set_asset_reader`: `asset://` pictures are drawn through the store's verified read; a missing or damaged file is a placeholder and is not cached, so it heals when the file returns. `QuickNotesApp.read_asset` is the reader.
- Tests: `tests/test_picture_migration.py` (15) and `tests/test_picture_assets_ui.py` (7). Mutation-checked: removing the compare-and-swap fails the race test; removing the pin fails the pinning test.

### Before enabling the migration in the app (important)

1. **Pictures would have a single copy.** After migration, database snapshots and off-site copies no longer contain pictures; the asset-list manifests and the off-site asset upload (plan 4.6) do not exist yet. Until they do, a lost or damaged `assets/` folder loses the pictures (the pinned `prepictures` snapshot holds only those from before the migration). Build the snapshot `.assets` lists and a local/off-site asset copy first, or accept that knowingly.
2. **New pictures still insert as `data:`** (`NoteEditor._insert_image` is unchanged). They are migrated on the next run. Switching insertion to the store belongs with step 1.
3. **No UI or startup trigger yet.** To run it: `PictureMigration(app.repository, app.asset_store, qt_can_decode, take_snapshot=snapshot_hook(app.database, app.store.backups_dir), workers=2).run()`; run it on the main thread in slices (`should_stop`) or from a worker that only stages (the `workers` option already keeps SQL on the caller).
4. Run on Windows: it adds file fsync and rename work.

## Stage 3b: asset backup (done, committed on top of Stage 3; 957 passed on Linux)

Makes a backup a **pair**: a verified database snapshot plus the asset files it needs (plan 4.6). This is the precondition that was blocking the picture migration.

- **Snapshot asset lists.** Every snapshot now also writes `notes-<label>-<stamp>.assets` (JSON, hash and size per asset), written durably before the manifest, and the manifest records its count and SHA-256 (`SnapshotInfo.assets_path / asset_count / assets_sha256`). The list is computed from the verified copy itself (`catalog.collect_asset_set`), not from `asset_refs`: `asset://` in every note (Trash included) and revision, the blobs of every manifest, every draft checkpoint. Works on old databases without the asset tables. Pruning removes the `.assets` with its snapshot; the sweep removes orphan or temp lists (orphans only after 10 minutes). Snapshots made before this change have no list and need no assets (they hold pictures inline); a list that is missing, tampered or malformed is an error, never "needs nothing".
- `storage/asset_backup.py`: `read_asset_list`, `snapshot_coverage(snapshot, store, deep=)` (missing / damaged / unreadable; fast = existence and size), `recover_assets(store, hashes, fetch)` (files only; downloads go through `put_file`, so a remote object whose content does not match its name can never enter the store; a damaged local object is quarantined first).
- **Off-site (`storage/offsite.py`).** `Provider` gets `supports_assets`, `has_asset`, `upload_asset`, `download_asset`, `download_asset_list`. `FolderProvider` implements them (`<folder>/assets/ab/<hash>`, copy then fsync then SHA-256 check then rename, copy-only) and also carries the `.assets` list beside the snapshot. `OffsiteManager(..., asset_store=)` uploads **and verifies the needed assets before the database snapshot**; a local file that is missing or does not rehash is never uploaded. If assets could not all be provided (or the destination cannot hold them) the snapshot is still uploaded, flagged `assets_missing` in its remote manifest, and a visible warning appears in the off-site status text: a database backup without its pictures is better than none but must never look complete. `fetch_into_backups` brings the asset list along; `recover_assets` fetches missing files.
- **Start-up / app.** After a restore in the same start every asset is fast-checked (`verify_all`). `RecoveryPrompt.snapshot_missing_assets` and the recovery dialog say how many picture files the offered backup lacks here. If start-up found assets missing or damaged and off-site is enabled, `QuickNotesApp._recover_missing_assets` fetches them on a worker thread (files only) and a timer then re-verifies on the main thread and refreshes the editor.
- Tests: `tests/test_asset_backup.py` (19). Mutation-checked: removing the asset-before-database step and removing the deep rehash before upload each fail tests.

### Limits (Stage 3b)

- **Google Drive cannot hold assets yet** (`supports_assets` is False): a Drive-only setup shows the "NOT backed up" warning. The plan's pack-file design is the way to add it.
- Off-site assets are copy-only: nothing is removed remotely until GC exists, and the remote "already there" check is name plus size (`FolderProvider.verify_remote_asset` rehashes, but nothing schedules it).
- No second local copy of the asset folder (optional in the plan; live plus off-site is two of the owner's three copies).
- Not run on Windows.

## Hardening pass: adversarial tests (committed on top of Stage 3b; 1003 passed on Linux)

`tests/test_storage_adversarial.py` (46 tests) deliberately breaks Stage 2, 3 and 3b and checks that the failure is contained. Faults injected: database failure on the Nth note, power cut at every file-write step, disk full (`ENOSPC`) on fsync / snapshot list / off-site copy, a real **`kill -9` of a migrating process** (run 15 times: always consistent, always resumes, every picture byte-identical), a user who types during every stage, a decoder that raises, a store that reports success with bad bytes, hostile markup (upper-case or duplicated `src`, bare text, unterminated quotes) and 40 random notes (migrate then re-inline must reproduce the original HTML exactly), garbage base64, hostile hashes (`../../x`), tampered or garbage manifest rows, 3 MB garbage HTML, an unusable asset folder at start-up, torn snapshot publication, every kind of damaged `.assets` list, a connection that drops mid-upload, a destination that is full, one that silently corrupts what it receives, remote bit rot, a dead network during recovery, and two migrations overlapping. Mutation-checked: 7 deliberate breaks of the guards are each caught (the first run missed three; tests were added for them).

Real weaknesses found and fixed:

1. **A broken reference index blocked saving a note.** Index maintenance ran inside the save's transaction, so a failure there lost the user's save. Now it runs under a SAVEPOINT (`NotesRepository._index`): the save succeeds, only the index work is undone (never left half-edited), `refs_dirty` is set, `on_index_error` tells the app once, and `Store` remembers `refs_dirty` in `state.json`. At the next start (or after any unclean exit) the index is rebuilt from the notes. The picture migration stays strict on purpose: an index failure there aborts that note's rewrite.
2. **A lost format-3 table did not come back.** `Database.connect` now re-creates any missing asset table (`IF NOT EXISTS`) for a database already at format 3, so a lost index table heals and the rebuild can run.
3. **A malformed manifest row could crash a read** (`{"blobs": 5}` raised `TypeError`). The envelope now rejects non-object `text` / `blobs` with `ManifestError`, so reading stored manifests never raises.

Known limitation shown by a test, not fixed: the remote "already there" check is name plus size, so remote bit rot that keeps the size is not noticed by sync (`FolderProvider.verify_remote_asset` finds it, and recovery never accepts such a copy). A scheduled remote deep-verify belongs with GC.

### Windows fix (found by the owner's first Windows run: 12 failures, one root cause plus one test issue)

- **Root cause:** `safety._write_text_durable` wrote in text mode, so on Windows every `\n` became `\r\n` and the asset list on disk no longer matched the SHA-256 computed over its text. Every snapshot's list looked tampered, so assets were never uploaded and recovery refused the list. Fixed by writing with `newline="\n"`. Snapshots already made by the first Windows build (CRLF lists) still verify: `asset_backup.list_checksum_ok` also accepts the CRLF form (entries and count are still checked; real tampering is still caught), used for local lists and for lists fetched from off-site.
- **Test issue:** the kill test used `signal.SIGKILL`, which does not exist on Windows; it now uses `proc.kill()` and checks that the process did not finish on its own.
- New tests emulate Windows text mode on Linux (`open(..., "w")` translating to CRLF), so this class of bug is caught without Windows. Lesson, same as the fsync one: **bytes you hash must be the bytes you write; open files that carry a checksum with an explicit `newline` or in binary mode.**

## Stage 4: `.qnotes` export/import bundle (done; 1042 passed on Linux)

- `storage/bundle.py` (no Qt). A bundle is a zip: `bundle.json` (notes with UUID, content_html, timestamps; manifests verbatim; asset list with size/kind/mime) plus `assets/<sha256>` entries. Note HTML keeps `asset://` and `component://`; old `data:` pictures stay inline. Shared pictures are stored once.
- **Export** (`plan_export` on the main thread, `write_bundle` files only): written to `<name>.part`, fsynced (writable handle), re-opened and every asset rehashed, then renamed. A bundle that does not verify is never published and an existing bundle is untouched on failure. Missing or damaged assets and manifests never stop the export: they are left out, listed in `ExportReport` and the app warns that the file is incomplete.
- **Import** (`import_bundle`, main thread): assets, then manifests, then notes (file first, database second). Only `bundle.json` and `assets/<64 hex>` entries are read, never extracted to a path from the zip; duplicate entry names are refused; `bundle.json` is size-bounded; each asset is copied to a temp file in the store and goes through `put_file`, so its bytes are hashed against its name (rule 12) and declared sizes must match; a manifest must hash to its key and is stored byte for byte (`catalog.put_manifest_verbatim`: requires every blob present, so unknown or newer manifest types survive). A bad asset or manifest is reported and skipped; the notes still import and show the placeholder. A crash half way leaves whole notes only; re-importing skips them by UUID.
- **UUID policy** (single device, nothing overwritten): same UUID + identical content in a live note is skipped; same UUID with different content, or a match in the Trash, imports as a new note with a fresh UUID (a copy). The same policy now applies to the old JSON import (`NoteManager.import_notes`), and the JSON export now writes `uuid`. Old JSON files without UUIDs import as before.
- **App:** export dialog offers `.qnotes` (default) or JSON with pictures inline; import sniffs the file (zip or JSON) and reports imported / already here / copies / unreadable / missing pictures.
- `NotesRepository` gained `get_uuids`, `find_by_uuid` and `import_note(note_uuid=)`.
- Tests: `tests/test_bundle.py` (36): round trip with picture, component and old inline picture, re-import no-op, copy rules, trash, missing/damaged assets and manifests at export, tampered / absent / wrong-size entries, unknown manifest type kept verbatim, manifest whose blob did not arrive is not stored, hostile names and values, oversized or duplicate entries, export failure and unverified export, crash mid import then re-run, store failure, stop request. Mutation-checked (removing the UUID skip, the copy rule, post-write verification, duplicate-name refusal, size check, `.part` cleanup, version check each fails tests). The hash check on staged assets and on manifests is double-guarded (a second guard catches it), so each was verified by removing both layers.

### Limits (Stage 4)

- The export and import run synchronously on the main thread behind a wait cursor, like PDF export. A bundle with very large pictures will freeze the window; `write_bundle` and `stage_asset` are files-only and can move to a worker.
- The UI wiring in `app/application.py` (dialogs, messages) has no automated test; the storage layer under it does.
- `component://` resolvers for PDF/clipboard are still not done (no component subsystem exists yet).
- Bundle format version 1; a newer bundle is refused with a message. Not run on Windows.

## Stage 5: asset garbage collection and Erase now (done; 1079 passed on Linux)

**The cleanup runs at start-up in report-only mode** (`ASSET_GC_LIVE = False` in `app/application.py`): it logs what it would hold and changes nothing. Flip the constant when you are ready.

- `storage/gc.py` (main thread, uses the catalog). **Kept (mark set):** every `asset://` / `component://` reference in live notes, Trash and every revision (scanned from the HTML, never from `asset_refs`); the blobs of referenced manifests; every draft checkpoint; every asset in every retained snapshot's `.assets` list. A snapshot list that should exist but is missing or damaged **refuses the whole run**.
- **Removed:** an unmarked object or catalog row older than the grace period (14 days; age is the newer of catalog time and file mtime) is **moved** to `hold/<yyyymmdd>/<hash>` and its catalog row dropped (file first, database second; a crash in between leaves a row with no file, dropped next run). Unreferenced manifests older than the grace period are removed, so their blobs become ordinary candidates. Holds older than 30 days are erased, after one more check that they are still unreferenced. A held object that is referenced again is **rescued** (full check, then moved back), which also covers the race where a worker re-stored an old object during a run.
- **Re-mark before acting:** the mark set is computed twice; a candidate that became referenced in between is dropped, and an expired hold that became referenced is not erased.
- **Grace is refreshed by re-storing:** `AssetStore.put_*` now touches the mtime of an object it finds already stored (best effort), so an old picture pasted again counts as new.
- **Circuit breakers (run refused, nothing touched):** caller says the integrity check failed or start-up verification is incomplete; unreadable snapshot list; no notes in the database but more than 10 objects in the store; more than 25% of the store (and more than 10 objects) would be held at once.
- **Dry run is the default** (`GcOptions.dry_run=True`) and reports exactly what a live run would do.
- **Erase now:** `references_in_html(catalog, html)` (call before deleting the note) then `erase_now(catalog, store, assets, manifests)`. It removes the files at once (objects, holds, quarantine copies), drops the rows, writes a tombstone to the new `erased_assets` table, and ignores snapshots and holds, but **never** removes anything a live note, Trash note, revision, referenced manifest or draft still uses. Storing the same bytes again clears the tombstone. Start-up recovery no longer fetches erased assets back from off-site. Note text in old snapshots is not scrubbed. `erased_assets` is added without a schema version bump (`CREATE IF NOT EXISTS`, also created for existing format-3 files).
- New catalog helpers: `live_references`, `list_manifest_rows`, `delete_manifests`, `drop_assets`, `count_notes`, `add_erased`, `erased_among`.
- Tests: `tests/test_gc.py` (37): each reference location, manifests, drafts, snapshots, damaged/missing lists, preconditions, breakers, rescue, hold expiry, rows without files, files without rows, a crash between move and row drop, a failed move, changes between scan and action, Erase now cases, the start-up hook. Mutation-checked: removing each of snapshot marking, draft marking, manifest-blob marking, grace, re-mark, both breakers, rescue, the hold re-check, the Erase-now in-use check, the tombstone, and the dry-run guard each fails a test.

### Limits and deviations (Stage 5)

- **No UI for Erase now yet** (API and tests only); the note-delete and Trash-purge paths do not call it. Superseded draft objects keep the ordinary 14-day grace, not the 1 day in the plan (drafts are not distinguishable from other blobs in the catalog).
- **Remote retention is not done:** off-site asset copies are still copy-only and never removed; the same union rule is to be applied to the remote store.
- Holds are on the same volume as the store (a rename). Not run on Windows (read-only attribute handling on delete is emulated by clearing the flag first).
- The picture migration is still not switched on; when it is, the first live GC run should come after at least one full backup cycle with asset lists.

## Stage 6: pictures into the store (built, switched off; 1092 passed on Linux)

One switch, **`PICTURES_IN_STORE = False`** in `app/application.py`. Off: the app behaves exactly as before. On:

- **New pictures** (insert, paste, drop) go to the asset store: `NoteEditor.set_picture_sink(sink)`; the app's sink (`_store_picture`, main thread) writes the file (fsynced), registers the catalog row and returns `asset://sha256/<hash>`. If the sink returns None or raises, the editor embeds the picture as before, so an insert never fails because of the store.
- **Existing pictures** are migrated 3 s after start-up by `begin_picture_migration`, in slices of about 150 ms on the main thread with 60 ms pauses (the window stays usable; user edits win through the compare-and-swap). The safety snapshot (`prepictures`, pinned) is taken first; if it fails nothing changes and the run stops with a log line. Targets left inline (undecodable) or that failed are skipped for the rest of the session, so they cannot stall the slices; the note open in the editor is skipped and picked up on the next run. It is resumable and idempotent. Quit stops it.
- `PictureMigration.run` gained `exclude(kind, id)`; `MigrationResult.failed` lists failed targets.
- Progress is logged only (start, per-problem lines, one summary at the end); there is no progress widget yet.
- Tests: `tests/test_picture_migration_app.py` (7: slices to completion, undecodable do not stall, open note skipped then picked up, second begin / stop safe, failed snapshot stops without changes, the sink, both switches default off), 3 editor sink tests, 2 `exclude`/`failed` tests. Mutation-checked (open-note skip, left-inline skip, editor fallback, continuing after a slice, `exclude`).

- **Pasted pictures (fix, found by the owner's first real test):** copying a picture inside a note hands other programs `data:` HTML, so pasting it back (or dropping or pasting HTML from a browser) embedded it again. `NoteEditor.insertFromMimeData` now moves `data:` pictures in pasted HTML into the store through the sink (decoded and validated first; the same picture is stored once; anything undecodable or unstorable stays embedded and the paste still works). The sink is now `sink(bytes, mime="image/png")`. Such pictures were never lost, only embedded; the migration moves them once the note is not open.

### Before turning the switch on

1. Run the full suite on Windows (file fsync and rename work in migration and the sink).
2. Off-site destination should be a folder (Drive cannot hold pictures yet and shows a "NOT backed up" warning).
3. Let one backup cycle with asset lists complete; consider a manual off-site sync check.
4. Keep `ASSET_GC_LIVE` off until the migration has finished and a full backup cycle has passed; the pinned `prepictures` snapshot stays pinned until you unpin it by hand.

## Stage 7a: Erase now in the Trash tab (done; 1101 passed on Linux)

- Data dialog, Trash tab: new **Erase now** button next to Delete now and Empty Trash. Delete now / Empty Trash keep the ordinary path (the note goes at once, its pictures are cleaned up later by GC); Erase now also removes the pictures and diagram files immediately.
- `storage.gc.erase_notes_now(repository, catalog, store, note_ids)`: for the selected Trash notes (live notes are never touched) it collects what the note **and its history** refer to (assets, manifests, their blobs), purges the notes, then runs `erase_now` on those files: each is removed only if nothing else still uses it, holds and quarantine copies go too, and a tombstone is written. The result is a one-line summary shown to the user. Old backups keep a copy until they expire; the confirmation says so.
- `QuickNotesApp.erase_trashed_now` wraps it (failures are logged and reported, never raised).
- Tests: 4 in `tests/test_gc.py` (notes + history + manifest blobs erased, shared files kept, live notes ignored, app wrapper) and `tests/test_data_dialog_erase.py` (the button asks first, erases, reports, and disables). Mutation-checked: removing the confirmation fails the UI test.

## Stage 7b: off-site asset cleanup (done, report-only; 1121 passed on Linux)

Off-site asset copies were copy-only. `storage/offsite_gc.py` (files only, no database, safe on a worker) now applies the same union rule to a **folder** destination:

- **Kept:** every asset in the `.assets` list of every backup still at the destination (each list checked against the checksum and count in that backup's manifest; a list that is missing, damaged or silently altered **refuses the whole run**), plus `keep_local`, the hashes live data and local backups need, computed on the main thread by the app (`mark_in_use`) and passed in. A backup made before lists existed needs nothing.
- **Removed:** remote assets not kept and older than 14 days (remote modified time) are **moved** to `<folder>/assets-hold/<yyyymmdd>/`, never deleted; a held copy that is needed again is put back; holds older than 30 days are erased if still unneeded.
- **Breakers (refused, nothing touched):** the destination cannot be listed; an unreadable or mismatching list; no backups but more than 10 asset files; more than 25% of the files (and more than 10) would be held at once. Dry run is the default.
- `Provider` gained `supports_asset_cleanup`, `list_remote_assets`, `hold_asset`, `list_held`, `restore_held`, `erase_held` (implemented by `FolderProvider`; Google Drive cannot hold assets, so it is skipped). `OffsiteManager.cleanup_remote_assets(keep_local, dry_run)` takes the manager lock (skips if a sync is running), records the summary in `offsite-state.json` and never raises. `asset_backup.parse_asset_list` was factored out of `read_asset_list` so remote lists get the same checks.
- **App:** at start-up the main thread computes `keep_local`, then a worker waits for the start-up sync and runs the sweep. **Report-only** (`OFFSITE_ASSET_GC_LIVE = False` in `app/application.py`): a log line says what it would hold.
- Tests: `tests/test_offsite_gc.py` (20). Mutation-checked: ignoring remote lists, ignoring local needs, no grace, no breaker, no empty-destination check, dry run acting, early hold erase, no rescue, and the checksum check on remote lists (a valid-but-shortened list) each fail a test.

### Limits (Stage 7b)

- Not for Google Drive. Remote hold is a rename at the destination; synced folders (Drive for desktop, OneDrive) will sync the moves like any other change.
- A remote asset whose size matches but whose bytes rotted is still not detected here (`verify_remote_asset` exists; nothing schedules it).
- Not run on Windows.

## Next

Erase now in the UI and Trash purge; remote retention for off-site assets; a progress indicator for the migration; optional `verify_note_references` on note open; Google Drive pack files. Open items 11 and 12 remain.
