"""Copy and paste of equations for the note editor (``NoteEditor`` mixes this in).

Paste
    Plain text that contains LaTeX (``$..$``, ``$$..$$``, ``\\[..\\]``, ``\\begin{align}``,
    fenced blocks, a bare ``\\frac{..}{..}`` line ...) is turned into equations, in one undo
    step, after RaTeX has accepted each piece. A small chip next to the caret offers
    *Keep as text* (or *Convert* when the setting says "ask"). Ctrl+Shift+V always pastes
    plain text.

Copy
    Every copy that contains an equation writes several formats, so each program takes the
    one it understands: ``text/plain`` with the LaTeX (``$..$``), ``text/html`` with the
    equations as inline pictures (alt text = the LaTeX), a lossless Quick Notes format for
    pasting back, and, when exactly one equation is selected, an image.

The detection itself lives in ``equations/latex_detect.py``.
"""
from __future__ import annotations

import base64
import html as html_lib
import logging
import re
from typing import List, Optional, Tuple

from PySide6.QtCore import QByteArray, QMimeData, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit

from equations import latex_detect, renderer
from equations import model as equation_model
from equations.latex_detect import DISPLAY, HEURISTIC, LIKELY, TEXT, Segment
from equations.renderer import EquationRenderError
from equations.resources import equation_svg
from ui import image_export, message_box
from ui.image_export import ExportPicture
from ui.inline_images import is_equation_name

logger = logging.getLogger(__name__)

QUICK_MIME = "application/x-quicknotes-html"
PASTE_MODES = ("auto", "ask", "never")
_OBJECT = "￼"
_MAYBE_MATH = re.compile(r"[$\\\[]|\^|_\{")
_IMG_TAG = re.compile(r'<img\b[^>]*?src="equation://[^"]*"[^>]*>', re.IGNORECASE)
_MAX_HTML_EQUATIONS = 150


class _PasteChip(QFrame):
    """A small floating bar next to the caret after a paste that contained LaTeX."""

    def __init__(self, parent, accent: str):
        super().__init__(parent)
        self.setObjectName("pasteChip")
        self.setStyleSheet(
            f"#pasteChip {{ background: rgba(32, 32, 36, 235); border: 1px solid {accent};"
            " border-radius: 8px; }"
            " #pasteChip QLabel { color: #e8e8e8; }"
            " #pasteChip QPushButton { color: #e8e8e8; border: none; padding: 2px 8px;"
            " border-radius: 5px; background: rgba(255,255,255,28); }"
            " #pasteChip QPushButton:hover { background: rgba(255,255,255,60); }"
        )
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(8, 4, 6, 4)
        self._lay.setSpacing(6)
        self._label = QLabel()
        self._lay.addWidget(self._label)
        self._buttons: List[QPushButton] = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(6000)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_options(self, text: str, actions: List[Tuple[str, object]], at: QPoint) -> None:
        for b in self._buttons:
            self._lay.removeWidget(b)
            b.deleteLater()
        self._buttons = []
        self._label.setText(text)
        for caption, callback in actions:
            b = QPushButton(caption)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, cb=callback: cb())
            self._lay.addWidget(b)
            self._buttons.append(b)
        self.adjustSize()
        parent = self.parentWidget()
        x, y = at.x(), at.y()
        if parent is not None:
            x = max(4, min(x, parent.width() - self.width() - 4))
            y = max(4, min(y, parent.height() - self.height() - 4))
        self.move(x, y)
        self.show()
        self.raise_()
        self._timer.start()


