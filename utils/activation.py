"""Bring the already-running instance to the front.

The first instance listens on a per-user, per-profile local socket (a named
pipe on Windows). A second launch connects, says "show", and exits, so the
user simply sees the existing window come forward, like Task Manager.
"""
from __future__ import annotations

import getpass
import hashlib
import json
import logging
from typing import Any, Callable, Dict, Optional, Tuple

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from utils import build_info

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

    def __init__(
        self,
        profile: str,
        on_show: Callable[[], None],
        parent: Optional[QObject] = None,
        *,
        on_quit: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent)
        self._name = activation_name(profile)
        self._on_show = on_show
        self._on_quit = on_quit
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

    def _run_quit(self) -> None:
        try:
            if self._on_quit is not None:
                self._on_quit()
        except Exception:  # noqa: BLE001
            logger.exception("Could not quit on request")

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
            # "ok" + which build this is (a build from before this existed answers just "ok")
            sock.write(b"ok " + json.dumps(build_info.current()).encode("utf-8"))
            sock.flush()
            sock.disconnectFromServer()
            if data == b"quit" and self._on_quit is not None:
                # After the reply, and never inside the socket handler: quitting tears the
                # server down. The updater sends this to close a running copy cleanly (the
                # normal quit path takes the shutdown snapshot) before replacing its files.
                QTimer.singleShot(0, self._run_quit)

        sock.readyRead.connect(on_ready)
        sock.disconnected.connect(sock.deleteLater)


def _ask(profile: str, command: bytes, timeout_ms: int) -> Tuple[bool, Optional[Dict[str, Any]]]:
    sock = QLocalSocket()
    sock.connectToServer(activation_name(profile))
    if not sock.waitForConnected(timeout_ms):
        return False, None
    sock.write(command + b"\n")
    sock.flush()
    # waitForBytesWritten() returns False when flush() already sent
    # everything, so it is not a failure signal; the reply is.
    sock.waitForBytesWritten(timeout_ms)
    if not sock.waitForReadyRead(timeout_ms):
        return False, None
    reply = bytes(sock.readAll()).strip()
    sock.disconnectFromServer()
    if not reply.startswith(b"ok"):
        return False, None
    info: Optional[Dict[str, Any]] = None
    rest = reply[2:].strip()
    if rest:
        try:
            parsed = json.loads(rest.decode("utf-8"))
            info = parsed if isinstance(parsed, dict) else None
        except (ValueError, UnicodeDecodeError):
            info = None
    return True, info


def ask_running_instance(profile: str, timeout_ms: int = 3000) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Ask the running instance to show itself. Returns ``(answered, build_info)``;
    ``build_info`` is None when it answered without saying which build it is (an older build)."""
    return _ask(profile, b"show", timeout_ms)


def request_quit(profile: str, timeout_ms: int = 3000) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Ask the running instance to quit the normal way. Same reply as ``ask_running_instance``;
    ``answered`` only means it heard the request (a build without ``on_quit`` ignores it)."""
    return _ask(profile, b"quit", timeout_ms)


def notify_running_instance(profile: str, timeout_ms: int = 3000) -> bool:
    """Ask the running instance to show itself. True only if it answered."""
    return ask_running_instance(profile, timeout_ms)[0]
