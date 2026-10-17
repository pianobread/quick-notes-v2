"""One place that makes sure a modal dialog is destroyed once it is closed.

A dialog created with a long-lived parent (the editor, the main window) is a
child of that parent, and Qt keeps children alive for as long as the parent
lives. Showing such a dialog with ``exec()`` and then dropping the Python
reference therefore leaves every widget of the dialog in memory, once per open.
``run_modal`` calls ``exec()`` and then schedules the dialog for deletion.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QDialog


def run_modal(dialog: QDialog, on_finished: Optional[Callable[[QDialog], None]] = None) -> int:
    """Run ``dialog`` modally, then ``deleteLater()`` it. Returns ``exec()``'s result.

    ``on_finished`` (optional) is called with the dialog after ``exec()`` returns
    and before the dialog is scheduled for deletion, so results can be read from
    it safely. The dialog must not be used after this function returns.
    """
    try:
        result = dialog.exec()
        if on_finished is not None:
            on_finished(dialog)
        return result
    finally:
        dialog.deleteLater()
