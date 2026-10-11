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
    QTextFormat,
    QTextImageFormat,
    QTextListFormat,
)
from PySide6.QtWidgets import QInputDialog, QMenu, QTextEdit

from equations import model as equation_model
from equations.advanced_editor import WebViewLifecycleManager
from equations.latex import is_representable_as_basic
from equations.model import EquationResource
from ui.equation_dialog import EquationDialog
from ui.inline_images import InlineImageHandler, is_equation_name

logger = logging.getLogger(__name__)

CHECKBOX_UNCHECKED = "\u2610"  # ☐
CHECKBOX_CHECKED = "\u2611"  # ☑


class NoteEditor(QTextEdit):
    """Rich-text editor for a single note."""

    content_changed = Signal()

    # Pictures are shown at most this wide (logical pixels)...
    _MAX_IMAGE_WIDTH = 600
    # ...but are stored with up to this many pixels across, so they stay
    # sharp on High-DPI screens and when the user enlarges them.
    _MAX_STORED_IMAGE_WIDTH = 1800

    # How much one A+/A- step changes an equation, in points (same as text).
    _EQUATION_SIZE_STEP = 2.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(True)
        self.setFrameStyle(0)
        self.setTabChangesFocus(False)
        self._equation_foreground = "#ffffff"
        self._equation_font_size = 16.0
        # Paints pictures and equations (see ui/inline_images.py); replaces
        # Qt's built-in image painter for this document.
        self._image_handler = InlineImageHandler(self)
        self._image_handler.set_defaults(self._equation_foreground, self._equation_font_size)
        self.document().documentLayout().registerHandler(
            QTextFormat.ObjectTypes.ImageObject, self._image_handler
        )
        self._accent_color = "#4c9ffe"
        self._dialog_stylesheet = ""
        self.textChanged.connect(self.content_changed)

        # Advanced (MathLive/WebView2) equation editor, reused while the
        # note editor remains alive to avoid repeated native WebView costs.
        self._webview_lifecycle = WebViewLifecycleManager(parent=self)
        self._webview_lifecycle.should_recycle.connect(self._recycle_advanced_dialog)
        self._webview_lifecycle.should_release.connect(self._recycle_advanced_dialog)
        self._advanced_dialog = None
        self._advanced_cursor_to_replace = None

    # -- persistence helpers --------------------------------------------

    def to_html(self) -> str:
        return self.toHtml()

    def set_html(self, html: str) -> None:
        was_blocked = self.blockSignals(True)
        self.setHtml(html)
        self._normalize_equation_formats()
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
        """Set the equation colour and the *default* equation size (points).

        Equations that haven't been resized individually follow this
        default; resized ones keep their own size.
        """
        self._equation_foreground = foreground or self._equation_foreground
        try:
            self._equation_font_size = max(1.0, float(font_size))
        except (TypeError, ValueError):
            pass
        self._image_handler.set_defaults(self._equation_foreground, self._equation_font_size)
        # Re-measure every inline image, then repaint.
        document = self.document()
        document.markContentsDirty(0, max(document.characterCount(), 1))
        self.viewport().update()

    def set_accent_color(self, color: str) -> None:
        if not color:
            return
        self._accent_color = color
        self._refresh_link_colors()

    def set_dialog_stylesheet(self, stylesheet: str) -> None:
        self._dialog_stylesheet = stylesheet

    # -- advanced (MathLive/WebView2) equation editor lifecycle -------------

    def _recycle_advanced_dialog(self) -> None:
        """Release the reusable advanced-editor WebView2 instance
        (implementation plan section 14). It is recreated -- and MathLive
        reloaded -- the next time the advanced editor is opened."""
        if self._advanced_dialog is not None:
            self._advanced_dialog.dispose_webview()
            self._advanced_dialog.deleteLater()
            self._advanced_dialog = None

    def configure_advanced_equation_lifecycle(
        self, idle_timeout_seconds: int, inactive_release_seconds: int
    ) -> None:
        """Apply the configurable WebView2 reuse timeouts from Settings."""
        self._webview_lifecycle.configure(idle_timeout_seconds, inactive_release_seconds)

    def notify_window_hidden(self) -> None:
        """Call when the Quick Notes window is hidden (sent to the tray)."""
        self._webview_lifecycle.notify_app_hidden()

    def notify_window_shown(self) -> None:
        """Call when the Quick Notes window becomes visible again."""
        self._webview_lifecycle.notify_app_shown()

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
        self._change_font_size(abs(delta))

    def decrease_font_size(self, delta: float = 2.0) -> None:
        self._change_font_size(-abs(delta))

    def _change_font_size(self, delta: float) -> None:
        """A+ / A-: resize the selected text -- and any equations in the
        selection, each from its own current size -- or, with nothing
        selected, the word under the cursor or the equation next to it."""
        cursor = self.textCursor()

        if not cursor.hasSelection():
            word = QTextCursor(cursor)
            word.select(QTextCursor.SelectionType.WordUnderCursor)
            has_word = any(ch.isalnum() for ch in word.selectedText())
            if not has_word:
                equation = self._equation_next_to(cursor)
                if equation is not None:
                    self._resize_equation(equation, delta)
                    return

        equations = self._equation_cursors_in(cursor) if cursor.hasSelection() else []
        for equation in equations:
            self._resize_equation(equation, delta)
        if equations and not cursor.selectedText().replace("\ufffc", "").strip():
            return  # only equations were selected: nothing else to resize

        current_fmt = cursor.charFormat()
        current_size = current_fmt.fontPointSize() or self.font().pointSize() or 11
        new_size = min(max(current_size + delta, 8), 48)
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
        """Embed an image directly as a base64 PNG data: URI.

        The picture keeps (up to) its full resolution; only its *display*
        size is limited. Downscaling the pixels themselves to the display
        size, as this used to, left nothing to work with on High-DPI
        screens or when the image was later enlarged -- the main reason
        pictures looked pixelated.
        """
        if image.isNull():
            return False

        orig_w = image.width()
        orig_h = image.height()

        # Display size (logical pixels, what the <img> width/height say).
        target_w = min(orig_w, self._MAX_IMAGE_WIDTH)
        calc_h = max(1, round(target_w * (orig_h / max(orig_w, 1))))

        # Stored pixels: full resolution, capped to keep notes a sane size.
        if orig_w > self._MAX_STORED_IMAGE_WIDTH:
            image = image.scaledToWidth(
                self._MAX_STORED_IMAGE_WIDTH, Qt.TransformationMode.SmoothTransformation
            )

        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            return False
        encoded = base64.b64encode(bytes(buffer.data())).decode("ascii")

        cursor = self.textCursor()
        cursor.insertHtml(
            f'<img src="data:image/png;base64,{encoded}" width="{target_w}" height="{calc_h}"><br>'
        )
        self.ensureCursorVisible()
        self.content_changed.emit()
        return True

    def _set_image_width(self, cursor: QTextCursor, new_width: int) -> None:
        """Resize the picture selected by ``cursor`` (see _object_cursor_at)
        to ``new_width`` logical pixels, keeping its proportions."""
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return
        img_fmt = fmt.toImageFormat()
        curr_w = img_fmt.width()
        curr_h = img_fmt.height()
        if curr_w <= 0 or curr_h <= 0:
            natural = self._image_handler.intrinsicSize(
                self.document(), cursor.selectionStart(), img_fmt
            )
            curr_w, curr_h = natural.width(), natural.height()
        img_fmt.setWidth(float(new_width))
        if curr_h > 0 and curr_w > 0:
            img_fmt.setHeight(float(new_width) * (curr_h / curr_w))

        cursor.setCharFormat(img_fmt)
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
        cursor.removeSelectedText()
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

    _OBJECT_CHAR = "\ufffc"

    def _equation_format(self, resource_name: str) -> QTextImageFormat:
        fmt = QTextImageFormat()
        fmt.setName(resource_name)
        # Centre the equation on the line of text rather than sitting its
        # bottom edge on the baseline (so a tall fraction doesn't push the
        # line apart, and "x = 1/2" reads naturally).
        fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
        return fmt

    def insert_equation(self, latex: str, editor: Optional[str] = None) -> bool:
        """Insert ``latex`` (real LaTeX -- both editors converge on it) as
        an inline equation at the cursor.

        It is drawn by the image handler at the default equation size from
        Settings (until it is resized), and shows a small error marker
        instead of crashing if RaTeX can't render it."""
        latex = (latex or "").strip()
        if not latex:
            return False

        resource_name = equation_model.encode_equation_uri(latex, editor=editor)
        # Text typed after the equation must not inherit the image's format.
        text_format = self.currentCharFormat()
        if text_format.isImageFormat():
            text_format = QTextCharFormat()

        cursor = self.textCursor()
        cursor.insertImage(self._equation_format(resource_name))
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(text_format)
        return True

    def _replace_equation_at_cursor(
        self, cursor: QTextCursor, latex: str, editor: Optional[str]
    ) -> None:
        """Replace the equation selected by ``cursor`` (see
        _object_cursor_at), keeping the size it had been given."""
        old_format = cursor.charFormat()
        resource_name = equation_model.encode_equation_uri(latex, editor=editor)
        new_format = self._equation_format(resource_name)
        if old_format.isImageFormat():
            old_image = old_format.toImageFormat()
            if self._image_handler.has_explicit_size(old_image):
                em = self._image_handler.em_points(old_image)
                new_format = self._image_handler.format_for_em(new_format, em)
        cursor.insertImage(new_format)
        self.content_changed.emit()

    def _normalize_equation_formats(self) -> None:
        """Give equations saved by older versions (which had no vertical
        alignment) the same centred alignment as new ones."""
        document = self.document()
        fixes = []
        block = document.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if (
                    fragment.isValid()
                    and fmt.isImageFormat()
                    and is_equation_name(fmt.toImageFormat().name())
                    and fmt.verticalAlignment() != QTextCharFormat.VerticalAlignment.AlignMiddle
                ):
                    fixes.append((fragment.position(), fragment.length()))
                it += 1
            block = block.next()
        if not fixes:
            return

        was_enabled = document.isUndoRedoEnabled()
        document.setUndoRedoEnabled(False)  # a load-time fix isn't an undo step
        cursor = QTextCursor(document)
        for position, length in fixes:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
            cursor.mergeCharFormat(fmt)
        document.setUndoRedoEnabled(was_enabled)

    # -- finding and resizing inline objects ---------------------------------

    def _object_cursor_at(self, point) -> Optional[QTextCursor]:
        """A cursor *selecting* the inline image (picture or equation)
        under ``point`` (viewport coordinates), or None.

        ``cursorForPosition`` puts the caret on whichever side of the image
        is nearer, and ``charFormat()`` describes the character *before*
        the caret, so reading the format straight off it picks the wrong
        character half the time. Check the characters on both sides.
        """
        caret = self.cursorForPosition(point)
        position = caret.position()
        document = self.document()
        for start in (position, position - 1):
            if start < 0 or start >= document.characterCount() - 1:
                continue
            if document.characterAt(start) != self._OBJECT_CHAR:
                continue
            probe = QTextCursor(document)
            probe.setPosition(start)
            probe.setPosition(start + 1, QTextCursor.MoveMode.KeepAnchor)
            if not probe.charFormat().isImageFormat():
                continue
            before = QTextCursor(document)
            before.setPosition(start)
            after = QTextCursor(document)
            after.setPosition(start + 1)
            left = self.cursorRect(before)
            right = self.cursorRect(after)
            if left.y() == right.y() and left.x() - 1 <= point.x() <= right.x() + 1:
                return probe
            if left.y() != right.y():
                # The image wrapped onto its own line; accept it.
                return probe
        return None

    def _equation_next_to(self, cursor: QTextCursor) -> Optional[QTextCursor]:
        """The equation directly before (preferred) or after the caret."""
        document = self.document()
        for start in (cursor.position() - 1, cursor.position()):
            if start < 0 or start >= document.characterCount() - 1:
                continue
            if document.characterAt(start) != self._OBJECT_CHAR:
                continue
            probe = QTextCursor(document)
            probe.setPosition(start)
            probe.setPosition(start + 1, QTextCursor.MoveMode.KeepAnchor)
            fmt = probe.charFormat()
            if fmt.isImageFormat() and is_equation_name(fmt.toImageFormat().name()):
                return probe
        return None

    def _equation_cursors_in(self, selection: QTextCursor) -> list:
        """One single-character cursor per equation inside ``selection``."""
        document = self.document()
        found = []
        for position in range(selection.selectionStart(), selection.selectionEnd()):
            if document.characterAt(position) != self._OBJECT_CHAR:
                continue
            probe = QTextCursor(document)
            probe.setPosition(position)
            probe.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
            fmt = probe.charFormat()
            if fmt.isImageFormat() and is_equation_name(fmt.toImageFormat().name()):
                found.append(probe)
        return found

    def _resize_equation(self, cursor: QTextCursor, delta: float) -> None:
        """Change one equation's size by ``delta`` points (``cursor``
        selects it). Reaching the Settings default size clears the explicit
        size, so the equation goes back to following that default."""
        fmt = cursor.charFormat().toImageFormat()
        current = self._image_handler.em_points(fmt)
        cursor.setCharFormat(self._image_handler.format_for_em(fmt, current + delta))
        self.content_changed.emit()

    def _reset_equation_size(self, cursor: QTextCursor) -> None:
        fmt = cursor.charFormat().toImageFormat()
        cursor.setCharFormat(
            self._image_handler.format_for_em(fmt, self._image_handler.default_em_points)
        )
        self.content_changed.emit()

    def open_equation_dialog(self) -> None:
        """Open the basic equation insertion dialog (Ctrl+Shift+E)."""
        dialog = EquationDialog(
            self,
            foreground=self._equation_foreground,
            font_size=self._equation_font_size,
        )
        dialog.setStyleSheet(self._dialog_stylesheet)
        if dialog.exec():
            latex = dialog.equation_text()
            if latex:
                self.insert_equation(latex, editor="basic")

    def open_advanced_equation_dialog(self) -> None:
        """Open the advanced (MathLive/WebView2) equation insertion dialog."""
        self._open_advanced_dialog(initial_latex="", cursor_to_replace=None)

    def _open_advanced_dialog(
        self, initial_latex: str, cursor_to_replace: Optional[QTextCursor]
    ) -> None:
        from ui.advanced_equation_dialog import AdvancedEquationDialog

        if self._advanced_dialog is None:
            self._advanced_dialog = AdvancedEquationDialog(
                self, lifecycle=self._webview_lifecycle
            )
            self._advanced_dialog.finished.connect(self._advanced_dialog_finished)
        dialog = self._advanced_dialog
        dialog.set_initial_latex(initial_latex)
        dialog.setStyleSheet(self._dialog_stylesheet)
        self._advanced_cursor_to_replace = cursor_to_replace
        self._webview_lifecycle.notify_used()
        dialog.open()

    def _advanced_dialog_finished(self, result: int) -> None:
        dialog = self._advanced_dialog
        if dialog is None:
            return
        cursor_to_replace = self._advanced_cursor_to_replace
        self._advanced_cursor_to_replace = None
        if result and dialog.equation_text():
            latex = dialog.equation_text()
            if cursor_to_replace is not None:
                self._replace_equation_at_cursor(cursor_to_replace, latex, editor="advanced")
            else:
                self.insert_equation(latex, editor="advanced")

    # -- internal -----------------------------------------------------------

    def _merge_char_format(self, fmt: QTextCharFormat) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.mergeCurrentCharFormat(fmt)

    # -- context menu for images and rich text ------------------------------

    def contextMenuEvent(self, event) -> None:
        cursor = self._object_cursor_at(event.pos())
        if cursor is not None:
            image_format = cursor.charFormat().toImageFormat()
            resource = equation_model.decode_equation_uri(image_format.name())
            menu = QMenu(self)
            if resource is not None:
                self._build_equation_menu(menu, cursor, resource)
            else:
                self._build_picture_menu(menu, cursor, image_format)
            menu.exec(event.globalPos())
            return
        super().contextMenuEvent(event)

    def _build_equation_menu(
        self, menu: QMenu, cursor: QTextCursor, resource: EquationResource
    ) -> None:
        handler = self._image_handler
        fmt = cursor.charFormat().toImageFormat()
        size_text = f"{handler.em_points(fmt):g} pt"
        menu.addAction("Edit Equation...").triggered.connect(
            lambda _=False, c=cursor, r=resource: self._open_equation_editor_for(r, c)
        )
        size_menu = menu.addMenu(f"Equation Size ({size_text})")
        size_menu.addAction("Larger").triggered.connect(
            lambda _=False, c=cursor: self._resize_equation(c, self._EQUATION_SIZE_STEP)
        )
        size_menu.addAction("Smaller").triggered.connect(
            lambda _=False, c=cursor: self._resize_equation(c, -self._EQUATION_SIZE_STEP)
        )
        reset = size_menu.addAction(f"Default ({handler.default_em_points:g} pt, from Settings)")
        reset.setEnabled(handler.has_explicit_size(fmt))
        reset.triggered.connect(lambda _=False, c=cursor: self._reset_equation_size(c))
        menu.addSeparator()
        menu.addAction("Delete Equation").triggered.connect(
            lambda _=False, c=cursor: self._delete_image(c)
        )

    def _build_picture_menu(
        self, menu: QMenu, cursor: QTextCursor, image_format: QTextImageFormat
    ) -> None:
        curr_w = int(image_format.width()) if image_format.width() > 0 else 400

        resize_menu = menu.addMenu(f"Image Size (Current: {curr_w}px)")
        for label, w in [
            ("Small (150px)", 150),
            ("Medium (300px)", 300),
            ("Large (500px)", 500),
            ("Full Width (650px)", 650),
        ]:
            action = resize_menu.addAction(label)
            action.triggered.connect(lambda _=False, w=w, c=cursor: self._set_image_width(c, w))

        custom_action = resize_menu.addAction("Custom Width...")
        custom_action.triggered.connect(lambda _=False, c=cursor: self._prompt_resize_image(c))

        menu.addSeparator()
        del_action = menu.addAction("Delete Image")
        del_action.triggered.connect(lambda _=False, c=cursor: self._delete_image(c))

    # -- double click to edit equation or resize image ---------------------

    def mouseDoubleClickEvent(self, event) -> None:
        """Double-click an equation to edit its LaTeX source, or image to resize."""
        cursor = self._object_cursor_at(event.position().toPoint())
        if cursor is not None:
            image_format = cursor.charFormat().toImageFormat()
            resource = equation_model.decode_equation_uri(image_format.name())
            if resource is not None:
                self._open_equation_editor_for(resource, cursor)
                return
            self._prompt_resize_image(cursor)
            return
        super().mouseDoubleClickEvent(event)

    def _open_equation_editor_for(self, resource: EquationResource, cursor: QTextCursor) -> None:
        """Reopen an existing equation in whichever editor it was made
        with -- or, for equations with no recorded editor (older notes),
        whichever editor can represent it without risking its structure
        (implementation plan section 15, 16)."""
        editor_kind = resource.editor
        if editor_kind is None:
            editor_kind = "basic" if is_representable_as_basic(resource.latex) else "advanced"

        if editor_kind == "advanced":
            self._open_advanced_dialog(resource.latex, cursor_to_replace=cursor)
            return

        dialog = EquationDialog(
            self,
            initial_text=resource.latex,
            foreground=self._equation_foreground,
            font_size=self._equation_font_size,
        )
        dialog.setStyleSheet(self._dialog_stylesheet)
        if dialog.exec():
            new_latex = dialog.equation_text()
            if new_latex:
                self._replace_equation_at_cursor(cursor, new_latex, editor="basic")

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
