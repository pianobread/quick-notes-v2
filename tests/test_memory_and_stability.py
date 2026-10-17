"""Regression tests for the memory/leak/stability report fixes."""
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import shiboken6
from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from equations import renderer, resources
from equations.cache import EquationCache
from models.note import NoteSummary
from storage.database import Database
from storage.notes_repository import NotesRepository
from storage.offsite import OffsiteManager
from tests.equation_fakes import FakeRaTeXBridge
from ui.dialog_lifetime import run_modal
from ui.inline_images import InlineImageHandler
from ui.note_list import NoteListPanel


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    return QApplication.instance() or QApplication([])


def _flush_deletes():
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


# -- dialogs are destroyed after they close (High) ---------------------------------

def test_run_modal_destroys_dialog_but_keeps_result():
    parent = QWidget()
    dialog = QDialog(parent)
    QTimer.singleShot(0, dialog.accept)
    seen = []
    result = run_modal(dialog, lambda d: seen.append(d.result()))
    assert result == QDialog.DialogCode.Accepted
    assert seen == [QDialog.DialogCode.Accepted]
    _flush_deletes()
    assert not shiboken6.isValid(dialog)
    assert parent.findChildren(QDialog) == []


def test_run_modal_repeated_opens_do_not_accumulate_children():
    parent = QWidget()
    for _ in range(20):
        dialog = QDialog(parent)
        QTimer.singleShot(0, dialog.reject)
        run_modal(dialog)
        _flush_deletes()
    assert parent.findChildren(QDialog) == []


def test_run_modal_deletes_even_if_callback_raises():
    dialog = QDialog()
    QTimer.singleShot(0, dialog.accept)

    def boom(_):
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        run_modal(dialog, boom)
    _flush_deletes()
    assert not shiboken6.isValid(dialog)


def test_data_dialog_job_finishing_after_close_touches_nothing(tmp_path):
    from ui.data_dialog import DataDialog, _ACTIVE_JOBS

    dialog = DataDialog.__new__(DataDialog)  # no UI needed to test the job guard
    QDialog.__init__(dialog)
    dialog._app = None
    dialog._jobs = []
    dialog._closed = False
    gate = threading.Event()
    called = []
    dialog._run(lambda: gate.wait(5) or "r", lambda r, e: called.append((r, e)))
    assert len(_ACTIVE_JOBS) >= 1
    dialog.done(0)  # closing while the job is running
    dialog.deleteLater()
    _flush_deletes()
    gate.set()
    for _ in range(100):
        QApplication.processEvents()
        if not _ACTIVE_JOBS:
            break
        threading.Event().wait(0.02)
    assert not _ACTIVE_JOBS
    assert called == []  # callback must not run against a closed dialog


# -- note list is light and updates one row (High) ---------------------------------

