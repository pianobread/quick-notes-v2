"""Central logging configuration.

The app must never show raw Python tracebacks to the user (spec section
15). Instead, unexpected errors are logged here with full detail, and a
short, friendly message is shown in the UI.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from utils.paths import get_log_path

_configured = False


def configure_logging(level: int = logging.INFO) -> None:
    global _configured
    if _configured:
        return

    log_path = get_log_path()
    handler = RotatingFileHandler(
        log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
    )
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(handler)

    _configured = True
