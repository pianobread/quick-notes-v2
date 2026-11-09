# Web host: brief

Code: `webhost/` (Python client, no Qt), `native/webhost/` (C#), `webui/` (page + Ketcher), tests `tests/test_webhost.py`, `webui/test/`. Build: `build_webhost.ps1`.

**What it is.** Some editors are web components (the chemistry editor is Ketcher, the flowchart / mind map editor is Excalidraw). A small separate process, the *host*, shows them in windows of their own; the main app only talks to it. The main app does not import any web code, and a crashing editor cannot take the notes down.

```
QuickNotesApp ──webhost.WebHostClient──(stdin/stdout, JSON lines)──▶ QuickNotes.WebHost.exe (C#, WinForms + WebView2)
                                                                      └─ one window per editor ── page (webui/) ── adapter ── Ketcher
```

## Layers (each only knows the next)

| Layer | Knows | Does not know |
|---|---|---|
| Python `webhost/` | the host protocol; `EditorResult` | WebView2, Ketcher, KET |
| C# `WebHost.Core` | the host protocol and the page protocol; sessions | what is inside `native` / `result` (copied through untouched) |
| C# `WebHost.Windows` | WinForms, WebView2, the virtual host `qn-webui.local` | everything about editors |
| `webui/src/main.ts` (shell) | the page protocol, Done/Cancel bar, drafts, close prompt | the editor |
| `webui/src/adapters/chemistry.tsx`, `diagram.tsx` | Ketcher, Excalidraw | the host |

Adding a component: one adapter implementing `ComponentAdapter` (`webui/src/adapter.ts`), registered in `adapters/index.ts`; an adapter that needs Escape for itself sets `escapeCloses = false`. No C# change. Python gets a small `webhost/<type>.py` like `chemistry.py` / `diagram.py`, and one `ComponentKind` entry in `app/component_kinds.py` (`KINDS`; `app/web_components.py::WebComponentController` serves every kind), plus an insert-menu entry. See `components/diagram.md` for the second component, which did exactly this.

## Host protocol (app ⇄ host), version 1

UTF-8, one JSON object per line. Stdout carries protocol only; the host logs to stderr. When the host's stdin closes it closes every window and exits (so a crashed app never leaves it behind).

Commands (app → host), each answered once by `{"id":N,"ok":true,...}` or `{"id":N,"ok":false,"code":"...","error":"..."}`:

| cmd | fields | notes |
|---|---|---|
| `hello`, `ping` | | `hello` returns `protocol`, `host_version`, `runtime` |
| `open` | `session`, `component`, `native?` (base64), `title?`, `owner_hwnd?` | reply comes when the window exists, not when the editor has loaded |
| `snapshot` | `session` | reply `result` = a full result without closing |
| `request_close` | `session` | as if the user pressed X (editor asks about unsaved work) |
| `close` | `session` | closes at once, discards changes |
| `focus`, `shutdown` | | |

Events (host → app): `ready` (first line; `protocol`, `host_version`, `runtime`), then per session: `editor_ready`, `loaded`, `draft` (`native`, `empty`; sent about 2.5 s after an edit stops), `submitted` (`changed`, `result`), `cancelled`, `error` (`message`, `fatal`), `closed` (`reason`; **always last, exactly once**). Reasons: `submitted`, `cancelled`, `user_closed`, `app_request`, `host_shutdown`, `host_died` (the client synthesizes this one).

Error codes: `webview2_missing`, `web_root_missing`, `no_such_session`, `duplicate_session`, `not_ready`, `closed`, `snapshot_failed`, `unknown_command`, `bad_request`, `shutting_down`, `internal`; the client adds `host_missing`, `startup_timeout`, `protocol_mismatch`, `timeout`, `host_died`.

**Closing rule.** First X: the page checks for unsaved changes and asks (Save / Discard / Keep editing). A second X while that is pending, or any X before the editor has loaded, closes for real, so a broken editor never traps the user.

`render` (command): `{session, component, native}` opens a hidden window, loads the blob, takes one snapshot and closes it. No events; the reply is `{"result": ...}` or an error code (`render_failed`, `closed`). Python: `WebHostClient.render(component, native, timeout=60)`.

## Page protocol (host ⇄ page), version 1

JSON objects through `window.chrome.webview` (`bridge.ts` is the only file that touches it). page → host: `ready`, `loaded`, `draft`, `submit`, `cancel`, `snapshot_result`, `close_aborted`, `error`. host → page: `load` (`native` base64 or null), `snapshot`, `request_close`. Wire names are snake_case.

## Using it from Python

```python
client = WebHostClient(default_command())          # one per app; starts lazily
session = client.open_editor_async("chemistry", native=blob_or_None, owner_hwnd=int(window.winId()),
                             on_submitted=..., on_cancelled=..., on_draft=..., on_error=..., on_closed=...)
```

**Never open an editor from a UI thread with `open_editor`** (it waits for the host to start, seconds on a cold start, and the host's window is owned by the app's window, so a blocked app thread freezes both). `open_editor_async` returns the session at once; a worker starts the host and sends `open`. If that fails, `on_open_failed(HostError)` fires and the session is closed (`on_closed("open_failed")`, or the host's own reason if its exit got there first). `open_timeout` (default 45 s) bounds the `open` reply.

`on_submitted(EditorResult)`: `native` (bytes to store, opaque), `svg`, `text` + `text_format`, `empty`, `changed`, `warnings`, `editor_version`. Callbacks run on the client's reader thread; pass `dispatch=` to move them to the Qt main thread. `idle_exit_seconds=` stops the host after the last editor closes (its web view processes hold memory); the next open restarts it. If the host dies, every open session gets `on_error(fatal)` then `on_closed("host_died")`.

## Rules worth knowing

* **`changed=False` means keep the blob you already have.** Ketcher re-centres a drawing on load, so a re-export can differ in the 7th decimal of coordinates. Storing it would create a new manifest for no edit.
* **An empty canvas has no SVG and no text** (`empty=True`): treat as "remove the component".
* **Nothing is stored by the host.** The app stores `native` through `ComponentService` (file first, database second) after `on_submitted`; `on_draft` maps to `ComponentService.save_draft`.
* **Debugging the page:** `QuickNotes.WebHost.exe --web-root <dir> --debug` enables dev tools (F12) and `window.ketcher`. The page can also be run in plain Chrome from `webui/dist` served over http with `?component=chemistry&debug=1`.

## Tests and what is verified

* `webui/test/adapter.test.mjs` (11 chemistry + 14 diagram): the real Ketcher and Excalidraw bundles in headless Chromium with a stand-in for WebView2's message channel (`npm run build && npm test`).
* `tests/test_webhost.py`: the Python client against `tests/fake_webhost.py` and the C# core (via `WebHost.TestHost`, skipped unless built). Mutation-checked in C#: removing "submit closes the window" and "second X forces close" each fail tests.
* **Not verified: `WebHost.Windows`** (the WinForms/WebView2 glue, about 250 lines). It has only been compiled against hand-written stand-ins for the WinForms and WebView2 types, on Linux. First thing to run on Windows: `python -m webhost.demo --debug`.

## Open / watch out

* Startup: the page is one 29 MB script (Ketcher's WASM is inlined); about 2.3 s cold in headless Chromium here, unmeasured in WebView2.
* WebView2 serves `.js` with the Windows registry's MIME type; if some tool has set `.js` to `text/plain` the module will not load. Fallback: serve files through `WebResourceRequested` with fixed types.
* No dark theme for Ketcher; its SVG has black bonds and coloured hetero-atoms on a transparent background (QSvgRenderer draws it correctly).
* The editor window is not yet tied to the note (no "bring back to front if the same diagram is opened twice"); that is app logic.
* Ketcher needs Node 24 to *build itself*; we only consume its published package, which installs on Node 22 with a warning.
