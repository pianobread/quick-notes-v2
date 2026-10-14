# Quick Notes RaTeX bridge (forked layout tree)

`quick_notes_ratex_bridge.dll` is the small C-ABI wrapper around RaTeX that the
app loads through ctypes. This version adds **`ratex_layout_json`**: the
positioned box tree of an equation, with source ranges, for the WYSIWYG editor
(`equations/wysiwyg/`). `ratex_render_svg`, `ratex_render_pdf`,
`ratex_last_error` and `ratex_free_buffer` are unchanged.

## Exports

| function | purpose |
|---|---|
| `ratex_render_svg(latex, display, font_size, padding, &ptr, &len)` | unchanged |
| `ratex_render_pdf(...)` | unchanged |
| `ratex_layout_json(latex, display, font_size, padding, &ptr, &len)` | **new**: schema-v1 JSON (see the header comment of `src/layout_json.rs`) |
| `ratex_last_error()` / `ratex_free_buffer(ptr, len)` | unchanged |

Coordinates in the JSON are em of the root font size, y down, origin at the
top-left of the equation without padding: `px = em * font_size + padding`, which
is exactly the frame of the SVG from `ratex_render_svg` with the same arguments.
Source ranges are **character** (Unicode scalar) offsets into the string you passed.

## How the fork works

Only two crates are patched: `ratex-parser` and `ratex-layout` (0.1.14). They are
**not** committed pristine; `vendor_ratex.py` downloads them from
`static.crates.io`, verifies the SHA-256, unpacks them to `vendor/` and applies
`ratex-fork.patch`. `Cargo.toml` then redirects them with `[patch.crates-io]`, so
`ratex-svg` / `ratex-pdf` also link the patched layout (rendering is unchanged:
4,293 SVGs from pristine and forked crates were byte-identical).

* parser: every node gets `loc` (character range), including macro output (mapped to the macro call), `\left..\right`, environments and sub/superscripts.
* layout: `LayoutBox` carries source tags; `to_display_list_with_placements` and `layout_tree.rs` expose the box tree with placements.

## Build

Toolchain: **rustc 1.97.0** (pinned in `rust-toolchain.toml`; it is the only version
tested; the dependency tree declares an MSRV of 1.85.1, untested).

Windows:

    powershell -ExecutionPolicy Bypass -File native\ratex_bridge\build_windows.ps1

Linux / macOS (for tests and development):

    python3 vendor_ratex.py
    cargo build --release          # target/release/libquick_notes_ratex_bridge.so
    cargo test  --release -p quick-notes-ratex-bridge

If `rustup` cannot download the pinned toolchain, build with any recent stable
toolchain: `RUSTUP_TOOLCHAIN=stable cargo build --release`.

## Check the output

    target/release/layout_dump | python3 tools/check_layout_json.py --summary
    target/release/layout_dump --inline '\frac{a}{b}'
    target/release/layout_dump --file tools/corpus.txt | python3 tools/check_layout_json.py --summary
    python3 tools/svg_regression.py        # forked vs pristine SVG output

`layout_dump` with no arguments prints the six sample equations
(`\frac{a}{b}`, `x^2_i`, `\sqrt[3]{x+1}`, a matrix, `\sum_{i=0}^n`, `\left( \right)`).

## Known limitations

* Anything produced by a macro maps to the macro call's range (opaque to the editor).
* `\left` / `\right` delimiters and matrix syntax have no range of their own; the Python side derives them.
* `\frac12` has an ambiguous boundary offset.
* Layout is display style only (matches `equation_vector`).
* Two corpus lines fail the checker: pathological macro bodies with a literal `#1` (`\Braket`, `\pod`).
* RaTeX drops a matrix row whose last cell is empty (`a&\\c&`); the editor works around it (`model._empty_cell_offsets`).
