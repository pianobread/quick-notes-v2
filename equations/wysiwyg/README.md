# WYSIWYG equation editor

`WysiwygEquationEditor(QWidget)`: click in rendered math, place a caret, type,
edit structurally. No web view. It renders through the existing cached vector
pipeline (`equation_vector`) and draws caret / selection on top using the box
tree from the forked RaTeX bridge (`ratex_layout_json`).

```python
from equations.wysiwyg import WysiwygEquationEditor
ed = WysiwygEquationEditor(latex=r"\frac{a}{b}")
ed.latexChanged.connect(print)      # also: caretMoved, editingFinished, cancelled, renderFailed
ed.set_latex("x^2");  ed.latex()
```

## Modules

| file | role (Qt-free unless noted) |
|---|---|
| `layout.py` | `parse_layout(json) -> LayoutDoc/LayoutNode` (the box tree) |
| `structure.py` | slots, items, caret stops, hit-testing, selection, vertical moves |
| `editing.py` | pure text edits: typing rules, structural Backspace/Delete |
| `model.py` | `EditorModel`: text, caret/selection, undo, last-good layout, placeholders |
| `symbols.py` | `\alpha`-style completion table |
| `fake_layout.py` | pure-Python stand-in for the engine (tests only) |
| `canvas.py` | `EquationCanvas` (Qt, not a widget): owns the model; geometry, painting, keys, mouse positions, completion list, caret blink. Shared by every host |
| `widget.py` | the equation window's editor: a thin host around the canvas (frame, margins, scroll bar, focus, Qt event forwarding) |

## Behaviour

`/` fraction (wraps the operand to the left, or the selection) · `^` `_` scripts ·
`sqrt` -> `\sqrt{}` · `\alp` + Tab/Enter completes · extra consecutive spaces -> `\;` ·
arrows walk the structure, Up/Down move between numerator/denominator, Home/End
stay in the current slot · Backspace/Delete remove empty structures and unwrap
others (never a dead key: at a script's base they act on what precedes the whole script; see `tests/wysiwyg/test_dead_keys.py`) · invalid LaTeX never raises: the last good render stays, `stale` is set and
edits degrade to plain text until the text is valid again.

## Tests and demo

    QT_QPA_PLATFORM=offscreen python -m pytest tests/wysiwyg

* Behaviour tests run against **both** `FakeLayout` and the real engine; real-engine
  tests skip unless a bridge built for this platform is found (`QUICK_NOTES_RATEX_DLL`,
  or `native/ratex_bridge/target/release`).
* `fixtures/samples.jsonl` is real `layout_dump` output.
* If `equations/resources.py` is not importable, `tests/wysiwyg/resources_stub.py`
  provides a stand-in for the widget tests.

Demo (Windows, real DLL): `python demo\wysiwyg_demo.py [LATEX] [--dll PATH] [--selftest]`.
