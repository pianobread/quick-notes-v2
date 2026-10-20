> **Archived note, not maintained:** Phase 2 and off-site backup (17 Oct); current behaviour is in detailed/storage.md.

# Phase 2 + off-site backup: what changed

**Trash.** Deleting a note moves it to the Trash for 30 days (blank notes are
simply erased). Tray icon > Data, Trash & Backups > Trash: Restore, Delete now,
Empty Trash. Expired entries are erased automatically.

**History.** While you edit, an earlier version is kept at most every 5
minutes (everything for 24 h, one per day for 30 days, one per month for a
year, never more than 200 per note). A deletion and a restore also keep the
previous text. Restoring a version is itself undoable.

**Database format 2.** Adds `notes.deleted_at` and the `note_revisions` table.
The upgrade is additive and transactional. A build that only knows format 1
refuses to open a format 2 file (by design); use backups from before the
upgrade if you ever need to go back.

**Restore.** Backups tab > Restore selected backup. It is applied on the next
start: your current files are copied to the quarantine folder first and the
backup is checksum-verified before it replaces anything.

**Off-site copy.** Backups tab. Either a folder (works with Google Drive for
desktop, OneDrive, a USB drive) or Google Drive directly (needs the one-time
setup in GOOGLE_DRIVE_SETUP.md). Only verified snapshots with notes are
uploaded, each upload is checksum-verified, failures are shown but never
affect notes, and the shutdown sync waits at most 20 seconds.

Not covered by tests on Linux: the Windows DPAPI token encryption, and a real
Google account sign-in. The OAuth and Drive client were exercised against an
in-process imitation of Google's endpoints (tests/fake_google.py).
