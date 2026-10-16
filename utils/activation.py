"""Bring the already-running instance to the front.

The first instance listens on a per-user, per-profile local socket (a named
pipe on Windows). A second launch connects, says "show", and exits, so the
user simply sees the existing window come forward, like Task Manager.
"""
from __future__ import annotations

import getpass
import hashlib
import logging
from typing import Callable, Optional

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

logger = logging.getLogger(__name__)


def activation_name(profile: str) -> str:
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "user"
    digest = hashlib.sha1(user.encode("utf-8")).hexdigest()[:8]
    return f"QuickNotes-{profile}-{digest}"


class ActivationServer(QObject):
    """Listens for "show" requests from later launches."""

    def __init__(self, profile: str, on_show: Callable[[], None], parent: Optional[QObject] = None):
        super().__init__(parent)
        self._name = activation_name(profile)
        self._on_show = on_show
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._handle_connection)

    @property
    def name(self) -> str:
        return self._name

    def start(self) -> bool:
        # Safe: the caller already holds the instance guard, so any leftover
        # socket file belongs to a dead process.
        QLocalServer.removeServer(self._name)
        ok = self._server.listen(self._name)
        if not ok:
            logger.warning("Activation server could not listen on %s: %s", self._name, self._server.errorString())
        return ok

    def stop(self) -> None:
        self._server.close()

    def _handle_connection(self) -> None:
        sock = self._server.nextPendingConnection()
        if sock is None:
            return

        def on_ready() -> None:
            data = bytes(sock.readAll()).strip()
            if data == b"show":
                try:
                    self._on_show()
                except Exception:  # noqa: BLE001
                    logger.exception("Could not show the window on request")
            sock.write(b"ok")
            sock.flush()
            sock.disconnectFromServer()

        sock.readyRead.connect(on_ready)
        sock.disconnected.connect(sock.deleteLater)


def notify_running_instance(profile: str, timeout_ms: int = 3000) -> bool:
    """Ask the running instance to show itself. True only if it answered."""
    sock = QLocalSocket()
    sock.connectToServer(activation_name(profile))
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(b"show\n")
    sock.flush()
    # waitForBytesWritten() returns False when flush() already sent
    # everything, so it is not a failure signal; the reply is.
    sock.waitForBytesWritten(timeout_ms)
    if not sock.waitForReadyRead(timeout_ms):
        return False
    reply = bytes(sock.readAll()).strip()
    sock.disconnectFromServer()
    return reply == b"ok"
