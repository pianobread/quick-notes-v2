"""Web editor components in a note: the application side (see docs/briefs/webhost.md,
docs/components/chemistry.md and docs/components/diagram.md).

One object serves every kind of web component (chemistry diagrams, flowcharts and mind maps; a new
kind is one entry in ``app/component_kinds.py``). It owns the web host client and connects four things:

* the note editor (asks for a new / an existing component, shows the picture),
* the web host (the editor window, and headless renders),
* the preview cache (regenerable pictures, storage plan 4.1b),
* storage (manifests and the native document through ``ComponentService``; drafts).

Threads: everything that touches the database or the editor runs on the main thread. The web
host's callbacks are moved there (``_MainThread``). Pictures that are missing are drawn again on
one worker thread, which only reads and writes files.
"""
from __future__ import annotations

import dataclasses
import logging
import threading
import uuid
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from app.component_kinds import CHEMISTRY, DIAGRAM, KINDS, ComponentKind
from storage.asset_store import AssetError, hash_bytes
from storage.component_transfer import export_components, import_components
from storage.components import ComponentService
from storage.preview_cache import PreviewCache
from storage.refs import parse_component_uri
from ui import stay_on_top
from webhost import EditorResult, HostError, WebHostClient, default_command

logger = logging.getLogger(__name__)

#: The host executable and its web files are looked for by ``webhost.default_command``.
PREVIEW_SWEEP_DELAY_MS = 20_000


class _MainThread(QObject):
    """Runs a callable on the thread this object lives on (the main thread), in order."""

    _call = Signal(object)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._call.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def __call__(self, fn: Callable[[], None]) -> None:
        self._call.emit(fn)

    @Slot(object)
    def _run(self, fn) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001 - never let a callback take the event loop down
            logger.exception("web component callback failed")


@dataclasses.dataclass
class _Info:
    native_hash: str
    text: Dict[str, str]
    kind: ComponentKind


@dataclasses.dataclass
class _Job:
    """One open editor window and what to do with its result."""

    note_id: int
    generation: int
    kind: ComponentKind
    cursor: QTextCursor          # selects the component being edited; collapsed for a new one
    old_uri: Optional[str]       # None for a new component
    slot: str                    # draft slot
    session: object = None
    done: bool = False
    loaded: bool = False
    waiting: bool = False        # the busy cursor is on for this job


