# Quick Notes: the `ui/` subsystem

Python + PySide6 (Qt 6), Windows is the target. Everything here is about how windows look and
behave; storage, settings and the equation engine live elsewhere (`app/`, `storage/`, `equations/`).

Read this first if you are about to change how something looks. Most of the bugs this project has
had were "a window or pop-up that is not part of the shared look", and the sections below say how
each kind of surface gets that look.

## 1. Map of the files

| File | What it is |
|---|---|
| `appearance.py` | `Appearance` (frozen snapshot of the look) and `AppearanceManager` (holds the current one, emits `changed`). `appearance_manager()` is the app-wide singleton. |
| `theme.py` | `build_stylesheet()`: the one QSS every window uses; colour helpers (`with_alpha`, `over`, `to_qcolor`); the alpha constants; generated indicator/arrow images; `stylesheet_parses()`. |
| `backdrop.py` | `BackdropMixin`: paints the rounded background and applies Acrylic/Mica to a window. |
| `themed_window.py` | `ThemedWindowMixin(BackdropMixin)`: follows the `AppearanceManager`. The base of every Quick Notes window. |
| `themed_dialog.py` | `ThemedDialog`: frameless, draggable title strip, size grip, `body_layout()`. A new window = subclass this. |
| `message_box.py` | `ThemedMessageBox` and `information/warning/critical/question` (replace `QMessageBox`). |
| `popup_surface.py` | Menus, combo lists, autocomplete lists: translucent + Acrylic, or opaque. |
| `scroll_reveal.py` | Horizontal scroll bars that only show on hover. |
| `main_window.py` | The note window (`MainWindow`): drag strip, note list, toolbar, editor. |
| `editor.py`, `editor_toolbar.py` | The rich-text editor (`NoteEditor`) and its toolbar. |
| `note_list.py` | Side panel: search, list, new/delete/export/import. |
| `settings_window.py` | Settings (non-modal, applies changes live). Fields come from `app/settings_schema.py`. |
| `data_dialog.py` | Data, Trash and Backups (still modal). |
| `custom_preset_dialog.py` | Create/edit a custom theme preset. |
| `equation_dialog.py` | The equation editor window (Visual / LaTeX modes). |
| `latex_line_edit.py` | The LaTeX-mode input with its autocomplete list. |
| `equation_palette.py` | The symbol list of the equation editor. |
| `equation_tools.py` | Controls shared by the equation window and the side panel: matrix size picker, matrix row/column and root-index buttons, the "invalid LaTeX" hint text. |
| `equation_session.py` | In-place equation editing in the note (mixed into `NoteEditor`): the live equation, keys/mouse/IME routing, write-back, the hidden text caret, the "invalid LaTeX" tooltip. |
| `equation_panel.py` | The side panel beside the note while an equation is live (symbols and tools); never takes keyboard focus; draggable by its title (place saved relative to the note), snaps back to the dock, closed/reopened with ✕ and Ctrl+Shift+S. |
| `equation_clipboard.py` | Copy/paste of equations (mixed into `NoteEditor`). |
| `image_export.py` | *Save as* SVG / PNG for equations and diagrams, and the sharp images the clipboard gets. One `ExportPicture` (SVG + size in the note) in, file or `QImage` out. |
| `inline_images.py` | Paints pictures and rendered equations inside the editor. |
| `tray.py` | Tray icon and menu. |
| `dialog_lifetime.py` | `run_modal()`: `exec()` then `deleteLater()` (stops dialogs leaking). |
| `../equations/wysiwyg/widget.py` | The visual equation editor widget (not in `ui/`, but part of the look). |
| `../app/window_group.py` | Hides/shows the note window together with its non-modal helper windows. |
| `../utils/win_backdrop.py` | The Win32 calls for Acrylic/Mica. |

## 2. How the look flows

```
Settings (app/settings.py)
   |  MainWindow.apply_settings  /  SettingsWindow._restyle (live preview of unsaved edits)
   v
Appearance.from_settings()  -->  appearance_manager().set(appearance)  -- changed(appearance) -->
   every ThemedWindowMixin window:  setStyleSheet(appearance.stylesheet)
                                    configure_backdrop(appearance.backdrop_config())
                                    on_appearance_changed(appearance)   # hook for hand-drawn parts
```

* `Appearance` holds the resolved colour palette (`theme` dict), `window_opacity`,
  `background_style` (`solid | acrylic | mica`) and `corner_radius`. It is frozen, so `set()` can
  skip identical values, and its `.stylesheet` is built once and cached.
* Windows never pass themes to each other. A window opened later simply reads
  `appearance_manager().current` in `init_themed()`.
* `Appearance.stylesheet` checks itself: if Qt cannot parse the QSS (Qt then silently drops the
  WHOLE sheet) it rebuilds it without the image-based marks and logs a warning.
* Hand-drawn widgets (the visual equation editor, the symbol palette) cannot use QSS; they get
  their colours in `on_appearance_changed` (see `EquationDialog`).

