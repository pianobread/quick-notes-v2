"""The note editor widget: a lightweight rich-text editor with support
for headings, lists, checkboxes, links, code spans, images, and rendered math
equations (spec sections 5-6).
"""
from __future__ import annotations

import base64
import logging
from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice, QMimeData, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QImageReader,
    QPixmap,
    QTextCharFormat,
    QTextCursor,
    QTextImageFormat,
    QTextListFormat,
)
from PySide6.QtWidgets import QInputDialog, QMenu, QTextEdit

from ui.equation_dialog import EquationDialog
from ui.equations import (
    CHECKBOX_CHECKED,
    CHECKBOX_UNCHECKED,
    equation_resource_name,
    equation_source_from_resource,
    font_family_to_fontset,
    render_equation_image,
)

logger = logging.getLogger(__name__)


class NoteEditor(QTextEdit):
    """Rich-text editor for a single note."""

    content_changed = Signal()

    _MAX_IMAGE_WIDTH = 600

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(True)
        self.setFrameStyle(0)
        self.setTabChangesFocus(False)
        self._equation_foreground = "#ffffff"
        self._equation_font_size = 16.0
        self._accent_color = "#4c9ffe"
        self._dialog_stylesheet = ""
        self.textChanged.connect(self.content_changed)

    # -- persistence helpers --------------------------------------------

    def to_html(self) -> str:
        return self.toHtml()

    def set_html(self, html: str) -> None:
        self._register_equation_resources(html)
        was_blocked = self.blockSignals(True)
        self.setHtml(html)
        self._refresh_link_colors()
        self.blockSignals(was_blocked)
        self.moveCursor(QTextCursor.MoveOperation.End)

    @property
    def equation_foreground(self) -> str:
        return self._equation_foreground

    @property
    def equation_font_size(self) -> float:
        return self._equation_font_size

    def set_equation_foreground(self, color: str) -> None:
        self.set_equation_appearance(color, self._equation_font_size)

    def set_equation_font_size(self, font_size: float) -> None:
        self.set_equation_appearance(self._equation_foreground, font_size)

    def set_equation_appearance(self, foreground: str, font_size: float) -> None:
        self._equation_foreground = foreground or self._equation_foreground
        try:
            self._equation_font_size = max(1.0, float(font_size))
        except (TypeError, ValueError):
            pass
        self._refresh_equation_resources()

    def set_accent_color(self, color: str) -> None:
        if not color:
            return
        self._accent_color = color
        self._refresh_link_colors()

    def set_dialog_stylesheet(self, stylesheet: str) -> None:
        self._dialog_stylesheet = stylesheet

    def _register_equation_resources(self, html: str) -> None:
        import re

        names = set(re.findall(r"equation://v1/[A-Za-z0-9_-]+", html or ""))
        fontset = font_family_to_fontset(self.font().family())
        for resource_name in names:
            source = equation_source_from_resource(resource_name)
            if source is None:
                continue
            image = render_equation_image(
                source,
                font_size=self._equation_font_size,
                foreground=self._equation_foreground,
                fontset=fontset,
            )
            if image is not None:
                self.document().addResource(
                    self.document().ResourceType.ImageResource,
                    QUrl(resource_name),
                    image,
                )

    def _refresh_equation_resources(self) -> None:
        import re
        names = set(re.findall(r"equation://v1/[A-Za-z0-9_-]+", self.toHtml() or ""))
        fontset = font_family_to_fontset(self.font().family())
        for resource_name in names:
            source = equation_source_from_resource(resource_name)
            if source is None:
                continue
            image = render_equation_image(
                source,
                font_size=self._equation_font_size,
                foreground=self._equation_foreground,
                fontset=fontset,
            )
            if image is not None:
                self.document().addResource(
                    self.document().ResourceType.ImageResource,
                    QUrl(resource_name),
                    image,
                )
        self.viewport().update()

    def _refresh_link_colors(self) -> None:
        color = QColor(self._accent_color)
        if not color.isValid():
            return

        was_blocked = self.blockSignals(True)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        try:
            block = self.document().begin()
            while block.isValid():
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    if fragment.isValid() and fragment.charFormat().isAnchor():
                        frag_cursor = QTextCursor(self.document())
                        frag_cursor.setPosition(fragment.position())
                        frag_cursor.setPosition(
                            fragment.position() + fragment.length(),
                            QTextCursor.MoveMode.KeepAnchor,
                        )
                        fmt = QTextCharFormat()
                        fmt.setForeground(color)
                        frag_cursor.mergeCharFormat(fmt)
                    it += 1
                block = block.next()
        finally:
            cursor.endEditBlock()
            self.blockSignals(was_blocked)
        self.viewport().update()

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
        current_families = current.fontFamilies()
        is_code = bool(current_families) and current_families[0] == "Consolas"
        if is_code:
            fmt.setFontFamilies([self.font().family()])
            fmt.setFontFixedPitch(False)
            fmt.clearBackground()
        else:
            fmt.setFontFamilies(["Consolas"])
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

    def increase_font_size(self, delta: float = 2.0) -> None:
        cursor = self.textCursor()
        current_fmt = cursor.charFormat()
        current_size = current_fmt.fontPointSize() or self.font().pointSize() or 11
        new_size = min(max(current_size + delta, 8), 48)
        fmt = QTextCharFormat()
        fmt.setFontPointSize(new_size)
        self._merge_char_format(fmt)

    def decrease_font_size(self, delta: float = 2.0) -> None:
        cursor = self.textCursor()
        current_fmt = cursor.charFormat()
        current_size = current_fmt.fontPointSize() or self.font().pointSize() or 11
        new_size = min(max(current_size - delta, 8), 48)
        fmt = QTextCharFormat()
        fmt.setFontPointSize(new_size)
        self._merge_char_format(fmt)

    def cycle_font_family(self) -> None:
        """Cycle font family between sans-serif, serif, and monospace."""
        families = ["Segoe UI", "Georgia", "Consolas"]
        cursor = self.textCursor()
        current_families = cursor.charFormat().fontFamilies()
        current_family = current_families[0] if current_families else self.font().family()

        next_family = families[0]
        for i, family in enumerate(families):
            if current_family.lower() == family.lower():
                next_family = families[(i + 1) % len(families)]
                break

        fmt = QTextCharFormat()
        fmt.setFontFamilies([next_family])
        fmt.setFontFixedPitch(next_family == "Consolas")
        self._merge_char_format(fmt)

    def insert_link(self, url: str, text: str | None = None) -> None:
        cursor = self.textCursor()
        display_text = text or url
        fmt = QTextCharFormat()
        fmt.setAnchor(True)
        fmt.setAnchorHref(url)
        fmt.setForeground(QColor(self._accent_color))
        fmt.setFontUnderline(True)
        cursor.insertText(display_text, fmt)

    # -- images ---------------------------------------------------------------

    def insert_image_from_file(self, path: str) -> bool:
        """Insert an image file at the cursor. Returns False if unreadable."""
        try:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            image = reader.read()
            if image.isNull():
                return False
            return self._insert_image(image)
        except Exception:
            logger.exception("Failed to insert image from %s", path)
            return False

    def _insert_image(self, image: QImage) -> bool:
        """Embed an image directly as a base64 PNG data: URI."""
        if image.isNull():
            return False

        orig_w = image.width()
        orig_h = image.height()

        target_w = min(orig_w, self._MAX_IMAGE_WIDTH)

        if orig_w > self._MAX_IMAGE_WIDTH:
            image = image.scaledToWidth(
                self._MAX_IMAGE_WIDTH, Qt.TransformationMode.SmoothTransformation
            )

        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            return False
        encoded = base64.b64encode(bytes(buffer.data())).decode("ascii")

        cursor = self.textCursor()
        calc_h = int(target_w * (orig_h / max(orig_w, 1)))
        cursor.insertHtml(f'<img src="data:image/png;base64,{encoded}" width="{target_w}" height="{calc_h}"><br>')
        self.ensureCursorVisible()
        self.content_changed.emit()
        return True

    def _set_image_width(self, cursor: QTextCursor, new_width: int) -> None:
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return
        img_fmt = fmt.toImageFormat()
        curr_w = img_fmt.width() if img_fmt.width() > 0 else float(new_width)
        curr_h = img_fmt.height()
        img_fmt.setWidth(float(new_width))
        if curr_h > 0 and curr_w > 0:
            img_fmt.setHeight(float(new_width) * (curr_h / curr_w))

        edit_cursor = QTextCursor(cursor)
        edit_cursor.setPosition(cursor.position())
        edit_cursor.setPosition(cursor.position() + 1, QTextCursor.MoveMode.KeepAnchor)
        edit_cursor.setCharFormat(img_fmt)
        self.content_changed.emit()

    def _prompt_resize_image(self, cursor: QTextCursor) -> None:
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return
        img_fmt = fmt.toImageFormat()
        curr_w = int(img_fmt.width()) if img_fmt.width() > 0 else 400
        new_w, ok = QInputDialog.getInt(
            self, "Resize Image", "Image width (pixels):", curr_w, 40, 2000, 10
        )
        if ok and new_w > 0:
            self._set_image_width(cursor, new_w)

    def _delete_image(self, cursor: QTextCursor) -> None:
        edit_cursor = QTextCursor(cursor)
        edit_cursor.setPosition(cursor.position())
        edit_cursor.setPosition(cursor.position() + 1, QTextCursor.MoveMode.KeepAnchor)
        edit_cursor.removeSelectedText()
        self.content_changed.emit()

    # -- clipboard paste and drag & drop for images ----------------------------

    def canInsertFromMimeData(self, source: QMimeData) -> bool:
        if source.hasImage():
            return True
        if source.hasUrls():
            for url in source.urls():
                if url.isLocalFile() and self._is_image_path(url.toLocalFile()):
                    return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:
        if source.hasImage():
            image_data = source.imageData()
            if isinstance(image_data, QImage) and not image_data.isNull():
                if self._insert_image(image_data):
                    return
            elif isinstance(image_data, QPixmap) and not image_data.isNull():
                if self._insert_image(image_data.toImage()):
                    return

        if source.hasUrls():
            inserted_any = False
            for url in source.urls():
                if url.isLocalFile():
                    local_path = url.toLocalFile()
                    if self._is_image_path(local_path):
                        if self.insert_image_from_file(local_path):
                            inserted_any = True
            if inserted_any:
                return

        super().insertFromMimeData(source)

    @staticmethod
    def _is_image_path(path: str) -> bool:
        ext = path.lower().rsplit(".", 1)[-1] if "." in path else ""
        return ext in ("png", "jpg", "jpeg", "bmp", "gif", "webp")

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
            if current_list is not None:
                current_list.remove(cursor.block())
            list_fmt = QTextListFormat()
            list_fmt.setStyle(style)
            cursor.createList(list_fmt)
        cursor.endEditBlock()

    def insert_checkbox(self) -> None:
        cursor = self.textCursor()
        cursor.insertText(f"{CHECKBOX_UNCHECKED} ")

    # -- equations ----------------------------------------------------------

    def insert_equation(self, latex_source: str) -> bool:
        """Render latex_source and insert as an inline image at cursor."""
        fontset = font_family_to_fontset(self.font().family())
        image = render_equation_image(
            latex_source,
            font_size=self._equation_font_size,
            foreground=self._equation_foreground,
            fontset=fontset,
        )
        if image is None:
            return False

        cursor = self.textCursor()
        resource_name = equation_resource_name(latex_source.strip())
        self.document().addResource(
            self.document().ResourceType.ImageResource,
            QUrl(resource_name),
            image,
        )
        cursor.insertImage(resource_name)
        return True

    def open_equation_dialog(self) -> None:
        """Open the equation insertion dialog."""
        fontset = font_family_to_fontset(self.font().family())
        dialog = EquationDialog(
            self,
            foreground=self._equation_foreground,
            font_size=self._equation_font_size,
            fontset=fontset,
        )
        dialog.setStyleSheet(self._dialog_stylesheet)
        if dialog.exec():
            text = dialog.equation_text()
            if text:
                self.insert_equation(text)

    # -- internal -----------------------------------------------------------

    def _merge_char_format(self, fmt: QTextCharFormat) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.mergeCurrentCharFormat(fmt)

    # -- context menu for images and rich text ------------------------------

    def contextMenuEvent(self, event) -> None:
        cursor = self.cursorForPosition(event.pos())
        fmt = cursor.charFormat()
        if fmt.isImageFormat():
            image_format = QTextImageFormat(fmt)
            resource_name = image_format.name()
            if not resource_name.startswith("equation://"):
                menu = QMenu(self)
                curr_w = int(image_format.width()) if image_format.width() > 0 else 400

                resize_menu = menu.addMenu(f"Image Size (Current: {curr_w}px)")
                for label, w in [
                    ("Small (150px)", 150),
                    ("Medium (300px)", 300),
                    ("Large (500px)", 500),
                    ("Full Width (650px)", 650),
                ]:
                    action = resize_menu.addAction(label)
                    action.triggered.connect(lambda _, w=w, c=cursor: self._set_image_width(c, w))

                custom_action = resize_menu.addAction("Custom Width...")
                custom_action.triggered.connect(lambda _, c=cursor: self._prompt_resize_image(c))

                menu.addSeparator()
                del_action = menu.addAction("Delete Image")
                del_action.triggered.connect(lambda _, c=cursor: self._delete_image(c))
                menu.exec(event.globalPos())
                return
        super().contextMenuEvent(event)

    # -- double click to edit equation or resize image ---------------------

    def mouseDoubleClickEvent(self, event) -> None:
        """Double-click an equation to edit its LaTeX source, or image to resize."""
        cursor = self.cursorForPosition(event.position().toPoint())
        fmt = cursor.charFormat()
        if fmt.isImageFormat():
            image_format = QTextImageFormat(fmt)
            source = equation_source_from_resource(image_format.name())
            if source is not None:
                fontset = font_family_to_fontset(self.font().family())
                dialog = EquationDialog(
                    self,
                    initial_text=source,
                    foreground=self._equation_foreground,
                    font_size=self._equation_font_size,
                    fontset=fontset,
                )
                dialog.setStyleSheet(self._dialog_stylesheet)
                if dialog.exec():
                    new_source = dialog.equation_text()
                    image = render_equation_image(
                        new_source,
                        font_size=self._equation_font_size,
                        foreground=self._equation_foreground,
                        fontset=fontset,
                    )
                    if image is not None:
                        resource_name = equation_resource_name(new_source)
                        self.document().addResource(
                            self.document().ResourceType.ImageResource,
                            QUrl(resource_name),
                            image,
                        )
                        cursor.setPosition(cursor.position())
                        cursor.setPosition(cursor.position() + 1, QTextCursor.MoveMode.KeepAnchor)
                        cursor.insertImage(resource_name)
                        self.content_changed.emit()
                return
            else:
                self._prompt_resize_image(cursor)
                return
        super().mouseDoubleClickEvent(event)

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

    def keyPressEvent(self, event) -> None:
        modifiers = event.modifiers()
        key = event.key()

        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)

        if ctrl and not alt:
            if key == Qt.Key.Key_B and not shift:
                self.toggle_bold()
                event.accept()
                return
            if key == Qt.Key.Key_I and not shift:
                self.toggle_italic()
                event.accept()
                return
            if key == Qt.Key.Key_U and not shift:
                self.toggle_underline()
                event.accept()
                return
            if (key == Qt.Key.Key_X and shift) or (key == Qt.Key.Key_S and alt):
                self.toggle_strikethrough()
                event.accept()
                return
            if (key == Qt.Key.Key_QuoteLeft and not shift) or (key == Qt.Key.Key_M and shift):
                self.toggle_code_format()
                event.accept()
                return
            if key in (Qt.Key.Key_Equal, Qt.Key.Key_Plus, Qt.Key.Key_BracketRight):
                self.increase_font_size()
                event.accept()
                return
            if key in (Qt.Key.Key_Minus, Qt.Key.Key_BracketLeft):
                self.decrease_font_size()
                event.accept()
                return
            if key == Qt.Key.Key_F and shift:
                self.cycle_font_family()
                event.accept()
                return
            if key == Qt.Key.Key_L and shift:
                self.toggle_bullet_list()
                event.accept()
                return
            if key == Qt.Key.Key_O and shift:
                self.toggle_numbered_list()
                event.accept()
                return
            if key == Qt.Key.Key_C and shift:
                self.insert_checkbox()
                event.accept()
                return
            if key == Qt.Key.Key_E and shift:
                self.open_equation_dialog()
                event.accept()
                return
            if key == Qt.Key.Key_0:
                self.set_heading(0)
                event.accept()
                return
            if key == Qt.Key.Key_1:
                self.set_heading(1)
                event.accept()
                return
            if key == Qt.Key.Key_2:
                self.set_heading(2)
                event.accept()
                return
            if key == Qt.Key.Key_3:
                self.set_heading(3)
                event.accept()
                return

        super().keyPressEvent(event)
