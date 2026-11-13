# packaging/

`QuickNotes.spec` freezes Quick Notes into a PyInstaller one-folder build:

    pip install -r requirements.txt pyinstaller
    pyinstaller packaging/QuickNotes.spec --noconfirm

The result is `dist/QuickNotes/QuickNotes.exe` plus `_internal/`. CI (`.github/workflows/build.yml`) does
exactly this, and ships the folder split into the `app`, `runtime`, `qt` and `typst` components; the build number is not baked
in but added as the tiny `stamp` component (`build_info.json`). Python and package versions are pinned in
`packaging/constraints.txt` so unchanged libraries are byte-identical between builds; raise a pin deliberately.

Intentionally **not** in the freeze, because the installer downloads them as separate components into
`<install>/resources/` (a sibling of the `app` folder, found by `utils/resources.py`):

* `resources/native/quick_notes_ratex_bridge.dll` (component `equations`)
* `resources/native/webhost/` (components `host` and `host-runtime`)
* `resources/web/` (component `web`)

Check a freeze without starting the app: `QuickNotes.exe --diagnose out.json` writes what the build is and which of
those files it can see.

`QuickNotes-Test.spec` at the repo root is the owner's own test build and is unrelated.
