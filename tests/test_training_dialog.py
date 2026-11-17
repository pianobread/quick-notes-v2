"""The training dialog: setup, review keys, summary, train and install. Offscreen Qt; the
repository is a stand-in and training uses the fake encoder."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import time
from dataclasses import dataclass
from datetime import datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from classify.span_engine import RulesSpanEngine
from classify.token_encoder import FakeTokenEncoder
from classify.training import dataset as ds
from classify.training import pipeline, registry
from ui import message_box
from ui import training_dialog as td
from ui.training_dialog import (PAGE_RESULT, PAGE_REVIEW, PAGE_SETUP, PAGE_SUMMARY, PAGE_WORKING, TrainingDialog,
                                note_blocks_from_html)

from tests import test_training_fit as fit_helpers

NOTES = {
    1: "<p>Meeting notes</p><p>Careful with the payment flow, the staging keys expire this weekend.</p>"
       "<p>Omar to send the revised timeline to design by Wednesday</p>",
    2: "<p>Biology</p><p>Why do C4 plants waste less energy in hot climates?</p><p>Lab moved to thursday.</p>",
    3: "<p>Empty-ish</p><p>nothing to see</p>",
}


@dataclass
class Summary:
    id: int
    plain_text: str
    modified_at: datetime = datetime(2026, 1, 1)


@dataclass
class FakeNote:
    id: int
    content_html: str


class FakeRepo:
    def get_summaries(self):
        return [Summary(i, html.split("</p>")[0].replace("<p>", "")) for i, html in NOTES.items()]

    def get_uuids(self, ids):
        return {i: f"uuid-{i}" for i in ids}

    def get_many(self, ids):
        return [FakeNote(i, NOTES[i]) for i in ids]


def wait_for(condition, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return condition()


@pytest.fixture
def quiet(monkeypatch):
    """Message boxes would block the test: record them instead."""
    shown = []
    for name in ("information", "warning"):
        monkeypatch.setattr(message_box, name, lambda parent, title, text, *a, _n=name, **k: shown.append((_n, title, text)))
    return shown


@pytest.fixture
def dialog(tmp_path, quiet):
    QApplication.instance() or QApplication([])
    d = TrainingDialog(FakeRepo(), None, classifier_dir=str(tmp_path / "cls"), bundled_dir=fit_helpers.base_folder(tmp_path))
    d.show()
    yield d
    d.close()
    d.deleteLater()


def start_review(d):
    d._teacher.setCurrentIndex(d._teacher.findData("rules"))
    d._order.setCurrentIndex(d._order.findData("note"))
    d._on_start()
    assert wait_for(lambda: d._pages.currentIndex() == PAGE_REVIEW)


def test_notes_become_the_blocks_the_editor_would_classify():
    nb = note_blocks_from_html("u", NOTES[1])
    assert [b.text[:6] for b in nb.blocks] == ["Meetin", "Carefu", "Omar t"] and nb.blocks[0].n_in_note == 3


def test_setup_lists_the_notes_and_starts_from_the_recent_ones(dialog):
    assert dialog._pages.currentIndex() == PAGE_SETUP
    assert dialog._notes.count() == 3 and len(dialog._checked_notes()) == 3
    assert not dialog._train_only.isEnabled()                    # nothing reviewed yet
    assert not dialog._rollback.isEnabled() and not dialog._reset.isEnabled()
    assert "bundled" in dialog._installed.text()


def test_without_any_model_the_setup_page_points_at_the_updater(tmp_path, quiet):
    """The starting model arrives through the updater (the "Highlight training" component); a user who lacks it must
    be told where to get it, not sent to a developer script."""
    QApplication.instance() or QApplication([])
    d = TrainingDialog(FakeRepo(), None, classifier_dir=str(tmp_path / "cls"), bundled_dir=str(tmp_path / "no-model"))
    try:
        text = d._installed.text()
        assert "No model yet" in text and "updater" in text and "Highlight training" in text
    finally:
        d.close()
        d.deleteLater()


def test_only_the_options_of_the_chosen_teacher_are_shown(dialog):
    for key, visible in (("rules", set()), ("folder", {"folder"}), ("llm", {"llm"})):
        dialog._teacher.setCurrentIndex(dialog._teacher.findData(key))
        shown = {owner for w, owner in dialog._form_rows.items() if dialog._form.isRowVisible(w)}
        assert shown == visible


def test_the_rules_teacher_leads_to_a_review_and_every_key_is_saved(dialog):
    start_review(dialog)
    s = dialog._session
    assert s.total >= 3 and "Predicted" in dialog._guess.text()
    first = s.current
    QTest.keyClick(dialog, Qt.Key_Return)
    assert s.position == 1 and dialog._store.decisions()[first.id].decision == "accept"
    QTest.keyClick(dialog, Qt.Key_N)
    assert s.answered()["reject"] == 1 and s.position == 2
    QTest.keyClick(dialog, Qt.Key_Z)                              # undo the reject
    assert s.position == 1 and len(dialog._store.decisions()) == 1
    QTest.keyClick(dialog, Qt.Key_2)                              # pick "Key point" instead
    last = list(dialog._store.decisions().values())[-1]
    assert (last.decision, last.label) in {("set", "key"), ("alt", "key")}
    assert s.position == 2 and dialog._pages.currentIndex() == PAGE_REVIEW
    QTest.keyClick(dialog, Qt.Key_S)                              # the last one: skipped, so the sitting ends
    assert s.finished and dialog._pages.currentIndex() == PAGE_SUMMARY
    QTest.keyClick(dialog, Qt.Key_Return)                         # review keys do nothing on other pages
    assert len(dialog._store.decisions()) == 2


def test_a_snippet_decided_in_an_earlier_sitting_is_not_asked_again(dialog):
    start_review(dialog)
    first = dialog._session.current
    dialog._accept()
    dialog.reject()                                                # Esc during the review: the summary
    assert dialog._pages.currentIndex() == PAGE_SUMMARY
    dialog._back_to_setup()
    start_review(dialog)
    ids = []
    while not dialog._session.finished:
        ids.append(dialog._session.current.id)
        dialog._skip()
    assert first.id not in ids


def test_escape_in_the_review_goes_to_the_summary_and_then_closes(dialog):
    start_review(dialog)
    dialog._accept()
    dialog.reject()
    assert dialog._pages.currentIndex() == PAGE_SUMMARY and dialog.isVisible()
    assert "1 snippets reviewed" in dialog._summary.text() and "kept back for testing" in dialog._summary.text()
    dialog.reject()
    assert not dialog.isVisible()


def test_with_nothing_to_suggest_it_says_so_and_stays_on_setup(dialog, quiet):
    for i in range(dialog._notes.count()):
        dialog._notes.item(i).setCheckState(Qt.Unchecked)
    dialog._notes.item(2).setCheckState(Qt.Checked)               # the dull note
    dialog._teacher.setCurrentIndex(dialog._teacher.findData("rules"))
    dialog._on_start()
    assert wait_for(lambda: quiet) and dialog._pages.currentIndex() == PAGE_SETUP
    assert quiet[0][1] == "Nothing to review"


def test_a_teacher_that_cannot_start_reports_why(dialog, quiet):
    dialog._teacher.setCurrentIndex(dialog._teacher.findData("llm"))
    dialog._llm_model.setText("")
    dialog._on_start()
    assert wait_for(lambda: quiet) and quiet[0][1] == "The teacher could not work"
    assert "name" in quiet[0][2] and dialog._pages.currentIndex() == PAGE_SETUP


def test_a_remote_address_is_refused_until_allowed(dialog, quiet):
    dialog._teacher.setCurrentIndex(dialog._teacher.findData("llm"))
    dialog._llm_model.setText("m")
    dialog._url.setText("https://api.example.com/v1")
    dialog._on_start()
    assert wait_for(lambda: quiet) and "leave" in quiet[0][2]


def test_no_note_ticked_asks_for_one(dialog, quiet):
    dialog._check_all(False)
    dialog._on_start()
    assert quiet[0][1] == "Choose notes" and dialog._pages.currentIndex() == PAGE_SETUP


def test_choices_are_remembered_but_the_key_is_not(tmp_path, quiet):
    QApplication.instance() or QApplication([])
    cdir = str(tmp_path / "cls")
    first = TrainingDialog(FakeRepo(), None, classifier_dir=cdir, bundled_dir=str(tmp_path))
    first._teacher.setCurrentIndex(first._teacher.findData("llm"))
    first._llm_model.setText("gemma")
    first._key.setText("secret-key")
    first._save_prefs()
    first.deleteLater()
    again = TrainingDialog(FakeRepo(), None, classifier_dir=cdir, bundled_dir=str(tmp_path))
    assert again._teacher.currentData() == "llm" and again._llm_model.text() == "gemma" and again._key.text() == ""
    assert "secret-key" not in open(os.path.join(cdir, "training_prefs.json"), encoding="utf-8").read()
    again.deleteLater()


def test_train_compare_and_install(tmp_path, dialog, monkeypatch, quiet):
    for d in fit_helpers.make_decisions().values():
        p = __import__("classify.training.proposals", fromlist=["Proposal"]).Proposal(
            d.note_uid, d.block, d.prev_text, d.next_text, d.start, d.end, d.top, d.top_score, d.second,
            d.second_score, d.teacher)
        dialog._store.record(p, d.decision, d.label)
    real = td.train_and_compare
    monkeypatch.setattr(td, "train_and_compare", lambda dec, cdir, bundled, progress, cancelled: pipeline.train_and_compare(
        dec, cdir, bundled, progress, cancelled, encoder_factory=lambda f: FakeTokenEncoder(),
        active_factory=lambda f: (RulesSpanEngine(), "the built-in rules")))
    dialog._refresh_setup()
    assert dialog._train_only.isEnabled()
    dialog._train_only.click()
    assert dialog._pages.currentIndex() == PAGE_SUMMARY and not dialog._keep.isVisible()
    dialog._train.click()
    assert wait_for(lambda: dialog._pages.currentIndex() == PAGE_RESULT, 60), quiet
    assert dialog._install.isEnabled() and dialog._table.rowCount() == 6
    assert dialog._table.item(1, 0).text() == "Warning" or any(
        dialog._table.item(r, 0).text() == "Warning" for r in range(6))
    changed = []
    dialog.model_changed.connect(lambda: changed.append(1))
    dialog._install.click()
    assert changed == [1] and registry.active_dir(dialog._dir) is not None
    assert dialog._pages.currentIndex() == PAGE_SETUP and "Installed: your model" in dialog._installed.text()
    assert dialog._rollback.isEnabled() is False and dialog._reset.isEnabled()
    dialog._reset.click()
    assert registry.active_dir(dialog._dir) is None and changed == [1, 1]


def test_a_model_that_is_not_better_cannot_be_installed_from_the_dialog(dialog, quiet):
    from classify.training.evaluation import Metrics, LabelMetrics, Verdict
    from classify.training.fitting import fit_candidate
    from classify.types import LABELS
    train, _ = ds.split_examples(ds.examples_from(fit_helpers.make_decisions(20).values()))
    cand = fit_candidate(FakeTokenEncoder(), train)
    m = Metrics({l: LabelMetrics() for l in LABELS})
    dialog._outcome = pipeline.Outcome("m-x", "/nowhere", cand, m, m, Verdict(False, ["Not better."]), "rules", 1, 1)
    dialog._fill_result(dialog._outcome)
    assert not dialog._install.isEnabled() and "not installed" in dialog._verdict.text()
    dialog._on_install()                                           # even if called directly
    assert registry.active_dir(dialog._dir) is None and not quiet


def test_closing_while_the_teacher_runs_is_safe(dialog, monkeypatch):
    import threading
    gate = threading.Event()
    real = td.collect_proposals

    def slow(*a, **k):
        gate.wait(5)
        return real(*a, **k)

    monkeypatch.setattr(td, "collect_proposals", slow)
    dialog._teacher.setCurrentIndex(dialog._teacher.findData("rules"))
    dialog._on_start()
    assert wait_for(lambda: dialog._worker is not None)
    dialog.close()
    gate.set()
    time.sleep(0.3)
    QApplication.processEvents()                                   # the late result must not touch dead widgets
    assert dialog._session is None


def test_settings_has_the_entry_and_it_asks_for_the_dialog():
    from app.settings import Settings
    from ui.settings_window import SettingsWindow
    QApplication.instance() or QApplication([])
    w = SettingsWindow(Settings(), None)
    got = []
    w.training_requested.connect(lambda: got.append(1))
    button = [b for b in w.findChildren(__import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton)
              if b.text() == "Train highlights..."]
    assert len(button) == 1
    button[0].click()
    assert got == [1]
    w.deleteLater()
