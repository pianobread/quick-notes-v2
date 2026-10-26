"""Editing an equation in place, inside the note.

``LiveEquationMixin`` is the part of :class:`ui.editor.NoteEditor` that lets one equation at a
time be edited where it sits (step 3 of the inline-editing plan, ``docs/plans``).

How it fits together
--------------------
* The equation is still one object character in the note.  While it is *live*, the image
  handler (``ui/inline_images.py``) draws it with an :class:`EquationCanvas` -- the same
  editor the equation window uses -- in the slot the text reserved for it, and reports the
  canvas's size so the text around it reflows.  Nothing else changes: the other equations
  stay cached SVGs and no canvas exists for them.
* The note editor keeps keyboard focus the whole time.  While an equation is live it hands
  keys, mouse positions and input-method text to the canvas first, hides its own text caret
  (see ``_live_hide_text_caret``), and runs no second widget, so there is nothing to keep in step.
* The note's document only changes when the edit is **written back**: on leaving the
  equation, and (keeping it live) whenever the note is saved (``to_html``).  Every write of
  one session is merged into one undo step, so Ctrl+Z in the note undoes the whole edit.
  Inside the equation Ctrl+Z is the equation's own undo.
* An equation left empty is removed.  Invalid LaTeX is kept as typed (the equation shows the
  red "equation error" box, and the source stays editable), as everywhere else in the app.

Without the layout engine (not Windows, DLL missing) nothing here starts and the equation
window works as before.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QFocusEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit, QToolTip

from equations import model as equation_model
from equations import renderer
from equations.wysiwyg.canvas import EquationCanvas
from ui.equation_tools import INVALID_LATEX_HINT

logger = logging.getLogger(__name__)

_OBJECT_CHAR = "￼"


class LiveEquationMixin:
    """Mixed into ``NoteEditor`` (a ``QTextEdit`` that has ``_image_handler``)."""

    # -- set up ---------------------------------------------------------------

    def _init_live_equation(self) -> None:
        self._inline_equations_enabled = True
        self._live_layout_provider = None      # tests inject a fake layout engine
        self._live_canvas: Optional[EquationCanvas] = None
        self._live_written = ""                # the LaTeX the note holds for the live equation
        self._live_joined = False              # the session already made an undo step
        self._live_committing = False
        self._live_new_pristine = False        # inserted empty, nothing written yet: cancelling = undo
        self.verticalScrollBar().valueChanged.connect(self._live_reposition_popup)
        self.horizontalScrollBar().valueChanged.connect(self._live_reposition_popup)
        self._live_check_pending = False
        self.document().contentsChange.connect(self._live_document_changed)

    # -- public API -----------------------------------------------------------

    def set_inline_equation_editing(self, enabled: bool) -> None:
        """Turn editing in place on or off (off: equations open in their own window only)."""
        self._inline_equations_enabled = bool(enabled)
        if not enabled:
            self.end_equation_edit()

    def inline_equation_editing(self) -> bool:
        return self._inline_equations_enabled

    def live_equation_active(self) -> bool:
        return self._live_canvas is not None

    def live_equation_canvas(self) -> Optional[EquationCanvas]:
        return self._live_canvas

    def live_equation_position(self) -> Optional[int]:
        return self._image_handler.active_position() if self._live_canvas is not None else None

    def can_edit_equations_inline(self) -> bool:
        if not self._inline_equations_enabled:
            return False
        return self._live_layout_provider is not None or renderer.layout_available()

    def begin_equation_edit(self, position: int, point: Optional[QPointF] = None,
                            caret: Optional[str] = None) -> bool:
        """Make the equation whose object character is at ``position`` live.

        ``point`` (viewport coordinates) puts the caret where it was clicked and lets the click
        carry on as a drag; ``caret`` is ``"start"`` or ``"end"`` instead.  Returns False (and
        changes nothing) when it cannot, e.g. the layout engine is missing.
        """
        if not self.can_edit_equations_inline():
            return False
        document = self.document()
        fmt = self._image_handler.equation_format_at(document, position)
        resource = equation_model.decode_equation_uri(fmt.name()) if fmt is not None else None
        if resource is None:
            return False
        if self._live_canvas is not None and self.live_equation_position() == position:
            self._live_place_caret(point, caret)         # already live: just move the caret
            return True
        self.end_equation_edit()

        canvas = EquationCanvas(self.viewport(), latex=resource.latex,
                                layout_provider=self._live_layout_provider)
        prefs_favorites = getattr(self, "_equation_prefs", {}).get("favorites")
        if prefs_favorites is not None:
            canvas.set_favorites(prefs_favorites)
        canvas.set_global_mapper(self._live_to_global)
        canvas.set_focused(self.hasFocus())

        self._live_canvas = canvas
        self._live_written = resource.latex.strip()
        self._live_joined = False
        self._live_new_pristine = False
        self._image_handler.set_active(document, position, canvas)
        canvas.latexChanged.connect(self._live_latex_changed)
        canvas.caretMoved.connect(self._live_caret_moved)
        canvas.editingFinished.connect(self._live_done)
        canvas.cancelled.connect(self._live_done)
        canvas.exitRequested.connect(self._live_exit)

        cursor = QTextCursor(document)
        cursor.setPosition(position)
        self.setTextCursor(cursor)
        self._live_hide_text_caret()                     # the equation draws the only caret
        self.viewport().repaint()                        # paint once so its rectangle is known
        self._live_place_caret(point, caret)
        self.equation_session_changed.emit(True)
        return True

    def end_equation_edit(self, commit: bool = True, cursor: Optional[str] = None) -> None:
        """Leave the live equation: write the edit back (``commit``) and show the plain SVG.

        ``cursor`` puts the note's text cursor ``"after"`` or ``"before"`` the equation
        (Esc, arrow keys); None leaves it for the caller (a click puts it where it landed).
        """
        canvas = self._live_canvas
        if canvas is None:
            return
        position = self.live_equation_position()
        discard_new = bool(commit and self._live_new_pristine and not canvas.latex().strip())
        if commit and not discard_new:
            self._write_live_equation(final=True)
            position = self.live_equation_position()    # an emptied equation was removed
        self._live_canvas = None
        self._live_new_pristine = False
        self._image_handler.clear_active()
        for signal, slot in ((canvas.latexChanged, self._live_latex_changed),
                             (canvas.caretMoved, self._live_caret_moved),
                             (canvas.editingFinished, self._live_done),
                             (canvas.cancelled, self._live_done),
                             (canvas.exitRequested, self._live_exit)):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        canvas.set_focused(False)                        # also closes the \ list
        canvas.deleteLater()
        self._live_show_text_caret()
        self.equation_session_changed.emit(False)
        if discard_new and position is not None:
            self._discard_new_equation(position)
            cursor = None
        if cursor is not None and position is not None:
            target = QTextCursor(self.document())
            after = position + 1 if self._object_at(position) else position
            at = after if cursor == "after" else position
            target.setPosition(min(at, self.document().characterCount() - 1))
            self.setTextCursor(target)
            if self.currentCharFormat().isImageFormat():  # text typed next must not become an image
                self.setCurrentCharFormat(QTextCharFormat())
        self.viewport().update()

    # -- the note's own text caret ------------------------------------------------

    def _live_hide_text_caret(self) -> None:
        """Stop the note drawing its own caret while the equation draws one.

        ``setCursorWidth(0)`` is not enough: with a fractional display scale (125 %, 150 %, usual
        on Windows) Qt draws a caret of width 0 as a one-pixel hairline, and two carets blink
        side by side.  Qt's text control draws its caret only while it believes the widget has
        focus, so it is told it has none -- the widget itself keeps the keyboard, which is what
        the equation needs.  Real focus changes tell it again (``focusInEvent``), hence the
        re-check there.
        """
        QTextEdit.focusOutEvent(self, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.PopupFocusReason))

    def _live_show_text_caret(self) -> None:
        """The session is over: the note's caret comes back (if the note has the keyboard)."""
        if self.hasFocus():
            QTextEdit.focusInEvent(self, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.OtherFocusReason))

    def _discard_new_equation(self, position: int) -> None:
        """A new equation left empty: take back its insertion (restoring any text it replaced)."""
        document = self.document()
        if document.isUndoAvailable():
            document.undo()
            if not self._object_at(position):
                return
            document.redo()                              # that undid something else: remove it by hand
        cursor = QTextCursor(document)
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self.content_changed.emit()

    def edit_live_equation_in_window(self) -> None:
        """Hand the equation being edited to the equation window (long, many-line work).

        What was typed so far is written into the note first; the window then edits that
        equation and replaces it when it is accepted -- exactly as "Edit in Window..." does
        for a resting one.
        """
        position = self.live_equation_position()
        if self._live_canvas is None or position is None:
            return
        self.end_equation_edit()
        fmt = self._image_handler.equation_format_at(self.document(), position)
        resource = equation_model.decode_equation_uri(fmt.name()) if fmt is not None else None
        if resource is None:                              # it was empty and is gone: a fresh window
            self.open_equation_dialog()
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        self._open_equation_editor_for(resource, cursor)

    def flush_live_equation(self) -> None:
        """Write the edit so far into the note, keeping the equation live (saving, hiding)."""
        if self._live_canvas is not None:
            self._write_live_equation(final=False)

    # -- writing back ---------------------------------------------------------

    def _object_at(self, position: int) -> bool:
        return self._image_handler.equation_format_at(self.document(), position) is not None

    def _write_live_equation(self, final: bool) -> None:
        canvas = self._live_canvas
        position = self.live_equation_position()
        if canvas is None or position is None or self._live_committing:
            return
        if not self._object_at(position):                # the note changed under us: nothing to write to
            return
        latex = canvas.latex().strip()
        if not latex and not final:
            return                                       # cleared but still editing: keep what is saved
        if latex == self._live_written:
            if latex or not final:
                return
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        self._live_committing = True
        try:
            if self._live_joined:
                cursor.joinPreviousEditBlock()
            else:
                cursor.beginEditBlock()
            try:
                if latex:
                    self._replace_equation_at_cursor(cursor, latex, editor="advanced")
                else:                                    # emptied: an empty equation is nothing
                    cursor.removeSelectedText()
                    self.content_changed.emit()
            finally:
                cursor.endEditBlock()
            self._live_joined = True
            self._live_new_pristine = False
            self._live_written = latex
        finally:
            self._live_committing = False

    # -- a new equation, in place -----------------------------------------------

    def new_equation(self) -> None:
        """Start an equation at the cursor and edit it in place (Ctrl+Shift+E, the toolbar).

        Selected text becomes the equation's LaTeX (``$..$`` stripped).  Without the layout
        engine, or with something other than plain text selected, the equation window opens
        as before.
        """
        if not self.can_edit_equations_inline():
            self.open_equation_dialog()
            return
        cursor = self.textCursor()
        latex = ""
        if cursor.hasSelection():
            selected = cursor.selection().toPlainText().strip()
            if not selected or _OBJECT_CHAR in selected:
                self.open_equation_dialog()
                return
            from equations.latex_detect import extract_latex
            latex = extract_latex(selected) or selected
        self.setFocus()
        self.end_equation_edit()
        start = cursor.selectionStart()
        keep = self.currentCharFormat()
        cursor.beginEditBlock()
        cursor.insertImage(self._equation_format(equation_model.encode_equation_uri(latex, editor="advanced")))
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        if keep.isImageFormat():
            keep = QTextCharFormat()
        self.setCurrentCharFormat(keep)
        self.content_changed.emit()
        if self.begin_equation_edit(start, caret="end"):
            self._live_joined = True          # what is typed joins the insertion: one undo step
            self._live_new_pristine = True    # leaving it empty takes the insertion back

    # -- the note changing under the live equation -------------------------------

    def _live_document_changed(self, _position: int, _removed: int, _added: int) -> None:
        """Something other than our own write-back changed the note (undo, clear, a load).

        While an equation is live the note itself does not change (the edit lives in the canvas
        until it is written back), so any change here may have taken the equation away.  Check
        once the change is complete -- never inside it, Qt is still busy with the document.
        """
        if self._live_canvas is None or self._live_committing or self._live_check_pending:
            return
        self._live_check_pending = True
        QTimer.singleShot(0, self._live_check_still_there)

    def _live_check_still_there(self) -> None:
        self._live_check_pending = False
        position = self.live_equation_position()
        if self._live_canvas is not None and (position is None or not self._object_at(position)):
            self.end_equation_edit(commit=False)       # nothing left to write to: just let go

    # -- canvas signals -------------------------------------------------------

    def _live_latex_changed(self, _latex: str) -> None:
        # The note itself changes only on write-back, so tell the autosave there is work to do.
        self.content_changed.emit()

    def _live_caret_moved(self) -> None:
        QTimer.singleShot(0, self._ensure_live_caret_visible)

    def _live_done(self) -> None:
        self.end_equation_edit(cursor="after")

    def _live_exit(self, direction: int) -> None:
        """An arrow key ran off the end of the equation: the note's cursor takes over."""
        position = self.live_equation_position()
        rtl = False
        if position is not None:
            block = self.document().findBlock(position)
            rtl = block.textDirection() == Qt.LayoutDirection.RightToLeft
        # Left/Right are visual: in a right-to-left paragraph "left" is *after* the object.
        goes_after = (direction > 0) != rtl
        self.end_equation_edit(cursor="after" if goes_after else "before")

    # -- coordinates ----------------------------------------------------------

    def _live_scroll_offset(self) -> QPointF:
        return QPointF(self.horizontalScrollBar().value(), self.verticalScrollBar().value())

    def _live_to_document(self, point) -> QPointF:
        """A viewport position as a document position (what the canvas is laid out in)."""
        return QPointF(point) + self._live_scroll_offset()

    def _live_to_global(self, point: QPoint) -> QPoint:
        offset = self._live_scroll_offset()
        return self.viewport().mapToGlobal(QPoint(int(point.x() - offset.x()), int(point.y() - offset.y())))

    def _live_reposition_popup(self, _value: int = 0) -> None:
        if self._live_canvas is not None:
            self._live_canvas.reposition_popup()

    def _live_tooltip(self, event) -> bool:
        """Hovering the live equation while its LaTeX is not valid yet: say why it shows the old picture."""
        canvas = self._live_canvas
        if canvas is None or not canvas.model.stale or not self._live_contains(event.pos()):
            return False
        QToolTip.showText(event.globalPos(), INVALID_LATEX_HINT, self.viewport())
        return True

    def _live_contains(self, point) -> bool:
        """Is this viewport position on the live equation?"""
        if self._live_canvas is None:
            return False
        rect = self._image_handler.active_dirty_rect()
        return (not rect.isEmpty()) and rect.contains(self._live_to_document(point))

    def _live_place_caret(self, point, caret: Optional[str]) -> None:
        canvas = self._live_canvas
        if canvas is None:
            return
        if caret == "start":
            canvas.model.set_caret(0)
        elif caret == "end":
            canvas.model.set_caret(len(canvas.model.text))
        elif point is not None and not self._image_handler.active_rect().isEmpty():
            doc_point = self._live_to_document(point)
            canvas.press(doc_point.x(), doc_point.y())

    def _ensure_live_caret_visible(self) -> None:
        canvas = self._live_canvas
        if canvas is None:
            return
        caret = canvas.caret_rect_px()
        if caret is None or self._image_handler.active_rect().isEmpty():
            return
        view = self.viewport().rect()
        offset = self._live_scroll_offset()
        top, bottom = caret.top() - offset.y(), caret.bottom() - offset.y()
        left, right = caret.left() - offset.x(), caret.right() - offset.x()
        vbar, hbar = self.verticalScrollBar(), self.horizontalScrollBar()
        if top < 0:
            vbar.setValue(int(vbar.value() + top - 4))
        elif bottom > view.height():
            vbar.setValue(int(vbar.value() + bottom - view.height() + 4))
        if left < 0:
            hbar.setValue(int(hbar.value() + left - 4))
        elif right > view.width():
            hbar.setValue(int(hbar.value() + right - view.width() + 4))

    # -- events (called first by NoteEditor's own handlers) ---------------------

    def _live_key_press(self, event) -> bool:
        """Give a key to the live equation.  True: handled here, the note editor must stop."""
        canvas = self._live_canvas
        if canvas is None:
            return False
        key, mods = event.key(), event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier and not mods & Qt.KeyboardModifier.AltModifier:
            step = self._live_resize_step(key)
            if step:
                self._live_resize(step)             # Ctrl+= / Ctrl+-: this equation, like text
                event.accept()
                return True
        if canvas.handle_key(event):
            event.accept()
            return True
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and not mods & ~Qt.KeyboardModifier.KeypadModifier:
            # Up/Down off the top or bottom of the equation: carry on in the note's text.
            self.end_equation_edit(cursor="before" if key == Qt.Key.Key_Up else "after")
            return False
        event.ignore()               # not an equation key: let the window see it, but not the text
        return True

    def _live_resize_step(self, key) -> float:
        step = getattr(self, "_EQUATION_SIZE_STEP", 2.0)
        if key in (Qt.Key.Key_Equal, Qt.Key.Key_Plus, Qt.Key.Key_BracketRight):
            return step
        if key in (Qt.Key.Key_Minus, Qt.Key.Key_BracketLeft):
            return -step
        return 0.0

    def _live_resize(self, delta: float) -> None:
        position = self.live_equation_position()
        if self._live_canvas is None or position is None or not self._object_at(position):
            return
        self.flush_live_equation()                  # the saved size is worked out from the saved text
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        self._resize_equation(cursor, delta)        # also tells the live equation (sync_live_size)

    def sync_live_size(self) -> None:
        """The live equation's size setting changed in the note: follow it."""
        if self._live_canvas is not None:
            self._image_handler.sync_active_size()

    def _live_arrow_enter(self, event) -> bool:
        """Left/Right with the note's cursor right next to an equation walks into it."""
        if self._live_canvas is not None or not self.can_edit_equations_inline():
            return False
        key = event.key()
        if key not in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            return False
        if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return False                              # Shift extends the selection, Ctrl jumps words
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        probe = QTextCursor(cursor)
        direction = (QTextCursor.MoveOperation.Left if key == Qt.Key.Key_Left
                     else QTextCursor.MoveOperation.Right)
        if not probe.movePosition(direction) or probe.position() == cursor.position():
            return False
        position = min(cursor.position(), probe.position())    # the character it would step over
        if not self._object_at(position):
            return False
        # The maths always reads left to right, whatever the paragraph does: walking right steps in
        # at its left edge (the start), walking left at its right edge (the end).
        if self.begin_equation_edit(position, caret="start" if key == Qt.Key.Key_Right else "end"):
            event.accept()
            return True
        return False

    def _live_mouse_press(self, event) -> bool:
        if self._live_canvas is None:
            return False
        if event.button() == Qt.MouseButton.LeftButton and self._live_contains(event.position()):
            doc_point = self._live_to_document(event.position())
            self._live_canvas.press(doc_point.x(), doc_point.y(),
                                    extend=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
            return True
        self.end_equation_edit()     # a click anywhere else leaves the equation, then does its normal job
        return False

    def _live_mouse_move(self, event) -> bool:
        canvas = self._live_canvas
        if canvas is None or not canvas.is_dragging():
            return False
        if event.buttons() & Qt.MouseButton.LeftButton:
            doc_point = self._live_to_document(event.position())
            canvas.move_to(doc_point.x(), doc_point.y())
        event.accept()
        return True

    def _live_mouse_release(self, event) -> bool:
        canvas = self._live_canvas
        if canvas is None or not canvas.is_dragging():
            return False
        canvas.release()
        event.accept()
        return True

    def _live_mouse_double_click(self, event) -> bool:
        if self._live_canvas is None:
            return False
        if event.button() == Qt.MouseButton.LeftButton and self._live_contains(event.position()):
            doc_point = self._live_to_document(event.position())
            self._live_canvas.double_click(doc_point.x(), doc_point.y())
            event.accept()
            return True
        self.end_equation_edit()
        return False

    def _live_input_method(self, event) -> bool:
        if self._live_canvas is None:
            return False
        self._live_canvas.commit_text(event.commitString())
        event.accept()
        return True

    def _live_input_method_query(self, query):
        """Where the input method should put its candidate window: at the equation's caret."""
        canvas = self._live_canvas
        if canvas is None or query != Qt.InputMethodQuery.ImCursorRectangle:
            return None
        caret = canvas.caret_rect_px()
        if caret is None:
            return None
        offset = self._live_scroll_offset()
        return QRectF(caret).translated(-offset).toRect()

    def _live_focus_in(self) -> None:
        if self._live_canvas is not None:
            self._live_hide_text_caret()         # Qt just told its text control it has focus again
            self._live_canvas.set_focused(True)

    def _live_focus_out(self, reason) -> None:
        canvas = self._live_canvas
        if canvas is None:
            return
        canvas.set_focused(False, keep_popup=reason == Qt.FocusReason.PopupFocusReason)
        if reason not in (Qt.FocusReason.PopupFocusReason, Qt.FocusReason.ActiveWindowFocusReason):
            self.end_equation_edit()     # focus went to another control in this window
