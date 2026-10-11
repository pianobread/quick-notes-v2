# WebView2 prototype

Windows 11 prototype using PySide6 + Microsoft's WebView2 runtime through the `qtwebview2` adapter + MathLive.

## Run

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python main.py
```

WebView2 Runtime is normally already present on Windows 11. This prototype intentionally loads MathLive from unpkg so both prototypes use exactly the same web content. For a real Quick Notes build, MathLive should be bundled locally/offline.

## Note
`qtwebview2` is currently a pre-release adapter. A failure specific to the adapter should not be interpreted as a WebView2 engine failure.
