# resources/native/

`quick_notes_ratex_bridge.dll` -- the resident native RaTeX bridge
(implementation plan sections 3, 13, 17). It is loaded once via `ctypes`
by `equations/ratex_bridge.py` and stays loaded for the lifetime of the
Quick Notes process.

This is a Windows x64 DLL. It is not used (and `equations.renderer`
reports itself unavailable) on other platforms.

## Rebuilding

The DLL here was built from the source in `native/ratex_bridge/` -- the
same Rust bridge validated by the RaTeX proof of concept, unchanged. To
rebuild it (Windows, with the Rust toolchain installed):

```powershell
cd native\ratex_bridge
cargo build --release
copy target\release\quick_notes_ratex_bridge.dll ..\..\resources\native\quick_notes_ratex_bridge.dll
```

End users running Quick Notes never need Rust or Cargo installed -- only
whoever is building/updating this DLL does (implementation plan section
17: "Rust is build-time only").

## API surface

The DLL exposes exactly four C ABI functions, all consumed only by
`equations/ratex_bridge.py`:

```
ratex_render_svg(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
ratex_render_pdf(latex, display_mode, font_size, padding, &out_ptr, &out_len) -> 0 | 1
ratex_last_error() -> const char*
ratex_free_buffer(ptr, len)
```

Nothing above `equations/ratex_bridge.py` should ever call into this DLL
directly -- `equations/renderer.py` is the supported entry point for the
rest of Quick Notes.
