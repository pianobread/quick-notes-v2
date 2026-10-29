"""Pictures stored as asset:// still render, copy and export (Qt side of Stage 3)."""
import base64
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QTextCursor
from PySide6.QtWidgets import QApplication

from app.picture_validation import qt_can_decode
from models.note import Note
from pdfexport import PdfExportOptions
from pdfexport.assets import AssetStore as PdfAssets
from pdfexport.exporter import build_typst_source
from storage.asset_store import AssetStore, hash_bytes
from storage.database import Database
from storage.notes_repository import NotesRepository
from storage.picture_migration import PictureMigration
from storage.refs import asset_uri
from ui.editor import NoteEditor


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


def png_bytes(w=20, h=10, color=0x336699) -> bytes:
    image = QImage(w, h, QImage.Format.Format_RGB32)
    image.fill(color)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(buf.data())


@pytest.fixture
def store(tmp_path):
    s = AssetStore(tmp_path / "assets")
    s.ensure_layout()
    return s


def test_qt_validator_accepts_pictures_rejects_garbage():
    assert qt_can_decode(png_bytes())
    assert not qt_can_decode(b"definitely not an image")
    assert not qt_can_decode(b"")


def test_editor_shows_asset_picture_only_with_a_reader(qt_app, store):
    h = store.put_bytes(png_bytes())
    ed = NoteEditor()
    try:
        html = f'<p>x</p><img src="{asset_uri(h)}" width="40" height="20">'
        ed.set_html(html)
        handler = ed._image_handler
        assert handler._load_picture(ed.document(), asset_uri(h)) is None      # no reader: placeholder
        ed.set_asset_reader(store.read)
        image = handler._load_picture(ed.document(), asset_uri(h))
        assert image is not None and image.width() == 20
        assert asset_uri(h) in ed.to_html()                                   # round-trips through Qt unchanged
    finally:
        ed.close()


def test_missing_asset_is_a_placeholder_and_heals_when_the_file_returns(qt_app, store):
    data = png_bytes(8, 8)
    h = hash_bytes(data)
    ed = NoteEditor()
    try:
        ed.set_asset_reader(store.read)
        assert ed._image_handler._load_picture(ed.document(), asset_uri(h)) is None
        store.put_bytes(data)
        assert ed._image_handler._load_picture(ed.document(), asset_uri(h)) is not None   # not cached as missing
    finally:
        ed.close()


def test_damaged_asset_is_never_displayed(qt_app, store):
    h = store.put_bytes(png_bytes(9, 9))
    p = store.path_for(h); p.chmod(0o644); p.write_bytes(png_bytes(5, 5))
    ed = NoteEditor()
    try:
        ed.set_asset_reader(store.read)
        assert ed._image_handler._load_picture(ed.document(), asset_uri(h)) is None
    finally:
        ed.close()


def test_copy_hands_other_programs_real_pictures(qt_app, store):
    h = store.put_bytes(png_bytes())
    ed = NoteEditor()
    try:
        ed.set_asset_reader(store.read)
        ed.set_html(f'<p>x</p><img src="{asset_uri(h)}" width="40" height="20">')
        ed.selectAll()
        mime = ed.createMimeDataFromSelection()
        assert "data:image/png;base64," in mime.html() and "asset://" not in mime.html()
    finally:
        ed.close()


def test_pdf_export_resolves_asset_pictures(store):
    h = store.put_bytes(png_bytes())
    note = Note(id=1, content_html=f'<p><img src="{asset_uri(h)}" width="40" height="20"></p>', plain_text="",
                created_at=__import__("datetime").datetime.now(), modified_at=__import__("datetime").datetime.now())
    assets = PdfAssets()
    src = build_typst_source([note], PdfExportOptions(), assets, [], asset_reader=store.read)
    (path,) = assets.files
    assert path.endswith(".png") and f'image("{path}"' in src


def test_real_editor_picture_migrates_and_still_displays(qt_app, store, tmp_path):
    ed = NoteEditor()
    db = Database(tmp_path / "n.db"); db.connect()
    try:
        assert ed._insert_image(QImage.fromData(png_bytes(30, 15)))
        html = ed.to_html()
        assert "data:image/png" in html
        repo = NotesRepository(db)
        note = repo.create(html, "p")
        result = PictureMigration(repo, store, qt_can_decode).run()
        assert result.notes_migrated == 1 and result.complete
        migrated = repo.get(note.id).content_html
        assert "data:" not in migrated and "asset://sha256/" in migrated
        ed.set_asset_reader(store.read)
        ed.set_html(migrated)
        name = ed.document().toHtml()
        h = next(iter(store.iter_hashes()))
        assert ed._image_handler._load_picture(ed.document(), asset_uri(h)).width() == 30
        assert asset_uri(h) in ed.to_html()                       # a later autosave keeps the reference
    finally:
        ed.close(); db.close()


