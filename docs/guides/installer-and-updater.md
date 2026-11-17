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
| `<pack>-<N>.zip` | one per pack: `app` (exe + Python code, a few MB), `stamp` (build number), `runtime`, `qt`, `typst`, `equations`, `host`, `host-runtime`, `web`, `ml`, `model`, `updater`. Packs a build did not change are the same files as in the earlier release |
| `manifest.json` (+ `.sig`) | sizes, SHA-256, install folders, requirements; per-pack `inputsHash` so the updater skips unchanged packs (library packs: hash of their content), and a `units` map the CI plan uses to skip rebuilding |
| `QuickNotesSetup.exe`, `installer.config.json` | the installer |
| `release-notes.md` body | first line is a machine marker (`<!-- quicknotes-release: {...} -->`); only releases with it are managed |

Default-branch builds are normal "latest" releases; other branches are pre-releases. The newest 5 builds per
branch are kept, builds of deleted branches are removed. `dev_tools/fetch_prebuilt.py` reads these same releases.
A pre-split `prebuilt-<branch>` release, if one exists, is no longer used and is never pruned.

Install layout: `<install>\app\` (app, runtime, qt, typst; the stamp goes in `app\_internal\`), `resources\native\` (+ `webhost\`), `resources\web\`, `updater\`, `install-state.json`.

## What changed in the app and the build

* `utils/resources.py`: finds `resources/` (env `QUICKNOTES_RESOURCES_DIR`, then `<install>\resources`, ...).
* `utils/build_info.py`: build number comes from CI (`build_info.json`), not a hand-edited constant.
* `utils/activation.py` + `main.py`: a `quit` command so the updater can close the app without killing it.
* `utils/diagnose.py`: `QuickNotes.exe --diagnose out.json`, used by CI to smoke-test the frozen exe.
* `packaging/QuickNotes.spec`: portable one-folder PyInstaller build (no `resources/native` or `resources/web`).
* `dev_tools/make_release.py`: turns CI artifacts into the release (`stamp`, `assemble`, `prune`, `slug`).
* `.github/workflows/build.yml`: plans which units changed, builds only those, and publishes only when the branch changed.

## Status of the design in `docs/plans/build-packs-and-updates.md`

Question 1 (how the app is distributed) is answered: an installer plus per-build releases. Phase 3 (a build
that ships only the app and the base packs) and the helper-swap option B of phase 4 (section 8.6) are implemented
here, with a C# updater. Phases 0-2 (in-app pack manager and catalog) are not, but the install layout is the
plan's baseline `resources\` layout so they compose.

## Pack groups and migration

The `ml` pack and the `model` pack together are the group `training` ("Highlight training", off by default), and are how
the highlight model is set up: tick it in the installer or the updater and both arrive, nothing else to run.
`ml` (installs to `resources\ml\`) holds numpy, onnxruntime and tokenizers; the app adds that folder to `sys.path`
(`utils/optional_python.py`) and works without it. `model` (installs to `resources\models\note-classifier\`, replaced as a
whole on every update) is the starting model: a small encoder and a word head trained on the labelled blocks in the
repository (`dev_tools/classifier/build_model_pack.py`, built in CI). The app uses it as the *bundled* model; a model
the user trains and installs from Settings > Editor > Train highlights lives in the profile (`<profile>\classifier\`),
wins over the bundled one, and is never touched by an update. Without the group the highlights use the rules and the
training screen says to tick Highlight training in the updater. People who already have `ml` get `model` on their next
update, because a group is installed and updated together. Packs with the same `group` (`editors`: `host`, `host-runtime`, `web`) are installed and updated together: if the user has
one, a newly added member of the group comes along. An install made with the old single `core` pack migrates on its next
update: the new packs re-supply most of `core`'s files, so only the files nothing else owns are removed (undone with the
rest if the swap fails). Adding optional fields (like `units`) to the manifest is safe for installed updaters; renaming
or restructuring existing ones needs a new `format`.
