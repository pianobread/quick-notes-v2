"""Web-editor components (chemistry diagrams, flowcharts, mind maps) in the note editor: insert, edit,
copy, resize, delete. The class keeps its original name, ``ChemistryMixin``.

A diagram is an inline image whose ``src`` is ``component://v1/<manifest hash>``; the image
handler draws its picture (see ``ui/inline_images.py``). This mixin adds what the editor does
with them. It never opens a window itself: it asks, through the editor's signals
``chemistry_new_requested`` / ``diagram_new_requested`` / ``chemistry_edit_requested``, and the application (see
``app/chemistry.py``) runs the web editor and calls back :meth:`insert_component` /
:meth:`replace_component`.

The *provider* given to :meth:`set_component_provider` has two methods, both non blocking:
``preview_svg(uri) -> bytes | None`` and ``clipboard_text(uri) -> str | None``; and optionally
``text_label(uri) -> str``, the name of the "Copy diagram as" text entry.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QByteArray, QMimeData
from PySide6.QtGui import QColor, QGuiApplication, QImage, QTextCharFormat, QTextCursor, QTextImageFormat
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QMenu

from ui import image_export, message_box
from ui.image_export import ExportPicture
from ui.inline_images import COMPONENT_DEFAULT_MAX_WIDTH, COMPONENT_DEFAULT_SCALE, is_component_name

logger = logging.getLogger(__name__)


class ChemistryMixin:
    """Mixed into ``NoteEditor`` (which declares the two signals)."""

    _component_provider = None

    # -- wiring ---------------------------------------------------------------------

    def set_component_provider(self, provider) -> None:
        self._component_provider = provider
        self._image_handler.set_component_provider(provider)
        self.refresh_components()

    def refresh_components(self) -> None:
        """Pictures changed (one was just drawn): measure and paint every diagram again."""
        self._image_handler.clear_component_cache()
        document = self.document()
        document.markContentsDirty(0, max(document.characterCount(), 1))
        self.viewport().update()

    # -- insert / replace ---------------------------------------------------------------

    def _component_format(self, uri: str) -> QTextImageFormat:
        fmt = QTextImageFormat()
        fmt.setName(uri)
        fmt.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
        return fmt

    def insert_component(self, uri: str, cursor: Optional[QTextCursor] = None) -> None:
        """Insert a diagram at ``cursor`` (default: the caret)."""
        text_format = self.currentCharFormat()
        if text_format.isImageFormat():
            text_format = QTextCharFormat()
        target = cursor if cursor is not None else self.textCursor()
        target.insertImage(self._component_format(uri))
        if cursor is None:
            self.setTextCursor(target)
            self.setCurrentCharFormat(text_format)
        self.content_changed.emit()

    def replace_component(self, cursor: QTextCursor, uri: str) -> None:
        """Swap the diagram selected by ``cursor`` for ``uri`` (a new version of it). Its size is
        reset: the new drawing may have another shape."""
        cursor.insertImage(self._component_format(uri))
        self.content_changed.emit()

    def new_chemistry(self) -> None:
        self.chemistry_new_requested.emit()

    def new_flowchart(self) -> None:
        self.diagram_new_requested.emit()

    # -- finding -----------------------------------------------------------------------

    def _component_cursor_at(self, point) -> Optional[QTextCursor]:
        cursor = self._object_cursor_at(point)
        if cursor is not None and is_component_name(cursor.charFormat().toImageFormat().name()):
            return cursor
        return None

    @staticmethod
    def component_uri_of(cursor: QTextCursor) -> Optional[str]:
        fmt = cursor.charFormat()
        if fmt.isImageFormat() and is_component_name(fmt.toImageFormat().name()):
            return fmt.toImageFormat().name()
        return None

    def request_chemistry_edit(self, cursor: QTextCursor) -> None:
        uri = self.component_uri_of(cursor)
        if uri:
            self.chemistry_edit_requested.emit(uri, QTextCursor(cursor))

    # -- the menu --------------------------------------------------------------------------

    def _build_component_menu(self, menu: QMenu, cursor: QTextCursor, uri: str) -> None:
        menu.addAction("Edit Diagram...").triggered.connect(
            lambda _=False, c=QTextCursor(cursor): self.request_chemistry_edit(c))
        copy_menu = menu.addMenu("Copy diagram as")
        text_action = copy_menu.addAction(self._text_label_of(uri))
        text_action.setEnabled(bool(self._clipboard_text_of(uri)))
        text_action.triggered.connect(lambda _=False, u=uri: self.copy_component_as(u, "text"))
        image_action = copy_menu.addAction("Image")
        image_action.setEnabled(self._preview_of(uri) is not None)
        image_action.triggered.connect(lambda _=False, u=uri: self.copy_component_as(u, "image"))
        save_action = menu.addAction("Save Diagram as...")
        save_action.setEnabled(self._preview_of(uri) is not None)
        save_action.triggered.connect(lambda _=False, u=uri: self.save_component_as(u))

        fmt = cursor.charFormat().toImageFormat()
        size_now = int(fmt.width()) if fmt.width() > 0 else int(self._image_handler.intrinsicSize(
            self.document(), cursor.selectionStart(), fmt).width())
        size_menu = menu.addMenu(f"Diagram Size (Current: {size_now}px)")
        for label, width in (("Small (150px)", 150), ("Medium (300px)", 300), ("Large (500px)", 500)):
            size_menu.addAction(label).triggered.connect(
                lambda _=False, w=width, c=cursor: self._set_image_width(c, w))
        size_menu.addAction("Custom Width...").triggered.connect(
            lambda _=False, c=cursor: self._prompt_resize_image(c))
        reset = size_menu.addAction("Default Size")
        reset.setEnabled(fmt.width() > 0)
        reset.triggered.connect(lambda _=False, c=cursor: self._reset_component_size(c))
        menu.addSeparator()
        menu.addAction("Delete Diagram").triggered.connect(lambda _=False, c=cursor: self._delete_image(c))

    def _reset_component_size(self, cursor: QTextCursor) -> None:
        fmt = cursor.charFormat().toImageFormat()
        self.replace_component(cursor, fmt.name())

    # -- clipboard ----------------------------------------------------------------------------

    def _preview_of(self, uri: str) -> Optional[bytes]:
        provider = self._component_provider
        try:
            return provider.preview_svg(uri) if provider is not None else None
        except Exception:  # noqa: BLE001
            logger.exception("could not get a diagram's picture")
            return None

    def _text_label_of(self, uri: str) -> str:
        """The menu entry for the component's text; a provider without ``text_label`` gets a plain one."""
        provider = self._component_provider
        try:
            return str(provider.text_label(uri)) if provider is not None and hasattr(provider, "text_label") else "Text"
        except Exception:  # noqa: BLE001
            logger.exception("could not get a component's text label")
            return "Text"

    def _clipboard_text_of(self, uri: str) -> Optional[str]:
        provider = self._component_provider
        try:
            return provider.clipboard_text(uri) if provider is not None else None
        except Exception:  # noqa: BLE001
            logger.exception("could not get a diagram's text")
            return None

    def copy_component_as(self, uri: str, how: str) -> bool:
        """Put a diagram on the clipboard as ``text`` (SMILES) or ``image``. False if there is nothing to copy."""
        clipboard = QGuiApplication.clipboard()
        if how == "text":
            text = self._clipboard_text_of(uri)
            if not text:
                return False
            clipboard.setText(text)
            return True
        if how == "image":
            image = self.component_png_image(uri)
            if image is None:
                return False
            mime = QMimeData()
            mime.setImageData(image)
            clipboard.setMimeData(mime)
            return True
        raise ValueError(how)

    def component_export_picture(self, uri: str) -> Optional[ExportPicture]:
        """The diagram as an exportable vector picture, at the size it is first shown in the note."""
        svg = self._preview_of(uri)
        if not svg:
            return None
        renderer = QSvgRenderer(QByteArray(svg))
        size = renderer.defaultSize()
        if not renderer.isValid() or size.isEmpty():
            return None
        shown = min(COMPONENT_DEFAULT_SCALE, COMPONENT_DEFAULT_MAX_WIDTH / size.width())
        return ExportPicture(svg, size.width() * shown, size.height() * shown)

    def component_png_image(self, uri: str) -> Optional[QImage]:
        """The diagram as a picture on white, for programs that cannot show an SVG."""
        picture = self.component_export_picture(uri)
        return image_export.render_image(picture, QColor("white")) if picture is not None else None

    def component_png_bytes(self, uri: str) -> Optional[bytes]:
        """PNG bytes for ``uri``'s picture (used when a selection is copied to other programs)."""
        image = self.component_png_image(uri)
        return image_export.png_bytes(image) if image is not None else None

    def save_component_as(self, uri: str) -> None:
        """Ask where, then save the diagram as an SVG or PNG file."""
        picture = self.component_export_picture(uri)
        if picture is None:
            message_box.warning(self, "Quick Notes", "This diagram has no picture yet, so it cannot be saved.")
            return
        image_export.save_picture(self, "Save diagram as", "diagram", picture)