def test_inserted_picture_goes_to_the_sink_and_displays(qt_app, store):
    ed = NoteEditor()
    try:
        ed.set_asset_reader(store.read)
        seen = []

        def sink(png):
            seen.append(png)
            return asset_uri(store.put_bytes(png))

        ed.set_picture_sink(sink)
        assert ed._insert_image(QImage.fromData(png_bytes(30, 15)))
        html = ed.to_html()
        assert len(seen) == 1 and "asset://sha256/" in html and "data:image" not in html
        h = hash_bytes(seen[0])
        assert ed._image_handler._load_picture(ed.document(), asset_uri(h)) is not None
    finally:
        ed.close()


@pytest.mark.parametrize("sink", [lambda png: None, lambda png: (_ for _ in ()).throw(OSError("disk full"))])
def test_a_failing_sink_falls_back_to_embedding(qt_app, sink):
    ed = NoteEditor()
    try:
        ed.set_picture_sink(sink)
        assert ed._insert_image(QImage.fromData(png_bytes(30, 15)))
        assert "data:image/png;base64," in ed.to_html()
    finally:
        ed.close()


def test_without_a_sink_pictures_are_embedded_as_before(qt_app):
    ed = NoteEditor()
    try:
        assert ed._insert_image(QImage.fromData(png_bytes(30, 15)))
        assert "data:image/png;base64," in ed.to_html()
    finally:
        ed.close()


def _store_sink(store):
    seen = []

    def sink(data, mime="image/png"):
        seen.append((data, mime))
        return asset_uri(store.put_bytes(data))

    return sink, seen


def _paste_html(ed, html):
    from PySide6.QtCore import QMimeData
    mime = QMimeData()
    mime.setHtml(html)
    ed.insertFromMimeData(mime)


def test_pasted_html_with_embedded_pictures_goes_to_the_store(qt_app, store):
    """Copying a picture inside a note hands out data: HTML (for other programs);
    pasting it back must not embed it again."""
    data = png_bytes(30, 15)
    uri = "data:image/png;base64," + base64.b64encode(data).decode()
    ed = NoteEditor()
    try:
        sink, seen = _store_sink(store)
        ed.set_asset_reader(store.read)
        ed.set_picture_sink(sink)
        _paste_html(ed, f'<p>hi</p><img src="{uri}" width="30" height="15"><img src="{uri}" width="30" height="15">')
        html = ed.to_html()
        assert "data:image" not in html and html.count(asset_uri(hash_bytes(data))) == 2
        assert len(seen) == 1 and seen[0][1] == "image/png"           # the same picture is stored once
    finally:
        ed.close()


def test_copy_then_paste_within_the_editor_keeps_asset_references(qt_app, store):
    data = png_bytes(30, 15)
    h = store.put_bytes(data)
    ed = NoteEditor()
    try:
        sink, _ = _store_sink(store)
        ed.set_asset_reader(store.read)
        ed.set_picture_sink(sink)
        ed.set_html(f'<p><img src="{asset_uri(h)}" width="30" height="15"></p>')
        ed.selectAll()
        mime = ed.createMimeDataFromSelection()
        ed.moveCursor(QTextCursor.MoveOperation.End)
        ed.insertFromMimeData(mime)
        html = ed.to_html()
        assert "data:image" not in html and html.count(asset_uri(h)) == 2
    finally:
        ed.close()


def test_undecodable_or_unstorable_pasted_pictures_stay_embedded_and_paste_still_works(qt_app, store):
    good = "data:image/png;base64," + base64.b64encode(png_bytes(5, 5)).decode()
    junk = "data:image/png;base64," + base64.b64encode(b"not an image").decode()
    ed = NoteEditor()
    try:
        ed.set_picture_sink(lambda data, mime="image/png": (_ for _ in ()).throw(OSError("disk full")))
        _paste_html(ed, f'<p>a</p><img src="{good}"><img src="{junk}">')
        html = ed.to_html()
        assert html.count("data:image/png;base64,") == 2 and ">a<" in html
    finally:
        ed.close()


def test_pasting_html_without_a_sink_is_unchanged(qt_app):
    uri = "data:image/png;base64," + base64.b64encode(png_bytes(5, 5)).decode()
    ed = NoteEditor()
    try:
        _paste_html(ed, f'<p>a</p><img src="{uri}">')
        assert "data:image/png;base64," in ed.to_html()
    finally:
        ed.close()
