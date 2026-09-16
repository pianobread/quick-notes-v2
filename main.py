"""Quick Notes entry point."""
from __future__ import annotations

import logging
import sys
import traceback

from PySide6.QtWidgets import QApplication, QMessageBox

from app.application import QuickNotesApp
from utils.logging_setup import configure_logging

logger = logging.getLogger(__name__)


def install_exception_hook() -> None:
    """Make sure an unexpected error is logged and shown politely instead
    of crashing to a raw traceback (spec section 15)."""

    def handle(exc_type, exc_value, exc_tb):
        logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
        try:
            QMessageBox.critical(
                None,
                "Quick Notes",
                "Something went wrong and Quick Notes needs to recover.\n"
                "The details have been written to the log file.",
            )
        except Exception:
            traceback.print_exception(exc_type, exc_value, exc_tb)

    sys.excepthook = handle


def main() -> int:
    configure_logging()
    install_exception_hook()

    app = QApplication(sys.argv)
    app.setApplicationName("Quick Notes")
    app.setOrganizationName("QuickNotes")

    quick_notes = QuickNotesApp(app)
    quick_notes.start()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
