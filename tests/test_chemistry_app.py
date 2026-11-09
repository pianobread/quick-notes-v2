"""Chemistry diagrams inside the app: storage helpers, drawing, and the controller's flows
(with a fake web host client; the real host is covered by test_webhost.py)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import QApplication

from app.web_components import WebComponentController
from app.note_manager import NoteManager
from storage.asset_inline import inline_component_uris
from storage.asset_store import AssetStore, hash_bytes
from storage.catalog import AssetCatalog
from storage.components import ComponentService
from storage.database import Database
from storage.notes_repository import NotesRepository
from storage.preview_cache import PreviewCache
from storage.refs import parse_component_uri
from ui.editor import NoteEditor
from ui.inline_images import tint_svg
from webhost import EditorResult, HostError
from webhost import chemistry

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200"><path d="M0 0L9 9" stroke="black"/></svg>'


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


def result(native=b"KET1", svg=SVG, text="CCO", empty=False, changed=True):
    return EditorResult(
        native=native, native_format="ket", svg=svg, text=text, text_format="smiles",
        empty=empty, editor_version="ketcher-3", changed=changed,
    )


# -- storage helpers ----------------------------------------------------------------------------------

def test_parse_component_uri_is_strict():
    h = "ab" * 32
    assert parse_component_uri(f"component://v1/{h}") == (1, h)
    assert parse_component_uri(f"component://v1/{h.upper()}") == (1, h)
    for bad in (f"component://v1/{h}x", f"component://1/{h}", "component://v1/abc", f"asset://{h}", "", None):
        assert parse_component_uri(bad) is None


def test_preview_cache_roundtrip_sweep_and_limits(tmp_path):
    cache = PreviewCache(tmp_path)
    h = "1" * 64
    assert cache.get(h) is None
    cache.put(h, "ketcher/3", SVG.encode())
    assert cache.get(h) == SVG.encode()
    with pytest.raises(ValueError):
        cache.put(h, "x", b"")
    with pytest.raises(ValueError):
        cache.put(h, "x", b"a" * (8 * 1024 * 1024 + 1))
    other = "2" * 64
    cache.put(other, "k", b"<svg/>")
    assert cache.sweep({h}, min_age_seconds=0) == 1
    assert cache.get(other) is None and cache.get(h) is not None
    assert cache.sweep({h}, min_age_seconds=0) == 0


def test_inline_component_uris_only_resolvable_ones():
    a, b = "a" * 64, "b" * 64
    html = f'<img src="component://v1/{a}"><img src="component://v1/{b}">'
    out = inline_component_uris(html, lambda uri: SVG.encode() if a in uri else None)
    assert "data:image/svg+xml" in out and f"component://v1/{b}" in out and f"component://v1/{a}" not in out
    assert inline_component_uris(html, None) == html

    def boom(uri):
        raise RuntimeError("x")

    assert inline_component_uris(html, boom) == html


def test_tint_svg_replaces_black_only():
    out = tint_svg(b'<path stroke="black" fill="#ff0000" d="M0"/>', QColor(10, 20, 30))
    assert b"rgb(10,20,30)" in out and b"#ff0000" in out and b"black" not in out


# -- controller flows -------------------------------------------------------------------------------

class FakeSession:
    def __init__(self, client, sid, handlers):
        self.id, self.client, self.h, self.focused = sid, client, handlers, 0

    def focus(self):
        self.focused += 1


class FakeClient:
    def __init__(self, command, dispatch=None, **kw):
        self.sessions, self.opened, self.renders, self.fail_open = [], [], [], None
        self.render_result = result()

    def open_editor_async(self, component, **handlers):
        s = FakeSession(self, f"s{len(self.sessions)}", handlers)
        self.opened.append(handlers)
        self.sessions.append(s)
        if self.fail_open:
            handlers["on_open_failed"](self.fail_open)
            handlers["on_closed"]("open_failed")
        return s

    def render(self, component, native, timeout=60.0):
        self.renders.append(native)
        if isinstance(self.render_result, Exception):
            raise self.render_result
        return self.render_result

    def close(self, timeout=3.0):
        pass


class FakeWindow:
    def __init__(self, editor):
        self.editor = editor
        self.loaded = []

    on_top = False

    def winId(self):
        return 0

    def window(self):
        return self

    def windowFlags(self):
        from PySide6.QtCore import Qt
        return Qt.WindowType.Window | (Qt.WindowType.WindowStaysOnTopHint if self.on_top else Qt.WindowType(0))

    def flush_pending_edits(self):
        pass

    def load_note_html(self, html):
        self.loaded.append(html)
        self.editor.set_html(html)


class Env:
    pass


@pytest.fixture
def env(tmp_path, monkeypatch):
    e = Env()
    while QApplication.overrideCursor() is not None:
        QApplication.restoreOverrideCursor()
    e.db = Database(tmp_path / "n.db")
    e.db.connect()
    e.store = AssetStore(tmp_path / "assets")
    e.store.ensure_layout()
    e.catalog = AssetCatalog(e.db)
    e.components = ComponentService(e.store, e.catalog)
    e.notes = NoteManager(NotesRepository(e.db))
    e.note = e.notes.create_note()
    e.editor = NoteEditor()
    e.window = FakeWindow(e.editor)
    e.errors = []
    e.client = FakeClient(["host"])
    monkeypatch.setattr(WebComponentController, "available", lambda self: True)
    monkeypatch.setattr(WebComponentController, "_command", lambda self: ["host"])
    e.ctl = WebComponentController(
        components=e.components, previews=PreviewCache(e.store.cache_dir), note_manager=e.notes,
        window=e.window, show_error=e.errors.append, client_factory=lambda cmd, **kw: e.client,
    )
    yield e
    while QApplication.overrideCursor() is not None:   # a test that left an editor "starting"
        QApplication.restoreOverrideCursor()
    e.editor.close()


def pump():
    QCoreApplication.processEvents()


def submit(env, res, index=-1):
    h = env.client.opened[index]
    h["on_submitted"](res)
    h["on_closed"]("submitted")
    pump()


def uris_in(editor):
    import re
    return re.findall(r"component://v1/[0-9a-f]{64}", editor.to_html())


def test_new_chemistry_is_stored_inserted_and_previewed(env):
    env.ctl.new_chemistry()
    assert len(env.client.opened) == 1
    submit(env, result())
    (uri,) = uris_in(env.editor)
    assert env.ctl.clipboard_text(uri) == "CCO"
    assert env.ctl.preview_svg(uri) == SVG.encode()
    assert env.client.renders == []                       # picture came from the submit
    assert env.errors == []


def test_cancel_and_empty_new_add_nothing(env):
    env.ctl.new_chemistry()
    env.client.opened[0]["on_cancelled"]()
    env.client.opened[0]["on_closed"]("cancelled")
    env.ctl.new_chemistry()
    submit(env, result(native=b"", svg="", text="", empty=True))
    assert uris_in(env.editor) == []


def make_diagram(env, native=b"KET1"):
    env.ctl.new_chemistry()
    submit(env, result(native=native))
    return uris_in(env.editor)[0]


def select_diagram(env):
    cursor = QTextCursor(env.editor.document())
    cursor.setPosition(1 if False else 0)
    cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
    block_cursor = QTextCursor(env.editor.document())
    for pos in range(env.editor.document().characterCount()):
        c = QTextCursor(env.editor.document())
        c.setPosition(pos)
        c.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
        if env.editor.component_uri_of(c):
            return c
    raise AssertionError("no diagram in the document")


def test_edit_replaces_in_place_and_unchanged_keeps_the_stored_one(env):
    old = make_diagram(env)
    env.ctl.edit_component(old, select_diagram(env))
    submit(env, result(native=b"KET2", text="CCN"))
    (new,) = uris_in(env.editor)
    assert new != old and env.ctl.clipboard_text(new) == "CCN"

    env.ctl.edit_component(new, select_diagram(env))
    submit(env, result(native=b"KET2-reexported", changed=False))
    assert uris_in(env.editor) == [new]


def test_editing_the_same_diagram_twice_focuses_the_open_window(env):
    uri = make_diagram(env)
    env.ctl.edit_component(uri, select_diagram(env))
    env.ctl.edit_component(uri, select_diagram(env))
    assert env.client.sessions[-1].focused == 1
    assert len(env.client.opened) == 2                      # the new one, then one edit window (not three)


def test_emptying_an_existing_diagram_removes_it(env):
    uri = make_diagram(env)
    env.ctl.edit_component(uri, select_diagram(env))
    submit(env, result(native=b"", svg="", text="", empty=True))
    assert uris_in(env.editor) == []


def test_result_after_switching_notes_edits_the_stored_note(env):
    uri = make_diagram(env)
    env.notes.update_current_note = None
    first = env.notes.current_note
    env.notes._repository.update(first.id, content_html=env.editor.to_html(), plain_text="")
    env.ctl.edit_component(uri, select_diagram(env))
    other = env.notes.create_note()                         # the person moves on
    env.notes.open_note(other.id)
    env.window.loaded.clear()
    submit(env, result(native=b"KET3", text="CCC"))
    stored = env.notes._repository.get(first.id).content_html
    assert uri not in stored
    (new,) = __import__("re").findall(r"component://v1/[0-9a-f]{64}", stored)
    assert env.ctl.clipboard_text(new) == "CCC"
    assert env.window.loaded == []                          # the other note on screen was not reloaded


def test_unknown_or_damaged_diagram_is_not_opened(env):
    env.ctl.edit_component("component://v1/" + "0" * 64, QTextCursor(env.editor.document()))
    assert env.client.opened == [] and env.errors


def test_open_failures_are_reported(env):
    env.client.fail_open = HostError("webview2_missing", "no runtime")
    env.ctl.new_chemistry()
    assert env.errors and "WebView2" in env.errors[-1]


def test_a_second_click_while_the_editor_starts_opens_nothing_more(env):
    env.ctl.new_chemistry()
    env.ctl.new_chemistry()
    assert len(env.client.opened) == 1
    env.client.opened[0]["on_loaded"]()
    env.ctl.new_chemistry()                                   # once it is up, the next one is allowed
    assert len(env.client.opened) == 2


def test_busy_cursor_is_on_only_while_the_editor_starts(env):
    app = QApplication.instance()
    assert app.overrideCursor() is None
    env.ctl.new_chemistry()
    assert app.overrideCursor() is not None
    env.client.opened[0]["on_loaded"]()
    assert app.overrideCursor() is None
    env.client.opened[0]["on_closed"]("user_closed")
    assert app.overrideCursor() is None


def test_busy_cursor_is_released_when_opening_fails(env):
    env.client.fail_open = HostError("startup_timeout", "slow")
    env.ctl.new_chemistry()
    assert QApplication.instance().overrideCursor() is None
    assert env.errors
    env.client.fail_open = None
    env.ctl.new_chemistry()                                   # a failed start does not block the next try
    assert len(env.client.opened) == 2
    env.client.opened[1]["on_closed"]("user_closed")


def test_a_window_closed_as_saved_without_a_result_is_reported(env):
    env.ctl.new_chemistry()
    env.client.opened[0]["on_closed"]("submitted")
    assert len(env.errors) == 1 and "without handing back" in env.errors[0]


def test_host_dying_is_reported_once(env):
    env.ctl.new_chemistry()
    env.client.opened[0]["on_closed"]("host_died")
    pump()
    assert len(env.errors) == 1


def test_drafts_are_saved_and_dropped(env):
    env.ctl.new_chemistry()
    h = env.client.opened[0]
    h["on_draft"](b"DRAFT", False)
    h["on_draft"](b"", True)
    slots = env.db.connection.execute("SELECT COUNT(*) FROM component_drafts").fetchone()[0]
    assert slots == 1
    submit(env, result())
    assert env.db.connection.execute("SELECT COUNT(*) FROM component_drafts").fetchone()[0] == 0


def test_missing_picture_is_drawn_again_in_the_background(env):
    uri = make_diagram(env)
    info = env.ctl._info(uri)
    for f in env.store.cache_dir.glob(f"{info.native_hash}.*"):
        f.unlink()
    assert env.ctl.preview_svg(uri) is None                 # never blocks
    deadline = time.time() + 5
    while time.time() < deadline and env.ctl.preview_svg(uri) is None:
        pump()
        time.sleep(0.02)
    assert env.ctl.preview_svg(uri) == SVG.encode()
    assert env.client.renders == [b"KET1"]


def test_failed_render_is_not_retried_in_a_loop(env):
    uri = make_diagram(env)
    info = env.ctl._info(uri)
    for f in env.store.cache_dir.glob(f"{info.native_hash}.*"):
        f.unlink()
    env.client.render_result = HostError("render_failed", "bad")
    for _ in range(30):
        env.ctl.preview_svg(uri)
        pump()
        time.sleep(0.02)
    assert len(env.client.renders) == 1


def test_export_embeds_diagrams_and_renders_missing_ones(env):
    uri = make_diagram(env)
    info = env.ctl._info(uri)
    for f in env.store.cache_dir.glob(f"{info.native_hash}.*"):
        f.unlink()
    note = env.notes.current_note
    note = type(note)(**{**note.__dict__, "content_html": f'<p><img src="{uri}"></p>'}) if False else note
    import dataclasses
    note = dataclasses.replace(note, content_html=f'<p><img src="{uri}"></p>')
    (out,) = env.ctl.notes_for_export([note])
    assert "data:image/svg+xml" in out.content_html and "component://" not in out.content_html
    assert env.client.renders == [b"KET1"]


def test_pdf_with_a_diagram_has_a_picture_not_a_placeholder(env):
    pdfexport = pytest.importorskip("pdfexport")
    if not pdfexport.is_available():
        pytest.skip("typst not installed")
    import dataclasses
    uri = make_diagram(env)
    note = dataclasses.replace(env.notes.current_note, content_html=f'<p>x</p><p><img src="{uri}"></p>')
    (prepared,) = env.ctl.notes_for_export([note])
    result = pdfexport.export_notes_to_pdf_bytes([prepared], pdfexport.PdfExportOptions())
    assert result.pdf_bytes.startswith(b"%PDF")
    assert not any("picture" in w.lower() for w in result.warnings)


def test_typst_source_sizes_a_diagram_without_stated_size(env):
    from pdfexport import PdfExportOptions
    from pdfexport.exporter import build_typst_source
    from pdfexport.assets import AssetStore as PdfAssets
    import dataclasses

    uri = make_diagram(env)
    note = dataclasses.replace(env.notes.current_note, content_html=f'<p><img src="{uri}"></p>')
    (prepared,) = env.ctl.notes_for_export([note])
    warnings = []
    source = build_typst_source([prepared], PdfExportOptions(), PdfAssets(), warnings)
    assert "image(" in source and "[picture]" not in source and not warnings
    assert "width: 0" not in source


# -- the toolbar ----------------------------------------------------------------------------------------

def test_insert_menu_holds_image_chemistry_and_flowchart_and_nothing_else_is_on_the_bar(env):
    from PySide6.QtWidgets import QToolButton
    from ui.editor_toolbar import EditorToolbar

    bar = EditorToolbar(env.editor)
    (button,) = [b for b in bar.findChildren(QToolButton) if b.text() == "Insert"]
    assert [a.text() for a in button.menu().actions()] == ["Image...", "Table", "Chemistry diagram", "Flowchart / mind map"]
    assert not [b for b in bar.findChildren(QToolButton) if b.text() in ("🖼", "⚗")]

    asked = []
    env.editor.chemistry_new_requested.connect(lambda: asked.append(1))
    button.menu().actions()[2].trigger()
    assert asked == [1]

    called = []
    bar.add_insert_entry("Mind map", lambda: called.append(1))   # a later editor adds a line, not a button
    button.menu().actions()[-1].trigger()
    assert called == [1]


def test_the_editor_window_is_asked_to_stay_on_top_when_the_note_window_is(env):
    env.ctl.new_chemistry()
    assert env.client.opened[0]["topmost"] is False
    env.client.opened[0]["on_closed"]("user_closed")
    env.window.on_top = True
    env.ctl.new_chemistry()
    assert env.client.opened[1]["topmost"] is True
