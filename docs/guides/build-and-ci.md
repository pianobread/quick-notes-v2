# Build and CI: the files a fresh clone needs

Three things are built from source and are not in the repo:

| File | Source | Built by | In git? |
|---|---|---|---|
| `resources/native/quick_notes_ratex_bridge.dll` | `native/ratex_bridge/` (Rust) | `build_windows.ps1` | no (ignored) |
| `resources/native/QuickNotes.WebHost.exe` | `native/webhost/` (C#, .NET 8) | `dotnet publish` | no (ignored) |
| `resources/web/` (Ketcher page) | `webui/` (Vite) | `npm run build` | no (ignored) |

Without the last two the chemistry editor cannot open (`HostError("host_missing")`, or an empty window).

## Fresh clone

    python dev_tools/fetch_prebuilt.py

downloads what CI built (see below) into `resources/`. Use `--force` to replace files already there,
`--branch NAME` to take another branch's build. A private repo needs the `gh` CLI signed in. Or build
locally: `native\ratex_bridge\build_windows.ps1` and `build_webhost.ps1`.

## The workflow (`.github/workflows/build.yml`)

Runs on every push to any branch and on pull requests, and by hand from the Actions tab. (There is no path
filter: a Python-only change must still produce a release.)

* **RaTeX bridge DLL** (Windows): pinned rustc 1.97.0, runs `build_windows.ps1` (vendors and patches the
  crates, `cargo test`, build, layout JSON check), then `dev_tools/check_dll_exports.py` refuses a DLL
  without the five exports.
* **Web editor bundle** (Linux): `npm ci`, `npm run build`, then the Playwright browser test.
* **Web host exe** (Windows): `dotnet publish`, self-contained single file.
* **Python tests** (Linux): the tests for the resource resolver, build info, activation, diagnose and
  release tooling.
* **Quick Notes app** (Windows): stamps `build_info.json` with the run number, freezes the app with
  PyInstaller (`packaging/QuickNotes.spec`) and smoke-tests it with `--diagnose`.
* **Installer and updater** (Windows): runs the `setup/` tests, publishes both programs as self-contained
  single files.
* **Publish build release** (pushes only): `dev_tools/make_release.py assemble` builds the per-pack zips and
  `manifest.json`, signs it if `RELEASE_SIGNING_KEY` is set, creates the release `build-<branch>-<N>` and prunes
  old ones. See `docs/guides/installer-and-updater.md`.
* **Publish prebuilt files** (pushes only): zips the three native/web files into `quicknotes-prebuilt.zip` on
  the rolling pre-release `prebuilt-<branch>` (deleted and recreated each time) for `fetch_prebuilt.py`.
  Nothing is committed back to the branch.

Pull requests build and test but publish nothing; the files are kept for a few days as run artifacts.

## Needs and limits

* Repository setting: the release jobs ask for `contents: write` themselves; if the organisation restricts
  the default token, set *Workflow permissions: Read and write*.
* Before the first release, create the signing key (`setup/README.md`, "Signing").
* The workflow was written without being run on GitHub; the first run may need small fixes (a toolchain
  version that rustup cannot find, the Playwright step).
* The exe is a few tens of MB; that is why it is a release asset and not committed.
