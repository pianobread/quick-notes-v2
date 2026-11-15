"""The note editor widget: a lightweight rich-text editor with support
for headings, lists, checkboxes, links, code spans, images, and rendered math
equations (spec sections 5-6).
"""
from __future__ import annotations

import base64
import logging
from typing import Optional

from PySide6.QtCore import QBuffer, QEvent, QIODevice, QMimeData, QPoint, QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QImageReader,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
    QTextImageFormat,
    QTextListFormat,
)
from PySide6.QtWidgets import QInputDialog, QMenu, QTextEdit

from equations import model as equation_model
from equations.model import EquationResource
from ui.component_support import ComponentMixin
from ui.equation_clipboard import QUICK_MIME, EquationClipboardMixin
from ui.equation_dialog import EquationDialog
from ui.equation_session import LiveEquationMixin
from storage.asset_inline import inline_asset_uris, inline_component_uris, sniff_image_mime
from storage.picture_migration import PictureMigration, decode_data_uri
from ui.inline_images import InlineImageHandler, is_component_name, is_equation_name
from ui.table_support import TableMixin

logger = logging.getLogger(__name__)

CHECKBOX_UNCHECKED = "\u2610"  # ☐
CHECKBOX_CHECKED = "\u2611"  # ☑


class NoteEditor(TableMixin, ComponentMixin, EquationClipboardMixin, LiveEquationMixin, QTextEdit):
    """Rich-text editor for a single note."""

    content_changed = Signal()
    equation_prefs_changed = Signal(dict)   # {favorites|last_mode|palette_open|dialog_size|...: ...}
    equation_session_changed = Signal(bool)  # an equation became live (True) / the live one was left (False)
    equation_dialog_opened = Signal(object)  # the (non-modal) EquationDialog, so a window group can track it
    escape_pressed = Signal()                # Esc in the editor (the window uses it to close the note list)
    chemistry_new_requested = Signal()       # the person asked for a new chemistry diagram at the caret
    diagram_new_requested = Signal()         # ... for a new flowchart / mind map
    component_edit_requested = Signal(str, object)  # (component uri, QTextCursor selecting it); every kind of component

    # Pictures are shown at most this wide (logical pixels)...
    _MAX_IMAGE_WIDTH = 600
    # ...but are stored with up to this many pixels across, so they stay
    # sharp on High-DPI screens and when the user enlarges them.
    _MAX_STORED_IMAGE_WIDTH = 1800

    # How much one A+/A- step changes an equation, in points (same as text).
    _EQUATION_SIZE_STEP = 2.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_equation_clipboard()
        self.setAcceptRichText(True)
        self.setFrameStyle(0)
        # Let the window background (opacity / Acrylic / Mica) show through the text area.
        self.viewport().setAutoFillBackground(False)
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
        self._image_handler.activeRepaint.connect(self._repaint_document_rect)
        self._init_live_equation()
        self._accent_color = "#4c9ffe"
        self._table_line_color = "#808080"
        self._equation_prefs: dict = {}
        self._equation_dialog: Optional[EquationDialog] = None
        self._equation_target: Optional[QTextCursor] = None   # where the dialog inserts
        self._equation_replacing = False
        self.textChanged.connect(self.content_changed)
        self._resize_drag: Optional[dict] = None   # a picture handle being dragged
        self.selectionChanged.connect(self.viewport().update)   # handles follow the selection
        self._extra_sources: dict = {}           # name -> [ExtraSelection]; see set_extra_selections_for
        self._init_classifier_overlay()

    # -- extra selections (one composer, so no source clobbers another) -------

    def set_extra_selections_for(self, name: str, selections) -> None:
        """Show ``selections`` under ``name`` together with every other source's."""
        if selections:
            self._extra_sources[name] = list(selections)
        else:
            self._extra_sources.pop(name, None)
        merged = [sel for key in sorted(self._extra_sources) for sel in self._extra_sources[key]]
        self.setExtraSelections(merged)

    # -- note classifier highlights (paint only, see ui/classifier_overlay.py) --

    def _init_classifier_overlay(self) -> None:
        from ui.classifier_overlay import ClassifierOverlay
        self.classifier_overlay = ClassifierOverlay(self)
        self.classifier_overlay.selections_changed.connect(
            lambda sels: self.set_extra_selections_for("classifier", sels))

    def _classifier_tooltip(self, event) -> bool:
        overlay = getattr(self, "classifier_overlay", None)
        if overlay is None or not overlay.enabled:
            return False
        cursor = self.cursorForPosition(event.pos())
        text = overlay.tooltip_for_block(cursor.block(), cursor.positionInBlock())
        if not text:
            return False
        from PySide6.QtWidgets import QToolTip
        QToolTip.showText(event.globalPos(), text, self.viewport())
        return True

    # -- persistence helpers --------------------------------------------

    def _repaint_document_rect(self, rect) -> None:
        """Repaint just ``rect`` (document coordinates): the live equation's blink and selection."""
        if rect.isEmpty():
            self.viewport().update()
            return
        offset = QPoint(self.horizontalScrollBar().value(), self.verticalScrollBar().value())
        self.viewport().update(rect.toAlignedRect().adjusted(-2, -2, 2, 2).translated(-offset))

    def set_picture_sink(self, sink) -> None:
        """Store newly inserted pictures through ``sink(bytes[, mime]) -> asset URI or None``
        (the asset store) instead of embedding them in the note. If it returns None or
        raises, the picture is embedded as before, so an insert never fails because of it."""
        self._picture_sink = sink

    def set_asset_reader(self, reader) -> None:
        """Let this editor show ``asset://`` pictures and copy them out as real
        pictures. ``reader(hash) -> bytes`` is the asset store's verified read."""
        self._asset_reader = reader
        self._image_handler.set_asset_reader(reader)

    def createMimeDataFromSelection(self):  # noqa: N802
        mime = self._add_component_formats(super().createMimeDataFromSelection())
        reader = getattr(self, "_asset_reader", None)
        try:
            if mime.hasHtml() and "component://" in mime.html():
                # Other programs cannot resolve component:// either: hand them each diagram as a picture.
                mime.setHtml(inline_component_uris(mime.html(), self._component_png_for_copy))
            if reader is not None and mime.hasHtml() and "asset://" in mime.html():
                # Other programs cannot resolve asset://; hand them the pictures themselves.
                # (The app's own format, QUICK_MIME, keeps the references for pasting back here.)
                mime.setHtml(inline_asset_uris(mime.html(), reader))
        except Exception:  # noqa: BLE001 - a copy must never fail because of the extras
            logger.exception("could not inline pictures for the clipboard")
        return mime

    def _component_png_for_copy(self, uri: str) -> Optional[bytes]:
        return self.component_png_bytes(uri)

    def to_html(self) -> str:
        self.flush_live_equation()      # an equation being edited is written into the note first
        return self.toHtml()

    #: Bumped every time a note is loaded into the editor (``set_html``). A web editor window that
    #: was opened for a diagram remembers it, to tell whether "its" note is still what is shown.
    document_generation = 0

    def set_html(self, html: str) -> None:
        self.document_generation += 1
        # Loading a note invalidates every cursor: an open equation window has nowhere
        # valid to insert any more, so it is closed (discarding what was typed).
        self.close_equation_dialog()
        self.end_equation_edit(commit=False)   # the note it belonged to is going away
        self._hide_paste_chip()
        was_blocked = self.blockSignals(True)
        self.setHtml(html)
        self._normalize_equation_formats()
        self._refresh_link_colors()
        self._restyle_tables()
        self.document().clearUndoRedoStacks()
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
        self._image_handler.set_accent(color)
        self._refresh_link_colors()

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
        """Align the selected paragraphs (or the current one): left, centre, right.
        Pictures and equations on those lines move with the text."""
        self.setAlignment(alignment | Qt.AlignmentFlag.AlignAbsolute)
        self.content_changed.emit()
        self.viewport().update()

    def align_left(self) -> None:
        self.set_alignment(Qt.AlignmentFlag.AlignLeft)

    def align_center(self) -> None:
        self.set_alignment(Qt.AlignmentFlag.AlignHCenter)

    def align_right(self) -> None:
        self.set_alignment(Qt.AlignmentFlag.AlignRight)

    def set_text_color(self, color: Optional[QColor]) -> None:
        """Colour the selected text (or the word at the caret). ``None`` goes back to the
        theme's own text colour."""
        fmt = QTextCharFormat()
        if color is None or not QColor(color).isValid():
            # A NoBrush foreground is "no explicit colour": drawn in the palette colour and
            # left out of the saved HTML.
            fmt.setForeground(QBrush(Qt.BrushStyle.NoBrush))
        else:
            fmt.setForeground(QColor(color))
        self._merge_char_format(fmt)
        self.content_changed.emit()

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
        png = bytes(buffer.data())
        source = None
        sink = getattr(self, "_picture_sink", None)
        if sink is not None:
            try:
                source = sink(png)
            except Exception:  # noqa: BLE001 - fall back to embedding
                logger.exception("Could not store the picture in the asset store; embedding it instead")
        if not source:
            source = "data:image/png;base64," + base64.b64encode(png).decode("ascii")

        cursor = self.textCursor()
        cursor.insertHtml(f'<img src="{source}" width="{target_w}" height="{calc_h}"><br>')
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
        self.import_clipboard_components(source)      # diagrams first, so the pasted note can show them
        if source.hasFormat(QUICK_MIME) and self._insert_latex_paste(source):
            return       # copied from a note: lossless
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

        if self._insert_latex_paste(source):      # LaTeX in plain text becomes equations
            return
        source = self._with_pictures_in_store(source)
        super().insertFromMimeData(source)

    def _externalize_pictures(self, html: str) -> str:
        """Move ``data:`` pictures in pasted or dropped HTML into the asset store (through
        the picture sink), so they are not embedded in the note. A picture that cannot be
        decoded or stored stays as it is."""
        sink = getattr(self, "_picture_sink", None)
        if sink is None:
            return html
        found = PictureMigration.find_pictures(html)
        if not found:
            return html
        replaced: dict = {}
        out, last = [], 0
        for match in found:
            uri = match.group("uri")
            if uri not in replaced:
                replaced[uri] = None
                try:
                    declared, data = decode_data_uri(uri)
                    if data and not QImage.fromData(data).isNull():
                        mime = declared if declared and declared.startswith("image/") else sniff_image_mime(data)
                        replaced[uri] = sink(data, mime or "image/png")
                except Exception:  # noqa: BLE001 - leave this picture embedded
                    logger.exception("Could not move a pasted picture into the asset store")
            if replaced[uri]:
                start, end = match.span("uri")
                out.append(html[last:start])
                out.append(replaced[uri])
                last = end
        out.append(html[last:])
        return "".join(out)

    def _with_pictures_in_store(self, source: QMimeData) -> QMimeData:
        """The same clipboard content with its embedded pictures moved into the store."""
        if getattr(self, "_picture_sink", None) is None or not source.hasHtml():
            return source
        html = source.html()
        new_html = self._externalize_pictures(html)
        if new_html == html:
            return source
        copy = QMimeData()
        copy.setHtml(new_html)
        if source.hasText():
            copy.setText(source.text())
        return copy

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

    def insert_equation(self, latex: str, editor: Optional[str] = None,
                        cursor: Optional[QTextCursor] = None) -> bool:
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

        if cursor is None:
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
        self.sync_live_size()
        self.content_changed.emit()

    def _reset_equation_size(self, cursor: QTextCursor) -> None:
        fmt = cursor.charFormat().toImageFormat()
        cursor.setCharFormat(
            self._image_handler.format_for_em(fmt, self._image_handler.default_em_points)
        )
        self.sync_live_size()
        self.content_changed.emit()

    def open_equation_dialog(self) -> None:
        """Open the equation editor for a new equation (Ctrl+Shift+E). With text selected,
        the window opens with that text (delimiters stripped) and replaces it."""
        initial = ""
        cursor = self.textCursor()
        if cursor.hasSelection():
            selected = cursor.selection().toPlainText().strip()
            if selected and "\ufffc" not in selected:
                from equations.latex_detect import extract_latex
                initial = extract_latex(selected) or selected
        self._open_equation_dialog(initial_latex=initial, cursor_to_replace=None, mode=None)

    def set_equation_prefs(self, favorites, last_mode: str, palette_open: bool, **extra) -> None:
        """Saved symbol-list favourites, last used mode and list visibility
        (``extra``: window size and section state, used by the equation window)."""
        self._equation_prefs = {"favorites": favorites, "last_mode": last_mode,
                                "palette_open": palette_open, **extra}
        dialog = getattr(self, "_equation_dialog", None)
        if dialog is not None and "shortcut_mode" in extra:      # Settings changed the keys
            dialog.set_shortcuts(extra["shortcut_mode"], extra.get("shortcut_symbols", ""))

    def equation_prefs(self) -> dict:
        """The equation preferences as the editor holds them (favourites, templates, whether the
        symbol list is open, ...); a copy."""
        return dict(self._equation_prefs)

    def _is_symbols_shortcut(self, event) -> bool:
        """The key of Settings > Shortcuts > "Show / hide symbols" (the same one the equation
        window uses for its symbol list); an empty setting switches it off."""
        key = self._equation_prefs.get("shortcut_symbols", "Ctrl+Shift+S")
        if not key:
            return False
        wanted = QKeySequence(key)
        return wanted.count() == 1 and QKeySequence(event.keyCombination()) == wanted

    def symbol_panel_wanted(self) -> bool:
        """Whether the symbol side panel is switched on (it still shows only while editing)."""
        return bool(self._equation_prefs.get("palette_open", True))

    def toggle_symbol_panel(self, show: Optional[bool] = None) -> None:
        """Switch the symbol side panel on or off (``show`` None: the other way round).  This is
        the same setting as Settings > Equations > "Show the symbol panel" and the panel's ✕."""
        wanted = (not self.symbol_panel_wanted()) if show is None else bool(show)
        self.update_equation_prefs({"palette_open": wanted})

    def update_equation_prefs(self, prefs: dict) -> None:
        """Remember changed equation preferences and tell the application to save them."""
        self._equation_prefs.update(prefs)
        self.equation_prefs_changed.emit(dict(prefs))

    @property
    def equation_dialog(self) -> Optional[EquationDialog]:
        """The open equation window, if any."""
        return self._equation_dialog

    def close_equation_dialog(self) -> None:
        """Discard an open equation window (its insert position is no longer valid)."""
        dialog = self._equation_dialog
        if dialog is not None:
            dialog.reject()

    def _open_equation_dialog(
        self, initial_latex: str, cursor_to_replace: Optional[QTextCursor], mode: Optional[str]
    ) -> None:
        self.end_equation_edit()    # the window and the note must not both be editing one equation
        existing = self._equation_dialog
        if existing is not None:
            # One window at a time: bring it forward. Choosing "Edit" on another equation
            # points the open window at that one instead.
            if cursor_to_replace is not None:
                self._equation_target = QTextCursor(cursor_to_replace)
                self._equation_replacing = True
                existing.set_initial_latex(initial_latex)
                if mode:
                    existing.set_mode(mode)
            existing.show()
            existing.raise_()
            existing.activateWindow()
            return
        prefs = self._equation_prefs
        dialog = EquationDialog(
            self,
            initial_text=initial_latex,
            foreground=self._equation_foreground,
            font_size=self._equation_font_size,
            mode=mode or prefs.get("last_mode") or "visual",
            favorite_items=prefs.get("favorites"),
            palette_open=bool(prefs.get("palette_open", True)),
            prefs_changed=self.update_equation_prefs,
            dialog_size=prefs.get("dialog_size"),
            dialog_size_compact=prefs.get("dialog_size_compact"),
            fav_collapsed=bool(prefs.get("fav_collapsed", False)),
            all_collapsed=bool(prefs.get("all_collapsed", False)),
            templates=prefs.get("templates"),
            shortcut_mode=prefs.get("shortcut_mode", "Ctrl+Shift+L"),
            shortcut_symbols=prefs.get("shortcut_symbols", "Ctrl+Shift+S"),
        )
        # The insert position is remembered as a cursor: Qt keeps it correct while the
        # user keeps typing elsewhere in the note.
        self._equation_target = QTextCursor(cursor_to_replace if cursor_to_replace is not None
                                            else self.textCursor())
        self._equation_replacing = cursor_to_replace is not None
        self._equation_dialog = dialog
        dialog.finished.connect(lambda result, d=dialog: self._on_equation_dialog_finished(d, result))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        self.equation_dialog_opened.emit(dialog)

    def _on_equation_dialog_finished(self, dialog: EquationDialog, result: int) -> None:
        if dialog is not self._equation_dialog:
            dialog.deleteLater()
            return
        target, replacing = self._equation_target, self._equation_replacing
        self._equation_dialog = None
        self._equation_target = None
        try:
            if result:
                latex = dialog.equation_text()
                kind = dialog.editor_kind
                if latex and target is not None and target.document() is self.document():
                    if replacing:
                        if self._is_equation_selection(target):
                            self._replace_equation_at_cursor(target, latex, editor=kind)
                    else:
                        self.insert_equation(latex, editor=kind, cursor=target)
        finally:
            dialog.deleteLater()

    def _is_equation_selection(self, cursor: QTextCursor) -> bool:
        """True while ``cursor`` still selects an equation (the note may have changed)."""
        if not cursor.hasSelection() or cursor.selectionEnd() - cursor.selectionStart() != 1:
            return False
        fmt = cursor.charFormat()
        return fmt.isImageFormat() and is_equation_name(fmt.toImageFormat().name())

    # -- internal -----------------------------------------------------------

    def _merge_char_format(self, fmt: QTextCharFormat) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        cursor.mergeCharFormat(fmt)
        self.mergeCurrentCharFormat(fmt)

    # -- context menu for images and rich text ------------------------------

    def contextMenuEvent(self, event) -> None:
        self.end_equation_edit()
        menu = self.build_context_menu(event.pos(), event.globalPos())
        if menu is None:
            super().contextMenuEvent(event)
            return
        menu.exec(event.globalPos())

    def build_context_menu(self, point, global_point) -> Optional[QMenu]:
        """The right-click menu for ``point`` (viewport coordinates), or None for Qt's own.

        * On an equation or picture: that object's menu -- unless it lies inside a selection that
          holds more than just it, then the ordinary selection menu (cut, copy, ... and the
          equation conversions) is what the person asked for, as everywhere else in the text.
        * On a selection: the standard menu plus the equation entries.
        """
        text_cursor = self.textCursor()
        cursor = self._object_cursor_at(point)
        if cursor is not None and self._inside_wider_selection(cursor, text_cursor):
            cursor = None
        if cursor is not None:
            image_format = cursor.charFormat().toImageFormat()
            resource = equation_model.decode_equation_uri(image_format.name())
            menu = QMenu(self)
            if is_component_name(image_format.name()):
                self._build_component_menu(menu, cursor, image_format.name())
            elif resource is not None:
                self._build_equation_menu(menu, cursor, resource)
            else:
                self._build_picture_menu(menu, cursor, image_format)
            return menu
        hit = self.cursorForPosition(point)
        in_table = hit.currentTable() is not None
        if in_table and not (text_cursor.hasSelection() and text_cursor.selectionStart() <= hit.position()
                             <= text_cursor.selectionEnd()):
            self.setTextCursor(hit)             # the clicked cell is what the table commands act on
            text_cursor = self.textCursor()
        if text_cursor.hasSelection() or in_table:
            menu = self.createStandardContextMenu(global_point)
            menu.addSeparator()
            if in_table:
                self.add_table_menu(menu)
                menu.addSeparator()
            if not text_cursor.hasSelection():
                return menu
            if self._selection_equations(text_cursor):
                menu.addAction("Copy as Markdown ($...$)").triggered.connect(
                    lambda _=False, c=QTextCursor(text_cursor): self.copy_equation_as(c, "markdown"))
            elif self.selection_has_math_text():
                menu.addAction("Convert to equation").triggered.connect(self.convert_selection_to_equations)
            else:
                menu.addAction("Turn into equation...").triggered.connect(self.new_equation)
            return menu
        return None

    @staticmethod
    def _inside_wider_selection(obj: QTextCursor, selection: QTextCursor) -> bool:
        """True when the object ``obj`` (a cursor selecting it) sits inside ``selection`` and the
        selection is more than that object alone."""
        if not selection.hasSelection():
            return False
        start, end = selection.selectionStart(), selection.selectionEnd()
        return (start <= obj.selectionStart() and obj.selectionEnd() <= end
                and end - start > obj.selectionEnd() - obj.selectionStart())

    def _build_equation_menu(
        self, menu: QMenu, cursor: QTextCursor, resource: EquationResource
    ) -> None:
        handler = self._image_handler
        fmt = cursor.charFormat().toImageFormat()
        size_text = f"{handler.em_points(fmt):g} pt"
        menu.addAction("Edit in Window...").triggered.connect(
            lambda _=False, c=cursor, r=resource: self._open_equation_editor_for(r, c)
        )
        copy_menu = menu.addMenu("Copy equation as")
        for caption, how in (("LaTeX", "latex"), ("Markdown ($...$)", "markdown"), ("Image", "image")):
            copy_menu.addAction(caption).triggered.connect(
                lambda _=False, c=QTextCursor(cursor), h=how: self.copy_equation_as(c, h))
        menu.addAction("Save equation as...").triggered.connect(
            lambda _=False, c=QTextCursor(cursor): self.save_equation_as(c))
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
        panel_on = self.symbol_panel_wanted()
        panel_action = menu.addAction("Hide symbol panel" if panel_on else "Show symbol panel")
        panel_action.setToolTip("The symbols and tools beside the note while an equation is edited (Ctrl+Shift+S)")
        panel_action.triggered.connect(lambda _=False, c=QTextCursor(cursor), on=panel_on: self._set_panel_from_menu(c, not on))
        menu.addSeparator()
        menu.addAction("Delete Equation").triggered.connect(
            lambda _=False, c=cursor: self._delete_image(c)
        )

    def _set_panel_from_menu(self, cursor: QTextCursor, show: bool) -> None:
        """"Show symbol panel": switch it on and start editing this equation, so it appears now."""
        self.toggle_symbol_panel(show)
        if show:
            self.begin_equation_edit(cursor.selectionStart(), caret="end")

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

    # -- dragging a picture's corner handles to resize it ---------------------------------

    _HANDLE = 9                                   # handle square, logical pixels
    _HANDLE_CURSORS = {
        "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
        "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
    }
    _MIN_PICTURE_WIDTH = 40
    _MAX_PICTURE_WIDTH = 2000

    def _selected_picture(self) -> Optional[QTextCursor]:
        """A cursor selecting the one plain picture that is selected (not an equation or a
        diagram), or None."""
        cursor = self.textCursor()
        if not cursor.hasSelection() or cursor.selectionEnd() - cursor.selectionStart() != 1:
            return None
        if self.document().characterAt(cursor.selectionStart()) != self._OBJECT_CHAR:
            return None
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return None
        name = fmt.toImageFormat().name()
        if is_equation_name(name) or is_component_name(name):
            return None
        return cursor

    def _picture_rect(self, cursor: QTextCursor) -> Optional[QRectF]:
        """Where the picture ``cursor`` selects is drawn, in viewport coordinates."""
        document = self.document()
        position = cursor.selectionStart()
        block = document.findBlock(position)
        layout = block.layout()
        if layout is None or layout.lineCount() == 0:
            return None
        offset = position - block.position()
        line = layout.lineForTextPosition(offset)
        if not line.isValid():
            return None
        fmt = cursor.charFormat().toImageFormat()
        size = self._image_handler.intrinsicSize(document, position, fmt)
        origin = layout.position()
        x = origin.x() + line.cursorToX(offset)[0]
        bottom = origin.y() + line.y() + line.ascent()      # inline pictures sit on the baseline
        rect = QRectF(x, bottom - size.height(), size.width(), size.height())
        return rect.translated(-self.horizontalScrollBar().value(), -self.verticalScrollBar().value())

    def _handle_rects(self, rect: QRectF) -> dict:
        h = float(self._HANDLE)
        return {
            "nw": QRectF(rect.left() - h / 2, rect.top() - h / 2, h, h),
            "ne": QRectF(rect.right() - h / 2, rect.top() - h / 2, h, h),
            "sw": QRectF(rect.left() - h / 2, rect.bottom() - h / 2, h, h),
            "se": QRectF(rect.right() - h / 2, rect.bottom() - h / 2, h, h),
        }

    def _handle_at(self, point) -> Optional[str]:
        picture = self._selected_picture()
        if picture is None:
            return None
        rect = self._picture_rect(picture)
        if rect is None:
            return None
        pos = QPointF(point)
        for name, box in self._handle_rects(rect).items():
            if box.adjusted(-3, -3, 3, 3).contains(pos):
                return name
        return None

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        self._paint_table_guide()
        picture = self._selected_picture()
        if picture is None:
            return
        rect = self._picture_rect(picture)
        if rect is None:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(self._accent_color)
        painter.setPen(QPen(accent, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect)
        painter.setBrush(QColor("#ffffff"))
        for box in self._handle_rects(rect).values():
            painter.drawRect(box)
        painter.end()

    def _begin_picture_resize(self, handle: str, event) -> None:
        picture = self._selected_picture()
        rect = self._picture_rect(picture)
        fmt = picture.charFormat().toImageFormat()
        self._resize_drag = {
            "cursor": QTextCursor(picture), "handle": handle, "x": event.position().x(),
            "width": max(rect.width(), 1.0), "height": max(rect.height(), 1.0), "started": False,
        }

    def _update_picture_resize(self, event) -> None:
        drag = self._resize_drag
        dx = event.position().x() - drag["x"]
        if drag["handle"] in ("nw", "sw"):
            dx = -dx                                      # dragging a left handle outwards = wider
        limit = max(self._MIN_PICTURE_WIDTH, self.viewport().width() - 24)
        limit = min(self._MAX_PICTURE_WIDTH, max(limit, drag["width"]))
        width = min(max(drag["width"] + dx, self._MIN_PICTURE_WIDTH), limit)
        width = round(width)
        cursor = QTextCursor(drag["cursor"])
        fmt = cursor.charFormat()
        if not fmt.isImageFormat():
            return
        image_format = fmt.toImageFormat()
        if round(image_format.width()) == width and drag["started"]:
            return
        image_format.setWidth(float(width))
        image_format.setHeight(width * drag["height"] / drag["width"])
        # One drag is one undo step: the first change opens it, the rest join it.
        if drag["started"]:
            cursor.joinPreviousEditBlock()
        else:
            cursor.beginEditBlock()
            drag["started"] = True
        cursor.setCharFormat(image_format)
        cursor.endEditBlock()
        self.viewport().update()

    def _finish_picture_resize(self) -> None:
        self._resize_drag = None
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)   # QTextEdit's default; unsetCursor() would drop it to the arrow
        self.viewport().update()

    # -- double click to edit equation or resize image ---------------------

    def mouseDoubleClickEvent(self, event) -> None:
        """Double-click an equation to edit its LaTeX source, or image to resize.

        While an equation is being edited in place a double-click selects inside it instead."""
        if self._live_mouse_double_click(event):
            return
        cursor = self._object_cursor_at(event.position().toPoint())
        if cursor is not None:
            image_format = cursor.charFormat().toImageFormat()
            if is_component_name(image_format.name()):
                self.request_component_edit(cursor)
                return
            resource = equation_model.decode_equation_uri(image_format.name())
            if resource is not None:
                self._open_equation_editor_for(resource, cursor)
                return
            self._prompt_resize_image(cursor)
            return
        super().mouseDoubleClickEvent(event)

    def _open_equation_editor_for(self, resource: EquationResource, cursor: QTextCursor) -> None:
        """Reopen an existing equation in the mode it was made with (equations from
        older notes with no recorded mode open in the visual mode)."""
        mode = {"basic": "text", "advanced": "visual"}.get(resource.editor or "", "visual")
        self._open_equation_dialog(resource.latex, cursor_to_replace=cursor, mode=mode)

    # -- interactive checkboxes -------------------------------------------

    def mousePressEvent(self, event) -> None:
        if self._live_mouse_press(event):
            return
        if (event.button() == Qt.MouseButton.LeftButton and self.can_edit_equations_inline()
                and not event.modifiers() & (Qt.KeyboardModifier.ShiftModifier
                                             | Qt.KeyboardModifier.ControlModifier)):
            hit = self._object_cursor_at(event.position().toPoint())
            if hit is not None and self.begin_equation_edit(hit.selectionStart(), point=event.position()):
                event.accept()
                return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._begin_table_drag(event.position()):
                event.accept()
                return
            handle = self._handle_at(event.position())
            if handle is not None:
                self._begin_picture_resize(handle, event)
                event.accept()
                return
            if not event.modifiers() & (Qt.KeyboardModifier.ShiftModifier
                                        | Qt.KeyboardModifier.ControlModifier):
                hit = self._object_cursor_at(event.position().toPoint())
                if hit is not None:
                    name = hit.charFormat().toImageFormat().name()
                    if not is_equation_name(name) and not is_component_name(name):
                        self.setTextCursor(hit)          # select the picture: shows its handles
                        self.setFocus()
                        event.accept()
                        return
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

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip and self._live_tooltip(event):
            return True
        if event.type() == QEvent.Type.ToolTip and self._classifier_tooltip(event):
            return True
        return super().viewportEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._table_drag is not None:
            self._update_table_drag(event.position())
            event.accept()
            return
        if self._resize_drag is not None:
            self._update_picture_resize(event)
            event.accept()
            return
        if not self._live_mouse_move(event):
            handle = self._handle_at(event.position())
            if handle is not None:
                self.viewport().setCursor(self._HANDLE_CURSORS[handle])
            elif event.buttons() == Qt.MouseButton.NoButton and self._table_hover(event.position()):
                pass                      # over a column line: the resize cursor is set
            elif event.buttons() == Qt.MouseButton.NoButton:
                self.viewport().setCursor(Qt.CursorShape.IBeamCursor)   # QTextEdit's default; unsetCursor() would drop it to the arrow
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._table_drag is not None:
            self._finish_table_drag()
            event.accept()
            return
        if self._resize_drag is not None:
            self._finish_picture_resize()
            event.accept()
            return
        if not self._live_mouse_release(event):
            super().mouseReleaseEvent(event)

    def inputMethodEvent(self, event) -> None:
        if not self._live_input_method(event):
            super().inputMethodEvent(event)

    def inputMethodQuery(self, query, argument=None):
        live = self._live_input_method_query(query)
        if live is not None:
            return live
        return super().inputMethodQuery(query) if argument is None else super().inputMethodQuery(query, argument)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._live_focus_in()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self._live_focus_out(event.reason())

    def hideEvent(self, event) -> None:
        self.flush_live_equation()      # hidden (tray) with an equation half edited: it is saved
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:
        if self._is_symbols_shortcut(event):
            self.toggle_symbol_panel()          # show / hide the side panel (also while editing in place)
            event.accept()
            return
        if self._live_key_press(event):     # an equation is being edited in place: it gets the key
            return
        if self._live_arrow_enter(event):   # ...or the arrow key walks into the one beside the cursor
            return
        modifiers = event.modifiers()
        key = event.key()
        if key == Qt.Key.Key_Escape and not modifiers:
            self.escape_pressed.emit()
        if self._table_key_press(event):    # Tab / Shift+Tab / Ctrl+Enter inside a table
            return

        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)

        if ctrl and shift and not alt and key == Qt.Key.Key_V:
            self.paste_plain_text()          # never converts LaTeX
            event.accept()
            return
        self._hide_paste_chip()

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
            if key == Qt.Key.Key_E and not shift:
                self.align_center()
                event.accept()
                return
            if key == Qt.Key.Key_L and not shift:
                self.align_left()
                event.accept()
                return
            if key == Qt.Key.Key_R and not shift:
                self.align_right()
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
            if key == Qt.Key.Key_T and shift:
                self.prompt_new_table()
                event.accept()
                return
            if key == Qt.Key.Key_E and shift:
                self.new_equation()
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
