# Inline equation editing: plan (v2, painted in the note, no overlay)

Status (25 Oct 2026): all seven steps are built and tested on Linux (774 tests pass without the engine, 1044 with it; the 2 known engine-bridge failures are unchanged). Windows hand check still to do (list at the end).
Delivered as one patch, `inline-equation-editing.patch`, against build 6 (it contains everything, steps 1-7 and the three fixes below). Apply from the project root with
`git apply --ignore-whitespace --whitespace=nowarn inline-equation-editing.patch` (it reverses with `-R`).

| Step | State |
|---|---|
| 1 Extract `EquationCanvas` (`equations/wysiwyg/canvas.py`) | done |
| 2 Inline object paints the live canvas (`ui/inline_images.py`) | done |
| 3 Session in the note editor (`ui/equation_session.py`): click in, keys/mouse/IME, write-back, one undo step, autosave | done |
| 4 Arrow keys in and out (right-to-left aware), Up/Down, Ctrl+Shift+E in place, Ctrl+= / Ctrl+- while editing | done |
| 5 Safety: flush on save / hide / focus loss / note switch | done (built into step 3) |
| 6 Side panel for symbols and tools (`ui/equation_panel.py`, shared controls in `ui/equation_tools.py`) | done |
| 7 Polish: editing outline, invalid-LaTeX hint, a Settings switch for in-place editing, doc updates | done |

### Fixed after the first Windows test (25 Oct 2026)

