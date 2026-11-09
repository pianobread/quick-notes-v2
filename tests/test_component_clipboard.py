"""Copy and paste of diagrams (chemistry, flowcharts): they travel as diagrams, like equations do, not as
pictures. Covers the Qt-free transfer (``storage/component_transfer.py``), the editor's clipboard formats
and the paste, also into a second profile. Fixtures are shared with ``test_chemistry_app.py``."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import base64
import json
import re

import pytest
from PySide6.QtCore import QMimeData
from PySide6.QtGui import QGuiApplication, QTextCursor
from PySide6.QtWidgets import QApplication, QMenu

from app.web_components import WebComponentController
from equations import renderer, resources
from equations.model import decode_equation_uri
from storage import component_transfer as transfer
from storage.asset_store import AssetStore, hash_bytes
from storage.catalog import AssetCatalog
from storage.components import ComponentService
from storage.database import Database
from storage.manifest import ComponentManifest, manifest_hash_of
from storage.notes_repository import NotesRepository
from storage.preview_cache import PreviewCache
from app.note_manager import NoteManager
from tests.equation_fakes import FakeRaTeXBridge
from tests.test_chemistry_app import (  # noqa: F401  (fixtures and helpers shared with the chemistry tests)
    SVG, Env, FakeClient, FakeWindow, env, pump, qt_app, result, select_diagram, submit, uris_in,
)
from ui.editor import NoteEditor
from ui.equation_clipboard import QUICK_MIME
from ui.component_support import COMPONENTS_MIME
from webhost import diagram

OBJ = "￼"


@pytest.fixture(autouse=True)
def fake_bridge():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    yield
    renderer.set_bridge_factory(None)
    resources.clear_cache()


def second_profile(tmp_path, monkeypatch):
    """Another profile: its own database, asset store and controller (a fake web host that cannot draw)."""
    e = Env()
    (tmp_path / "other").mkdir(exist_ok=True)
    e.db = Database(tmp_path / "other" / "n.db")
    e.db.connect()
    e.store = AssetStore(tmp_path / "other" / "assets")
    e.store.ensure_layout()
    e.catalog = AssetCatalog(e.db)
    e.components = ComponentService(e.store, e.catalog)
    e.notes = NoteManager(NotesRepository(e.db))
    e.note = e.notes.create_note()
    e.editor = NoteEditor()
    e.window = FakeWindow(e.editor)
    e.errors = []
    e.client = FakeClient(["host"])
    e.client.render_result = RuntimeError("this host cannot draw")
    e.ctl = WebComponentController(
        components=e.components, previews=PreviewCache(e.store.cache_dir), note_manager=e.notes,
        window=e.window, show_error=e.errors.append, client_factory=lambda cmd, **kw: e.client,
    )
    return e


def make_diagram(env, res=None):
    """Draw a new chemistry diagram through the controller; returns its component URI."""
    env.ctl.new_chemistry()
    submit(env, res or result())
    return uris_in(env.editor)[-1]


def select_all(editor):
    cursor = QTextCursor(editor.document())
    cursor.select(QTextCursor.SelectionType.Document)
    editor.setTextCursor(cursor)


# -- the transfer, without Qt --------------------------------------------------------------------------------

def test_export_then_import_into_another_profile_is_verbatim(env, tmp_path, monkeypatch):
    uri = make_diagram(env)
    manifest_hash = uri.rsplit("/", 1)[1]
    payload = transfer.export_components(env.catalog, env.store, [manifest_hash], previews=env.ctl._previews)
    other = second_profile(tmp_path, monkeypatch)
    assert other.catalog.get_manifest(manifest_hash) is None

    report = transfer.import_components(other.components, payload, previews=other.ctl._previews)

    assert report.ok and report.available == [manifest_hash]
    here, there = env.catalog.get_manifest(manifest_hash), other.catalog.get_manifest(manifest_hash)
    assert there.json == here.json and there.hash == manifest_hash        # byte for byte, so the HTML needs no change
    native = there.manifest.blobs["native"]
    assert other.store.read(native) == b"KET1"
    assert other.ctl._previews.get(native) == SVG.encode()                # the picture came along


def test_importing_into_the_same_profile_stores_nothing_new(env):
    uri = make_diagram(env)
    manifest_hash = uri.rsplit("/", 1)[1]
    payload = transfer.export_components(env.catalog, env.store, [manifest_hash], previews=env.ctl._previews)
    before = len(env.catalog.list_manifest_rows())
    report = transfer.import_components(env.components, payload, previews=env.ctl._previews)
    assert report.ok and len(env.catalog.list_manifest_rows()) == before


def test_a_manifest_of_an_unknown_type_travels_untouched(env, tmp_path, monkeypatch):
    blob = env.components.store_blob(b"future bytes")
    text = json.dumps({"type": "hologram", "schema_version": 9, "text": {}, "blobs": {"n": blob}, "extra": 1},
                      sort_keys=True, separators=(",", ":"))
    h = manifest_hash_of(text)
    env.catalog.put_manifest_verbatim(h, text)
    payload = transfer.export_components(env.catalog, env.store, [h])
    other = second_profile(tmp_path, monkeypatch)
    assert transfer.import_components(other.components, payload).ok
    assert other.catalog.get_manifest(h).json == text and other.store.read(blob) == b"future bytes"


def test_export_leaves_out_what_is_missing_damaged_or_too_big(env):
    uri = make_diagram(env)
    h = uri.rsplit("/", 1)[1]
    assert transfer.export_components(env.catalog, env.store, ["0" * 64]) is None            # unknown manifest
    assert transfer.export_components(env.catalog, env.store, [h], max_bytes=10) is None     # too big for a copy
    native = env.catalog.get_manifest(h).manifest.blobs["native"]
    env.store.path_for(native).chmod(0o644)
    env.store.path_for(native).write_bytes(b"damaged")
    assert transfer.export_components(env.catalog, env.store, [h]) is None                   # never carries bad bytes
    assert transfer.export_components(env.catalog, env.store, []) is None


def payload_of(entries):
    return json.dumps({"format": 1, "components": entries}).encode()


def test_import_rejects_bad_payloads_without_raising(env, tmp_path, monkeypatch):
    other = second_profile(tmp_path, monkeypatch)
    for junk in (b"", b"not json", b"[]", b'{"format": 2, "components": []}', b'{"format": 1, "components": 5}',
                 b"\xff\xfe", b'{"format": 1}'):
        report = transfer.import_components(other.components, junk)
        assert not report.ok and not report.available
    assert not transfer.import_components(other.components, b" " * (transfer.MAX_IMPORT_BYTES + 1)).ok
    assert other.catalog.list_manifest_rows() == []


def test_import_checks_every_name_against_its_content(env, tmp_path, monkeypatch):
    blob = env.components.store_blob(b"KET1")
    manifest = ComponentManifest.build("chemistry", 1, {"text": "CCO"}, {"native": blob})
    h, text = manifest.hash, manifest.to_json()
    good = base64.b64encode(b"KET1").decode()
    other = second_profile(tmp_path, monkeypatch)

    cases = {
        "text does not hash to the key": {"hash": "a" * 64, "manifest": text, "blobs": {blob: good}},
        "blob bytes are not what the name says": {"hash": h, "manifest": text,
                                                   "blobs": {blob: base64.b64encode(b"other").decode()}},
        "blob is not base64": {"hash": h, "manifest": text, "blobs": {blob: "***"}},
        "blob not sent and not here": {"hash": h, "manifest": text, "blobs": {}},
        "manifest is not text": {"hash": h, "manifest": 5, "blobs": {blob: good}},
        "hash is not a hash": {"hash": "../../x", "manifest": text, "blobs": {blob: good}},
    }
    for label, entry in cases.items():
        report = transfer.import_components(other.components, payload_of([entry]))
        assert not report.available and report.skipped, label
        assert other.catalog.list_manifest_rows() == [], label
    # one bad entry does not stop a good one after it
    report = transfer.import_components(
        other.components, payload_of([cases["blob is not base64"], {"hash": h, "manifest": text, "blobs": {blob: good}}])
    )
    assert report.available == [h] and len(report.skipped) == 1


def test_a_sent_picture_only_fills_a_gap_and_only_for_the_manifests_own_blob(env, tmp_path, monkeypatch):
    uri = make_diagram(env)
    h = uri.rsplit("/", 1)[1]
    stored = env.catalog.get_manifest(h)
    native = stored.manifest.blobs["native"]
    other = second_profile(tmp_path, monkeypatch)
    other.ctl._previews.put(native, "mine", b"<svg>mine</svg>")
    entry = {"hash": h, "manifest": stored.json, "blobs": {native: base64.b64encode(b"KET1").decode()},
             "previews": {native: "<svg>theirs</svg>", "f" * 64: "<svg>stray</svg>"}}
    assert transfer.import_components(other.components, payload_of([entry]), previews=other.ctl._previews).ok
    assert other.ctl._previews.get(native) == b"<svg>mine</svg>"             # not replaced
    assert other.ctl._previews.get("f" * 64) is None                          # not one of the manifest's blobs


# -- the editor's clipboard formats ------------------------------------------------------------------------------------

def test_copying_a_diagram_alone_writes_every_format(env):
    uri = make_diagram(env)
    cursor = select_diagram(env)
    env.editor.setTextCursor(cursor)
    mime = env.editor.createMimeDataFromSelection()

    assert mime.text() == "CCO"                                               # SMILES, not an object character
    assert OBJ not in mime.text()
    assert "component://" not in mime.html() and "data:image/" in mime.html() # other programs get a picture
    assert uri.encode() in bytes(mime.data(QUICK_MIME))                       # the note's own format keeps the diagram
    assert mime.hasFormat(COMPONENTS_MIME) and mime.hasImage()


def test_copying_text_around_a_diagram_keeps_the_text_and_the_diagram_text(env):
    make_diagram(env)
    env.editor.moveCursor(QTextCursor.MoveOperation.Start)
    env.editor.insertPlainText("see ")
    env.editor.moveCursor(QTextCursor.MoveOperation.End)
    env.editor.insertPlainText(" now")
    select_all(env.editor)
    mime = env.editor.createMimeDataFromSelection()
    assert mime.text() == "see CCO now"
    assert not mime.hasImage()                                                # more than one diagram alone: no image


def test_a_selection_without_a_diagram_is_untouched(env):
    env.editor.insertPlainText("just words")
    select_all(env.editor)
    mime = env.editor.createMimeDataFromSelection()
    assert mime.text() == "just words"
    assert not mime.hasFormat(QUICK_MIME) and not mime.hasFormat(COMPONENTS_MIME)


def test_a_diagram_without_text_leaves_no_object_characters(env):
    make_diagram(env, result(text=""))
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()
    assert OBJ not in mime.text() and mime.hasFormat(QUICK_MIME)


def test_copy_then_paste_in_the_same_note_gives_a_diagram_not_a_picture(env):
    uri = make_diagram(env)
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()
    env.editor.moveCursor(QTextCursor.MoveOperation.End)
    env.editor.insertFromMimeData(mime)
    html = env.editor.to_html()
    assert html.count(uri) == 2 and "data:image" not in html
    assert len(env.catalog.list_manifest_rows()) == 1                          # the same diagram, not a new one


def test_cut_and_paste_through_the_real_clipboard(env):
    uri = make_diagram(env)
    env.editor.setTextCursor(select_diagram(env))
    env.editor.cut()
    assert uri not in env.editor.to_html()
    env.editor.paste()
    assert uris_in(env.editor) == [uri]


def test_pasting_into_another_profile_brings_the_diagram_with_its_data_and_picture(env, tmp_path, monkeypatch):
    uri = make_diagram(env)
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()

    other = second_profile(tmp_path, monkeypatch)
    assert other.ctl.clipboard_text(uri) is None                               # unknown there: a placeholder
    other.editor.insertFromMimeData(mime)
    pump()

    assert uris_in(other.editor) == [uri]
    assert other.ctl.clipboard_text(uri) == "CCO"                              # the stale "unknown" answer was dropped
    assert other.ctl.preview_svg(uri) == SVG.encode()                          # drawn at once ...
    assert other.client.renders == []                                          # ... without asking the host
    manifest = other.catalog.get_manifest(uri.rsplit("/", 1)[1]).manifest
    assert other.store.read(manifest.blobs["native"]) == b"KET1"               # and it can be edited there


def test_a_pasted_diagram_can_be_edited_in_the_other_profile(env, tmp_path, monkeypatch):
    uri = make_diagram(env)
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()
    other = second_profile(tmp_path, monkeypatch)
    other.editor.insertFromMimeData(mime)
    other.ctl.edit_component(uri, select_diagram(other))
    assert other.client.opened and other.client.opened[0]["native"] == b"KET1"


def test_a_diagram_and_an_equation_copied_together_both_come_back(env):
    uri = make_diagram(env)
    env.editor.moveCursor(QTextCursor.MoveOperation.Start)
    env.editor.insert_equation("x^2")
    select_all(env.editor)
    mime = env.editor.createMimeDataFromSelection()
    text = mime.text()
    assert "x^2" in text and "CCO" in text and OBJ not in text                 # the equation as LaTeX, the diagram as SMILES
    assert "equation://" not in mime.html() and "component://" not in mime.html()

    env.editor.set_html("")
    env.editor.insertFromMimeData(mime)
    html = env.editor.to_html()
    assert uri in html
    assert [decode_equation_uri(m).latex for m in re.findall(r"equation://[^\"]+", html.replace("&amp;", "&"))] == ["x^2"]


def test_a_copy_too_big_to_carry_still_pastes_inside_the_profile(env, monkeypatch):
    uri = make_diagram(env)
    monkeypatch.setattr(transfer, "MAX_EXPORT_BYTES", 10)
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()
    assert not mime.hasFormat(COMPONENTS_MIME) and mime.hasFormat(QUICK_MIME)  # nothing to carry, still lossless here
    env.editor.moveCursor(QTextCursor.MoveOperation.End)
    env.editor.insertFromMimeData(mime)
    assert uris_in(env.editor) == [uri, uri]


def test_a_broken_clipboard_payload_does_not_stop_the_paste(env, tmp_path, monkeypatch):
    uri = make_diagram(env)
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()
    mime.setData(COMPONENTS_MIME, b"garbage")
    other = second_profile(tmp_path, monkeypatch)
    other.editor.insertFromMimeData(mime)                                       # no exception
    assert uris_in(other.editor) == [uri]                                       # the reference is there; shown as a placeholder
    assert other.ctl.preview_svg(uri) is None


def test_copy_failures_in_the_provider_never_break_a_copy(env, monkeypatch):
    make_diagram(env)
    monkeypatch.setattr(env.ctl, "clipboard_payload", lambda uris: (_ for _ in ()).throw(RuntimeError("boom")))
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()                            # falls back, does not raise
    assert mime.hasText() or mime.hasHtml()


def test_flowcharts_copy_and_paste_like_chemistry(env, tmp_path, monkeypatch):
    env.ctl.new_flowchart()
    submit(env, result(text="Start\nDone?", svg=SVG))
    uri = uris_in(env.editor)[0]
    env.editor.setTextCursor(select_diagram(env))
    mime = env.editor.createMimeDataFromSelection()
    assert mime.text() == "Start\nDone?"
    other = second_profile(tmp_path, monkeypatch)
    other.editor.insertFromMimeData(mime)
    assert uris_in(other.editor) == [uri] and other.ctl.clipboard_text(uri) == "Start\nDone?"


# -- the menu -------------------------------------------------------------------------------------------------------------

def test_the_diagram_menu_has_a_copy_that_writes_every_format(env):
    uri = make_diagram(env)
    menu = QMenu()
    env.editor._build_component_menu(menu, select_diagram(env), uri)
    action = next(a for a in menu.actions() if a.text() == "Copy Diagram")
    action.trigger()
    mime = QGuiApplication.clipboard().mimeData()
    assert mime.hasFormat(COMPONENTS_MIME) and mime.hasFormat(QUICK_MIME) and mime.text() == "CCO"
