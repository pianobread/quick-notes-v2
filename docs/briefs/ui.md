# UI: brief

Full version: `../detailed/ui.md`. Code: `ui/`, `app/window_group.py`, `utils/win_backdrop.py`.

* **One look for everything.** `AppearanceManager` holds a frozen `Appearance` (palette, opacity, backdrop style, corner radius). Every window that mixes in `ThemedWindowMixin` restyles itself live when it changes.
* **New window = subclass `ThemedDialog`** and put widgets in `body_layout()`. Message boxes use `ui.message_box`, never `QMessageBox` (except before any window exists).
* **One stylesheet** (`theme.py::build_stylesheet`). Controls are translucent so the backdrop shows; hover fills are separate, more opaque colours; check marks and arrows are generated PNGs.
* **Backdrop:** `solid` and `acrylic` work; `mica` is still broken. Opacity is background alpha only, never `setWindowOpacity`.
* **Pop-ups** (menus, combo lists, autocomplete) are handled by one application-wide filter in `popup_surface.py`: Acrylic when possible, opaque otherwise.
* **Modal dialogs** go through `run_modal()` so they are deleted after `exec()`. Only non-modal windows may join `WindowGroup`.
* **If something looks black on Windows:** it is almost always an unthemed top-level window or a pop-up with a transparent fill.
* **Not verified on real Windows:** pop-up Acrylic details, the alpha constants, hover scroll bars. See `../project/open-issues.md`.
