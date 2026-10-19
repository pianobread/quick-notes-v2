"""Hide and show the note window together with the windows that belong to it.

The note window and its helper windows (the equation editor, later Settings) are
separate top-level windows, so hiding only the note window leaves the helpers floating
on the screen. ``WindowGroup`` hides all of them, remembers which were visible, and
brings exactly those back.

Only *non-modal* windows can be members: ``hide()`` on a dialog that is running under
``exec()`` ends its event loop and rejects it, which would throw away what the user typed.
"""
from __future__ import annotations

import logging
from typing import Callable, List

from PySide6.QtWidgets import QApplication, QWidget

logger = logging.getLogger(__name__)


class WindowGroup:
    def __init__(self, main: QWidget, show_main: Callable[[], None] | None = None):
        self._main = main
        self._show_main = show_main or main.show
        self._members: List[QWidget] = []
        self._hidden: List[QWidget] = []

    # ---- membership ------------------------------------------------------------
    def register(self, window: QWidget) -> None:
        if window is self._main or window in self._members:
            return
        self._members.append(window)
        window.destroyed.connect(lambda _=None, w=window: self._forget(w))

    def _forget(self, window: QWidget) -> None:
        self._members = [w for w in self._members if w is not window]
        self._hidden = [w for w in self._hidden if w is not window]

    @staticmethod
    def _alive(window: QWidget) -> bool:
        try:
            window.isVisible()
            return True
        except RuntimeError:        # the C++ object is gone
            return False

    def members(self) -> List[QWidget]:
        self._members = [w for w in self._members if self._alive(w)]
        return list(self._members)

    def visible_members(self) -> List[QWidget]:
        return [w for w in self.members() if w.isVisible()]

    # ---- hide / show --------------------------------------------------------------
    def hide_all(self) -> None:
        """Hide every visible member, then the main window."""
        self._hidden = self.visible_members()
        for w in self._hidden:
            w.hide()
        self._main.hide()

    def show_all(self) -> None:
        """Show the main window and the members that were hidden with it; the topmost
        helper (not the note) gets the focus."""
        self._show_main()
        restored = [w for w in self._hidden if self._alive(w)]
        self._hidden = []
        for w in restored:
            w.show()
        if restored:
            top = restored[-1]
            top.raise_()
            top.activateWindow()

    def raise_modal_if_any(self) -> bool:
        """A modal dialog is open: raise it and report True (the caller should not hide)."""
        modal = QApplication.activeModalWidget()
        if modal is None:
            return False
        modal.raise_()
        modal.activateWindow()
        return True
