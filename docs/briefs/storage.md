# Storage: brief

Full version: `../detailed/storage.md`. Code: `storage/`, `models/`, `app/startup.py`, `app/note_manager.py`.

* **SQLite, one file per profile** under `%USERPROFILE%\QuickNotes\profiles\<profile>\`. Durable settings: `DELETE` journal, `synchronous=FULL`, exclusive lock. Only `storage/database.py` holds a connection.
* **A note** has `content_html` and `plain_text`. The note list uses summaries and never loads HTML.
* **Delete = Trash** for 30 days. **History** keeps earlier versions (at most one per 5 minutes, pruned by age, 200 per note).
* **Snapshots** (`startup`, `shutdown`, `auto` every 15 min if changed, `manual`) use SQLite's backup API, are integrity-checked, and have a manifest with a SHA-256.
* **Start-up never silently starts empty.** Damaged, missing-with-history or shrunk stores are quarantined (copy only) and the user chooses: restore, start empty, or quit.
* **Off-site:** copy verified snapshots to a folder or Google Drive (`drive.file` scope, PKCE sign-in, DPAPI-stored token). Failures are recorded and retried, never raised.
* **Legacy import** from the old AppData locations is copy-only and happens once per unchanged source.
* **Dev tip:** set `QUICKNOTES_PROFILE=dev` to run the source tree beside the installed app.
* **Watch out:** pictures sit inside note HTML (every autosave rewrites them); DPAPI and real Google sign-in were never run here.