## 3. Windows

* **Any new window**: subclass `ThemedDialog`, put widgets in `self.body_layout()`. Nothing else.
  It paints the shared background, follows the appearance live and gets the Acrylic effect.
  Show it with `show()` (non-modal) where you can; modal ones use `run_modal(dialog)`.
* **Message boxes**: use `ui.message_box` (`warning(parent, title, text)` ...), never `QMessageBox`.
  Native boxes are only left in `app/application.py` (they run before any window exists) and
  `main.py`.
* **Plain `QDialog` / `QInputDialog` / `QColorDialog`** inherit the stylesheet from their parent
  and get an opaque `bg` background (the transparent rule is scoped to
  `QDialog[themedWindow="true"]`). They work, but they are not part of the look. `QColorDialog`
  stays opaque on purpose; a picker or any custom dialog should be a `ThemedDialog`.
* **`MainWindow`** is frameless, `Tool` (off the taskbar) and always on top. Its editor column is
  toolbar, a 1 px divider (`QFrame#toolbarDivider`, edge to edge), then the editor.
* **`WindowGroup`** (`app/window_group.py`) hides/shows the note window with its non-modal helper
  windows. Only non-modal windows may join (hiding a modal one ends `exec()` and rejects it).

## 4. Backdrop (`backdrop.py`, `utils/win_backdrop.py`)

* `solid`: the window paints its background colour with alpha = window opacity.
* `acrylic`: Windows blurs what is behind. Done with `SetWindowCompositionAttribute`; the tint alpha
  is the window opacity. Needs a Qt translucent window (`WA_TranslucentBackground`). The window is
  clipped with a rounded mask. Acrylic paints alpha 1, never 0: fully transparent pixels of a
  layered window let clicks through.
* `mica`: DWM system backdrop, needs a NON-translucent window. **Still broken** (note and equation
  windows go black). Left alone on purpose.
* Never use `setWindowOpacity`: it fades text and makes the window layered, which breaks both effects.
  Opacity is the background alpha only.
* Changing `WA_TranslucentBackground` recreates the native window. `BackdropMixin` re-shows a
  visible window and re-applies the effect on `WinIdChange`.
* If the effect fails the window falls back to the plain translucent look.

## 5. The stylesheet (`theme.py`)

`build_stylesheet(theme, transparent_surfaces=True, images=True)` returns one QSS for every window.

* **Translucent controls.** On a window that shows its backdrop, controls use `with_alpha(sec_bg, N)`:
  `BUTTON_ALPHA=105`, `BUTTON_HOVER_ALPHA=175`, `FIELD_ALPHA=125`, `SURFACE_ALPHA=55`. In QSS a
  `:hover` background REPLACES the fill instead of overlaying it, so hover states are a separate,
  more opaque `rgba`. `surface_overrides()` makes `QTextEdit`/`QListWidget`/`QSplitter` transparent
  so the backdrop shows through the big surfaces.
* **Pop-up rules** (`QMenu`, `QComboBox QAbstractItemView`, `QListWidget#popupList`): opaque by
  default, `[popupBlur="true"]` uses `POPUP_FILL_ALPHA` (140). Hover/selected rows are solid blends
  made with `over(sec_bg, hover_bg)`, because a translucent row would show the desktop through.
* **Check boxes, radio buttons, spin-box and combo arrows** are styled with images: QSS can only
  show a tick/dot/chevron from a file, so `_indicator_image()` draws small PNGs (plus `@2x`) with
  QPainter into `<temp>/quick_notes_ui/` once per colour. Image URLs are quoted (paths with spaces).
  If an image cannot be written the rule is skipped (box and fill still show).
* **Horizontal scroll bar** states are `QScrollBar[reveal="off|dim|on"]` (see section 7).
* **Alpha constants to tune** (never tuned on a real Windows screen): the four control alphas,
  `POPUP_FILL_ALPHA=140`, `POPUP_TINT_ALPHA=120`, `EDITOR_ALPHA=200`.
* `to_qcolor()` reads `rgba()` strings (QColor cannot); `with_alpha()` returns `rgba(r,g,b,a)`;
  `over(base, overlay, alpha)` blends a translucent colour onto a base.
* **Do not** put a rule at the end of the sheet that Qt may not parse; run the tests (a
  parse failure is detected by `stylesheet_parses`).

## 6. Pop-ups (`popup_surface.py`)

Menus, the list a `QComboBox` opens and the autocomplete lists are separate top-level windows.
Left alone they are opaque and only paint inside their rounded border (black corners on Windows),
and a list with a transparent fill is entirely black.

One application-wide event filter (installed by `ThemedWindowMixin.init_themed`) handles them:

1. **Polish** (before the native window exists): for every `QMenu`, `QComboBoxPrivateContainer`
   and widget marked with `mark_popup()` that uses the app stylesheet: frameless, no drop shadow,
   `WA_TranslucentBackground`, and the property `popupBlur` = "can Acrylic be used here".
