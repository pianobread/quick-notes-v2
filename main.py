"""Quick Notes entry point."""
from __future__ import annotations

import logging
import sys
import traceback

from PySide6.QtWidgets import QApplication, QMessageBox

from app.application import QuickNotesApp
from app.startup import StartupAborted
from storage.database import StorageError
from utils import build_info, optional_python
from utils.activation import ActivationServer, ask_running_instance
from utils.diagnostics import log_startup_info
from utils.instance_guard import InstanceGuard, InstanceGuardError
from utils.logging_setup import configure_logging
from utils.paths import get_instance_lock_path, get_profile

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
    if "--diagnose" in sys.argv:
        from utils.diagnose import run_cli

        return run_cli(sys.argv)
    configure_logging()
    install_exception_hook()
    optional_python.activate()      # the optional ML libraries (resources/ml), when installed
    # Record exactly which files this process will use, before touching them.
    log_startup_info(logger)

    app = QApplication(sys.argv)
    app.setApplicationName("Quick Notes")
    app.setOrganizationName("QuickNotes")

    profile = get_profile()
    guard = InstanceGuard(profile, get_instance_lock_path())
    try:
        acquired = guard.acquire()
    except InstanceGuardError as exc:
        logger.critical("Could not take the instance guard: %s", exc)
        QMessageBox.critical(
            None,
            "Quick Notes",
            "Quick Notes could not make sure it is the only copy running, so it "
            f"did not start (to protect your notes).\n\n{exc}",
        )
        return 1

    if not acquired:
        # Another instance owns this profile: bring it to the front and exit.
        answered, running = ask_running_instance(profile)
        if answered:
            note = build_info.mismatch_message(running)
            if note:
                logger.warning("The running copy is not this build: %s", running)
                QMessageBox.warning(None, "Quick Notes", note)
            return 0
        info = guard.read_info()
        QMessageBox.warning(
            None,
            "Quick Notes",
            "Quick Notes is already running but is not responding.\n\n"
            "Wait a moment and try again, or end the running copy in Task Manager."
            + (f"\n\n(Running copy: process {info['pid']})" if info.get("pid") else ""),
        )
        return 0

    try:
        try:
            quick_notes = QuickNotesApp(app)
        except StartupAborted:
            return 0  # the user chose to quit at a recovery prompt; nothing was changed
        except StorageError:
            return 1  # already explained to the user and logged
        activation = ActivationServer(profile, quick_notes.show_window, on_quit=quick_notes.quit)
        activation.start()
        quick_notes.start()
        return app.exec()
    finally:
        guard.release()


if __name__ == "__main__":
    sys.exit(main())
