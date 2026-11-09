# resources/icons/

One `<name>.svg` per button. Drop a file in with the right name and that button shows it from the
next start; a missing file leaves the button's text label (`B`, `I`, `⚙` ...), so you can draw them
one at a time.

**How to draw them**

* Canvas `viewBox="0 0 24 24"`, no fixed `width`/`height` needed.
* Use `currentColor` for every stroke and fill (`stroke="currentColor"`, `fill="currentColor"`).
  The app swaps it for the theme's text colour, so one file works in light, dark and custom themes
  and follows Settings live. Do not hard-code colours.
* Line icons: a stroke of about 1.75 to 2 with round caps and joins looks right at 16 px.
* Keep about 2 px of empty margin inside the canvas.
* A disabled button shows the same drawing dimmed; nothing to draw for that.

**Names the app asks for**

| Name | Where |
|---|---|
| `browse` | title bar: note list |
| `settings` | title bar: Settings |
| `hide` | title bar: hide the window |
| `bold` `italic` `underline` `strike` | formatting toolbar |
| `bullet` `numbered` `checkbox` | lists |
| `code` | code format |
| `size-up` `size-down` | text size |
| `font` | cycle font |
| `align-left` `align-center` `align-right` | paragraph alignment |
| `text-color` | text colour menu |
| `link` | insert link |
| `insert` | the Insert menu (Image, Chemistry diagram, ...) |
| `equation` | insert equation |
| `table` | the Table entry of the Insert menu |
| `help` | equation editor: shortcut list |
| `matrix` | equation editor: insert matrix |
| `row-add` `row-remove` `col-add` `col-remove` | equation editor: matrix row / column tools |

Try a set without copying it in: set the environment variable `QUICK_NOTES_ICON_DIR` to a folder.
