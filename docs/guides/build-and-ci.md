# Build and CI: the files a fresh clone needs

Three things are built from source and are not (all) in the repo:

| File | Source | Built by | In git? |
|---|---|---|---|
| `resources/native/quick_notes_ratex_bridge.dll` | `native/ratex_bridge/` (Rust) | `build_windows.ps1` | yes (kept current by CI) |
| `resources/native/QuickNotes.WebHost.exe` | `native/webhost/` (C#, .NET 8) | `dotnet publish` | no (ignored) |
| `resources/web/` (Ketcher page) | `webui/` (Vite) | `npm run build` | no (ignored) |

Without the last two the chemistry editor cannot open (`HostError("host_missing")`, or an empty window).

## Fresh clone

    python dev_tools/fetch_prebuilt.py

downloads what CI built (see below) into `resources/`. Use `--force` to replace files already there,
`--branch NAME` to take another branch's build. A private repo needs the `gh` CLI signed in. Or build
locally: `native\ratex_bridge\build_windows.ps1` and `build_webhost.ps1`.

## The workflow (`.github/workflows/build.yml`)

Runs when anything under `native/ratex_bridge/`, `native/webhost/` or `webui/` changes (or the workflow
itself, or `build_webhost.ps1`), and by hand from the Actions tab.

* **RaTeX bridge DLL** (Windows): pinned rustc 1.97.0, runs `build_windows.ps1` (vendors and patches the
  crates, `cargo test`, build, layout JSON check), then `dev_tools/check_dll_exports.py` refuses a DLL
  without the five exports.
* **Web editor bundle** (Linux): `npm ci`, `npm run build`, then the Playwright browser test.
* **Web host exe** (Windows): `dotnet publish`, self-contained single file.
* **Publish** (pushes and manual runs only, never pull requests): zips the three into
  `quicknotes-prebuilt.zip` on the rolling pre-release `prebuilt-<branch>` (deleted and recreated each
  time, so releases do not pile up), and, if the Rust sources changed in the push, commits the rebuilt DLL
  to the branch with `[skip ci]`. A Windows rebuild is never byte-identical, which is why the DLL is only
  committed when its sources changed.

Pull requests build and test but publish nothing; the files are kept for a few days as run artifacts.

## Needs and limits

* Repository setting: Actions need *Workflow permissions: Read and write* (or the default token must be
  allowed to create releases and push). A protected branch that forbids bot pushes will make the
  "Commit the rebuilt DLL" step fail; the release is still published first.
* The workflow was written without being run on GitHub; the first run may need small fixes (a toolchain
  version that rustup cannot find, the Playwright step).
* The exe is a few tens of MB; that is why it is a release asset and not committed.
