"""Data, Trash and Backups: one dialog for everything that protects notes.

Tabs:
* Trash: restore or permanently delete removed notes (30 days, or "Delete now").
* History: earlier saved versions of the open note.
* Backups: local snapshots, restore, and the off-site copy (folder or Google Drive).

The dialog only talks to a small set of methods on the application object
(``repository``, ``offsite``, ``store`` ...), so it holds no storage logic.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, List, Optional

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QMessageBox,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from models.note import derive_display_name
from storage.asset_inline import inline_asset_uris
from storage.maintenance import reclaimable_bytes
from storage.notes_repository import TRASH_RETENTION
from storage.offsite import OffsiteConfig, OffsiteError, RemoteBackup
from storage.safety import list_snapshots
from ui import message_box
from ui.dialog_lifetime import run_modal
from ui.themed_dialog import ThemedDialog

logger = logging.getLogger(__name__)


# Jobs that are still running. A job is deliberately *not* parented to the
# dialog that started it: the dialog can be closed (and destroyed) while a
# backup or restore is still running, and the worker thread must never emit
# from a QObject that has been deleted. This set keeps each job alive until
# its result has been delivered.
_ACTIVE_JOBS: set = set()


class _Job(QObject):
    """Runs a function on a plain thread and reports back on the UI thread."""

    done = Signal(object, object)  # result, exception

    def __init__(self, fn: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._fn = fn

    def start(self) -> None:
        _ACTIVE_JOBS.add(self)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            self.done.emit(self._fn(), None)
        except Exception as exc:  # noqa: BLE001
            self.done.emit(None, exc)


def _local(ts: datetime) -> str:
    return ts.astimezone().strftime("%Y-%m-%d %H:%M")


class DataDialog(ThemedDialog):
    #: Emitted after something changed that the main window should redraw.
    data_changed = Signal()
    #: Emitted after the open note's content was replaced from history.
    note_reloaded = Signal()
    #: Emitted when a restore was queued and the app should close to apply it.
    quit_requested = Signal()

    def __init__(self, app, current_note_id: Optional[int], parent=None):
        super().__init__(parent, title="Quick Notes: Data, Trash and Backups")
        self._app = app
        self._note_id = current_note_id
        self._jobs: List[_Job] = []
        self._closed = False
        self.setWindowTitle("Quick Notes: Data, Trash and Backups")
        self.resize(560, 520)

        layout = self.body_layout()
        self._tabs = QTabWidget()
        layout.addWidget(self._tabs)
        self._build_trash_tab()
        self._build_history_tab()
        self._build_backup_tab()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)

    # ------------------------------------------------------------------ helpers

    def _run(self, fn, on_done):
        job = _Job(fn)  # no parent: see _ACTIVE_JOBS
        self._jobs.append(job)

        def finish(result, exc):
            _ACTIVE_JOBS.discard(job)
            if job in self._jobs:
                self._jobs.remove(job)
            if self._closed:
                return  # the dialog is gone; its widgets must not be touched
            on_done(result, exc)

        job.done.connect(finish)
        job.start()

    def done(self, result: int) -> None:
        # Called by accept/reject/close. Flag it before the widgets are
        # destroyed so a job that finishes later does nothing.
        self._closed = True
        super().done(result)

    def _confirm(self, text: str) -> bool:
        return message_box.question(self, "Quick Notes", text) == QMessageBox.StandardButton.Yes

    # -------------------------------------------------------------------- trash

    def _build_trash_tab(self) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel(
            f"Deleted notes stay here for {TRASH_RETENTION.days} days. "
            "Delete now removes a note at once; its pictures are cleaned up later. "
            "Erase now also removes its pictures and diagrams from this computer immediately."
        ))
        self._trash_list = QListWidget()
        self._trash_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        v.addWidget(self._trash_list, 1)
        row = QHBoxLayout()
        self._restore_btn = QPushButton("Restore")
        self._purge_btn = QPushButton("Delete now")
        self._empty_btn = QPushButton("Empty Trash")
        self._erase_btn = QPushButton("Erase now")
        self._erase_btn.clicked.connect(self._trash_erase_now)
        self._restore_btn.clicked.connect(self._trash_restore)
        self._purge_btn.clicked.connect(self._trash_purge)
        self._empty_btn.clicked.connect(self._trash_empty)
        for b in (self._restore_btn, self._purge_btn, self._erase_btn, self._empty_btn):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self._trash_list.itemSelectionChanged.connect(self._update_trash_buttons)
        self._tabs.addTab(page, "Trash")
        self._reload_trash()

    def _reload_trash(self) -> None:
        self._trash_list.clear()
        now = datetime.now(timezone.utc)
        for note in self._app.repository.list_trash():
            left = TRASH_RETENTION - (now - note.deleted_at) if note.deleted_at else TRASH_RETENTION
            days = max(0, left.days)
            item = QListWidgetItem(f"{note.display_name}   (deleted {_local(note.deleted_at)}; erased in {days} days)")
            item.setData(Qt.ItemDataRole.UserRole, note.id)
            self._trash_list.addItem(item)
        self._update_trash_buttons()

    def _selected_trash_ids(self) -> List[int]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self._trash_list.selectedItems()]

    def _update_trash_buttons(self) -> None:
        has = bool(self._selected_trash_ids())
        self._restore_btn.setEnabled(has)
        self._purge_btn.setEnabled(has)
        self._erase_btn.setEnabled(has)
        self._empty_btn.setEnabled(self._trash_list.count() > 0)

    def _trash_restore(self) -> None:
        ids = self._selected_trash_ids()
        if ids:
            self._app.repository.restore_from_trash(ids)
            self._reload_trash()
            self.data_changed.emit()

    def _trash_purge(self) -> None:
        ids = self._selected_trash_ids()
        if ids and self._confirm(f"Permanently delete {len(ids)} note(s)? This cannot be undone."):
            self._app.repository.purge(ids)
            self._reload_trash()

    def _trash_erase_now(self) -> None:
        ids = self._selected_trash_ids()
        if ids and self._confirm(
            f"Erase {len(ids)} note(s) and their pictures and diagrams from this computer right now? "
            "This cannot be undone. Older backups keep a copy until they expire."
        ):
            summary = self._app.erase_trashed_now(ids)
            self._reload_trash()
            message_box.information(self, "Quick Notes", summary)

    def _trash_empty(self) -> None:
        if self._confirm("Permanently delete everything in the Trash? This cannot be undone."):
            self._app.repository.empty_trash()
            self._reload_trash()

    # ------------------------------------------------------------------ history

    def _build_history_tab(self) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(QLabel("Earlier saved versions of the note you have open."))
        self._rev_list = QListWidget()
        self._rev_list.setMaximumHeight(150)
        self._rev_preview = QTextBrowser()
        v.addWidget(self._rev_list)
        v.addWidget(self._rev_preview, 1)
        self._rev_restore = QPushButton("Restore this version")
        self._rev_restore.clicked.connect(self._restore_revision)
        row = QHBoxLayout()
        row.addWidget(self._rev_restore)
        row.addStretch(1)
        v.addLayout(row)
        self._revisions = []
        self._rev_list.currentRowChanged.connect(self._show_revision)
        self._tabs.addTab(page, "History")
        self._reload_history()

    def _reload_history(self) -> None:
        self._rev_list.clear()
        self._rev_preview.clear()
        self._revisions = self._app.repository.list_revisions(self._note_id) if self._note_id else []
        labels = {"auto": "saved", "deleted": "before deletion", "before-restore": "before a restore"}
        for rev in self._revisions:
            self._rev_list.addItem(f"{_local(rev.saved_at)}  -  {labels.get(rev.reason, rev.reason)}  -  {rev.display_name}")
        if not self._revisions:
            self._rev_list.addItem("(no earlier versions yet)")
        self._rev_restore.setEnabled(False)

    def _show_revision(self, row: int) -> None:
        ok = 0 <= row < len(self._revisions)
        self._rev_restore.setEnabled(ok)
        if ok:
            self._rev_preview.setHtml(inline_asset_uris(self._revisions[row].content_html, self._app.read_asset))

    def _restore_revision(self) -> None:
        row = self._rev_list.currentRow()
        if not (0 <= row < len(self._revisions)) or self._note_id is None:
            return
        rev = self._revisions[row]
        if self._confirm(f"Replace the open note with the version from {_local(rev.saved_at)}?\n\n"
                         "The current text is kept in the history, so you can undo this."):
            self._app.repository.restore_revision(self._note_id, rev.id)
            self._reload_history()
            self.note_reloaded.emit()

    # ------------------------------------------------------------------ backups

    def _build_backup_tab(self) -> None:
        page = QWidget()
        v = QVBoxLayout(page)

        v.addWidget(QLabel("<b>Backups on this computer</b>"))
        self._snap_list = QListWidget()
        self._snap_list.setMaximumHeight(130)
        v.addWidget(self._snap_list)
        row = QHBoxLayout()
        self._snap_restore = QPushButton("Restore selected backup...")
        open_folder = QPushButton("Open backups folder")
        self._snap_restore.clicked.connect(self._restore_local_snapshot)
        open_folder.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._app.store.backups_dir)))
        )
        row.addWidget(self._snap_restore)
        row.addWidget(open_folder)
        row.addStretch(1)
        v.addLayout(row)

        crow = QHBoxLayout()
        self._compact_btn = QPushButton("Compact database")
        self._compact_btn.setToolTip(
            "Gives back the space left behind by deleted notes and history. Takes a backup first; "
            "notes cannot be edited for a few seconds while it runs."
        )
        self._compact_btn.clicked.connect(self._compact_now)
        self._compact_label = QLabel()
        crow.addWidget(self._compact_btn)
        crow.addWidget(self._compact_label, 1)
        v.addLayout(crow)
        self._refresh_compact_label()

        v.addSpacing(8)
        v.addWidget(QLabel("<b>Off-site copy</b> (protects against a lost disk or a reinstall)"))
        cfg = self._app.offsite.config()
        self._radio_off = QRadioButton("Off")
        self._radio_folder = QRadioButton("A folder (Google Drive for desktop, OneDrive, USB drive...)")
        self._radio_drive = QRadioButton("Google Drive (direct)")
        {"folder": self._radio_folder, "gdrive": self._radio_drive}.get(
            cfg.provider if cfg.enabled else "", self._radio_off
        ).setChecked(True)
        for r in (self._radio_off, self._radio_folder, self._radio_drive):
            v.addWidget(r)
            r.toggled.connect(self._save_offsite_config)

        frow = QHBoxLayout()
        self._folder_edit = QLineEdit(cfg.folder)
        self._folder_edit.setPlaceholderText("Folder to copy backups into")
        self._folder_edit.editingFinished.connect(self._save_offsite_config)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse_folder)
        frow.addWidget(self._folder_edit, 1)
        frow.addWidget(browse)
        v.addLayout(frow)

        drow = QHBoxLayout()
        self._drive_label = QLabel()
        self._drive_connect = QPushButton("Connect Google Drive")
        self._drive_disconnect = QPushButton("Disconnect")
        self._drive_connect.clicked.connect(self._connect_drive)
        self._drive_disconnect.clicked.connect(self._disconnect_drive)
        drow.addWidget(self._drive_label, 1)
        drow.addWidget(self._drive_connect)
        drow.addWidget(self._drive_disconnect)
        v.addLayout(drow)

        self._status = QLabel()
        self._status.setWordWrap(True)
        v.addWidget(self._status)
        arow = QHBoxLayout()
        self._sync_btn = QPushButton("Back up now")
        self._remote_btn = QPushButton("Restore from off-site...")
        self._sync_btn.clicked.connect(self._sync_now)
        self._remote_btn.clicked.connect(self._choose_remote)
        arow.addWidget(self._sync_btn)
        arow.addWidget(self._remote_btn)
        arow.addStretch(1)
        v.addLayout(arow)
        v.addStretch(1)

        self._tabs.addTab(page, "Backups")
        self._reload_snapshots()
        self._refresh_offsite_ui()

    def _reload_snapshots(self) -> None:
        self._snap_list.clear()
        for snap in list_snapshots(self._app.store.backups_dir):
            when = snap.created_utc[:16].replace("T", " ")
            item = QListWidgetItem(f"{when} UTC  -  {snap.label}  -  {snap.note_count} notes")
            item.setData(Qt.ItemDataRole.UserRole, snap.path.name)
            self._snap_list.addItem(item)

    def _queue_restore(self, snapshot_name: str, description: str) -> None:
        if not self._confirm(
            f"Restore {description}?\n\nQuick Notes will close and apply it the next time you start it. "
            "Your current notes are kept in the quarantine folder, not deleted."
        ):
            return
        self._app.store.request_restore(snapshot_name)
        self.quit_requested.emit()
        self.accept()

    def _restore_local_snapshot(self) -> None:
        item = self._snap_list.currentItem()
        if item is not None:
            self._queue_restore(item.data(Qt.ItemDataRole.UserRole), item.text())

    # -- off-site settings --------------------------------------------------------

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose the backup folder", self._folder_edit.text())
        if chosen:
            self._folder_edit.setText(chosen)
            self._radio_folder.setChecked(True)
            self._save_offsite_config()

    def _save_offsite_config(self) -> None:
        cfg = self._app.offsite.config()
        cfg.enabled = not self._radio_off.isChecked()
        cfg.provider = "gdrive" if self._radio_drive.isChecked() else "folder"
        cfg.folder = self._folder_edit.text().strip()
        try:
            cfg.save(self._app.offsite.config_path)
        except OSError:
            logger.exception("Could not save the off-site settings")
        self._refresh_offsite_ui()

    def _refresh_offsite_ui(self) -> None:
        folder_mode = self._radio_folder.isChecked()
        drive_mode = self._radio_drive.isChecked()
        self._folder_edit.setEnabled(folder_mode)
        connected = self._app.drive_tokens.connected
        have_client = self._app.google_client_available()
        self._drive_connect.setVisible(drive_mode and not connected)
        self._drive_disconnect.setVisible(drive_mode and connected)
        self._drive_connect.setEnabled(have_client)
        if not drive_mode:
            self._drive_label.setText("")
        elif not have_client:
            self._drive_label.setText(
                f"Setup needed: put google_client.json in {self._app.google_client_path.parent} (see GOOGLE_DRIVE_SETUP.md)."
            )
            self._drive_label.setWordWrap(True)
        else:
            self._drive_label.setText("Connected." if connected else "Not connected yet.")
        enabled = not self._radio_off.isChecked()
        self._sync_btn.setEnabled(enabled)
        self._remote_btn.setEnabled(enabled)
        self._status.setText(self._app.offsite.status_text())

    def _connect_drive(self) -> None:
        self._drive_connect.setEnabled(False)
        self._drive_label.setText("Waiting for you to sign in in your browser...")

        def finished(_result, exc):
            self._drive_connect.setEnabled(True)
            if exc is not None:
                message_box.warning(self, "Quick Notes", f"Could not connect to Google Drive:\n\n{exc}")
            self._refresh_offsite_ui()

        self._run(self._app.connect_drive, finished)

    def _disconnect_drive(self) -> None:
        if self._confirm("Disconnect Google Drive? Existing backups stay in your Drive."):
            self._app.drive_tokens.clear()
            self._refresh_offsite_ui()

    def _refresh_compact_label(self) -> None:
        free = reclaimable_bytes(self._app.database)
        self._compact_label.setText(f"{free / (1024 * 1024):.1f} MB of unused space inside the database file")

    def _compact_now(self) -> None:
        if not self._confirm(
            "Compact the database now?\n\nA backup is taken first. It can take a few seconds, "
            "during which notes cannot be edited."
        ):
            return
        self._compact_btn.setEnabled(False)
        self._compact_label.setText("Compacting... please keep this window open.")

        def finished(summary, exc):
            self._compact_btn.setEnabled(True)
            self._reload_snapshots()
            if exc is not None:
                self._refresh_compact_label()
                message_box.warning(self, "Quick Notes", f"Compaction failed; your notes were not changed:\n\n{exc}")
                return
            self._refresh_compact_label()
            message_box.information(self, "Quick Notes", summary)

        self._run(self._app.compact_database, finished)

    def _sync_now(self) -> None:
        self._sync_btn.setEnabled(False)
        self._status.setText("Copying...")

        def finished(count, exc):
            self._sync_btn.setEnabled(True)
            self._refresh_offsite_ui()
            if exc is None and not self._app.offsite.state().get("last_error"):
                self._status.setText(f"Done ({count or 0} new). " + self._app.offsite.status_text())

        def work():
            self._app.take_manual_snapshot()
            return self._app.offsite.sync()

        self._run(work, finished)

    def _choose_remote(self) -> None:
        self._status.setText("Looking for off-site backups...")

        def listed(backups, exc):
            self._refresh_offsite_ui()
            if exc is not None:
                message_box.warning(self, "Quick Notes", f"Could not read the off-site backups:\n\n{exc}")
                return
            if not backups:
                message_box.information(self, "Quick Notes", "No off-site backups were found.")
                return
            self._pick_remote(backups)

        def work():
            provider = self._app.offsite._factory(self._app.offsite.config())
            if provider is None:
                raise OffsiteError("Off-site backup is not set up completely.")
            provider.check()
            return [b for b in provider.list_backups()]

        self._run(work, listed)

    def _pick_remote(self, backups: List[RemoteBackup]) -> None:
        picker = ThemedDialog(self, title="Choose an off-site backup")
        picker.resize(480, 320)
        v = picker.body_layout()
        lst = QListWidget()
        for b in backups:
            item = QListWidgetItem(f"{b.created_utc[:16].replace('T', ' ')} UTC  -  {b.label or 'backup'}  -  {b.note_count} notes")
            item.setData(Qt.ItemDataRole.UserRole, b)
            lst.addItem(item)
        lst.setCurrentRow(0)
        v.addWidget(lst)
        go = QPushButton("Download and restore...")
        v.addWidget(go)

        def chosen():
            item = lst.currentItem()
            if item is None:
                return
            backup: RemoteBackup = item.data(Qt.ItemDataRole.UserRole)
            go.setEnabled(False)
            go.setText("Downloading...")

            def downloaded(snap, exc):
                picker.accept()
                if exc is not None:
                    message_box.warning(self, "Quick Notes", f"Could not download that backup:\n\n{exc}")
                    return
                self._reload_snapshots()
                self._queue_restore(snap.path.name, f"the off-site backup from {backup.created_utc[:16].replace('T', ' ')} UTC ({snap.note_count} notes)")

            self._run(lambda: self._app.offsite.fetch_into_backups(backup), downloaded)

        go.clicked.connect(chosen)
        run_modal(picker)
