# Storage: brief

Full version: `../detailed/storage.md`. Code: `storage/`, `models/`, `app/startup.py`, `app/note_manager.py`.

* **SQLite, one file per profile** under `%USERPROFILE%\QuickNotes\profiles\<profile>\`. Durable settings: `DELETE` journal, `synchronous=FULL`, exclusive lock. Only `storage/database.py` holds a connection.
* **A note** has `content_html` and `plain_text`. The note list uses summaries and never loads HTML.
* **Delete = Trash** for 30 days. **History** keeps earlier versions (at most one per 5 minutes, pruned by age, 200 per note).
* **Snapshots** (`startup`, `shutdown`, `auto` every 15 min if changed, `manual`) use SQLite's backup API, are integrity-checked, **xz-compressed** (`.db.xz`, decoded again and compared before they count) and have a manifest with a SHA-256. Old plain `.db` snapshots still work; if compression ever fails a plain copy is kept instead.
* **Start-up never silently starts empty.** Damaged, missing-with-history or shrunk stores are quarantined (copy only) and the user chooses: restore, start empty, or quit.
* **Asset cleanup:** local GC is **live** at start-up (`ASSET_GC_LIVE = True`: unused files older than 14 days are moved to `hold/`, erased after 30 more). Off-site GC is still report-only (`OFFSITE_ASSET_GC_LIVE = False`). `PICTURES_IN_STORE = True`: new pictures go to the asset store and existing ones are migrated after start-up (pinned `prepictures` snapshot first); Drive cannot hold pictures yet (shown as NOT backed up), use a folder destination.
* **Off-site:** copy verified snapshots (the compressed file) to a folder or Google Drive (`drive.file` scope, PKCE sign-in, DPAPI-stored token). Failures are recorded and retried, never raised.
* **Legacy import** from the old AppData locations is copy-only and happens once per unchanged source.
* **Dev tip:** set `QUICKNOTES_PROFILE=dev` to run the source tree beside the installed app.
* **Watch out:** pictures sit inside note HTML (every autosave rewrites them); the DB file only shrinks when you press Data > Backups > Compact database (`VACUUM` on a worker, backup first; never automatic); DPAPI and real Google sign-in were never run here.