class WebComponentController(QObject):
    #: A picture was written to the cache: diagrams in the editor should be measured and drawn again.
    previews_changed = Signal()

    def __init__(
        self,
        *,
        components: ComponentService,
        previews: PreviewCache,
        note_manager,
        window,
        show_error: Callable[[str], None],
        client_factory: Optional[Callable[..., WebHostClient]] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self._components = components
        self._catalog = components.catalog
        self._store = components.store
        self._previews = previews
        self._notes = note_manager
        self._window = window
        self._show_error = show_error
        self._client_factory = client_factory or WebHostClient
        self._client: Optional[WebHostClient] = None
        self._main = _MainThread(self)
        self._jobs: Dict[str, _Job] = {}
        self._info_cache: Dict[str, Optional[_Info]] = {}
        self._queue: List[tuple] = []     # (native hash, kind)
        self._worker: Optional[threading.Thread] = None
        self._failed: set = set()
        self._busy: set = set()          # queued or being drawn
        self._reported_unavailable = False
        self.previews_changed.connect(self._window.editor.refresh_components)

        editor = self._window.editor
        editor.set_component_provider(self)
        editor.chemistry_new_requested.connect(self.new_chemistry)
        editor.diagram_new_requested.connect(self.new_flowchart)
        editor.component_edit_requested.connect(self.edit_component)
        QTimer.singleShot(PREVIEW_SWEEP_DELAY_MS, self.sweep_previews)

    # -- the provider the editor draws and copies from ----------------------------------------------

    def preview_svg(self, uri: str) -> Optional[bytes]:
        """The diagram's picture, or None. Never blocks: a missing picture is queued to be drawn again."""
        info = self._info(uri)
        if info is None:
            return None
        data = self._previews.get(info.native_hash)
        if data is None:
            self._schedule(info.native_hash, info.kind)
        return data

    def clipboard_text(self, uri: str) -> Optional[str]:
        info = self._info(uri)
        return (info.text.get("text") or None) if info else None

    def clipboard_payload(self, uris) -> Optional[bytes]:
        """What copying these diagrams must carry so another profile can paste them: each manifest and its
        data (and its picture). None if there is nothing to carry. Never raises."""
        hashes = [parsed[1] for parsed in map(parse_component_uri, uris) if parsed is not None]
        try:
            return export_components(self._catalog, self._store, hashes, previews=self._previews)
        except Exception:  # noqa: BLE001 - a copy must never fail because of the extras
            logger.exception("could not collect diagrams for the clipboard")
            return None

    def accept_clipboard_payload(self, payload: bytes) -> None:
        """A paste carried diagrams: store them (file first, database second) before the note refers to
        them. Anything that cannot be stored is logged; the paste itself still goes ahead and shows the
        placeholder for it."""
        try:
            report = import_components(self._components, payload, previews=self._previews)
        except Exception:  # noqa: BLE001
            logger.exception("could not take over pasted diagrams")
            return
        for manifest_hash in report.available:
            self._info_cache.pop(manifest_hash, None)   # an earlier "unknown" answer is no longer true
        if report.skipped:
            logger.warning("pasted diagrams not stored: %s", report.skipped)
        if report.available:
            self.previews_changed.emit()

    def text_label(self, uri: str) -> str:
        """The context menu's name for the component's text ("Text (SMILES)", "Text (outline)")."""
        info = self._info(uri)
        return info.kind.text_label if info else "Text"

    def _info(self, uri: str) -> Optional[_Info]:
        """What the manifest says, or None for something this build cannot show (unknown type, damaged,
        a newer version): that is drawn as a placeholder and never touched."""
        parsed = parse_component_uri(uri)
        if parsed is None or parsed[0] != 1:
            return None
        manifest_hash = parsed[1]
        if manifest_hash in self._info_cache:
            return self._info_cache[manifest_hash]
        info: Optional[_Info] = None
        try:
            stored = self._catalog.get_manifest(manifest_hash)
            manifest = stored.manifest if stored is not None and stored.usable else None
            kind = KINDS.get(manifest.type) if manifest is not None else None
            if kind is not None and "native" in manifest.blobs:
                info = _Info(manifest.blobs["native"], dict(manifest.text), kind)
        except Exception:  # noqa: BLE001
            logger.exception("could not read the manifest of %.80s", uri)
            return None  # not cached: the database may recover
        self._info_cache[manifest_hash] = info
        return info

    # -- new / edit ---------------------------------------------------------------------------------

    def available(self) -> bool:
        """Whether the host program can be started (it is only started when a diagram is opened)."""
        try:
            command = self._command()
        except Exception:  # noqa: BLE001
            return False
        from pathlib import Path

        first = Path(command[0])
        return first.exists() or len(first.parts) == 1  # a bare name (a test host) is looked up on PATH

    def _command(self) -> List[str]:
        import os

        return default_command(debug=bool(os.environ.get("QUICK_NOTES_WEBHOST_DEBUG")))

    def _get_client(self) -> WebHostClient:
        if self._client is None:
            self._client = self._client_factory(self._command(), dispatch=self._main, idle_exit_seconds=120.0)
        return self._client

    @Slot()
    def new_chemistry(self) -> None:
        """A new chemistry diagram at the caret."""
        self._open(CHEMISTRY, native=None, cursor=QTextCursor(self._window.editor.textCursor()), old_uri=None)

    @Slot()
    def new_flowchart(self) -> None:
        """A new flowchart / mind map at the caret."""
        self._open(DIAGRAM, native=None, cursor=QTextCursor(self._window.editor.textCursor()), old_uri=None)

    @Slot(str, object)
    def edit_component(self, uri: str, cursor: QTextCursor) -> None:
        """Open the component ``uri`` (any kind: its manifest says which editor) for editing."""
        for job in self._jobs.values():
            if job.old_uri == uri and not job.done and job.note_id == self._current_note_id():
                try:
                    job.session.focus()
                except HostError:
                    pass
                return
        info = self._info(uri)
        if info is None:
            self._show_error("This diagram cannot be opened: it was made by a newer version, or its data is damaged.")
            return
        try:
            native = self._store.read(info.native_hash)
        except AssetError as exc:
            logger.warning("diagram data unavailable: %s", exc)
            self._show_error("The data of this diagram is missing or damaged, so it cannot be edited.")
            return
        self._open(info.kind, native=native, cursor=QTextCursor(cursor), old_uri=uri)

    def _current_note_id(self) -> int:
        note = self._notes.current_note
        return note.id if note is not None else 0

    def _open(self, kind: ComponentKind, native: Optional[bytes], cursor: QTextCursor, old_uri: Optional[str]) -> None:
        if any(not j.loaded and not j.done for j in self._jobs.values()):
            return  # an editor is still starting: a second click must not open a second window
        if not self.available():
            self._show_error(
                f"The {kind.editor_name} is not installed. Build it with build_webhost.ps1 "
                "(it needs the .NET SDK and Node.js)."
            )
            return
        job = _Job(
            note_id=self._current_note_id(),
            generation=self._window.editor.document_generation,
            kind=kind,
            cursor=cursor,
            old_uri=old_uri,
            slot=f"{kind.component[:4]}:" + uuid.uuid4().hex[:12],
        )
        try:
            hwnd = int(self._window.winId())
        except Exception:  # noqa: BLE001
            hwnd = None
        # Never wait for the host here: starting it and loading the editor takes seconds the first time, and
        # the host's window is owned by ours, so a blocked main thread would freeze both. The call returns at
        # once; the host's answers come back on the main thread.
        self._set_waiting(job, True)
        try:
            job.session = self._get_client().open_editor_async(
                kind.component,
                native=native,
                title=kind.title,
                owner_hwnd=hwnd,
                topmost=stay_on_top.is_on_top(self._window),
                on_loaded=lambda j=job: self._on_loaded(j),
                on_draft=lambda data, empty, j=job: self._on_draft(j, data, empty),
                on_submitted=lambda result, j=job: self._on_submitted(j, result),
                on_cancelled=lambda j=job: self._on_cancelled(j),
                on_error=lambda message, fatal, j=job: self._on_error(j, message, fatal),
                on_closed=lambda reason, j=job: self._on_closed(j, reason),
                on_open_failed=lambda exc, j=job: self._open_failed(j, exc),
            )
        except HostError as exc:
            self._open_failed(job, exc)
            return
        if not job.done:
            self._jobs[job.session.id] = job

    def _set_waiting(self, job: _Job, on: bool) -> None:
        """A busy cursor while the editor starts, so the click visibly did something."""
        if job.waiting == on:
            return
        job.waiting = on
        if on:
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        else:
            QApplication.restoreOverrideCursor()

    def _on_loaded(self, job: _Job) -> None:
        job.loaded = True
        self._set_waiting(job, False)

    def _open_failed(self, job: _Job, exc: HostError) -> None:
        job.done = True
        self._set_waiting(job, False)
        name = job.kind.editor_name
        logger.warning("could not open the %s: %s (%s)", name, exc, exc.code)
        if exc.code == "webview2_missing":
            self._show_error(f"The Microsoft WebView2 Runtime is required for the {name} and is not installed.")
        else:
            self._show_error(f"Could not start the {name}.\n\n{exc}")

    # -- results (main thread) ---------------------------------------------------------------------

    def _on_draft(self, job: _Job, data: bytes, empty: bool) -> None:
        if empty or job.done:
            return
        try:
            self._components.save_draft(job.note_id, job.slot, data)
        except Exception:  # noqa: BLE001 - a failed checkpoint must never disturb the editing
            logger.warning("could not save a diagram draft", exc_info=True)

    def _on_cancelled(self, job: _Job) -> None:
        job.done = True
        self._drop_draft(job)

    def _on_error(self, job: _Job, message: str, fatal: bool) -> None:
        logger.warning("%s: %s%s", job.kind.editor_name, message, " (fatal)" if fatal else "")
        if fatal:
            self._set_waiting(job, False)
        if fatal and not job.done:
            self._show_error(f"The {job.kind.editor_name} reported a problem:\n\n{message}")

    def _on_closed(self, job: _Job, reason: str) -> None:
        self._set_waiting(job, False)
        if job.session is not None:
            self._jobs.pop(job.session.id, None)
        job.loaded = True
        if reason == "submitted" and not job.done:
            job.done = True  # the window closed as if saved, but its result never reached us
            self._show_error(
                f"The {job.kind.editor_name} closed without handing back the diagram. Your work was checkpointed "
                "a moment before and is kept; please try again."
            )
        if reason == "host_died" and not job.done:
            job.done = True
            self._show_error(
                f"The {job.kind.editor_name} stopped unexpectedly. Your drawing was checkpointed a moment ago "
                "and is kept; it can be recovered after restarting."
            )

    def _on_submitted(self, job: _Job, result: EditorResult) -> None:
        job.done = True
        if result.empty:
            # An emptied canvas on an existing diagram means "remove it"; on a new one there is nothing to add.
            if job.old_uri:
                self._apply(job, None)
            self._drop_draft(job)
            return
        if job.old_uri and result.changed is False:
            self._drop_draft(job)                       # nothing was edited: keep the stored version exactly
            return
        try:
            handle = self._components.create_manifest(**job.kind.manifest_parts(result))
        except Exception as exc:  # noqa: BLE001 - the draft stays, so the work is not lost
            logger.exception("could not store a diagram")
            self._show_error(f"The diagram could not be saved:\n\n{exc}")
            return
        try:  # the picture first, so the note never shows a placeholder for a diagram that was just drawn
            if result.svg:
                self._previews.put(hash_bytes(result.native), result.editor_version, result.svg.encode("utf-8"))
        except Exception:  # noqa: BLE001 - only a cache; it is drawn again when needed
            logger.warning("could not cache a diagram's picture", exc_info=True)
        self._apply(job, handle.uri)
        self._drop_draft(job)
        self.previews_changed.emit()

    def _drop_draft(self, job: _Job) -> None:
        try:
            self._components.finish_draft(job.note_id, job.slot)
        except Exception:  # noqa: BLE001
            logger.debug("could not drop a diagram draft", exc_info=True)

    # -- putting the result into the note --------------------------------------------------------------

    def _apply(self, job: _Job, new_uri: Optional[str]) -> None:
        """``new_uri`` None removes the diagram. In the common case the note is still on screen and the
        change is made there (one undo step, saved by the normal autosave). Otherwise the person has
        moved on; the stored note is changed instead."""
        editor = self._window.editor
        current = self._notes.current_note
        on_screen = (
            current is not None and current.id == job.note_id and editor.document_generation == job.generation
        )
        if on_screen:
            cursor = job.cursor
            if job.old_uri and editor.component_uri_of(cursor) != job.old_uri:
                # The diagram was deleted or moved while its editor was open: put the new one where it was.
                cursor.clearSelection()
                job.old_uri = None
            if new_uri is None:
                if cursor.hasSelection():
                    cursor.removeSelectedText()
                    editor.content_changed.emit()
            elif job.old_uri:
                editor.replace_component(cursor, new_uri)
            else:
                cursor.clearSelection()
                editor.insert_component(new_uri, cursor)
            return
        self._apply_to_stored_note(job, new_uri)

    def _apply_to_stored_note(self, job: _Job, new_uri: Optional[str]) -> None:
        old = job.old_uri

        def transform(html: str) -> Optional[str]:
            if old:
                if old not in html:
                    return None
                return html.replace(old, new_uri, 1) if new_uri else _remove_image_tag(html, old)
            if new_uri is None:
                return None
            tag = f'<p><img src="{new_uri}" /></p>'
            cut = html.rfind("</body>")
            return html + tag if cut < 0 else html[:cut] + tag + html[cut:]

        self._window.flush_pending_edits()
        updated = self._notes.modify_note_html(job.note_id, transform)
        if updated is None:
            self._show_error(
                "The diagram was saved, but the note it belonged to has changed, so it could not be placed in it."
            )
            return
        if self._notes.current_note is not None and self._notes.current_note.id == updated.id:
            self._window.load_note_html(updated.content_html)

    # -- pictures that are missing --------------------------------------------------------------------------

    def _schedule(self, native_hash: str, kind: ComponentKind) -> None:
        if native_hash in self._failed or native_hash in self._busy or not self.available():
            return
        self._busy.add(native_hash)
        self._queue.append((native_hash, kind))
        self._pump()

    def _pump(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        if not self._queue:
            return
        native_hash, kind = self._queue.pop(0)
        client = self._get_client()
        self._worker = threading.Thread(
            target=self._render_one, args=(client, native_hash, kind), name="component-render", daemon=True
        )
        self._worker.start()

    def _render_one(self, client: WebHostClient, native_hash: str, kind: ComponentKind) -> None:
        """Worker thread: files and the host only, never the database or the editor."""
        ok = False
        try:
            native = self._store.read(native_hash)
            result = client.render(kind.component, native)
            if result.svg:
                self._previews.put(native_hash, result.editor_version, result.svg.encode("utf-8"))
                ok = True
        except (AssetError, HostError, ValueError, OSError) as exc:
            logger.warning("could not draw a diagram's picture (%s): %s", native_hash[:12], exc)
        except Exception:  # noqa: BLE001
            logger.exception("unexpected failure drawing a diagram's picture")
        self._main(lambda: self._render_done(native_hash, ok))

    def _render_done(self, native_hash: str, ok: bool) -> None:
        self._busy.discard(native_hash)
        if ok:
            self.previews_changed.emit()
        else:
            self._failed.add(native_hash)
        self._pump()

    def ensure_previews(self, uris, timeout: float = 60.0) -> int:
        """Draw every listed diagram that has no picture yet, one after another, and wait (export uses
        this). Returns how many are still missing. Blocks the caller."""
        missing = 0
        for uri in uris:
            info = self._info(uri)
            if info is None:
                missing += 1
                continue
            if self._previews.get(info.native_hash) is not None:
                continue
            try:
                native = self._store.read(info.native_hash)
                result = self._get_client().render(info.kind.component, native, timeout=timeout)
                self._previews.put(info.native_hash, result.editor_version, result.svg.encode("utf-8"))
            except Exception as exc:  # noqa: BLE001 - export carries on with a placeholder
                logger.warning("could not draw a diagram for export: %s", exc)
                missing += 1
        return missing

    def notes_for_export(self, notes):
        """Copies of ``notes`` whose diagrams are embedded as pictures (drawn first when missing; a
        diagram that cannot be drawn stays a ``component://`` name and becomes "[picture]")."""
        from storage.asset_inline import _COMPONENT_RE_FULL, inline_component_uris

        uris = []
        for note in notes:
            uris.extend(_COMPONENT_RE_FULL.findall(note.content_html or ""))
        if not uris:
            return notes
        self.ensure_previews(dict.fromkeys(uris))
        return [
            dataclasses.replace(n, content_html=inline_component_uris(n.content_html, self.preview_for_export))
            for n in notes
        ]

    def preview_for_export(self, uri: str) -> Optional[bytes]:
        info = self._info(uri)
        return self._previews.get(info.native_hash) if info else None

    # -- housekeeping ------------------------------------------------------------------------------------

    def sweep_previews(self) -> None:
        """Remove cached pictures of documents no manifest refers to any more (they are regenerable)."""
        try:
            keep = set()
            for manifest_hash, _created in self._catalog.list_manifest_rows():
                stored = self._catalog.get_manifest(manifest_hash)
                if stored is not None:
                    keep.update(stored.blob_hashes)
            removed = self._previews.sweep(keep)
            if removed:
                logger.info("Removed %d unused diagram picture(s) from the cache.", removed)
        except Exception:  # noqa: BLE001 - housekeeping never stops the app
            logger.debug("preview sweep failed", exc_info=True)

    def shutdown(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                client.close(timeout=3.0)
            except Exception:  # noqa: BLE001
                logger.debug("web host did not close cleanly", exc_info=True)


def _remove_image_tag(html: str, uri: str) -> Optional[str]:
    """``html`` without the first ``<img ... src="uri" ...>`` tag; None if it is not there."""
    at = html.find(uri)
    if at < 0:
        return None
    start = html.rfind("<img", 0, at)
    end = html.find(">", at)
    if start < 0 or end < 0:
        return None
    return html[:start] + html[end + 1:]
