# native/ratex_bridge/

Source for the resident RaTeX native bridge (implementation plan sections
3, 13, 17): the proven bridge from the RaTeX POC, unmodified. It wraps
`ratex-parser`, `ratex-layout`, `ratex-svg`, and `ratex-pdf` 0.1.14 behind
a deliberately tiny C ABI (`ratex_render_svg`, `ratex_render_pdf`,
`ratex_last_error`, `ratex_free_buffer`) so Python only ever deals in
`str -> bytes`.

The prebuilt DLL lives at `resources/native/quick_notes_ratex_bridge.dll`
-- see `resources/native/README.md` for how to rebuild it. This directory
is source only; it does not need to be shipped to end users.
