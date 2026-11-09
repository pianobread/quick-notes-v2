"""The diagram component (flowcharts, mind maps) inside the app: the manifest mapping, and the shared
controller serving a second kind of web component next to chemistry. The fixtures are real messages
captured from the Excalidraw page (see ``webui/test/adapter.test.mjs``)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import base64
import json
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QMenu

from app.component_kinds import CHEMISTRY, DIAGRAM, KINDS
from storage.manifest import MAX_TEXT_FIELD_BYTES
from tests.test_chemistry_app import (  # noqa: F401  (fixtures and helpers shared with the chemistry tests)
    SVG, env, pump, qt_app, result, select_diagram, submit, uris_in,
)
from webhost import EditorResult, HostError, chemistry, diagram

FIXTURES = Path(__file__).parent / "fixtures"
SUBMIT = json.loads((FIXTURES / "webhost_diagram_submit.json").read_text("utf-8"))
FLOW_SVG = (FIXTURES / "diagram_flow.svg").read_bytes()


def flow(**over) -> EditorResult:
    """A real result from the page, optionally with some fields replaced."""
    r = EditorResult.from_wire(SUBMIT["result"], SUBMIT["changed"])
    import dataclasses

    return dataclasses.replace(r, **over)


# -- the fixture really is what the adapter promises ------------------------------------------------------------

def test_fixture_is_a_real_excalidraw_result():
    r = flow()
    doc = json.loads(r.native)
    assert doc["type"] == "excalidraw" and r.native_format == "excalidraw"
    assert list(doc["appState"]) == ["viewBackgroundColor"]              # no scroll / zoom in the blob
    assert [e["text"] for e in doc["elements"] if e["type"] == "text"] == ["Start", "Done?", "Ship it"]
    assert r.text == "Start\nDone?\nShip it" and r.text_format == "text"
    assert r.editor_version.startswith("excalidraw@") and not r.empty and r.warnings == ()
    assert "#1e1e1e" not in r.svg and "@font-face" not in r.svg


# -- manifest mapping --------------------------------------------------------------------------------------------

def test_manifest_parts_follow_the_component_envelope():
    r = flow()
    parts = diagram.manifest_parts(r)
    assert parts["type"] == "diagram" and parts["schema_version"] == 1
    assert parts["blob_data"] == {"native": r.native}
    assert parts["text"] == {
        "native_format": "excalidraw", "editor": r.editor_version, "text": r.text, "text_format": "text",
    }


def test_manifest_parts_empty_is_refused_and_oversize_or_missing_text_is_left_out():
    with pytest.raises(ValueError):
        diagram.manifest_parts(flow(empty=True))
    big = diagram.manifest_parts(flow(text="x" * (MAX_TEXT_FIELD_BYTES + 1)))
    assert "text" not in big["text"] and "text_format" not in big["text"]
    none = diagram.manifest_parts(flow(text="", text_format=""))
    assert "text" not in none["text"]
    assert diagram.manifest_parts(flow(text_format=""))["text"]["text_format"] == "text"
    assert diagram.clipboard_text({}) is None and diagram.clipboard_text({"text": "a"}) == "a"
    assert diagram.preview_cache_key("h", "v").startswith("diagram-svg:")


def test_result_round_trips_through_storage(env):
    handle = env.components.create_manifest(**diagram.manifest_parts(flow()))
    manifest = env.catalog.get_manifest(handle.hash).manifest
    assert manifest.type == "diagram"
    assert env.store.read(manifest.blobs["native"]) == flow().native      # exactly the bytes to give the editor back


def test_kinds_are_distinct_and_keyed_by_manifest_type():
    assert set(KINDS) == {"chemistry", "diagram"}
    assert KINDS["diagram"] is DIAGRAM and KINDS["chemistry"] is CHEMISTRY
    assert DIAGRAM.component == "diagram" and CHEMISTRY.component == "chemistry"
    assert DIAGRAM.text_label != CHEMISTRY.text_label


# -- the controller with both kinds ---------------------------------------------------------------------------------

def record(env):
    """Remember which component each window / render was asked for."""
    opened, rendered = [], []
    open_orig, render_orig = env.client.open_editor_async, env.client.render

    def open_(component, **kw):
        opened.append((component, kw.get("title"), kw.get("native")))
        return open_orig(component, **kw)

    def render(component, native, timeout=60.0):
        rendered.append(component)
        return render_orig(component, native, timeout)

    env.client.open_editor_async, env.client.render = open_, render
    return opened, rendered


def make_flowchart(env, res=None):
    env.ctl.new_flowchart()
    submit(env, res or flow())
    return uris_in(env.editor)[-1]


def make_molecule(env):
    env.ctl.new_chemistry()
    submit(env, result())
    return uris_in(env.editor)[-1]


def test_new_flowchart_opens_the_diagram_editor_and_is_stored_inserted_and_previewed(env):
    opened, rendered = record(env)
    uri = make_flowchart(env)
    assert opened == [("diagram", "Flowchart / mind map", None)]
    assert env.ctl.clipboard_text(uri) == "Start\nDone?\nShip it"
    assert env.ctl.preview_svg(uri) == flow().svg.encode()
    assert rendered == [] and env.errors == []                      # the picture came from the submit
    assert env.catalog.get_manifest(uri.rsplit("/", 1)[1]).manifest.type == "diagram"


def test_new_chemistry_still_opens_the_chemistry_editor(env):
    opened, _ = record(env)
    make_molecule(env)
    assert opened == [("chemistry", "Chemistry diagram", None)]


def test_editing_opens_the_editor_that_made_the_component_with_its_own_document(env):
    mol, chart = make_molecule(env), make_flowchart(env)
    opened, _ = record(env)
    for uri in (chart, mol):
        cursor = [c for c in _cursors(env) if env.editor.component_uri_of(c) == uri][0]
        env.ctl.edit_component(uri, cursor)
        env.client.opened[-1]["on_cancelled"]()
        env.client.opened[-1]["on_closed"]("cancelled")
    assert [(o[0], o[2]) for o in opened] == [("diagram", flow().native), ("chemistry", b"KET1")]


def _cursors(env):
    from PySide6.QtGui import QTextCursor

    out = []
    for pos in range(env.editor.document().characterCount()):
        c = QTextCursor(env.editor.document())
        c.setPosition(pos)
        c.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
        if env.editor.component_uri_of(c):
            out.append(c)
    return out


def test_editing_a_flowchart_replaces_it_in_place_and_unchanged_keeps_the_stored_one(env):
    old = make_flowchart(env)
    env.ctl.edit_component(old, select_diagram(env))
    submit(env, flow(native=flow().native + b" ", text="Start\nDone?\nShip it\nMore"))
    (new,) = uris_in(env.editor)
    assert new != old and env.ctl.clipboard_text(new).endswith("More")
    env.ctl.edit_component(new, select_diagram(env))
    submit(env, flow(native=b"re-exported", changed=False))
    assert uris_in(env.editor) == [new]


def test_both_kinds_live_in_one_note_and_each_resolves_to_its_own_data(env):
    mol, chart = make_molecule(env), make_flowchart(env)
    assert mol != chart and len(uris_in(env.editor)) == 2
    assert env.ctl.clipboard_text(mol) == "CCO" and env.ctl.clipboard_text(chart).startswith("Start")
    assert env.ctl.text_label(mol) == "Text (SMILES)" and env.ctl.text_label(chart) == "Text (outline)"
    assert env.ctl.text_label("component://v1/" + "0" * 64) == "Text"          # unknown: plain, never an error


def test_a_missing_flowchart_picture_is_drawn_again_by_the_diagram_editor(env):
    uri = make_flowchart(env)
    _, rendered = record(env)
    env.client.render_result = flow()
    for f in env.store.cache_dir.glob(f"{env.ctl._info(uri).native_hash}.*"):
        f.unlink()
    assert env.ctl.preview_svg(uri) is None                         # never blocks
    deadline = time.time() + 5
    while time.time() < deadline and env.ctl.preview_svg(uri) is None:
        pump()
        time.sleep(0.02)
    assert env.ctl.preview_svg(uri) == flow().svg.encode()
    assert rendered == ["diagram"]


def test_export_renders_each_kind_with_its_own_editor(env):
    import dataclasses

    mol, chart = make_molecule(env), make_flowchart(env)
    for uri in (mol, chart):
        for f in env.store.cache_dir.glob(f"{env.ctl._info(uri).native_hash}.*"):
            f.unlink()
    _, rendered = record(env)
    env.client.render_result = flow()
    note = dataclasses.replace(env.notes.current_note, content_html=f'<p><img src="{mol}"><img src="{chart}"></p>')
    (out,) = env.ctl.notes_for_export([note])
    assert out.content_html.count("data:image/svg+xml") == 2 and "component://" not in out.content_html
    assert sorted(rendered) == ["chemistry", "diagram"]


def test_messages_name_the_right_editor(env):
    env.client.fail_open = HostError("host_missing", "gone")
    env.ctl.new_flowchart()
    env.ctl.new_chemistry()
    assert "diagram editor" in env.errors[0] and "chemistry editor" in env.errors[1]
    env.errors.clear()
    env.client.fail_open = HostError("webview2_missing", "no runtime")
    env.ctl.new_flowchart()
    assert "WebView2" in env.errors[0] and "diagram editor" in env.errors[0]


def test_drafts_of_a_flowchart_use_their_own_slot(env):
    env.ctl.new_flowchart()
    env.client.opened[-1]["on_draft"](b'{"type":"excalidraw"}', False)
    (slot,) = [r[0] for r in env.db.connection.execute("SELECT slot FROM component_drafts")]
    assert slot.startswith("diag:")
    submit(env, flow())
    assert env.db.connection.execute("SELECT COUNT(*) FROM component_drafts").fetchone()[0] == 0


# -- the editor: menu and toolbar ------------------------------------------------------------------------------------

def test_context_menu_names_the_text_entry_after_the_kind(env):
    mol, chart = make_molecule(env), make_flowchart(env)
    for uri, label in ((mol, "Text (SMILES)"), (chart, "Text (outline)")):
        menu = QMenu()
        env.editor._build_component_menu(menu, select_diagram(env), uri)
        copy = [a for a in menu.actions() if a.text() == "Copy diagram as"][0].menu()
        assert [a.text() for a in copy.actions()] == [label, "Image"]
        assert all(a.isEnabled() for a in copy.actions())


def test_a_provider_without_text_label_gets_a_plain_entry(env):
    class Bare:
        def preview_svg(self, uri): return SVG.encode()
        def clipboard_text(self, uri): return "x"

    env.editor.set_component_provider(Bare())
    assert env.editor._text_label_of("component://v1/" + "1" * 64) == "Text"


def test_toolbar_flowchart_entry_asks_for_a_new_flowchart(env):
    from PySide6.QtWidgets import QToolButton
    from ui.editor_toolbar import EditorToolbar

    bar = EditorToolbar(env.editor)
    (button,) = [b for b in bar.findChildren(QToolButton) if b.text() == "Insert"]
    asked = []
    env.editor.diagram_new_requested.connect(lambda: asked.append("diagram"))
    env.editor.chemistry_new_requested.connect(lambda: asked.append("chemistry"))
    entry = [a for a in button.menu().actions() if a.text() == "Flowchart / mind map"][0]
    entry.trigger()
    assert asked == ["diagram"]


# -- the picture ---------------------------------------------------------------------------------------------------------

def test_exported_svg_is_drawable_by_qt_and_has_a_size():
    renderer = QSvgRenderer(QByteArray(FLOW_SVG))
    assert renderer.isValid() and not renderer.defaultSize().isEmpty()
    size = renderer.defaultSize()
    image = QImage(size, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    dark = sum(1 for x in range(0, size.width(), 3) for y in range(0, size.height(), 3) if image.pixelColor(x, y).lightness() < 80)
    assert dark > 50                                                 # lines and text were really drawn


def test_pure_black_ink_follows_the_note_colour_on_a_dark_theme():
    from ui.inline_images import tint_svg

    out = tint_svg(FLOW_SVG, QColor(230, 230, 230))
    assert b'stroke="#000000"' not in out and b"rgb(230,230,230)" in out


def test_pdf_with_a_flowchart_has_a_picture_not_a_placeholder(env):
    pdfexport = pytest.importorskip("pdfexport")
    if not pdfexport.is_available():
        pytest.skip("typst not installed")
    import dataclasses

    uri = make_flowchart(env)
    note = dataclasses.replace(env.notes.current_note, content_html=f'<p>x</p><p><img src="{uri}"></p>')
    (prepared,) = env.ctl.notes_for_export([note])
    out = pdfexport.export_notes_to_pdf_bytes([prepared], pdfexport.PdfExportOptions())
    assert out.pdf_bytes.startswith(b"%PDF")
    assert not any("picture" in w.lower() for w in out.warnings)


def test_typst_source_sizes_a_flowchart_like_a_molecule(env):
    import dataclasses

    from pdfexport import PdfExportOptions
    from pdfexport.exporter import build_typst_source
    from pdfexport.assets import AssetStore as PdfAssets
    uri = make_flowchart(env)
    note = dataclasses.replace(env.notes.current_note, content_html=f'<p><img src="{uri}"></p>')
    (prepared,) = env.ctl.notes_for_export([note])
    warnings = []
    source = build_typst_source([prepared], PdfExportOptions(), PdfAssets(), warnings)
    assert "image(" in source and "[picture]" not in source and not warnings and "width: 0" not in source


def test_the_editors_signals_reach_the_controller(env):
    opened, _ = record(env)
    env.editor.diagram_new_requested.emit()
    env.client.opened[-1]["on_cancelled"]()
    env.client.opened[-1]["on_closed"]("cancelled")
    env.editor.chemistry_new_requested.emit()
    assert [o[0] for o in opened] == ["diagram", "chemistry"]
