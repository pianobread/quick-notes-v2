# resources/native/

`quick_notes_ratex_bridge.dll` -- the resident native RaTeX bridge
(implementation plan sections 3, 13, 17). It is loaded once via `ctypes`
by `equations/ratex_bridge.py` and stays loaded for the lifetime of the
Quick Notes process.

This is a Windows x64 DLL. It is not used (and `equations.renderer`
reports itself unavailable) on other platforms.

## Rebuilding

The DLL here is built from the source in `native/ratex_bridge/`, which links
a small patch of RaTeX (`ratex-fork.patch`, source ranges and a layout tree)
that the advanced equation editor needs. **A DLL built before that patch has
no `ratex_layout_json` export**: everything else keeps working, but the
advanced editor then shows a notice and a plain LaTeX field. Rebuild it on
Windows (Rust via rustup, MSVC build tools, git, Python 3):

```powershell
powershell -ExecutionPolicy Bypass -File native\ratex_bridge\build_windows.ps1
```

The script pins rustc 1.97.0, downloads and patches the two forked crates
(`vendor_ratex.py`), runs the tests, builds, validates the layout JSON and
copies the DLL here (keeping a `.bak` of the old one). See
`native/ratex_bridge/README.md` for details and for building on other platforms.

End users running Quick Notes never need Rust or Cargo installed -- only
whoever is building/updating this DLL does (implementation plan section
17: "Rust is build-time only").

## API surface

The DLL exposes five C ABI functions, all consumed only by
`equations/ratex_bridge.py`:

```
ratex_render_svg(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
ratex_render_pdf(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
ratex_layout_json(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1   (forked build)
ratex_last_error() -> const char*
ratex_free_buffer(ptr, len)
```

Nothing above `equations/ratex_bridge.py` should ever call into this DLL
directly -- `equations/renderer.py` is the supported entry point for the
rest of Quick Notes.
