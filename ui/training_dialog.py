"""Teach the highlight model from your own notes (opened from Settings).

Pages, in order:

    setup     choose notes and a teacher (rules, a model folder, or a local language model)
    working   the teacher reads the notes (a worker thread; Cancel stops it)
    review    one snippet at a time: accept, take the second guess, reject, pick a label
    summary   what you decided so far; train now or keep reviewing
    working   the small model is trained and compared with the installed one
    result    the comparison; Install is enabled only when the new model is really better

All logic is in ``classify/training`` (Qt-free and tested). This file only moves data between
those functions, worker threads and widgets. Nothing here edits a note.
"""
from __future__ import annotations

import html
import json
import logging
import os
import threading
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QProgressBar, QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from classify.training import registry
from classify.training.dataset import ReviewStore, counts, is_holdout
from classify.training.evaluation import Metrics
from classify.training.pipeline import Outcome, train_and_compare
from classify.training.proposals import NoteBlocks, Proposal, order_proposals
from classify.training.session import ReviewSession
from classify.training.teachers import EngineTeacher, LlmConfig, LlmTeacher, TeacherError, collect_proposals
from classify.types import LABEL_NAMES, LABELS
from models.note import derive_display_name
from ui import message_box
from ui.themed_dialog import ThemedDialog
from utils.paths import get_classifier_dir
from utils.resources import find

logger = logging.getLogger(__name__)

PAGE_SETUP, PAGE_WORKING, PAGE_REVIEW, PAGE_SUMMARY, PAGE_RESULT = range(5)
TEACHERS = (("rules", "Built-in rules"), ("model", "The installed highlight model"),
            ("folder", "Another model folder..."), ("llm", "A language model on this computer"))
ORDERS = (("useful", "Least sure first, mixing the labels"), ("note", "Note by note"))
DEFAULT_SELECTED_NOTES = 30
PREFS_FILE = "training_prefs.json"
REVIEW_FILE = "review.jsonl"

# Workers are not parented to the dialog: it can close while one still runs, and a thread must
# never emit from a deleted QObject (same reason as ui/data_dialog.py).
_ACTIVE: set = set()


class _Worker(QObject):
    progress = Signal(str, int, int)        # message, done, total (total 0: no count)
    done = Signal(object, object)           # result, exception

    def __init__(self, fn: Callable[[Callable[[str, int, int], None], Callable[[], bool]], Any]):
        super().__init__()
        self._fn = fn
        self.cancel_requested = False

    def start(self) -> None:
        _ACTIVE.add(self)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            result = self._fn(lambda m, d=0, t=0: self.progress.emit(m, d, t), lambda: self.cancel_requested)
            self.done.emit(result, None)
        except Exception as exc:  # noqa: BLE001 - reported to the user, not lost
            logger.exception("Training worker failed")
            self.done.emit(None, exc)


def note_blocks_from_html(uid: str, content_html: str) -> NoteBlocks:
    """The blocks the highlights classify, exactly as the editor builds them."""
    from PySide6.QtGui import QTextDocument
    from ui.classifier_adapter import blocks_from_document
    document = QTextDocument()
    document.setHtml(content_html)
    return NoteBlocks(uid, tuple(info for _, info in blocks_from_document(document)))


def _percent(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.2f}"


