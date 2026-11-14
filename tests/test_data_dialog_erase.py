"""The Trash tab's Erase now button."""
import os
import types

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from storage.database import Database
from storage.notes_repository import NotesRepository
from ui import data_dialog as dd


@pytest.fixture(scope="module", autouse=True)
def qt_app():
    yield QApplication.instance() or QApplication([])


class FakeApp:
    def __init__(self, repo, backups):
        from pathlib import Path
        from storage.offsite import OffsiteConfig
        self.repository = repo
        self.database = repo.database if hasattr(repo, 'database') else repo._db
        self.erased = []
        self.store = types.SimpleNamespace(backups_dir=backups)
        self.read_asset = lambda h: b""
        self.drive_tokens = types.SimpleNamespace(connected=False)
        self.google_client_path = Path(backups) / "google_client.json"
        self.google_client_available = lambda: False
        self.offsite = types.SimpleNamespace(
            config=lambda: OffsiteConfig(), status_text=lambda: "", state=lambda: {},
            config_path=Path(backups) / "cfg.json")

    def compact_database(self):
        self.compacted = getattr(self, "compacted", 0) + 1
        return "Done: smaller."

    def erase_trashed_now(self, ids):
        self.erased.append(list(ids))
        self.repository.purge(list(ids))
        return "done"


@pytest.fixture
def dialog(tmp_path):
    db = Database(tmp_path / "n.db"); db.connect()
    repo = NotesRepository(db)
    note = repo.create("<p>x</p>", "x")
    repo.delete(note.id)
    (tmp_path / "backups").mkdir()
    app = FakeApp(repo, tmp_path / "backups")
    d = dd.DataDialog(app, None)
    yield d, app, note
    d.close()
    db.close()


def test_erase_now_button_asks_then_erases_and_reports(dialog, monkeypatch):
    d, app, note = dialog
    shown = []
    monkeypatch.setattr(dd.message_box, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    monkeypatch.setattr(dd.message_box, "information", lambda parent, title, text: shown.append(text))
    d._trash_list.setCurrentRow(0)
    d._trash_list.item(0).setSelected(True)
    assert d._erase_btn.isEnabled()
    d._erase_btn.click()
    assert app.erased == []                                         # declined: nothing happens
    monkeypatch.setattr(dd.message_box, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    d._erase_btn.click()
    assert app.erased == [[note.id]] and shown == ["done"] and d._trash_list.count() == 0
    assert not d._erase_btn.isEnabled()


def test_compact_button_asks_then_compacts_on_a_worker_and_reports(dialog, monkeypatch, qt_app):
    import time
    d, app, note = dialog
    shown = []
    monkeypatch.setattr(dd.message_box, "information", lambda parent, title, text: shown.append(text))
    monkeypatch.setattr(dd.message_box, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    d._compact_btn.click()
    assert getattr(app, "compacted", 0) == 0 and d._compact_btn.isEnabled()      # declined
    monkeypatch.setattr(dd.message_box, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    d._compact_btn.click()
    assert not d._compact_btn.isEnabled() and "Compacting" in d._compact_label.text()   # busy, window not frozen
    deadline = time.time() + 5
    while not shown and time.time() < deadline:
        qt_app.processEvents()
        time.sleep(0.01)
    assert app.compacted == 1 and shown == ["Done: smaller."] and d._compact_btn.isEnabled()