class EquationClipboardMixin:
    """Mixed into ``NoteEditor`` (before ``QTextEdit``)."""

    # ---- configuration ------------------------------------------------------------
    def _init_equation_clipboard(self) -> None:
        self._latex_paste_mode = "auto"
        self._latex_copy_format = "dollar"
        self._paste_chip: Optional[_PasteChip] = None
        self._paste_region: Optional[Tuple[QTextCursor, QTextCursor]] = None
        self._paste_state: dict = {}
        self._latex_validator = None

    def set_latex_clipboard_prefs(self, paste_mode: str, copy_format: str) -> None:
        self._latex_paste_mode = paste_mode if paste_mode in PASTE_MODES else "auto"
        self._latex_copy_format = copy_format if copy_format in latex_detect.COPY_FORMATS else "dollar"

    def _validator(self):
        if self._latex_validator is None:
            self._latex_validator = latex_detect.make_renderer_validator()
        return self._latex_validator

    def set_latex_validator(self, validator) -> None:
        """Tests and unusual setups can replace the 'does RaTeX accept it' check."""
        self._latex_validator = validator

    # ---- equations inside a selection ------------------------------------------------
    def _selection_equations(self, cursor: QTextCursor) -> List[Tuple[Optional[str], bool, int]]:
        """One ``(latex or None, alone_on_its_line, position)`` per object in the selection,
        in document order. ``None`` is a picture, not an equation."""
        document = self.document()
        out: List[Tuple[Optional[str], bool, int]] = []
        for pos in range(cursor.selectionStart(), cursor.selectionEnd()):
            if document.characterAt(pos) != _OBJECT:
                continue
            probe = QTextCursor(document)
            probe.setPosition(pos)
            probe.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
            fmt = probe.charFormat()
            if not fmt.isImageFormat():
                continue
            name = fmt.toImageFormat().name()
            resource = equation_model.decode_equation_uri(name) if is_equation_name(name) else None
            alone = document.findBlock(pos).text().strip() == _OBJECT
            out.append((resource.latex if resource else None, alone, pos))
        return out

    def _equation_size_pt(self, position: int) -> float:
        document = self.document()
        probe = QTextCursor(document)
        probe.setPosition(position)
        probe.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
        try:
            return float(self._image_handler.em_points(probe.charFormat().toImageFormat()))
        except Exception:  # noqa: BLE001 - fall back to the default size
            return float(self._equation_font_size)

    # ---- copy ---------------------------------------------------------------------------
    def selection_as_text(self, cursor: Optional[QTextCursor] = None, style: Optional[str] = None) -> str:
        """The selection as plain text with each equation written as LaTeX."""
        cursor = cursor or self.textCursor()
        style = style or self._latex_copy_format
        plain = cursor.selection().toPlainText()
        if _OBJECT not in plain:
            return plain
        found = self._selection_equations(cursor)
        parts = plain.split(_OBJECT)
        out = [parts[0]]
        for i, part in enumerate(parts[1:]):
            if i < len(found):
                latex, alone, pos = found[i]
                if latex is not None:
                    out.append(latex_detect.wrap_latex(latex, alone, style))
                else:
                    out.append(self._object_plain_text(pos))
            out.append(part)
        return "".join(out)

    def _object_plain_text(self, position: int) -> str:
        """The plain text for a picture-like object that is not an equation (a diagram says its SMILES
        or outline; ``ComponentMixin`` overrides this). A plain picture has none."""
        return ""

    def createMimeDataFromSelection(self) -> QMimeData:  # noqa: N802
        base = super().createMimeDataFromSelection()          # type: ignore[misc]
        cursor = self.textCursor()
        try:
            found = self._selection_equations(cursor) if cursor.hasSelection() else []
            if not any(latex is not None for latex, _a, _p in found):
                return base
            fragment = cursor.selection()
            original_html = fragment.toHtml()
            mime = QMimeData()
            mime.setText(self.selection_as_text(cursor))
            mime.setHtml(self._html_with_pictures(original_html, found))
            mime.setData(QUICK_MIME, QByteArray(original_html.encode("utf-8")))
            equations = [f for f in found if f[0] is not None]
            if len(equations) == 1 and len(found) == 1 and not fragment.toPlainText().replace(_OBJECT, "").strip():
                image = self._equation_png_image(equations[0][0], equations[0][2])
                if image is not None:
                    mime.setImageData(image)
            return mime
        except Exception:  # noqa: BLE001 - a copy must never fail because of the extras
            logger.exception("could not build the equation clipboard formats")
            return base

    def equation_export_picture(self, latex: str, position: int) -> Optional[ExportPicture]:
        """The equation as an exportable vector picture, black, at its size in the note."""
        try:
            drawn = equation_svg(latex, foreground="#000000", font_size=self._equation_size_pt(position))
        except EquationRenderError:
            return None
        return ExportPicture(drawn.svg.encode("utf-8"), drawn.width, drawn.height)

    def _picture_for_clipboard(self, latex: str, position: int) -> Optional[QImage]:
        """The equation in black on transparent, sharp enough for Word / mail."""
        picture = self.equation_export_picture(latex, position)
        return image_export.render_image(picture) if picture is not None else None

    def _html_with_pictures(self, original_html: str, found) -> str:
        tags = list(_IMG_TAG.finditer(original_html))
        if not tags:
            return original_html
        out: List[str] = []
        last = 0
        equation_index = 0
        for tag in tags:
            out.append(original_html[last:tag.start()])
            last = tag.end()
            latex = None
            while equation_index < len(found):
                candidate = found[equation_index]
                equation_index += 1
                if candidate[0] is not None:
                    latex, pos = candidate[0], candidate[2]
                    break
            if latex is None:
                out.append(tag.group(0))
                continue
            image = self._picture_for_clipboard(latex, pos) if equation_index <= _MAX_HTML_EQUATIONS else None
            if image is None:
                out.append(html_lib.escape(latex_detect.wrap_latex(latex, False, "dollar")))
                continue
            ratio = max(1.0, image.devicePixelRatio())
            data = base64.b64encode(image_export.png_bytes(image)).decode("ascii")
            out.append(
                f'<img src="data:image/png;base64,{data}" alt="{html_lib.escape(latex, quote=True)}"'
                f' width="{round(image.width() / ratio)}" height="{round(image.height() / ratio)}"'
                ' style="vertical-align:middle" />'
            )
        out.append(original_html[last:])
        return "".join(out)

    def _equation_png_image(self, latex: str, position: int) -> Optional[QImage]:
        """One equation as a picture for chat apps: black on white."""
        picture = self.equation_export_picture(latex, position)
        return image_export.render_image(picture, QColor("#ffffff")) if picture is not None else None

    # -- explicit copy actions (context menu) ---------------------------------------------
    def copy_equation_as(self, cursor: QTextCursor, how: str) -> None:
        """``how``: ``latex`` (bare source), ``markdown`` (``$..$``) or ``image``."""
        found = self._selection_equations(cursor)
        equations = [f for f in found if f[0] is not None]
        if not equations:
            return
        clipboard = QGuiApplication.clipboard()
        if how == "image":
            image = self._equation_png_image(equations[0][0], equations[0][2])
            if image is not None:
                clipboard.setImage(image)
            return
        clipboard.setText(self.selection_as_text(cursor, "bare" if how == "latex" else "dollar"))

    def save_equation_as(self, cursor: QTextCursor) -> None:
        """Ask where, then save the equation selected by ``cursor`` as an SVG or PNG file."""
        found = [f for f in self._selection_equations(cursor) if f[0] is not None]
        if not found:
            return
        picture = self.equation_export_picture(found[0][0], found[0][2])
        if picture is None:
            message_box.warning(self, "Quick Notes", "This equation could not be drawn, so it cannot be saved.")
            return
        image_export.save_picture(self, "Save equation as", "equation", picture)

    # ---- paste ---------------------------------------------------------------------------
    def _insert_latex_paste(self, source: QMimeData) -> bool:
        """Handle the Quick Notes format and LaTeX in plain text. True when handled."""
        if source.hasFormat(QUICK_MIME):
            try:
                html = bytes(source.data(QUICK_MIME)).decode("utf-8")
            except UnicodeDecodeError:
                html = ""
            if html:
                self._hide_paste_chip()
                fresh = QMimeData()
                fresh.setHtml(html)
                QTextEdit.insertFromMimeData(self, fresh)       # type: ignore[arg-type]
                return True
        if self._latex_paste_mode == "never" or not source.hasText():
            return False
        text = source.text()
        if not text or len(text) > latex_detect.MAX_DETECT_CHARS or not _MAYBE_MATH.search(text):
            return False
        segments = latex_detect.split_math(text, self._validator())
        sure = latex_detect.math_segments(segments, LIKELY)
        maybe = latex_detect.math_segments(segments, HEURISTIC)
        if not maybe:
            return False
        auto = self._latex_paste_mode == "auto"
        converted_level = LIKELY if auto else None
        region = self._write_segments(self.textCursor(), segments, converted_level)
        self._offer_paste_options(text, segments, region, converted=len(sure) if auto else 0, total=len(maybe))
        return True

    def paste_plain_text(self) -> None:
        """Ctrl+Shift+V: the clipboard as plain text, never converted."""
        self._hide_paste_chip()
        text = QGuiApplication.clipboard().text()
        if text:
            self.textCursor().insertText(text)

    def _write_segments(self, cursor: QTextCursor, segments: List[Segment],
                        convert_from: Optional[str]) -> Tuple[QTextCursor, QTextCursor]:
        """Replace the selection of ``cursor`` by ``segments``; math at or above
        ``convert_from`` becomes equations, the rest goes back in as the text it was.
        One undo step. Returns cursors at the start and end of what was written."""
        need = latex_detect.CONFIDENCE_ORDER.get(convert_from or "", 99)
        text_format = self.currentCharFormat()
        if text_format.isImageFormat():
            text_format = QTextCharFormat()
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        start = QTextCursor(cursor)
        start.setKeepPositionOnInsert(True)
        at_line_start = cursor.atBlockStart()
        for i, seg in enumerate(segments):
            if seg.is_math and latex_detect.CONFIDENCE_ORDER[seg.confidence] >= need:
                if seg.kind == DISPLAY and not at_line_start:
                    cursor.insertText("\n", text_format)
                name = equation_model.encode_equation_uri(seg.text, editor="advanced")
                cursor.insertImage(self._equation_format(name))
                at_line_start = False
                nxt = segments[i + 1] if i + 1 < len(segments) else None
                if seg.kind == DISPLAY and nxt is not None and not (nxt.kind == TEXT and nxt.text.startswith(("\n", "\r"))):
                    cursor.insertText("\n", text_format)
                    at_line_start = True
            else:
                chunk = seg.raw if seg.is_math else seg.text
                cursor.insertText(chunk, text_format)
                if chunk:
                    at_line_start = chunk.endswith("\n")
        cursor.endEditBlock()
        end = QTextCursor(cursor)
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(text_format)
        return start, end

    # -- the chip -----------------------------------------------------------------------
    def _offer_paste_options(self, original: str, segments, region, converted: int, total: int) -> None:
        self._paste_region = region
        self._paste_state = {"original": original, "segments": segments}
        if self._paste_chip is None:
            self._paste_chip = _PasteChip(self.viewport(), getattr(self, "_accent_color", "#4c9ffe"))
        rect = self.cursorRect(region[1])
        at = QPoint(rect.left(), rect.bottom() + 6)
        if converted:
            more = total - converted
            actions = [("Keep as text", self._chip_keep_as_text)]
            if more > 0:
                actions.append((f"Convert {more} more", self._chip_convert_all))
            label = f"Pasted {converted} equation{'s' if converted != 1 else ''}"
        else:
            actions = [(f"Convert to equation{'s' if total != 1 else ''}", self._chip_convert_all)]
            label = f"{total} equation{'s' if total != 1 else ''} found"
        self._paste_chip.show_options(label, actions, at)

    def _hide_paste_chip(self) -> None:
        if getattr(self, "_paste_chip", None) is not None:
            self._paste_chip.hide()
        self._paste_region = None

    def _region_cursor(self) -> Optional[QTextCursor]:
        if self._paste_region is None:
            return None
        start, end = self._paste_region
        if start.document() is not self.document() or end.position() < start.position():
            return None
        cursor = QTextCursor(self.document())
        cursor.setPosition(start.position())
        cursor.setPosition(end.position(), QTextCursor.MoveMode.KeepAnchor)
        return cursor

    def _chip_keep_as_text(self) -> None:
        cursor = self._region_cursor()
        original = self._paste_state.get("original")
        self._hide_paste_chip()
        if cursor is None or original is None:
            return
        cursor.beginEditBlock()
        cursor.insertText(original)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def _chip_convert_all(self) -> None:
        cursor = self._region_cursor()
        segments = self._paste_state.get("segments")
        self._hide_paste_chip()
        if cursor is None or segments is None:
            return
        self._write_segments(cursor, segments, HEURISTIC)

    # ---- converting existing text ---------------------------------------------------------
    def selection_has_math_text(self) -> bool:
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return False
        text = cursor.selection().toPlainText()
        if _OBJECT in text or not _MAYBE_MATH.search(text):
            return False
        return bool(latex_detect.math_segments(latex_detect.split_math(text, self._validator())))

    def convert_selection_to_equations(self) -> bool:
        """Turn the LaTeX in the selected text into equations. False when it found none."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return False
        text = cursor.selection().toPlainText()
        segments = latex_detect.split_math(text, self._validator())
        if not latex_detect.math_segments(segments):
            return False
        self._hide_paste_chip()
        self._write_segments(cursor, segments, HEURISTIC)
        return True
