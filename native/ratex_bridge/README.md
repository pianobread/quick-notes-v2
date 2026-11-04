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

* parser, macros: macro bodies are stamped with the whole call, argument tokens keep their real ranges; `last_end` is the end of the last consumed token (no running maximum), a stripped argument's closing brace is credited to that argument's last token (`arg_closers`), and `\left..\right`, array cells and scripts built from macro tokens are widened to cover their real children. Every call is recorded (`MacroCall`) and reported as the `macro` field of the layout JSON.
* parser, physics: `macro_expander/physics.rs` adds the common `physics`-package macros (`\qty \abs \norm \comm \acomm \ev \expval \mel \ketbra \braket{a}{b} \dd \dv \pdv \grad \curl \laplacian \mqty \pmqty \bmqty \vmqty \vb \va \vu \order \eval \Tr ...`). Nothing RaTeX/KaTeX already defines is overridden (`\div` stays ÷). An argument printed twice (`\ev{A}{\psi}`, `\dv[n]`) is claimed by its first copy only.
* layout JSON: nodes that stand for a macro call get `content` = the argument interior (`\boxed{x}` is a wrapper around `x`); `\ce` / `\pu` glyphs are aligned with the typed characters (`"derived": true`, `node: "chem"`).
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
    target/release/layout_dump --file tools/corpus_macros.txt | python3 tools/check_layout_json.py --summary
    python3 tools/svg_regression.py        # forked vs pristine SVG output

`layout_dump` with no arguments prints the six sample equations
(`\frac{a}{b}`, `x^2_i`, `\sqrt[3]{x+1}`, a matrix, `\sum_{i=0}^n`, `\left( \right)`).

## Known limitations (macros)

* Chemistry alignment is a heuristic (in order, skipping `^ _ { }`, spaces, arrow strokes, at most two stray characters): glyphs that have no typed counterpart (`⋅10` of `1.2e3`) get `src: null`; arrows are not caret stops.
* `\pdv{f}{x}{y}` and other macros that print several arguments in one box only expose the first braced one per box; `\braket{a}` (physics, one argument) cannot be stepped past its closing brace in the editor.
* The checked-in Windows DLL (`resources/native/`) must be rebuilt with `build_windows.ps1` to get any of this; `dev_tools/lib/*.so` is already rebuilt.
* `tools/corpus_macros.txt` holds the macro / chemistry / physics lines (checked with `check_layout_json.py`; not used by `svg_regression.py`, the pristine crates cannot parse them).


* Anything produced by a macro maps to the macro call's range (opaque to the editor).
* `\left` / `\right` delimiters and matrix syntax have no range of their own; the Python side derives them.
* `\frac12` has an ambiguous boundary offset.
* Layout is display style only (matches `equation_vector`).
* One corpus line fails the checker: a pathological macro body with a literal `#1` (`\pod`).
* RaTeX drops a matrix row whose last cell is empty (`a&\\c&`); the editor works around it (`model._empty_cell_offsets`).