class TrainingDialog(ThemedDialog):
    #: The installed highlight model changed (installed, rolled back or reset).
    model_changed = Signal()

    def __init__(self, repository, parent=None, *, classifier_dir: Optional[str] = None,
                 bundled_dir: Optional[str] = None):
        super().__init__(parent, title="Quick Notes: Train highlights")
        self._repo = repository
        self._dir = classifier_dir or str(get_classifier_dir())
        self._bundled = bundled_dir or str(find("models", "note-classifier"))
        self._store = ReviewStore(os.path.join(self._dir, REVIEW_FILE))
        self._worker: Optional[_Worker] = None
        self._session: Optional[ReviewSession] = None
        self._outcome: Optional[Outcome] = None
        self._closed = False
        self._cancel_to = PAGE_SETUP
        self.setWindowTitle("Quick Notes: Train highlights")
        self.resize(760, 600)

        self._pages = QStackedWidget()
        self.body_layout().addWidget(self._pages)
        for build in (self._build_setup, self._build_working, self._build_review, self._build_summary,
                      self._build_result):
            self._pages.addWidget(build())
        self._load_prefs()
        self._refresh_setup()

    # ================================================================== setup
    def _build_setup(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)

        self._installed = QLabel()
        self._installed.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self._installed, 1)
        self._rollback = QPushButton("Roll back")
        self._rollback.setToolTip("Go back to the model that was active before this one.")
        self._rollback.clicked.connect(self._on_rollback)
        self._reset = QPushButton("Use the bundled model")
        self._reset.clicked.connect(self._on_reset)
        row.addWidget(self._rollback)
        row.addWidget(self._reset)
        lay.addLayout(row)

        lay.addWidget(self._heading("1. Choose notes"))
        self._notes = QListWidget()
        self._notes.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        lay.addWidget(self._notes, 1)
        buttons = QHBoxLayout()
        for text, state in (("Select all", True), ("Select none", False)):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, s=state: self._check_all(s))
            buttons.addWidget(b)
        self._notes_info = QLabel()
        buttons.addWidget(self._notes_info, 1)
        lay.addLayout(buttons)

        lay.addWidget(self._heading("2. Choose who suggests the highlights"))
        form = QFormLayout()
        self._teacher = QComboBox()
        for key, text in TEACHERS:
            self._teacher.addItem(text, key)
        self._teacher.currentIndexChanged.connect(self._teacher_changed)
        form.addRow("Teacher", self._teacher)
        self._folder = QLineEdit()
        self._folder.setPlaceholderText("A folder with manifest.json, span_head.npz and the encoder")
        self._browse = QPushButton("Browse...")
        self._browse.clicked.connect(self._pick_folder)
        self._folder_row = QWidget()
        fr = QHBoxLayout(self._folder_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.addWidget(self._folder, 1)
        fr.addWidget(self._browse)
        form.addRow("Model folder", self._folder_row)
        self._url = QLineEdit("http://localhost:11434/v1")
        form.addRow("Server address", self._url)
        self._llm_model = QLineEdit()
        self._llm_model.setPlaceholderText("The model's name in your server, e.g. gemma3:12b")
        form.addRow("Model name", self._llm_model)
        self._key = QLineEdit()
        self._key.setEchoMode(QLineEdit.EchoMode.Password)
        self._key.setPlaceholderText("Only if the server asks for one (never saved)")
        form.addRow("Key", self._key)
        self._remote = QCheckBox("Allow an address that is not on this computer (your notes are sent there)")
        form.addRow("", self._remote)
        self._order = QComboBox()
        for key, text in ORDERS:
            self._order.addItem(text, key)
        form.addRow("Review order", self._order)
        lay.addLayout(form)
        self._form_rows = {self._folder_row: "folder", self._url: "llm", self._llm_model: "llm",
                           self._key: "llm", self._remote: "llm"}
        self._form = form

        self._file_note = QLabel(f"Your decisions are saved to {os.path.join(self._dir, REVIEW_FILE)}. "
                                 "The file contains your note text; keep it private.")
        self._file_note.setWordWrap(True)
        self._file_note.setEnabled(False)
        lay.addWidget(self._file_note)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self._train_only = QPushButton("Train from earlier reviews")
        self._train_only.clicked.connect(self._go_summary)
        self._start = QPushButton("Start")
        self._start.setDefault(True)
        self._start.clicked.connect(self._on_start)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for b in (self._train_only, self._start, close):
            actions.addWidget(b)
        lay.addLayout(actions)
        return page

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        return label

    def _check_all(self, state: bool) -> None:
        for i in range(self._notes.count()):
            self._notes.item(i).setCheckState(Qt.CheckState.Checked if state else Qt.CheckState.Unchecked)

    def _teacher_changed(self) -> None:
        kind = self._teacher.currentData()
        for widget, owner in self._form_rows.items():
            self._form.setRowVisible(widget, owner == kind)

    def _pick_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose a model folder", self._folder.text() or self._dir)
        if chosen:
            self._folder.setText(chosen)

    def _refresh_setup(self) -> None:
        decisions = self._store.decisions()
        reviewed: Dict[str, int] = {}
        for d in decisions.values():
            reviewed[d.note_uid] = reviewed.get(d.note_uid, 0) + 1
        checked = {self._notes.item(i).data(Qt.ItemDataRole.UserRole + 1) for i in range(self._notes.count())
                   if self._notes.item(i).checkState() == Qt.CheckState.Checked}
        first_fill = self._notes.count() == 0
        self._notes.clear()
        summaries = self._repo.get_summaries()
        uids = self._repo.get_uuids([s.id for s in summaries])
        for index, summary in enumerate(summaries):
            uid = uids.get(summary.id, f"id-{summary.id}")
            done = reviewed.get(uid, 0)
            text = derive_display_name(summary.plain_text) + (f"   ({done} reviewed)" if done else "")
            item = QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            wanted = index < DEFAULT_SELECTED_NOTES if first_fill else uid in checked
            item.setCheckState(Qt.CheckState.Checked if wanted else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, summary.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, uid)
            self._notes.addItem(item)
        self._notes_info.setText(f"{len(summaries)} notes; {len(decisions)} snippets reviewed so far")
        self._train_only.setEnabled(bool(decisions))
        self._start.setEnabled(bool(summaries))
        pointer = registry.read_active(self._dir) or {}
        active = registry.active_dir(self._dir)
        if active:
            trained = (registry.folder_manifest(active) or {}).get("trained_on", {})
            self._installed.setText(f"Installed: your model {pointer.get('id')} "
                                    f"(trained on {trained.get('examples', '?')} examples).")
        else:
            if os.path.isfile(os.path.join(self._bundled, registry.MANIFEST_FILE)):
                self._installed.setText("Installed: the bundled model.")
            else:
                self._installed.setText("No model yet (only the built-in rules). Open the Quick Notes updater and "
                                        "tick Highlight training to get a starting model to train from. "
                                        "Running from source: run dev_tools/classifier/make_starter_model.py once.")
        self._rollback.setEnabled(bool(pointer.get("previous")))
        self._reset.setEnabled(bool(active))
        self._teacher_changed()

    # -- remembered choices (never the key) ------------------------------------------
    def _prefs_path(self) -> str:
        return os.path.join(self._dir, PREFS_FILE)

    def _load_prefs(self) -> None:
        try:
            with open(self._prefs_path(), encoding="utf-8") as handle:
                prefs = json.load(handle)
            if not isinstance(prefs, dict):
                return
        except (OSError, ValueError):
            return
        for combo, key in ((self._teacher, "teacher"), (self._order, "order")):
            index = combo.findData(prefs.get(key))
            if index >= 0:
                combo.setCurrentIndex(index)
        self._folder.setText(str(prefs.get("folder", "")))
        self._url.setText(str(prefs.get("url", self._url.text())))
        self._llm_model.setText(str(prefs.get("model", "")))
        self._remote.setChecked(bool(prefs.get("allow_remote", False)))

    def _save_prefs(self) -> None:
        prefs = {"teacher": self._teacher.currentData(), "order": self._order.currentData(),
                 "folder": self._folder.text(), "url": self._url.text(), "model": self._llm_model.text(),
                 "allow_remote": self._remote.isChecked()}
        try:
            os.makedirs(self._dir, exist_ok=True)
            with open(self._prefs_path(), "w", encoding="utf-8", newline="\n") as handle:
                json.dump(prefs, handle, indent=2)
        except OSError:
            logger.warning("Could not save the training choices")

    # -- the installed model ---------------------------------------------------------
    def _on_rollback(self) -> None:
        restored = registry.rollback(self._dir)
        if restored is None:
            message_box.information(self, "Roll back", "There is no earlier model to go back to.")
        self.model_changed.emit()
        self._refresh_setup()

    def _on_reset(self) -> None:
        registry.clear_active(self._dir)
        self.model_changed.emit()
        self._refresh_setup()

    # ================================================================== start
    def _checked_notes(self) -> List[tuple]:
        return [(self._notes.item(i).data(Qt.ItemDataRole.UserRole), self._notes.item(i).data(Qt.ItemDataRole.UserRole + 1))
                for i in range(self._notes.count()) if self._notes.item(i).checkState() == Qt.CheckState.Checked]

    def _on_start(self) -> None:
        chosen = self._checked_notes()
        if not chosen:
            message_box.information(self, "Choose notes", "Tick at least one note.")
            return
        self._save_prefs()
        self._show_working("Reading your notes", cancel_to=PAGE_SETUP)
        self._prepared: List[NoteBlocks] = []
        self._pending = list(chosen)
        self._total = len(chosen)
        QTimer.singleShot(0, self._prepare_chunk)

    def _prepare_chunk(self) -> None:
        """Turn the notes into blocks on this thread (QTextDocument), a few at a time so the
        window keeps responding."""
        if self._closed or self._pages.currentIndex() != PAGE_WORKING or self._worker is not None:
            return
        if self._cancelled_early:
            return
        chunk, self._pending = self._pending[:8], self._pending[8:]
        for note in self._repo.get_many([note_id for note_id, _ in chunk]):
            uid = dict(chunk).get(note.id)
            if uid is not None:
                self._prepared.append(note_blocks_from_html(uid, note.content_html))
        self._set_progress("Reading your notes", self._total - len(self._pending), self._total)
        if self._pending:
            QTimer.singleShot(0, self._prepare_chunk)
        else:
            self._run_teacher()

    def _teacher_factory(self) -> Callable[[], Any]:
        kind = self._teacher.currentData()
        folder, url, model = self._folder.text().strip(), self._url.text().strip(), self._llm_model.text().strip()
        key, remote = self._key.text(), self._remote.isChecked()
        directory, bundled = self._dir, self._bundled

        def build():
            if kind == "rules":
                from classify.span_engine import RulesSpanEngine
                return EngineTeacher(RulesSpanEngine(), "rules")
            if kind in ("model", "folder"):
                from classify.model_folder import load_span_engine
                path = folder if kind == "folder" else (registry.active_dir(directory) or bundled)
                if kind == "folder" and not path:
                    raise TeacherError("choose a model folder")
                engine, reason = load_span_engine(path)
                if engine is None:
                    raise TeacherError(f"that model could not be loaded: {reason}")
                return EngineTeacher(engine, f"model:{os.path.basename(path.rstrip('/\\')) or 'model'}")
            return LlmTeacher(LlmConfig(base_url=url, model=model, api_key=key, allow_remote=remote))
        return build

    def _run_teacher(self) -> None:
        build, notes, mode = self._teacher_factory(), self._prepared, self._order.currentData()
        skip = set(self._store.decisions())

        def work(progress, cancelled):
            teacher = build()
            progress("Asking the teacher", 0, len(notes))
            run = collect_proposals(teacher, notes, lambda d, t: progress("Asking the teacher", d, t), cancelled)
            return run, order_proposals(run.proposals, mode, skip)

        self._launch(work, self._teacher_done)

    def _teacher_done(self, result, exc) -> None:
        if exc is not None:
            self._back_to_setup()
            message_box.warning(self, "The teacher could not work", str(exc) if isinstance(exc, TeacherError)
                                else "Something went wrong; the details are in the log.")
            return
        run, ordered = result
        if run.cancelled:
            self._back_to_setup()
            return
        if not ordered:
            self._back_to_setup()
            extra = f" {len(run.failures)} notes failed: {run.failures[0]}." if run.failures else ""
            message_box.information(self, "Nothing to review",
                                    "The teacher found nothing new to highlight in these notes." + extra)
            return
        if run.failures:
            message_box.information(self, "Some notes were skipped",
                                    f"{len(run.failures)} of {run.notes_done} notes failed ({run.failures[0]}). "
                                    "The rest are ready to review.")
        self._session = ReviewSession(ordered, self._store)
        self._pages.setCurrentIndex(PAGE_REVIEW)
        self._show_proposal()

    # ================================================================== working page
    def _build_working(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        self._work_label = QLabel()
        self._work_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._bar = QProgressBar()
        lay.addWidget(self._work_label)
        lay.addWidget(self._bar)
        self._cancel = QPushButton("Cancel")
        self._cancel.clicked.connect(self._on_cancel)
        lay.addWidget(self._cancel, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        return page

    _cancelled_early = False

    def _show_working(self, text: str, cancel_to: int) -> None:
        self._cancelled_early = False
        self._cancel_to = cancel_to
        self._cancel.setEnabled(True)
        self._set_progress(text, 0, 0)
        self._pages.setCurrentIndex(PAGE_WORKING)

    def _set_progress(self, text: str, done: int, total: int) -> None:
        self._work_label.setText(text)
        self._bar.setRange(0, total)               # 0, 0 is the busy indicator
        self._bar.setValue(done if total else 0)

    def _launch(self, work, on_done) -> None:
        worker = _Worker(work)
        self._worker = worker
        worker.progress.connect(self._on_progress)

        def finished(result, exc):
            _ACTIVE.discard(worker)
            if self._worker is worker:
                self._worker = None
            if not self._closed:
                on_done(result, exc)

        worker.done.connect(finished)
        worker.start()

    def _on_progress(self, text: str, done: int, total: int) -> None:
        if not self._closed and self._pages.currentIndex() == PAGE_WORKING:
            self._set_progress(text, done, total)

    def _on_cancel(self) -> None:
        self._cancel.setEnabled(False)
        self._work_label.setText("Stopping...")
        if self._worker is not None:
            self._worker.cancel_requested = True       # the teacher stops between notes
        else:
            self._cancelled_early = True
            self._back_to_setup()

    def _back_to_setup(self) -> None:
        self._pages.setCurrentIndex(PAGE_SETUP)
        self._refresh_setup()

    # ================================================================== review page
    def _build_review(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self._progress_label = QLabel()
        lay.addWidget(self._progress_label)
        self._card = QLabel()
        self._card.setWordWrap(True)
        self._card.setTextFormat(Qt.TextFormat.RichText)
        self._card.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._card.setMinimumHeight(180)
        self._card.setMargin(10)
        lay.addWidget(self._card, 1)
        self._guess = QLabel()
        self._guess.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self._guess)

        row = QHBoxLayout()
        specs = (("Accept (Enter)", self._accept), ("Second guess (A)", self._alternative),
                 ("Reject (N)", self._reject), ("Skip (S)", self._skip), ("Undo (Z)", self._undo))
        self._alt_button: Optional[QPushButton] = None
        self._undo_button: Optional[QPushButton] = None
        for text, slot in specs:
            b = QPushButton(text)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)      # so Enter never presses a button twice
            b.clicked.connect(lambda _=False, s=slot: s())
            row.addWidget(b)
            if slot == self._alternative:
                self._alt_button = b
            if slot == self._undo:
                self._undo_button = b
        lay.addLayout(row)
        pick = QHBoxLayout()
        pick.addWidget(QLabel("Or pick:"))
        for number, label in enumerate(LABELS, 1):
            b = QPushButton(f"{number} {LABEL_NAMES[label]}")
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, l=label: self._set(l))
            pick.addWidget(b)
        lay.addLayout(pick)
        hint = QLabel("Esc: finish reviewing. Every answer is saved as you go.")
        hint.setEnabled(False)
        lay.addWidget(hint)

        def bind(keys, slot):
            for key in keys:
                QShortcut(QKeySequence(key), page, activated=slot, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        bind(("Return", "Enter", "Y"), self._accept)
        bind(("A",), self._alternative)
        bind(("N", "X"), self._reject)
        bind(("S",), self._skip)
        bind(("Z", "Backspace"), self._undo)
        for number, label in enumerate(LABELS, 1):
            bind((str(number),), lambda l=label: self._set(l))
        return page

    def _show_proposal(self) -> None:
        session = self._session
        if session is None:
            return
        if session.finished:
            self._go_summary()
            return
        p: Proposal = session.current
        esc = html.escape
        before, snippet, after = p.block.text[:p.start], p.snippet, p.block.text[p.end:]
        dim = "color: gray;"
        parts = []
        if p.prev_text:
            parts.append(f'<div style="{dim}">{esc(p.prev_text)}</div><br>')
        parts.append(f'<div>{esc(before)}<span style="background-color: rgba(120, 160, 255, 90);">'
                     f'<b>{esc(snippet)}</b></span>{esc(after)}</div>')
        if p.next_text:
            parts.append(f'<br><div style="{dim}">{esc(p.next_text)}</div>')
        self._card.setText("".join(parts))
        self._progress_label.setText(f"{session.position + 1} of {session.total}    "
                                     f"(suggested by {esc(p.teacher)})")
        second = (f"{LABEL_NAMES[p.second]}" + (f" {p.second_score:.0%}" if p.second_score else "")
                  if p.second else "none")
        self._guess.setText(f"<b>Predicted:</b> {LABEL_NAMES[p.label]} {p.score:.0%} &nbsp;&nbsp; "
                            f"<b>Second guess:</b> {second}")
        if self._alt_button is not None:
            self._alt_button.setEnabled(p.second is not None)
        if self._undo_button is not None:
            self._undo_button.setEnabled(session.can_undo)

    def _answer(self, action: Callable[[], bool]) -> None:
        try:
            if action():
                self._show_proposal()
        except OSError:
            logger.exception("Could not save a review decision")
            message_box.warning(self, "Could not save", "Your answer could not be written to the review file. "
                                "Check the disk and try again.")

    def _accept(self) -> None:
        if self._session:
            self._answer(self._session.accept)

    def _alternative(self) -> None:
        if self._session:
            self._answer(self._session.alternative)

    def _reject(self) -> None:
        if self._session:
            self._answer(self._session.reject)

    def _skip(self) -> None:
        if self._session:
            self._answer(self._session.skip)

    def _set(self, label: str) -> None:
        if self._session:
            self._answer(lambda: self._session.set_label(label))

    def _undo(self) -> None:
        if self._session and self._session.can_undo:
            self._answer(lambda: self._session.undo() is not None)

    # ================================================================== summary page
    def _build_summary(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._summary.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self._summary, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self._keep = QPushButton("Keep reviewing")
        self._keep.clicked.connect(lambda: (self._pages.setCurrentIndex(PAGE_REVIEW), self._show_proposal()))
        self._train = QPushButton("Train a new model")
        self._train.setDefault(True)
        self._train.clicked.connect(self._on_train)
        back = QPushButton("Back")
        back.clicked.connect(self._back_to_setup)
        for b in (self._keep, self._train, back):
            row.addWidget(b)
        lay.addLayout(row)
        return page

    def _go_summary(self) -> None:
        decisions = self._store.decisions()
        tally = counts(decisions.values())
        rows = "".join(f"<tr><td>{LABEL_NAMES[l]}&nbsp;&nbsp;</td><td>{tally[l]['yes']} accepted&nbsp;&nbsp;</td>"
                       f"<td>{tally[l]['no']} turned down</td></tr>" for l in LABELS)
        notes = {d.note_uid for d in decisions.values()}
        held = sum(1 for u in notes if is_holdout(u))
        text = (f"<p><b>{len(decisions)} snippets reviewed in {len(notes)} notes.</b></p><table>{rows}</table>"
                f"<p>{held} of those notes are kept back for testing: the new model never learns from them, "
                f"and they decide whether it is better than the one you have.</p>")
        if self._session is not None:
            answered = self._session.answered()
            text += (f"<p>This sitting: {answered['accept'] + answered['alt'] + answered['set']} accepted or "
                     f"changed, {answered['reject']} rejected, {answered['skip']} skipped.</p>")
        self._summary.setText(text)
        self._keep.setVisible(self._session is not None and not self._session.finished)
        self._train.setEnabled(bool(decisions))
        self._pages.setCurrentIndex(PAGE_SUMMARY)

    # ================================================================== train and compare
    def _on_train(self) -> None:
        decisions = self._store.decisions()
        directory, bundled = self._dir, self._bundled
        self._show_working("Training", cancel_to=PAGE_SUMMARY)

        def work(progress, cancelled):
            return train_and_compare(decisions, directory, bundled, lambda m: progress(m, 0, 0), cancelled)

        self._launch(work, self._train_done)

    def _train_done(self, outcome, exc) -> None:
        if exc is not None:
            self._go_summary()
            text = str(exc) if exc.__class__.__name__ == "FitError" else "Training failed; the details are in the log."
            if str(exc) != "cancelled":
                message_box.warning(self, "Training did not finish", text)
            return
        self._outcome = outcome
        self._fill_result(outcome)
        self._pages.setCurrentIndex(PAGE_RESULT)

    def _build_result(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        self._verdict = QLabel()
        self._verdict.setWordWrap(True)
        self._verdict.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self._verdict)
        self._table = QTableWidget(0, 5)
        self._table.setHorizontalHeaderLabels(["Label", "Test snippets\n(accepted / turned down)",
                                               "Average precision\nnow", "Average precision\nnew", "New model"])
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self._table, 1)
        explain = QLabel("Average precision says how well a model puts the snippets you accepted above the ones "
                         "you turned down (1.00 is perfect), measured on notes the new model did not learn from.")
        explain.setWordWrap(True)
        explain.setEnabled(False)
        lay.addWidget(explain)
        row = QHBoxLayout()
        row.addStretch(1)
        self._install = QPushButton("Use this model")
        self._install.clicked.connect(self._on_install)
        keep = QPushButton("Keep what I have")
        keep.clicked.connect(self._back_to_setup)
        row.addWidget(self._install)
        row.addWidget(keep)
        lay.addLayout(row)
        return page

    def _fill_result(self, outcome: Outcome) -> None:
        v = outcome.verdict
        head = "The new model is better." if v.install else "The new model was not installed."
        self._verdict.setText(f"<p><b>{head}</b></p><p>{'<br>'.join(html.escape(r) for r in v.reasons)}</p>"
                              f"<p>Compared with {html.escape(outcome.active_name)} on {outcome.test_examples} "
                              f"held-out blocks; learned from {outcome.train_examples}.</p>")
        self._table.setRowCount(len(LABELS))
        for row, label in enumerate(LABELS):
            new, old = outcome.new.per_label[label], outcome.old.per_label[label]
            cells = (LABEL_NAMES[label], f"{new.positives} / {new.negatives}", _percent(old.ap), _percent(new.ap),
                     "on" if outcome.candidate.modes[label] != "rules" else "rules only")
            for col, text in enumerate(cells):
                self._table.setItem(row, col, QTableWidgetItem(text))
        self._table.resizeColumnsToContents()
        self._install.setEnabled(v.install)
        self._install.setToolTip("" if v.install else "Only a model that is better is installed.")

    def _on_install(self) -> None:
        outcome = self._outcome
        if outcome is None or not outcome.verdict.install:
            return
        try:
            registry.install(self._dir, outcome.model_id)
        except registry.RegistryError as exc:
            message_box.warning(self, "Could not use the model", str(exc))
            return
        self.model_changed.emit()
        message_box.information(self, "Installed", "The highlights now use your new model. "
                                "You can go back from this window with Roll back.")
        self._back_to_setup()

    # ================================================================== closing
    def reject(self) -> None:
        index = self._pages.currentIndex()
        if index == PAGE_REVIEW:
            self._go_summary()
        elif index == PAGE_WORKING:
            self._on_cancel()
        else:
            super().reject()

    def done(self, result: int) -> None:
        self._closed = True
        if self._worker is not None:
            self._worker.cancel_requested = True
        super().done(result)
