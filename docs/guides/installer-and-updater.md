# Installer and updater

`QuickNotesSetup.exe` installs Quick Notes and downloads everything it needs from this repository's GitHub
releases. `QuickNotesUpdater.exe` (installed beside the app) updates it, lets you pick any branch and any
published build of it, and uninstalls. Source: `setup/` (see `setup/README.md` for building, config and signing).

## What a user sees

**Install.** Run `QuickNotesSetup.exe` (stable link:
`https://github.com/<owner>/<repo>/releases/latest/download/QuickNotesSetup.exe`, which only works for a
public repo). It selects the default branch and its newest build; *Advanced* lets you pick another branch or
an older build. The next page chooses the folder (default `%LOCALAPPDATA%\Programs\QuickNotes`), optional
features (the editors) and shortcuts, and shows the download and disk size. It then downloads, verifies,
installs, and offers to start the app. No administrator rights are needed (Visual C++ runtime and WebView2 are
installed through their own installers if missing, and those may ask).

**Update.** Start menu > *Quick Notes Updater*. The branch defaults to the installed one (or the configured
default if that has no builds); the newest build is preselected. The plan lists exactly which packs will be
downloaded. Quick Notes is closed politely (never killed) only after everything is downloaded and checked,
so it is closed for seconds. Switching branch or going back to an older build is the same action.

**Uninstall.** Apps & features runs `QuickNotesUpdater.exe --uninstall`. Notes in `%USERPROFILE%\QuickNotes`
are kept unless you tick the box.

## Release structure

Every push that changes what is built (see `docs/guides/build-and-ci.md`) publishes an immutable release `build-<branch-slug>-<N>` (N = workflow
run number):

| Asset | |
|---|---|
| `<pack>-<N>.zip` | one per pack we build: `app` (our Python source and the small `QuickNotes.exe` launcher, a few MB), `stamp` (build number), `equations`, `host`, `host-runtime`, `web`, `updater`. Packs a build did not change are the same files as in the earlier release. **`python`, `pyside6`, `shiboken6` and `typst` are not files of the release**: see *Upstream packs* below |
| `manifest.json` (+ `.sig`) | sizes, SHA-256, install folders, requirements; per-pack `inputsHash` so the updater skips unchanged packs (library packs: hash of their content), and a `units` map the CI plan uses to skip rebuilding |
| `QuickNotesSetup.exe`, `installer.config.json` | the installer |
| `release-notes.md` body | first line is a machine marker (`<!-- quicknotes-release: {...} -->`); only releases with it are managed |

Default-branch builds are normal "latest" releases; other branches are pre-releases. The newest 5 builds per
branch are kept, builds of deleted branches are removed. `dev_tools/fetch_prebuilt.py` reads these same releases.
A pre-split `prebuilt-<branch>` release, if one exists, is no longer used and is never pruned.

Install layout: `<install>\app\` (`QuickNotes.exe`, the Python runtime, `site-packages\` with Qt and typst, `src\` with our code and the stamp `src\build_info.json`), `resources\native\` (+ `webhost\`), `resources\web\`, `updater\`, `install-state.json`.

### Upstream packs (third-party code is not re-hosted)

A release does not contain Python, Qt or typst. For those packs the manifest has `url` (a python.org or PyPI address on the host
allow-list in `Manifest.UpstreamHosts`), `size` and `sha256` of that download, and `keep`: the files of the download to install
(the wheel of Qt is 73 MB but the app uses a fraction of it). The updater downloads the file itself (the GitHub token is never
sent to another host), checks size and SHA-256 against the signed manifest, and unpacks only the `keep` list; a `keep` entry
missing from the download is an error. `inputsHash` is a hash of address, digest and file list, so an update downloads such a pack
only when one of them changed.

`dev_tools/deps_lock.py` produces these entries in CI: PyInstaller freezes the app once and only serves as a detector (which
Qt and typst files does the program really use?); the script maps those files onto the pinned wheels (`packaging/constraints.txt`,
`packaging/upstream.json`) and writes `deps.lock.json`. `dev_tools/build_layout.py` then assembles the installed folder from the lock
and the sources and CI starts it (`QuickNotes.exe --diagnose`), so a file missing from a `keep` list fails the build, not a user.
To bump Qt or typst: change the pin in `constraints.txt`; the lock follows. The Python embeddable zip comes from python.org, which
publishes no digest through an API: its hash is recorded in the signed manifest when the lock is made.

## What changed in the app and the build

* `utils/resources.py`: finds `resources/` (env `QUICKNOTES_RESOURCES_DIR`, then `<install>\resources`, ...).
* `utils/build_info.py`: build number comes from CI (`build_info.json`), not a hand-edited constant.
* `utils/activation.py` + `main.py`: a `quit` command so the updater can close the app without killing it.
* `utils/diagnose.py`: `QuickNotes.exe --diagnose out.json`, used by CI to smoke-test the frozen exe.
* `packaging/QuickNotes.spec`: portable one-folder PyInstaller build (no `resources/native` or `resources/web`). Used by CI only to detect which dependency files are needed; the build itself is not shipped.
* `packaging/launcher/launcher.c`: the `QuickNotes.exe` launcher (loads the Python beside it and runs `src\main.py`).
* `dev_tools/make_release.py`: turns CI artifacts into the release (`stamp`, `assemble`, `prune`, `slug`).
* `.github/workflows/build.yml`: plans which units changed, builds only those, and publishes only when the branch changed.

## Status of the design in `docs/plans/build-packs-and-updates.md`

Question 1 (how the app is distributed) is answered: an installer plus per-build releases. Phase 3 (a build
that ships only the app and the base packs) and the helper-swap option B of phase 4 (section 8.6) are implemented
here, with a C# updater. Phases 0-2 (in-app pack manager and catalog) are not, but the install layout is the
plan's baseline `resources\` layout so they compose.

## Pack groups and migration

Packs with the same `group` (`editors`: `host`, `host-runtime`, `web`) are installed and updated together: if the user has
one, a newly added member of the group comes along. An install made with the old single `core` pack migrates on its next
update: the new packs re-supply most of `core`'s files, so only the files nothing else owns are removed (undone with the
rest if the swap fails). Adding optional fields (like `units`) to the manifest is safe for installed updaters; renaming
or restructuring existing ones needs a new `format`.