1. **`QTextCursor::setPosition: Position 'N' out of range` on the console.** `InlineImageHandler.equation_format_at` asked Qt about the character after an equation that ends the note, which does not exist. It now answers "no" for any position outside the document; the session also ends quietly if the note changes under it. Tests: `tests/test_inline_equation_robustness.py` (they listen to Qt's own message stream and failed before the fix).
2. **Two carets while editing.** The note's text caret was hidden with `setCursorWidth(0)`, but at fractional display scaling (125 %, 150 %) Qt draws a zero-width caret as a one-pixel hairline. The caret is now hidden by telling the text control it lost focus while the widget keeps the real focus. Tests: `tests/caret_ink.py` and `tests/test_inline_equation_caret.py` render at fractional scale and count caret pixels (they failed on the old mechanism).
3. **Minus sign cannot be deleted** in `\Delta \;d \;= \;\sqrt{(x_{2}-x_{1})^{2}+...}`. An old bug, present in the original zip too, not a refactor regression: the caret after `-` is also "the start of the `x` in `x_{1}`", and Backspace ran "unwrap this script", which rewrote the text to itself. Backspace at the start of a script base now acts on what precedes the whole script; the same rule was fixed for matrix edges and brace-less groups, and Delete mirrors it. Tests: `tests/wysiwyg/test_dead_keys.py` (89 cases incl. the exact formula; a corpus-wide rule "every caret stop gets somewhere with Backspace and Delete").

Written against build 6 of the code. Tested on Linux only; Windows needs a hand check (display scaling, IME, caret look). Replaces v1, which used a widget laid over the equation; that was dropped because an overlay has to be kept in step with the text by hand (scroll, reflow, resize) and splits focus between two owners.

## The idea in one paragraph

Equations stay what they are today: a one-character inline object in the note, painted as a cached SVG. When the caret **enters** one equation, that single object switches from "paint the SVG" to "paint the live editor": the same SVG plus caret, selection and empty-slot boxes, drawn by the object itself in the exact slot the text reserved for it. The note editor keeps keyboard focus the whole time and passes keys, clicks and input-method text to the equation's model while it is active. When the caret **leaves**, the result is written back in one step and the live state is dropped. The symbols and tools live in a side panel that appears while an equation is being edited.

## Why this is the right shape

* **Cannot drift.** The live equation is drawn inside the rectangle Qt gives the object (`drawObject`), so it is always exactly where the text put it: scrolling, reflow, window moves and resizes are handled by Qt, not by us.
* **One focus owner.** The note never loses focus. Arrow keys at the edge of the equation simply move the note's own text cursor. No hand-offs, no second widget to activate.
* **Lazy by construction.** A resting equation costs one cached SVG paint (about 2 ms warm), as now. A live one adds a layout pass of 0.1 to 0.4 ms per key. Only one equation is ever live, so a note with 200 equations costs the same as one with 1.
* **One copy of the editor logic.** The drawing and input handling now inside the popup's widget are extracted into one reusable piece that both the popup and the note use. No duplicate to keep in sync, which is the point of avoiding the shortcut.
* **One undo step.** The note's document changes only when you leave the equation. Ctrl+Z in the note undoes the whole edit; inside the equation, Ctrl+Z uses the equation's own undo.

## How it behaves

| You do | What happens |
|---|---|
| Click an equation | It becomes editable, caret where you clicked. Same size, no jump. |
| Arrow Right just before an equation (or Left just after) | Enters it, caret at its start (or end). |
| Arrow past the first or last position inside it | Leaves it; the note's cursor is right beside it. |
| Esc or Ctrl+Enter | Done: leaves and keeps the edit. Ctrl+Z reverts it. |
| Click elsewhere, switch notes, hide the window | Same as done. Typing is never lost. |
| Enter inside an equation | New line in the equation (as in the popup). |
| `\`, `/`, `^`, `_`, `sqrt`, Tab in a matrix | Exactly as in the popup; the completion list opens under the caret. |
| Leave an empty equation | It is removed. |
| Leave with invalid LaTeX | Kept as typed, shown with the existing red "equation error" box; re-enter to fix. Same philosophy as today. |
| Ctrl+= / Ctrl+- while editing | Resizes this equation, as for resting ones. |
| Ctrl+Shift+E | Inserts an empty equation at the caret and starts editing it (selected text is converted, as now). |
| Double-click | Selects the slot/word inside the live equation. The popup stays reachable via right-click "Edit in window..." and a button on the side panel for long multi-line work. |

## How it works inside

### 1. Extract the reusable editor piece (`equations/wysiwyg/canvas.py`, new)

`EquationCanvas` is a plain object (not a widget) holding the `EditorModel` plus everything `widget.py` does that is not "being a window": em-to-pixel mapping, `paint(painter, rect, focused)`, `handle_key(event) -> bool`, `press/move/release/double_click(local_point)`, copy and paste, input-method commit, completion state, caret blink state. It talks to its host through a few callbacks (`request_update(rect)`, `caret_rect_changed`, `exit_requested(direction)`, `done`, `cancelled`).

`WysiwygEquationEditor` becomes a thin widget around it (scroll bar, focus, Qt event forwarding). The popup keeps working and now shares the code. This step is a pure refactor: the existing `tests/wysiwyg` and `test_equation_dialog.py` must pass unchanged before anything else is built.

### 2. The note's inline object learns an "active" state (`ui/inline_images.py`)

* `InlineImageHandler.set_active(position, canvas)`.
* `intrinsicSize` for the active position returns the canvas's live size; every other equation is untouched.
* `drawObject` for the active position calls `canvas.paint(painter, rect, focused=True)` instead of the plain SVG draw, and records the rect it was given.
* After each change the note calls `document.markContentsDirty(pos, 1)`, so the text around it reflows as a fraction grows or a second line appears.

### 3. The session in the note editor (`ui/equation_session.py`, new, used by `ui/editor.py`)

While a session is active the note editor:
* routes `keyPressEvent`, mouse press/move/release, double-click and input-method events to the canvas first. A mouse position is mapped using the rect `drawObject` last painted, the same rect the visuals came from, so clicks and drawing cannot disagree;
* hides its own text caret (cursor width 0) and runs one blink timer that repaints just that rectangle;
* places the completion list under the canvas's caret, converted from the recorded rect to screen coordinates;
* on `exit_requested(-1 or +1)` ends the session and puts the note's cursor just before or after the equation; on `done` or click-away it ends the session and writes back through the existing `_replace_equation_at_cursor` (which keeps the equation's size).

Keys the equation does not use (Ctrl+B and so on) fall through to the note unchanged.

### 4. Never lose edits

Three things flush the session without ending it: `to_html()` (autosave and switching notes), the window being hidden, and the window losing focus. Repeated flushes of one session are merged into one undo step (`joinPreviousEditBlock`).

## The side panel (symbols and tools)

A small themed panel docked against the note window (right side; left if there is no room), shown only while an equation is being edited. It is the existing `SymbolPalette` (favourites with separators, all symbols with search, "My templates") plus the buttons now in the popup's top row: matrix size picker, matrix row/column tools (only while the caret is in a matrix), root index, and "Open in window".

Why a side panel rather than a toolbar or menu on the equation: the note window is small and an equation sits in the middle of text, so anything attached to it would cover text and jump as it grows; and the symbol list is large (search, drag to favourites), which needs real space. Keyboard users never need it, since `\` plus a name inserts anything.

* Appears when an equation goes live (if the "symbols open" setting is on; its ✕ turns that setting off, Settings → Equations → "Show the symbol panel" turns it on), disappears when the session ends; moving straight to another equation does not flicker it.
* Never takes focus, so the note keeps the keyboard. Clicking a symbol inserts it into the live equation.
* A normal `WindowGroup` member, so hiding the note hides it.
* Built the first time it is needed, then reused.
* Same favourites, templates and collapsed-state settings as today: nothing to migrate.

As built: no search box in the panel (it would need the keyboard); the "All symbols" list narrows as `\name` is typed in the equation. Docks right of the note, left if there is no room; re-docks when the note moves or resizes; hides with the note (`WindowGroup`). Every control has no focus policy, and if the OS activates the panel anyway the keyboard is handed straight back to the note.

## What stays the same

Storage format (`equation://v2/...`), the RaTeX bridge and all Rust, PDF export, clipboard, A+/A-, Settings. Without the engine, equations stay placeholders and editing falls back to the popup's LaTeX mode.

## Build order (each step shippable and testable)

1. **Extract `EquationCanvas`.** Pure refactor, popup unchanged, existing tests are the safety net.
2. **Active state in the image handler.** Live size, live painting, recorded rect, reflow. Tested offscreen: painted rect equals reserved rect after every edit.
3. **Session in the note editor.** Click to enter, key/mouse/IME routing, hidden text caret, blink, write-back as one undo step, Esc and click-away.
4. **Keyboard in and out.** Arrows across the boundary, Ctrl+Shift+E starting an empty live equation, delete-if-empty, A+/A- while live.
5. **Safety.** Flush on `to_html`, hide, focus loss, note switch; session ends cleanly if the note's content changes under it.
6. **Side panel.**
7. **Polish.** Subtle editing outline, invalid-LaTeX hint, popup demoted to "Edit in window...".

## Risks

| Risk | Plan |
|---|---|
| The refactor breaks the popup | Step 1 changes no behaviour and must keep every existing test green before step 2 starts. |
| Input method (IME) and the completion list live in the note editor now | Routed explicitly in step 3; tested with simulated commits; checked by hand on Windows. |
| Reflow while typing feels jumpy | Only the one object is marked dirty; measure with `dev_tools/notes-app-perf-kit`. |
| Caret blink repaints too much | Repaint only the object's rectangle, not the viewport. |
| Only verifiable on Linux here | Windows is the target. I will list exactly what to try there: caret position, display scaling, IME, the side panel with Acrylic. |

## Decisions made for you (easy to change)

* Esc **keeps** the edit (undo reverts), unlike the popup where Esc cancels.
* Single click edits; selecting a whole equation as an object is Shift+Arrow or the right-click menu.
* The side panel is the home for symbols; the popup stays as an escape hatch, not removed.
* Settings → Equations → "Edit equations in the note" (on by default) switches in-place editing off; equations then open in the window as before.
* The editing outline is a thin rounded line in the accent colour; invalid LaTeX shows a tooltip over the equation ("This LaTeX is not valid yet; the last valid version is shown.") as well as the existing red underline.

## Windows hand check

Caret: only one caret visible while editing, at 100 %, 125 %, 150 % display scaling · panel docks right (and left near the screen edge), looks right with Acrylic, never takes the keyboard (click a symbol, keep typing) · IME text in an equation · Backspace/Delete around subscripts, exponents, matrices, `\sum` · "Edit in window..." · invalid LaTeX tooltip · outline colour follows the accent · Settings switches (in-place editing, symbol panel).

## Not in this plan

Typing `$` to start an equation, deleting the old popup once inline editing has proven itself, and removing the leftover two-editor modules.
