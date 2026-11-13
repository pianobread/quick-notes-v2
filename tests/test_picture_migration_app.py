"""The app drives the picture migration in short slices and keeps the window usable."""
import os
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app import application
from storage.asset_store import AssetStore
from storage.catalog import AssetCatalog
from storage.database import Database
from storage.notes_repository import NotesRepository
from tests.test_picture_migration import page, png, uri


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def app(tmp_path, monkeypatch):
    db = Database(tmp_path / "n.db"); db.connect()
    store = AssetStore(tmp_path / "assets"); store.ensure_layout()
    (tmp_path / "backups").mkdir()
    a = application.QuickNotesApp.__new__(application.QuickNotesApp)
    a.database, a.repository = db, NotesRepository(db)
    a.asset_store, a.asset_catalog = store, AssetCatalog(db)
    a.store = types.SimpleNamespace(backups_dir=tmp_path / "backups")
    a.note_manager = types.SimpleNamespace(current_note=None)
    a._migration_timer = None
    a._migration_state = None
    monkeypatch.setattr(application, "_MIGRATION_SLICE_SECONDS", 0.005)
    monkeypatch.setattr(application, "_MIGRATION_PAUSE_MS", 1)
    yield a
    a.stop_picture_migration()
    db.close()


def spin_until_done(app, limit_ms=15000):
    loop = QEventLoop()
    poll = QTimer()
    poll.setInterval(5)
    poll.timeout.connect(lambda: loop.quit() if app._migration_timer is None else None)
    poll.start()
    QTimer.singleShot(limit_ms, loop.quit)
    loop.exec()
    poll.stop()
    assert app._migration_timer is None, "migration did not finish"


def test_migration_runs_in_slices_to_completion(app):
    ids = [app.repository.create(page(uri(png(i))), f"n{i}").id for i in range(40)]
    app.begin_picture_migration()
    spin_until_done(app)
    assert app._migration_state["slices"] > 1                        # genuinely sliced
    assert all("data:" not in app.repository.get(i).content_html for i in ids)


def test_undecodable_pictures_do_not_stall_the_slices(app):
    bad = app.repository.create(page(uri(b"not an image")), "bad").id
    good = [app.repository.create(page(uri(png(i))), f"g{i}").id for i in range(10, 20)]
    app.begin_picture_migration()
    spin_until_done(app)
    assert "data:" in app.repository.get(bad).content_html            # stays inline, reported
    assert all("data:" not in app.repository.get(i).content_html for i in good)
    assert ("note", bad) in app._migration_state["skip"]


def test_the_note_open_in_the_editor_is_left_alone_until_it_is_closed(app):
    open_id = app.repository.create(page(uri(png(1))), "open").id
    other = app.repository.create(page(uri(png(2))), "other").id
    app.note_manager.current_note = types.SimpleNamespace(id=open_id)
    app.begin_picture_migration()
    spin_until_done(app)
    assert "data:" in app.repository.get(open_id).content_html
    assert "data:" not in app.repository.get(other).content_html
    app.note_manager.current_note = None                              # user moved on
    app.begin_picture_migration()
    spin_until_done(app)
    assert "data:" not in app.repository.get(open_id).content_html


def test_a_second_begin_while_running_does_nothing_and_stop_is_safe(app):
    for i in range(30):
        app.repository.create(page(uri(png(i))), f"n{i}")
    app.begin_picture_migration()
    first = app._migration_timer
    app.begin_picture_migration()
    assert app._migration_timer is first
    app.stop_picture_migration()
    app.stop_picture_migration()
    assert app._migration_timer is None


def test_failed_snapshot_stops_without_changing_anything(app, monkeypatch):
    nid = app.repository.create(page(uri(png(1))), "x").id
    monkeypatch.setattr(application, "snapshot_hook", lambda *a: (lambda: (_ for _ in ()).throw(OSError("disk full"))))
    app.begin_picture_migration()
    spin_until_done(app)
    assert "data:" in app.repository.get(nid).content_html


def test_the_store_sink_registers_the_picture_and_never_raises(app):
    from storage.components import ComponentService
    app._components = ComponentService(app.asset_store, app.asset_catalog)
    data = png(5)
    source = app._store_picture(data)
    assert source.startswith("asset://sha256/")
    assert app.asset_store.read(source.rsplit("/", 1)[1]) == data
    assert app.asset_catalog.get_asset(source.rsplit("/", 1)[1]).state == "present"
    app._components = types.SimpleNamespace(store_blob=lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    assert app._store_picture(data) is None


def test_switch_defaults():
    """Pictures stay embedded until the migration is switched on; local asset cleanup is live;
    the off-site cleanup stays report-only."""
    assert application.PICTURES_IN_STORE is False
    assert application.ASSET_GC_LIVE is True
    assert application.OFFSITE_ASSET_GC_LIVE is False
