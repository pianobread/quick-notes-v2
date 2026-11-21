# Build and CI: the files a fresh clone needs

Three things are built from source and are not in the repo:

| File | Source | Built by | In git? |
|---|---|---|---|
| `resources/native/quick_notes_ratex_bridge.dll` | `native/ratex_bridge/` (Rust) | `build_windows.ps1` | no (ignored) |
| `resources/native/webhost/` (host exe + libraries) | `native/webhost/` (C#, .NET 8) | `dotnet publish` | no (ignored) |
| `resources/web/` (Ketcher page) | `webui/` (Vite) | `npm run build` | no (ignored) |

Without the last two the chemistry editor cannot open (`HostError("host_missing")`, or an empty window).

## Fresh clone

    python dev_tools/fetch_prebuilt.py

downloads what CI built (see below) into `resources/`. Use `--force` to replace files already there,
`--branch NAME` to take another branch's build. A private repo needs the `gh` CLI signed in. Or build
locally: `native\ratex_bridge\build_windows.ps1` and `build_webhost.ps1`.

## The workflow (`.github/workflows/build.yml`)

Runs on pushes (not ones that only touch `*.md` or `docs/`), on pull requests from forks (same-repo branches are
already covered by their push), and by hand from the Actions tab.

**It builds only what changed.** The `plan` job hashes each unit's inputs (its sources, its tests, its toolchain and
the build tooling itself, never prose) and compares them with the `units` recorded in the manifests of earlier
releases (`make_release.py plan`). A unit that some earlier build already made is skipped and its packs are copied
from that release. Consequences: a Python-only change compiles no Rust, C# or web code; a test-only change runs just the
tests; merging a branch that was already built builds nothing; and when the branch's content equals its newest build,
no release is published at all (run it by hand with *publish_anyway* to force one). Changing `make_release.py` or
`build.yml` rebuilds everything, since they decide how the outputs are made.

Units:

* **RaTeX bridge DLL** (Windows): pinned rustc 1.97.0, `build_windows.ps1`, then `check_dll_exports.py`.
* **Web editor bundle** (Linux): `npm ci`, `npm run build`, the Playwright browser test.
* **Web host** (Windows): `dotnet publish`, self-contained **folder** (not a single file, see below).
* **Python tests** (Linux): resource resolver, build info, activation, diagnose, release tooling, prebuilt fetcher.
* **Quick Notes app** (Windows): Python 3.12.10 with every package pinned in `packaging/constraints.txt`, PyInstaller
  (`packaging/QuickNotes.spec`), smoke test with `--diagnose`. The build number is *not* baked in here.
* **Installer and updater** (Windows): the `setup/` tests, then both programs as self-contained single files.
* **Publish build release**: `make_release.py assemble` makes the per-pack zips and `manifest.json` (rebuilt units
  freshly, the others copied), adds the `stamp` pack with the build number, signs if `RELEASE_SIGNING_KEY` is set,
  creates `build-<branch>-<N>` and prunes old ones. See `docs/guides/installer-and-updater.md`.

Nothing is committed back to the branch. Pull requests from forks build and test but publish nothing.

## Why updates are small

A build is not one big pack. Our own Python source plus the small launcher is `app`; the build number is `stamp` (just
`build_info.json`); the web host becomes `host` (its own few files) and `host-runtime` (the .NET runtime). Python, Qt and typst
are **not stored in releases at all**: the manifest points at python.org and PyPI with a SHA-256 and a list of the files to
unpack, and the installer downloads them itself (see "Upstream packs" in `installer-and-updater.md`). Content-identified packs
are downloaded again only when they really changed; `app` and `host` are the only ones that change with the code. A Python
edit therefore costs a few MB plus a tiny stamp, and a release is a few tens of MB instead of ~260 MB.

Wheels are immutable, so nothing needs to be rebuilt byte-identically: the Python version and packages are pinned
(`packaging/constraints.txt`; raise a pin on purpose, in its own commit, and expect one bigger download). If an update ever re-downloads a library pack
without a dependency change, some file in it is not reproducible: compare two builds' pack contents.

## Needs and limits

* Repository setting: the release jobs ask for `contents: write` themselves; if the organisation restricts
  the default token, set *Workflow permissions: Read and write*.
* Before the first release, create the signing key (`setup/README.md`, "Signing").
* The workflow was written without being run on GitHub; the first run may need small fixes (a toolchain
  version that rustup cannot find, the Playwright step).
* The binaries are tens of MB; that is why they are release assets and not committed.
* The WebView2 NuGet reference in the host project still floats (`1.0.*`); a new version arrives with the next host rebuild.
* The updater and installer are still self-contained single files (~tens of MB each); they change rarely and the updater only fetches itself when its own sources changed.
