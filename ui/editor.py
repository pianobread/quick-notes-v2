"""The note editor widget: a lightweight rich-text editor with support
for headings, lists, checkboxes, links, code spans, and rendered math
equations (spec sections 5-6).
"""
from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextListFormat
from PySide6.QtWidgets import QTextEdit

from ui.equations import CHECKBOX_CHECKED, CHECKBOX_UNCHECKED, render_equation_image

logger = logging.getLogger(__name__)


class NoteEditor(QTextEdit):
    """Rich-text editor for a single note.

    Kept intentionally close to a plain QTextEdit: formatting is applied
    directly to the current selection/cursor using Qt's built-in rich
    text model rather than a custom document format, so the widget stays
    simple and its HTML output round-trips cleanly through storage.
    """

    content_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(True)
        self.setFrameStyle(0)
        self.setTabChangesFocus(False)
        self.textChanged.connect(self.content_changed)

    # -- persistence helpers --------------------------------------------

    def to_html(self) -> str:
        return self.toHtml()

    def set_html(self, html: str) -> None:
        was_blocked = self.blockSignals(True)
        self.setHtml(html)
        self.blockSignals(was_blocked)
        self.moveCursor(QTextCursor.MoveOperation.End)

    # -- basic character formatting ---------------------------------------

    def toggle_bold(self) -> None:
        fmt = QTextCharFormat()
        current_weight = self.currentFont().weight()
        fmt.setFontWeight(
            QFont.Weight.Normal if current_weight > QFont.Weight.Normal else QFont.Weight.Bold
        )
        self._merge_char_format(fmt)

    def toggle_italic(self) -> None:
        fmt = QTextCharFormat()
        fmt.setFontItalic(not self.fontItalic())
        self._merge_char_format(fmt)

    def toggle_underline(self) -> None:
        fmt = QTextCharFormat()
        fmt.setFontUnderline(not self.fontUnderline())
        self._merge_char_format(fmt)

    def toggle_strikethrough(self) -> None:
        fmt = QTextCharFormat()
        fmt.setFontStrikeOut(not self.currentCharFormat().fontStrikeOut())
        self._merge_char_format(fmt)

    def toggle_code_format(self) -> None:
        fmt = QTextCharFormat()
        current = self.currentCharFormat()
        is_code = current.fontFamily() == "Consolas"
        if is_code:
            fmt.setFontFamily(self.font().family())
            fmt.setFontFixedPitch(False)
            fmt.clearBackground()
        else:
            fmt.setFontFamily("Consolas")
            fmt.setFontFixedPitch(True)
            fmt.setBackground(QColor(128, 128, 128, 60))
        self._merge_char_format(fmt)

    def set_heading(self, level: int) -> None:
        """level 0 = normal paragraph text, 1-3 = heading sizes."""
        cursor = self.textCursor()
        block_fmt = cursor.blockFormat()
        char_fmt = QTextCharFormat()
        sizes = {0: None, 1: 20, 2: 16, 3: 14}
        size = sizes.get(level)
        base_size = self.document().defaultFont().pointSize() or 11
        char_fmt.setFontPointSize(size if size else base_size)
        char_fmt.setFontWeight(
            QFont.Weight.Bold if level in (1, 2, 3) else QFont.Weight.Normal
        )
        cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
        cursor.mergeCharFormat(char_fmt)
        cursor.setBlockFormat(block_fmt)
        self.mergeCurrentCharFormat(char_fmt)

    def set_alignment(self, alignment: Qt.AlignmentFlag) -> None:
        self.setAlignment(alignment)

    def insert_link(self, url: str, text: str | None = None) -> None:
        cursor = self.textCursor()
        display_text = text or url
        fmt = QTextCharFormat()
        fmt.setAnchor(True)
        fmt.setAnchorHref(url)
        fmt.setForeground(QColor("#4c9ffe"))
        fmt.setFontUnderline(True)
        cursor.insertText(display_text, fmt)

    # -- lists -------------------------------------------------------------

    def toggle_bullet_list(self) -> None:
        self._toggle_list(QTextListFormat.Style.ListDisc)

    def toggle_numbered_list(self) -> None:
        self._toggle_list(QTextListFormat.Style.ListDecimal)

    def _toggle_list(self, style: QTextListFormat.Style) -> None:
        cursor = self.textCursor()
        current_list = cursor.currentList()
        cursor.beginEditBlock()
        if current_list and current_list.format().style() == style:
            block_fmt = cursor.blockFormat()
            block_fmt.setIndent(0)
            cursor.setBlockFormat(block_fmt)
            current_list.remove(cursor.block())
        else:
            list_fmt = QTextListFormat()
            list_fmt.setStyle(style)
            cursor.createList(list_fmt)
        cursor.endEditBlock()

    def insert_checkbox(self) -> None:
        cursor = self.textCursor()
        cursor.insertText(f"{CHECKBOX_UNCHECKED} ")

    # -- equations ----------------------------------------------------------

    def insert_equation(self, latex_source: str) -> bool:
        """Render latex_source (mathtext syntax) and insert it as an
        inline image at the cursor position.

        Returns False (without modifying the document) if rendering
        fails, e.g. because of a malformed equation - the editor must
        never crash on bad input (spec section 15).
        """
        image = render_equation_image(latex_source)
        if image is None:
            return False

        cursor = self.textCursor()
        resource_name = f"equation://{abs(hash(latex_source))}-{id(image)}"
        self.document().addResource(
            self.document().ResourceType.ImageResource, QUrl(resource_name), image
        )
        cursor.insertImage(resource_name)
        return True

    # -- internal -----------------------------------------------------------

    def _merge_char_format(self, fmt: QTextCharFormat) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.mergeCurrentCharFormat(fmt)

    # -- interactive checkboxes -------------------------------------------

    def mousePressEvent(self, event) -> None:
        cursor = self.cursorForPosition(event.position().toPoint())
        block_text = cursor.block().text()
        pos_in_block = cursor.positionInBlock()
        toggled = self._maybe_toggle_checkbox(cursor, block_text, pos_in_block)
        if not toggled:
            super().mousePressEvent(event)

    def _maybe_toggle_checkbox(
        self, cursor: QTextCursor, block_text: str, pos_in_block: int
    ) -> bool:
        for glyph, replacement in (
            (CHECKBOX_UNCHECKED, CHECKBOX_CHECKED),
            (CHECKBOX_CHECKED, CHECKBOX_UNCHECKED),
        ):
            index = block_text.find(glyph)
            if index != -1 and index <= pos_in_block <= index + len(glyph):
                block_start = cursor.block().position()
                select_cursor = QTextCursor(self.document())
                select_cursor.setPosition(block_start + index)
                select_cursor.setPosition(
                    block_start + index + len(glyph), QTextCursor.MoveMode.KeepAnchor
                )
                select_cursor.insertText(replacement)
                return True
        return False
