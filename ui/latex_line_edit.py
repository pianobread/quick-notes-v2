"""The basic equation editor's input field: a ``QLineEdit`` with a few
VS Code-style conveniences for typing LaTeX.

* typing ``\\`` opens a command suggestion list that narrows as you type
  (Up/Down to move, Enter/Tab to accept, Escape to dismiss);
* typing ``{``, ``(`` or ``[`` inserts the closer too, typing the closer
  steps over it, and Backspace inside an auto-inserted empty pair removes both;
* Ctrl+Right / Ctrl+Left jump across matching brackets (anything else falls
  back to the normal word-by-word movement).

The text itself is never parsed or rewritten; see ``equations.latex_editing``
for the (Qt-free) rules.
"""
from __future__ import annotations

from typing import Set

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractItemView, QLineEdit, QListWidget

from equations import latex_editing as editing
from ui.popup_surface import mark_popup

_VISIBLE_ROWS = 8


class LatexLineEdit(QLineEdit):
    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self._auto_closers: Set[int] = set()  # indices of auto-inserted closers
        self._last_text = self.text()

        # A tool-tip style window never takes focus, so typing keeps going
        # into the line edit while the list is open.
        self._popup = QListWidget(self)
        self._popup.setWindowFlags(Qt.WindowType.ToolTip)
        self._popup.setObjectName("popupList")      # styled by ui/theme.py
        mark_popup(self._popup)                      # Acrylic or opaque, never black
        self._popup.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._popup.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._popup.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._popup.itemClicked.connect(lambda _item: self._accept_suggestion())

        self.textChanged.connect(self._on_text_changed)
        self.textEdited.connect(lambda _text: self._refresh_popup(open_if_closed=True))
        self.cursorPositionChanged.connect(lambda *_: self._refresh_popup(open_if_closed=False))

    # -- popup ---------------------------------------------------------------

    def popup_visible(self) -> bool:
        return self._popup.isVisible()

    def popup_items(self) -> list:
        return [self._popup.item(i).text() for i in range(self._popup.count())]

    def _refresh_popup(self, open_if_closed: bool) -> None:
        if self.hasSelectedText() or (not open_if_closed and not self._popup.isVisible()):
            self._hide_popup()
            return
        found = editing.command_prefix(self.text(), self.cursorPosition())
        suggestions = editing.suggest_commands(found[1]) if found else []
        if not suggestions:
            self._hide_popup()
            return
        self._popup.clear()
        self._popup.addItems(suggestions)
        self._popup.setCurrentRow(0)
        rows = min(len(suggestions), _VISIBLE_ROWS)
        width = self._popup.sizeHintForColumn(0) + 2 * self._popup.frameWidth() + 24
        self._popup.resize(
            max(width, 140), rows * self._popup.sizeHintForRow(0) + 2 * self._popup.frameWidth()
        )
        rect = self.cursorRect()
        self._popup.move(self.mapToGlobal(QPoint(rect.left(), self.height())))
        self._popup.show()

    def _hide_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()

    def _accept_suggestion(self) -> None:
        item = self._popup.currentItem()
        if item is None:
            return
        text, cursor = self.text(), self.cursorPosition()
        found = editing.command_prefix(text, cursor)
        self._hide_popup()
        if found is None:
            return
        self.setSelection(found[0], cursor - found[0])
        self.insert(item.text())  # replaces the selection; keeps undo history
        self._hide_popup()

    def _move_suggestion(self, step: int) -> None:
        count = self._popup.count()
        self._popup.setCurrentRow((self._popup.currentRow() + step) % count)

    # -- auto-inserted bracket bookkeeping -------------------------------------

    def _on_text_changed(self, text: str) -> None:
        self._auto_closers = editing.shift_positions(self._auto_closers, self._last_text, text)
        self._last_text = text

    # -- keyboard -------------------------------------------------------------

    def event(self, event) -> bool:
        # Qt turns Tab into "focus next widget" before keyPressEvent runs, so
        # accepting a suggestion with Tab has to be caught here.
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Tab
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and self._popup.isVisible()
        ):
            self._accept_suggestion()
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._popup.isVisible() and self._handle_popup_key(event):
            return
        if self._handle_bracket_navigation(event) or self._handle_brackets(event):
            return
        super().keyPressEvent(event)

    def _handle_popup_key(self, event: QKeyEvent) -> bool:
        key = event.key()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._accept_suggestion()
        elif key == Qt.Key.Key_Escape:
            self._hide_popup()
        elif key == Qt.Key.Key_Down:
            self._move_suggestion(1)
        elif key == Qt.Key.Key_Up:
            self._move_suggestion(-1)
        else:
            return False
        event.accept()
        return True

    def _handle_bracket_navigation(self, event: QKeyEvent) -> bool:
        if event.modifiers() != Qt.KeyboardModifier.ControlModifier:
            return False  # Shift+Ctrl (select by word) etc. stay untouched
        if event.key() == Qt.Key.Key_Right:
            direction = 1
        elif event.key() == Qt.Key.Key_Left:
            direction = -1
        else:
            return False
        target = editing.bracket_jump(self.text(), self.cursorPosition(), direction)
        if target is None:
            return False
        self.deselect()
        self.setCursorPosition(target)
        event.accept()
        return True

    def _handle_brackets(self, event: QKeyEvent) -> bool:
        if self.isReadOnly():
            return False
        modifiers = event.modifiers()
        # Ctrl on its own is a shortcut; Ctrl+Alt is how AltGr layouts type { [ ( .
        if modifiers & Qt.KeyboardModifier.ControlModifier and not modifiers & Qt.KeyboardModifier.AltModifier:
            return False
        text, cursor = self.text(), self.cursorPosition()
        char = event.text()

        if event.key() == Qt.Key.Key_Backspace and not self.hasSelectedText():
            if editing.can_delete_pair(text, cursor, self._auto_closers):
                self.setSelection(cursor - 1, 2)
                self.del_()
                event.accept()
                return True
            return False

        if len(char) != 1 or self.hasSelectedText():
            return False
        if editing.should_skip_closer(text, cursor, char):
            self.setCursorPosition(cursor + 1)
            event.accept()
            return True
        closer = editing.closer_to_insert(text, cursor, char)
        if closer is None:
            return False
        self.insert(char + closer)
        self.setCursorPosition(cursor + 1)
        self._auto_closers.add(cursor + 1)
        event.accept()
        return True

    # -- housekeeping ---------------------------------------------------------

    def focusOutEvent(self, event) -> None:
        self._hide_popup()
        super().focusOutEvent(event)

    def hideEvent(self, event) -> None:
        self._hide_popup()
        super().hideEvent(event)
