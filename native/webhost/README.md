# native/webhost

C# side of the web host. Design and protocol: `docs/briefs/webhost.md`.

* `src/WebHost.Core`: protocol, sessions, stdio transport. Platform neutral, no UI.
* `src/WebHost.Windows`: the real host (WinForms + WebView2). Windows only. **Not yet run.**
* `tests/WebHost.TestHost`: same protocol, fake windows; used by `tests/test_webhost.py`.

Build the real host (from the repo root, needs the .NET 8 SDK; `build_webhost.ps1` does this plus the web bundle):

    dotnet publish native\webhost\src\WebHost.Windows -c Release -o native\webhost\out

Build the test host (any OS): `cd native/webhost/tests && dotnet build WebHost.TestHost -c Release`.

The WebView2 Runtime must be installed (it is part of Windows 11). The user-data folder defaults to `%LOCALAPPDATA%\QuickNotes\webview2`.
