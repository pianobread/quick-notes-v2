# setup/: the installer and the updater

Two Windows programs (C#, WPF, .NET 8) and the library they share. Everything they decide lives in
`Setup.Core`; the two GUIs only show it.

| Folder | What it is | Output |
|---|---|---|
| `src/Setup.Core/` | GitHub client, manifest and signature check, planner, download/verify/unpack/swap engine, Windows registry and shortcuts | library |
| `src/Installer/` | the wizard | `QuickNotesSetup.exe` (one self-contained file) |
| `src/Updater/` | branch + version picker, also the uninstaller | `QuickNotesUpdater.exe` (installed to `<install>\updater\`) |
| `src/Shared/` | `Theme.xaml` / `Theme.cs` (follows Windows light/dark), linked into both GUIs | |
| `tests/Setup.Tests/` | dependency-free test runner with an in-memory fake GitHub | |

How it fits together (release layout, what changed in the app) is in `docs/guides/installer-and-updater.md`.

## Build and test

    dotnet run --project setup/tests/Setup.Tests -c Release        # exit code = number of failures
    dotnet publish setup/src/Updater/QuickNotes.Updater.csproj -c Release -o setup/out/updater
    dotnet publish setup/src/Installer/QuickNotes.Setup.csproj -c Release -o setup/out/installer

The two GUI projects need Windows (WPF). `Setup.Core` and the tests build anywhere with the .NET 8 SDK.
CI does all of this in the `setup` job of `.github/workflows/build.yml`.

## The two config files

`src/Installer/installer.config.json` and `src/Updater/updater.config.json`:

    { "repository": "https://github.com/pianobread/quick-notes-v2", "defaultBranch": "main" }

* `repository`: any form of GitHub URL (`https://github.com/o/r`, `.git`, `git@github.com:o/r`, `o/r`).
* `defaultBranch`: preselected when nothing is installed yet (the updater prefers the *installed* branch).
* optional `appName`, and `apiBaseUrl` (https only; for GitHub Enterprise).

Each program reads the file **beside its exe** first and falls back to a copy embedded at build time, so
pointing at another repository needs no rebuild: edit the JSON next to the exe. Comments are allowed.
Release assets include `installer.config.json` for that reason.

## Private repositories

Anonymous downloads only work for a **public** repository. For a private one each person needs their own
**read-only** token (a fine-grained personal access token with *Contents: Read* on this repository). Set
`QUICKNOTES_GITHUB_TOKEN` (or `GITHUB_TOKEN`) before running, or paste it when the program asks. The paste
box has *Remember it on this computer*, ticked by default: the token is then kept in the Windows Credential
Manager (Windows Credentials > `QuickNotes/GitHub`), encrypted by Windows for that user only, and the installer
and the updater both use it, so it is typed once. It is saved only after GitHub accepts it, is only ever sent to
the API host, and is deleted on uninstall. Order of precedence: typed, environment variable, remembered.
Shipping a token inside the exe is not safe (anyone can extract it); make the repo (or a separate public
releases repo, via `repository`) public instead if you want a download link that works for everyone.

## Signing (do this before the first release)

Each release's `manifest.json` can be signed (ECDSA P-256 / SHA-256). The public key is compiled into the
installer and updater, so **it must be in the first build anyone installs**; builds made before the key was
added cannot verify later ones.

    openssl ecparam -name prime256v1 -genkey -noout -out key.pem
    openssl ec -in key.pem -pubout

1. Store the private key (`key.pem`, whole file) as the repository secret `RELEASE_SIGNING_KEY`.
2. Paste the public PEM (the `BEGIN PUBLIC KEY` block) into `src/Setup.Core/release-signing.pub.pem`, replacing
   the comment lines or keeping them above the block.
3. Commit, then let CI publish.

While the file has no key block, releases are not signature-checked and CI prints a warning. Once it has one,
CI **refuses to publish** if the secret is missing, and the programs refuse unsigned or wrongly signed
releases. Never commit `key.pem`.

## Not verified on Windows

The WPF windows, `WindowsPlatform` (registry, shortcuts, VC++ and WebView2 installers) and the first CI run
have not been run. Expect small fixes on the first real run. `Setup.Core` is covered by the tests.