2. **Show**: apply Acrylic (`POPUP_TINT_ALPHA`, tint = `secondary_background`) and a rounded mask.
   If that fails the pop-up flips to `popupBlur=false` and becomes opaque.
3. **Resize**: refresh the mask.

Pop-ups ignore the window-opacity setting on purpose: blurred with a small see-through, or opaque.
Without Acrylic (non-Windows, old Windows) everything is opaque. Every pop-up logs
`Pop-up <class> (<name>): blur=...` at INFO.

**Own pop-up widget** (a top-level list or frame): set `objectName("popupList")` for the list look,
set its window flags first, then `mark_popup(widget)`. See `LatexLineEdit` and
`equations/wysiwyg/widget.py::_CompletionPopup`.

Unstyled pop-ups (a `QMenu` with no parent and no stylesheet) are left native. The tray menu is
given the app stylesheet explicitly in `tray.py`.

## 7. Scrolling

* `scroll_reveal.py`: an application-wide filter finds every horizontal `QScrollBar` when it is
  first styled and attaches a `_Revealer`. The handle is invisible until the pointer comes within
  `NEAR_PX` (36 px) of the bar itself (or the bar is used / scrolled / dragged), then fades out
  ~0.45 s after the pointer moves away; being elsewhere over the scroll area does not show it. The
  check runs on Qt's hover events (the area, its viewport and the bar get `WA_Hover`), never on
  a repeating timer (a repeating timer per bar crashed Qt's timer dispatch in a long test run);
  `_pointer_position()` is a function of its own so tests can move the pointer. The revealer must
  not store the scroll area: a reference cycle through Qt objects crashed Python's garbage collector.
  States `on` / `dim` / `off` are the dynamic property `reveal`, styled in `theme.py`. The bar still
  reserves its thin strip when hidden. Slots are connected with lambdas: PySide could not resolve
  the bound methods of that QObject (`Slot '_Revealer::' not found`).
* **Visual equation editor** (`equations/wysiwyg/widget.py`): not a scroll area, so it scrolls by
  hand. `_scroll_x` shifts the draw origin (`_draw_origin`), which drawing, caret and mouse
  mapping all go through. Its own horizontal `QScrollBar` appears when the equation is wider than
  the box, follows the caret, and the wheel scrolls it. The content width is the larger of the
  vector width and the layout's width (the caret is placed from the layout).
* **LaTeX-mode preview** sits in a `QScrollArea` (both directions).

## 8. Editor side, in short

* `NoteEditor` is a `QTextEdit`; its viewport is transparent so the backdrop shows. Equations and
  pictures are inline images painted by `InlineImageHandler` (`inline_images.py`) at device pixel
  ratio. Equation size follows Settings unless an equation was resized on its own.
* `EquationDialog` has two modes (Visual: `WysiwygEquationEditor`; LaTeX: `LatexLineEdit` + preview).
  It hands back one LaTeX string; RaTeX (a Windows DLL) is the only thing that renders LaTeX.
  The visual editor's field is `EDITOR_ALPHA` (200) see-through.
* Context menus are built by `NoteEditor.build_context_menu` (shown by `contextMenuEvent`) and are ordinary `QMenu`s (so they get the
  pop-up treatment).

## 9. Recipes

* **Add a window**: `class Foo(ThemedDialog)`, widgets into `body_layout()`. Hand-painted parts:
  override `on_appearance_changed(appearance)` (it can run during construction: guard widgets that
  do not exist yet).
* **Change how a control looks**: edit `_build_stylesheet` in `theme.py`; run
  `tests/test_appearance_system.py`.
* **Add a pop-up list**: see section 6.
* **Something looks black on Windows**: it is almost always a top-level window that is not themed
  (a plain dialog, a new pop-up) or a pop-up with a transparent fill. Check the log for
  `Pop-up ...` lines and `Window backdrop (...)` lines.
* **A new build "did not change anything"**: a second launch only brings the already-running copy
  forward. Since update 6 the launcher warns when that copy is a different build
  (`utils/build_info.py`; raise `BUILD_NUMBER` with every shipped build).

## 10. Testing

`pip install PySide6 pytest pypdf typst`, then from the project root
`QT_QPA_PLATFORM=offscreen python -m pytest -q`. Baseline: 591 passed, 137 skipped (the skips need
the Windows RaTeX DLL). The process may segfault at exit under offscreen Qt.

`tests/test_appearance_system.py` covers the look system. Offscreen tests can check properties and
read pixels from `widget.grab()` (a translucent window keeps its alpha), but they cannot show
Acrylic. To eyeball offscreen, grab a window onto a checkerboard.

**Needs a real Windows check** (nothing here ran on Windows): pop-up Acrylic (flicker, corners,
screen edges, editor right-click menus, combo lists, both autocomplete lists), the alpha constants
over real Acrylic, hover scroll bars, the Mica style, the backup picker.
