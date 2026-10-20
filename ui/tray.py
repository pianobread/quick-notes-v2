"""System tray icon and menu, letting Quick Notes live in the background
instead of requiring its window to stay open (spec section 2/13)."""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


class TrayIcon(QSystemTrayIcon):
    show_requested = Signal()
    new_note_requested = Signal()
    data_requested = Signal()
    quit_requested = Signal()

    def __init__(self, icon: QIcon, parent=None):
        super().__init__(icon, parent)
        self.setToolTip("Quick Notes")

        menu = QMenu()
        show_action = menu.addAction("Show Quick Notes")
        show_action.triggered.connect(self.show_requested)

        new_action = menu.addAction("New Note")
        new_action.triggered.connect(self.new_note_requested)

        data_action = menu.addAction("Data, Trash && Backups...")
        data_action.triggered.connect(self.data_requested)

        menu.addSeparator()
        quit_action = menu.addAction("Quit Quick Notes")
        quit_action.triggered.connect(self.quit_requested)

        # The tray menu has no parent window, so it takes the app look from the manager.
        from ui.appearance import appearance_manager
        menu.setStyleSheet(appearance_manager().current.stylesheet)
        appearance_manager().changed.connect(lambda a, m=menu: m.setStyleSheet(a.stylesheet))
        self._menu = menu
        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_requested.emit()
