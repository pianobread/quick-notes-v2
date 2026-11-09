"""Web-editor components (chemistry diagrams, flowcharts, mind maps) in the note editor: insert, edit,
copy, resize, delete. (Every kind of component; the class used to be called ``ChemistryMixin``.)

A diagram is an inline image whose ``src`` is ``component://v1/<manifest hash>``; the image
handler draws its picture (see ``ui/inline_images.py``). This mixin adds what the editor does
with them. It never opens a window itself: it asks, through the editor's signals
``chemistry_new_requested`` / ``diagram_new_requested`` / ``component_edit_requested``, and the application (see
``app/web_components.py``) runs the web editor and calls back :meth:`insert_component` /
:meth:`replace_component`.

The *provider* given to :meth:`set_component_provider` has two methods, both non blocking:
``preview_svg(uri) -> bytes | None`` and ``clipboard_text(uri) -> str | None``; and optionally
``text_label(uri) -> str``, the name of the "Copy diagram as" text entry, and the pair
``clipboard_payload(uris) -> bytes | None`` / ``accept_clipboard_payload(bytes)`` that let a copy carry
the diagrams themselves (see below).

Copy and paste work like equations (``ui/equation_clipboard.py``). A copy that contains diagrams writes
several formats, so each program takes the one it understands:

* ``text/plain``: each diagram as its text (SMILES, outline); other objects leave no trace.
* ``text/html``: each diagram as a picture (the note's own format keeps ``component://``).
* ``QUICK_MIME``: the note's own HTML, lossless, so pasting into a note brings back *diagrams*, not pictures.
* ``COMPONENTS_MIME``: the diagrams' manifests, data and pictures (``storage/component_transfer.py``), so the
  paste also works in another profile, after a restore, or in a second copy of the app.
* an image, when exactly one diagram alone is selected (chat apps).
"""
from __future__ import annotations

import logging
from typing import List, Optional

from PySide6.QtCore import QByteArray, QMimeData
from PySide6.QtGui import QColor, QGuiApplication, QImage, QTextCharFormat, QTextCursor, QTextImageFormat
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QMenu

from ui import image_export, message_box
from ui.equation_clipboard import QUICK_MIME
from ui.image_export import ExportPicture
from ui.inline_images import COMPONENT_DEFAULT_MAX_WIDTH, COMPONENT_DEFAULT_SCALE, is_component_name

logger = logging.getLogger(__name__)

#: The diagrams of a copy: manifests, their data and pictures, for pasting into another profile.
COMPONENTS_MIME = "application/x-quicknotes-components"
_OBJECT = "\ufffc"


class ComponentMixin:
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

    def request_component_edit(self, cursor: QTextCursor) -> None:
        uri = self.component_uri_of(cursor)
        if uri:
            self.component_edit_requested.emit(uri, QTextCursor(cursor))

    # -- the menu --------------------------------------------------------------------------

    def _build_component_menu(self, menu: QMenu, cursor: QTextCursor, uri: str) -> None:
        menu.addAction("Edit Diagram...").triggered.connect(
            lambda _=False, c=QTextCursor(cursor): self.request_component_edit(c))
        menu.addAction("Copy Diagram").triggered.connect(
            lambda _=False, c=QTextCursor(cursor): self.copy_component(c))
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

    # -- copy and paste of the diagrams themselves -----------------------------------------------

    def _component_uris_in(self, start: int, end: int) -> List[str]:
        """The diagrams between two document positions, in order (one entry per occurrence). Read from the
        text fragments, so it never asks a one-character cursor for a format (see ``equations`` brief)."""
        document = self.document()
        found: List[str] = []
        block = document.findBlock(start)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                fmt = fragment.charFormat()
                if fmt.isImageFormat() and is_component_name(fmt.toImageFormat().name()):
                    first = fragment.position()
                    # an object is one character; a fragment may hold several in a row
                    for at in range(first, first + fragment.length()):
                        if start <= at < end:
                            found.append(fmt.toImageFormat().name())
                it += 1
            block = block.next()
        return found

    def _component_uri_at(self, position: int) -> Optional[str]:
        found = self._component_uris_in(position, position + 1)
        return found[0] if found else None

    def _object_plain_text(self, position: int) -> str:
        """Plain text of the diagram at ``position`` (the equation mixin asks for every non-equation object)."""
        uri = self._component_uri_at(position)
        return (self._clipboard_text_of(uri) or "") if uri else ""

    def _plain_text_of_selection(self, start: int, plain: str) -> str:
        """``plain`` (the selection's text, one character per document position) with every diagram
        replaced by its text and every other object dropped."""
        out = []
        for offset, ch in enumerate(plain):
            out.append(self._object_plain_text(start + offset) if ch == _OBJECT else ch)
        return "".join(out)

    @staticmethod
    def _plain_copy_of(source: QMimeData) -> QMimeData:
        """The same formats in an ordinary QMimeData, whose entries stay what we set them to."""
        mime = QMimeData()
        for fmt in source.formats():
            if fmt not in ("text/plain", "text/html") and not fmt.startswith("application/x-qt-image"):
                mime.setData(fmt, source.data(fmt))
        if source.hasHtml():
            mime.setHtml(source.html())
        if source.hasText():
            mime.setText(source.text())
        return mime

    def _add_component_formats(self, mime: QMimeData) -> QMimeData:
        """``mime`` (what Qt or the equation mixin made of the selection) plus what a diagram needs: see the
        module docstring. A selection without a diagram is returned as it is."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return mime
        try:
            uris = self._component_uris_in(cursor.selectionStart(), cursor.selectionEnd())
            if not uris:
                return mime
            from_equations = mime.hasFormat(QUICK_MIME)       # the equation mixin already wrote the note format
            if not from_equations:
                mime = self._plain_copy_of(mime)              # Qt's own object recomputes text/html on every read
            fragment = cursor.selection()
            if not from_equations:
                mime.setData(QUICK_MIME, QByteArray(fragment.toHtml().encode("utf-8")))
                text = self._plain_text_of_selection(cursor.selectionStart(), fragment.toPlainText())
                if text.strip():
                    mime.setText(text)
                else:
                    mime.removeFormat("text/plain")           # not a row of object-replacement characters
            provider = self._component_provider
            if provider is not None and hasattr(provider, "clipboard_payload"):
                payload = provider.clipboard_payload(list(dict.fromkeys(uris)))
                if payload:
                    mime.setData(COMPONENTS_MIME, QByteArray(payload))
            if not from_equations and fragment.toPlainText() == _OBJECT:       # one diagram and nothing else
                image = self.component_png_image(uris[0])
                if image is not None:
                    mime.setImageData(image)
        except Exception:  # noqa: BLE001 - a copy must never fail because of the extras
            logger.exception("could not add the diagram clipboard formats")
        return mime

    def import_clipboard_components(self, source: QMimeData) -> None:
        """Before a paste: store the diagrams the clipboard carries, so the note can show them."""
        if not source.hasFormat(COMPONENTS_MIME):
            return
        provider = self._component_provider
        if provider is None or not hasattr(provider, "accept_clipboard_payload"):
            return
        try:
            provider.accept_clipboard_payload(bytes(source.data(COMPONENTS_MIME)))
        except Exception:  # noqa: BLE001 - the paste still goes ahead, with a placeholder
            logger.exception("could not take over the pasted diagrams")

    def copy_component(self, cursor: QTextCursor) -> None:
        """Copy the diagram selected by ``cursor`` the way Ctrl+C would (every format)."""
        self.setTextCursor(QTextCursor(cursor))
        self.copy()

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
