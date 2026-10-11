# Equation system rewrite -- implementation notes

This implements the equation architecture plan: a basic editor and an
advanced (MathLive) editor that both converge on LaTeX, rendered on-screen
by a single shared native RaTeX engine, with the PDF path kept ready (but
not wired into a document exporter, since none exists yet).

## What's here

- `equations/` -- new pure-Python package: persistence (`model.py`),
  basic-syntax conversion (`latex.py`), the resident native bridge
  (`ratex_bridge.py`), the public renderer API (`renderer.py`), the
  render cache (`cache.py`), Qt integration (`resources.py`), the basic
  editor's logic (`basic_editor.py`), the advanced editor's WebView2
  lifecycle policy + basic/advanced conversion check (`advanced_editor.py`),
  and PDF-export infrastructure (`pdf_export.py`). See its `__init__.py`
  for a one-line map of each module to the plan's section numbers.
- `native/ratex_bridge/` -- the Rust bridge source, copied over unchanged
  from the proven proof of concept (see below for why it wasn't modified).
- `resources/native/quick_notes_ratex_bridge.dll` -- the prebuilt DLL from
  the same POC.
- `resources/mathlive/` -- the advanced editor's page, with MathLive
  0.110.0 vendored locally (offline, no CDN).
- `ui/equation_dialog.py` -- rewritten basic editor: the input field holds
  simplified syntax, but what gets rendered *and stored* is always the
  converted LaTeX (the old version inconsistently stored the raw text).
- `ui/advanced_equation_dialog.py` -- new: MathLive inside WebView2 via
  the `qtwebview2` package, using its documented JS bridge
  (`window.qtwebview.api.*`) in both directions rather than evaluating
  arbitrary JavaScript to read a value back.
- `ui/editor.py`, `ui/editor_toolbar.py`, `ui/main_window.py` -- wired up
  to the new package: resource decode/render/cache, a split toolbar
  button (basic vs. advanced), double-click reopens whichever editor an
  equation was made with (or a safe guess for older equations), and the
  window's show/hide events drive the WebView2 idle/release timers.
- `app/settings.py`, `ui/settings_window.py` -- two new configurable
  timeouts for the advanced editor's WebView2 lifecycle (defaults: 5 min
  idle, 1 min inactive-release, per the plan).
- `tests/test_equation_*.py` -- new suite covering every module above,
  using an injectable fake bridge (`tests/equation_fakes.py`) so it runs
  without the Windows DLL. **106 tests pass** in this Linux sandbox
  (`QT_QPA_PLATFORM=offscreen python -m pytest`).
- Removed: `ui/equations.py` (the old Matplotlib-based renderer). Its two
  checkbox glyph constants moved into `ui/editor.py`, where they actually
  belong. `matplotlib` was removed from `requirements.txt`.

## What was *not* changed, and why

**The Rust bridge itself is untouched.** I reviewed `native/ratex_bridge/src/lib.rs`
in detail and it matches the documented, POC-proven C ABI exactly
(`ratex_render_svg`, `ratex_render_pdf`, `ratex_last_error`,
`ratex_free_buffer`). I deliberately did not add a colour parameter to
it (equation colour is instead handled by recolouring the SVG in
`equations/resources.py` before rasterizing) so as not to change a
proven interface without being able to fully validate the change:

