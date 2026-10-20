# Google Drive backup: one-time setup

Quick Notes can copy its verified backups straight into your Google Drive.
Google requires every app to identify itself with an "OAuth client", and I
cannot ship one for you, so you create your own (free, about 5 minutes, once).

What the app can do with it: **only see and manage files it created itself**
(Google's `drive.file` scope). It cannot read the rest of your Drive. It never
sees your password; you sign in on Google's own page in your browser.

## Steps

1. Go to https://console.cloud.google.com and create a project (any name, for
   example "Quick Notes").
2. **APIs & Services > Library**: search for **Google Drive API** and click **Enable**.
3. **APIs & Services > OAuth consent screen** (may be called "Google Auth Platform"):
   - User type: **External**. App name: Quick Notes. Your email for support and contact.
   - Add the scope `.../auth/drive.file` if asked.
   - **Publishing status: set it to "In production".**
     Important: while an External app is left in "Testing", Google expires the
     sign-in after **7 days**, and backups would silently stop. `drive.file` is
     a non-sensitive scope, so publishing needs no verification review.
4. **APIs & Services > Credentials > Create credentials > OAuth client ID**:
   - Application type: **Desktop app**. Name: Quick Notes.
   - Click **Download JSON**.
5. Rename the downloaded file to **google_client.json** and put it in:
   `C:\Users\<you>\QuickNotes\`
6. In Quick Notes: tray icon > **Data, Trash & Backups... > Backups**, choose
   **Google Drive (direct)**, click **Connect Google Drive**, and sign in.
   Your browser shows "Quick Notes is connected"; go back to the app.

Backups go into a folder called **Quick Notes Backups** in your Drive.

## Good to know

- The sign-in token is stored encrypted for your Windows user
  (`...\QuickNotes\profiles\prod\config\google_token.json`). Copying it to
  another PC or user does not work; connect again there.
- If access is revoked or expires, the Backups tab says so and asks you to
  connect again. Notes are never affected.
- The newest 30 backups are kept (plus the one holding the most notes);
  older ones are moved to your Drive trash, not erased.
- Backups are the raw notes database. They are not encrypted by Quick Notes;
  they are protected by your Google account.
- To restore on a new PC: install Quick Notes, put `google_client.json` in
  place, connect, then **Restore from off-site...**.

## Easier alternative (no setup)

If you have **Google Drive for desktop** installed, choose **A folder** in the
Backups tab and pick a folder inside your Google Drive. Google's own app syncs
it. This needs no client file at all.