def test_summaries_are_light_and_ordered(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    repo = NotesRepository(db)
    a = repo.create("<p>" + "x" * 5000 + "</p>", "first line\n" + "y" * 5000)
    b = repo.create("<p>b</p>", "second")
    summaries = repo.get_summaries()
    assert [s.id for s in summaries] == [n.id for n in repo.get_all()]
    by_id = {s.id: s for s in summaries}
    assert len(by_id[a.id].plain_text) <= 300
    assert by_id[a.id].display_name == "first line"
    assert not hasattr(by_id[a.id], "content_html")
    assert [s.id for s in repo.search_summaries("second")] == [b.id]
    assert [s.id for s in repo.search_summaries("")] == [s.id for s in summaries]
    db.close()


def _summary(i, text):
    from datetime import datetime
    return NoteSummary(i, text, datetime(2026, 1, 1, 12, i % 60))


def test_update_note_moves_saved_row_to_top_without_rebuild(qt_app):
    panel = NoteListPanel()
    panel.set_notes([_summary(1, "one"), _summary(2, "two"), _summary(3, "three")], 3)
    top = panel._list.item(0)
    panel.update_note(_summary(1, "one edited"), 3)
    assert panel._list.item(0) is top and top.text() == "one edited"  # patched in place
    panel.update_note(_summary(3, "three edited"), 3)
    texts = [panel._list.item(i).text() for i in range(panel._list.count())]
    assert texts == ["three edited", "one edited", "two"]
    assert panel._list.item(0).isSelected()


def test_update_note_inserts_new_note_but_not_while_searching(qt_app):
    panel = NoteListPanel()
    panel.set_notes([_summary(1, "one")])
    panel.update_note(_summary(2, "new"), 2)
    assert panel._list.count() == 2 and panel._list.item(0).text() == "new"
    panel._search_box.setText("one")
    panel.update_note(_summary(9, "unrelated"), 9)
    assert panel._list.count() == 2  # filtered view: non-listed note not added


# -- caches are bounded by bytes (Medium/Low) --------------------------------------

def test_equation_cache_byte_budget_evicts_oldest_but_keeps_newest():
    cache = EquationCache(max_entries=100, max_bytes=100, cost=len)
    cache.set("a", "x" * 60)
    cache.set("b", "x" * 60)
    assert cache.get("a") is None and cache.get("b") is not None
    assert cache.total_bytes == 60
    cache.set("huge", "x" * 500)  # alone exceeds the budget: still kept
    assert cache.get("huge") is not None and len(cache) == 1
    cache.clear()
    assert cache.total_bytes == 0


def test_failed_keys_is_bounded():
    failed = resources._FailedKeys(max_entries=10)
    for i in range(50):
        failed.add(str(i))
    assert len(failed) == 10
    assert "49" in failed and "0" not in failed


def test_preview_cache_clear_and_byte_limit():
    renderer.set_bridge_factory(FakeRaTeXBridge)
    resources.clear_cache()
    try:
        resources.render_equation_image("x^2", dpi=96)
        assert len(resources._image_cache) == 1
        assert resources._image_cache.total_bytes > 0
        resources.clear_preview_cache()
        assert len(resources._image_cache) == 0
    finally:
        renderer.set_bridge_factory(None)
        resources.clear_cache()


# -- inline pictures --------------------------------------------------------------

def test_picture_cache_key_covers_whole_uri():
    n = 5000
    base = "data:image/png;base64," + "A" * n
    # differ at a spot the old sampled key never looked at
    other = base[:1000] + "B" + base[1001:]
    assert len(base) == len(other)
    key = InlineImageHandler._cache_key
    assert key(base) != key(other)
    assert key(base) == key(str(base))
    assert key("short") == "short"


def test_wide_picture_is_reduced_but_keeps_logical_size(qt_app):
    img = QImage(4000, 1000, QImage.Format.Format_ARGB32)
    img.fill(QColor("red"))
    out = InlineImageHandler._limit_width(img)
    assert out.width() == InlineImageHandler._MAX_DECODED_WIDTH
    assert abs(out.deviceIndependentSize().width() - 4000) < 1
    assert abs(out.deviceIndependentSize().height() - 1000) < 1


def test_decoded_cache_respects_byte_budget(qt_app):
    h = InlineImageHandler()
    h._MAX_DECODED_BYTES = 2 * 400 * 400 * 4 + 10  # room for two 400x400 images
    from PySide6.QtGui import QTextDocument
    doc = QTextDocument()
    import base64
    from PySide6.QtCore import QBuffer, QIODevice
    uris = []
    for shade in (10, 20, 30, 40):
        im = QImage(400, 400, QImage.Format.Format_ARGB32)
        im.fill(QColor(shade, shade, shade))
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        im.save(buf, "PNG")
        uris.append("data:image/png;base64," + base64.b64encode(bytes(buf.data())).decode())
    for u in uris:
        h._load_picture(doc, u)
    assert len(h._decoded) <= 2
    assert h._decoded_bytes <= h._MAX_DECODED_BYTES


# -- off-site state updates are serialised (Medium) -------------------------------

def test_offsite_update_state_does_not_lose_concurrent_updates(tmp_path):
    mgr = OffsiteManager(tmp_path / "profile", tmp_path / "backups", tmp_path / "cfg.json", lambda cfg: None)
    errors = []

    def writer(prefix):
        try:
            for i in range(60):
                mgr._update_state(**{f"{prefix}{i}": i})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(p,)) for p in "abcd"]
    [t.start() for t in threads]
    [t.join() for t in threads]
    state = mgr.state()
    assert not errors
    assert all(f"{p}{i}" in state for p in "abcd" for i in range(60))
