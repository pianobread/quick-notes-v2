# UI: brief

Full version: `../detailed/ui.md` (not yet updated for the 25 Oct changes below). Code: `ui/`, `app/window_group.py`, `app/palette.py`, `utils/win_backdrop.py`.

* **One look for everything.** `AppearanceManager` holds a frozen `Appearance` (palette, opacity, backdrop style, corner radius). Every window that mixes in `ThemedWindowMixin` restyles itself live when it changes.
* **Each backdrop style keeps its own opacity.** `window_opacity` is the Solid level, `acrylic_opacity` the Acrylic tint; `Appearance.window_opacity` is whichever belongs to the style in use, so switching never makes one nearly opaque or the other nearly clear. Both sliders are in Settings → Appearance. Mica ignores both.
* **Colours come from a generator** (`app/palette.py`, Qt-free). From a background (and optionally accent and text) it derives panel, border, hover, checked and selection colours and checks WCAG contrast: text 4.5:1 (a plainly wrong colour is replaced, a slightly faint one nudged), accent 3:1 (generated accents 4.5:1), mid-tone backgrounds put the panel on the far side so text stays readable. `resolve_theme` uses it whenever the user overrides the background, text or accent, so a pale background no longer keeps a dark preset's panels. The four built-in presets are untouched. The custom-theme dialog has "Generate panel, border and hover colours" (on for new themes).
* **Icons are SVG files** in `resources/icons/<name>.svg` (24 x 24, `currentColor`); `ui/icons.py` tints them with the theme text colour and re-tints on theme change. A missing file leaves the button's text glyph, so they can be drawn one at a time. Names are listed in `resources/icons/README.md`; none ship yet.
* **Local shortcuts** (note window focused, all in Settings → Shortcuts, empty disables): Solid/Acrylic switch `Ctrl+Shift+B` (from Mica goes to Acrylic; ignored where Acrylic is unsupported; an open Settings window follows), search notes `Ctrl+K` (opens the list, focuses and selects the search box; pressed again goes back to the note).
* **Hiding and showing keeps the text cursor, selection and scroll.** `MainWindow.show_and_focus` no longer moves to the end; loading a note still does.
* **New window = subclass `ThemedDialog`** and put widgets in `body_layout()`. Message boxes use `ui.message_box`, never `QMessageBox` (except before any window exists).
* **One stylesheet** (`theme.py::build_stylesheet`). Controls are translucent so the backdrop shows; hover fills are separate, more opaque colours; check marks and arrows are generated PNGs.
* **Backdrop:** `solid` and `acrylic` work; `mica` is still broken. Opacity is background alpha only, never `setWindowOpacity`.
* **Pop-ups** (menus, combo lists, autocomplete) are handled by one application-wide filter in `popup_surface.py`: Acrylic when possible, opaque otherwise.
* **Modal dialogs** go through `run_modal()` so they are deleted after `exec()`. Only non-modal windows may join `WindowGroup`.
* **If something looks black on Windows:** it is almost always an unthemed top-level window or a pop-up with a transparent fill.
* **Not verified on real Windows:** the Solid/Acrylic switch and the two default levels (0.92 / 0.45), pop-up Acrylic details, the alpha constants, proximity scroll bars (they show only when the pointer is near the bar), icon sharpness at 125 / 150 % scaling. See `../project/open-issues.md`.
