# packaging/

`QuickNotes.spec` freezes Quick Notes into a PyInstaller one-folder build:

    pip install -r requirements.txt pyinstaller
    pyinstaller packaging/QuickNotes.spec --noconfirm

The result is `dist/QuickNotes/QuickNotes.exe` plus `_internal/`. CI (`.github/workflows/release.yml`) does
exactly this, after writing `build_info.json` (see `dev_tools/make_release.py stamp`), and ships the folder as the
`app` component.

Intentionally **not** in the freeze, because the installer downloads them as separate components into
`<install>/resources/` (a sibling of the `app` folder, found by `utils/resources.py`):

* `resources/native/quick_notes_ratex_bridge.dll` (component `equations`)
* `resources/native/QuickNotes.WebHost.exe` (component `host`)
* `resources/web/` (component `web`)

Check a freeze without starting the app: `QuickNotes.exe --diagnose out.json` writes what the build is and which of
those files it can see.

`QuickNotes-Test.spec` at the repo root is the owner's own test build and is unrelated.
