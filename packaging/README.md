# packaging/

`QuickNotes.spec` freezes Quick Notes into a PyInstaller one-folder build:

    pip install -r requirements.txt pyinstaller
    pyinstaller packaging/QuickNotes.spec --noconfirm

The freeze is **not shipped**. CI runs it only to see which files of Qt (PySide6) and typst the program really uses;
`dev_tools/deps_lock.py` maps them onto the pinned PyPI wheels and writes `deps.lock.json` (address, SHA-256, size and file list per
download). A release holds our own source (`app` pack) and a small launcher (`launcher/launcher.c`, built with gcc in CI);
the installer downloads Python (the embeddable zip, `upstream.json`), Qt and typst itself and unpacks only the listed files.
See `docs/guides/installer-and-updater.md`, "Upstream packs".

* `constraints.txt`: exact versions of every package (and of Python in CI). Raising a pin changes what the lock downloads.
* `upstream.json`: the Python embeddable zip address and which PyPI projects become packs.
* `launcher/launcher.c`: `QuickNotes.exe`, which loads the Python beside it and runs `src\main.py`.

Try the installed layout locally (after the freeze and `deps_lock.py`): `python dev_tools/build_layout.py --lock deps.lock.json
--launcher <QuickNotes.exe> --out layout`, then `layout\app\QuickNotes.exe --diagnose out.json`.

Intentionally **not** in the freeze, because the installer downloads them as separate components into
`<install>/resources/` (a sibling of the `app` folder, found by `utils/resources.py`):

* `resources/native/quick_notes_ratex_bridge.dll` (component `equations`)
* `resources/native/webhost/` (components `host` and `host-runtime`)
* `resources/web/` (component `web`)

Check a freeze without starting the app: `QuickNotes.exe --diagnose out.json` writes what the build is and which of
those files it can see.

`QuickNotes-Test.spec` at the repo root is the owner's own test build and is unrelated.