- This sandbox has no Windows target and no `rustup` (the network
  allowlist doesn't include `static.rust-lang.org`/`sh.rustup.rs`).
- The apt-installed `rustc`/`cargo` (1.75) is too old for the current
  transitive dependency graph of `ratex-*` 0.1.14 (a dependency now
  requires `edition2024`), so I couldn't even cross-check a *native*
  Linux build against the real crates.io crates.
- I did confirm `ratex-parser`/`ratex-layout`/`ratex-svg`/`ratex-pdf`/
  `ratex-types` 0.1.14 are genuinely published on crates.io, so the
  bridge's `Cargo.toml` is sound.

If you have a Windows machine with a current Rust toolchain, rebuilding
is one command -- see `resources/native/README.md`.

**No PDF export system was built.** Per the plan, only the infrastructure
(`equations/pdf_export.py`, and `renderer.render_pdf`) is in place; there
is still no document exporter anywhere in the app to hang it off of.

**The `qtwebview2` JS-bridge API** was cross-checked against the installed
pre-release package (`0.6.0rc10`) and exercised end-to-end on Windows.
The advanced editor degrades to a clear, non-crashing message if
`qtwebview2` or the runtime is missing.

## Bugfix log

- **Equations pixelated / too thick, not sizeable like text (fixed):**
  - *Thick:* `_recolor_svg` injected a `stroke: <colour> !important` rule
    over every path. RaTeX draws glyphs as filled paths with
    `stroke="none"`, so this outlined every glyph (1.5-unit line) and made
    the maths look bold. It now only re-tints paint attributes that are
    already set.
  - *Pixelated:* equations were rasterized at 3x and handed to
    `QTextEdit`, whose built-in image painter draws without smoothing, so
    the 3x -> 1x reduction was nearest-neighbour. Equations (and pictures)
    are now painted by `ui/inline_images.py::InlineImageHandler`, which
    replaces the built-in handler for the editor's document and draws the
    RaTeX SVG as vectors at the exact size needed. (It must derive from
    `QPyTextObject`; a plain `QTextObjectInterface` subclass is silently
    rejected by `registerHandler`.)
  - *Sizing:* an equation with no `width`/`height` follows
    **Settings > Equation font size** (now explicitly in points, like text).
    A+/A-/Ctrl+=/Ctrl+- (selected, or next to the caret) or the right-click
    menu give it its own size, stored as the `<img>` width/height so it
    survives save/reload (Qt does not export a font size for an image
    fragment, so a char-format font size would not persist). Returning to the
    default size removes the explicit size again.
  - Equations are vertically centred on the text line (`vertical-align:
    middle`); older notes are migrated on load.
- **Extra spaces in equations (fixed):** LaTeX math mode ignores spaces.
  In the basic editor, of N consecutive spaces the first stays a separator
  and the other N-1 become `\;`. The MathLive page does the same for
  consecutive Space key presses.
- **Pictures pixelated (fixed):** pictures were shrunk to <= 600 px before
  being stored (and drawn unsmoothed), leaving nothing to work with on
  High-DPI screens or when enlarged. They are now stored at up to 1800 px
  across, displayed at <= 600 logical px, and painted with an area-averaged
  copy at the exact screen size.
- Hit-testing for double-click / right-click on an inline image now checks
  the characters on both sides of the caret (`_object_cursor_at`);
  `QTextCursor.charFormat()` describes the character *before* the caret.


- **WebView2 reload crash (fixed):** the advanced editor previously
  called the reused WebView2 widget with `reload(url)` to load a
  different equation, guessing at the real widget's method signature.
  `qtwebview2`'s `reload()` actually takes no arguments, and because
  `qtwebview2` queues calls made before the native view is ready and
  flushes them later (outside any local `try/except`), the resulting
  `TypeError` surfaced as an unhandled exception that crashed the app.
  Fixed in `ui/advanced_equation_dialog.py`: the editor no longer reloads
  the hidden WebView to change equations. It synchronizes the existing
  MathLive field directly, avoiding both the bad signature and the hidden
  native-surface lifecycle issue. The focused tests use a fake
  `qtwebview2` module to cover this reuse path.

- **WebView2 lifecycle/memory (fixed):** creating a fresh WebView2 plus
  localhost WSGI server for every dialog caused Python thread/server
  resources and native WebView allocations to accumulate. The editor now
  shares one local MathLive HTTP server and executor, keeps one WebView
  per note editor, and updates the existing MathLive field directly when
  reopened. This avoids hidden-surface reloads and repeated native
  WebView creation. Windows testing showed RSS stabilising after the
  first load across repeated opens, with MathLive and changing LaTeX
  remaining usable.

## Try it

```sh
export QT_QPA_PLATFORM=offscreen   # headless Qt, e.g. in this sandbox / CI
pip install -r requirements.txt -r requirements-dev.txt
pytest -q
```

On Linux/macOS, `equations.renderer.is_available()` returns `False` (no
Windows DLL) and every equation renders as a small, clearly-marked
placeholder instead of crashing -- verified above. On Windows, drop in
place and equations render for real; nothing else about the app needs to
change.
