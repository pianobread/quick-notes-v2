"""Starts the web host process and talks to it. Qt free; thread based.

Callbacks and events arrive on the reader thread. To get them on your own thread
(the Qt main thread, say) pass ``dispatch=``: a function taking one zero-argument
callable and arranging for it to run where you want, in order. For Qt, emit a
``Signal(object)`` owned by a QObject that lives on the main thread, and connect it to
a slot that calls the object it receives.
"""
from __future__ import annotations

import base64
import itertools
import json
import logging
import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from utils import resources
from webhost.session import EditorResult, EditorSession, Handler

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
ENV_COMMAND = "QUICK_NOTES_WEBHOST"


class HostError(RuntimeError):
    """A command failed. ``code`` is short and stable (``webview2_missing``,
    ``no_such_session``, ``host_died``, ``timeout`` ...); ``str(e)`` is for people."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def host_exe() -> Path:
    """The web host executable. It lives in its own folder (``resources/native/webhost/``) next to the libraries it
    needs; a single-file build from before that split sat directly in ``resources/native/``, still found if present."""
    current = resources.find("native", "webhost", "QuickNotes.WebHost.exe")
    if current.exists():
        return current
    legacy = resources.find("native", "QuickNotes.WebHost.exe")
    return legacy if legacy.exists() else current


def default_command(
    web_root: Optional[Path] = None, user_data: Optional[Path] = None, debug: bool = False
) -> List[str]:
    """The command line that starts the real host.

    ``QUICK_NOTES_WEBHOST`` overrides everything (a command line, split like a shell
    would; used by tests to start a fake host). Otherwise the executable is
    ``resources/native/webhost/QuickNotes.WebHost.exe`` and the web files are ``resources/web``.
    """
    override = os.environ.get(ENV_COMMAND)
    if override:
        return shlex.split(override, posix=(os.name != "nt"))
    exe = host_exe()
    root = Path(web_root) if web_root else resources.find("web")
    cmd = [str(exe), "--web-root", str(root)]
    if user_data:
        cmd += ["--user-data", str(user_data)]
    if debug:
        cmd.append("--debug")
    return cmd


class _Pending:
    __slots__ = ("event", "reply")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.reply: Optional[Dict[str, Any]] = None


class WebHostClient:
    def __init__(
        self,
        command: Optional[Sequence[str]] = None,
        *,
        dispatch: Optional[Callable[..., None]] = None,
        startup_timeout: float = 30.0,
        request_timeout: float = 15.0,
        open_timeout: float = 45.0,
        idle_exit_seconds: Optional[float] = None,
    ):
        """``idle_exit_seconds``: stop the host (and its web view processes, which
        hold memory) this long after the last editor closes; the next open restarts it."""
        self._command = list(command) if command else None
        self._dispatch_fn = dispatch
        self._startup_timeout = startup_timeout
        self._request_timeout = request_timeout
        self._open_timeout = open_timeout
        self._idle_exit = idle_exit_seconds

        self._lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._ready = threading.Event()
        self._ready_info: Dict[str, Any] = {}
        self._ids = itertools.count(1)
        self._session_ids = itertools.count(1)
        self._pending: Dict[int, _Pending] = {}
        self._sessions: Dict[str, EditorSession] = {}
        self._stopping = False
        self._idle_timer: Optional[threading.Timer] = None

    # -- lifecycle ---------------------------------------------------------------------

    @property
    def runtime(self) -> str:
        """What the host says it renders with, e.g. ``WebView2 130.0.2849.39`` (after start)."""
        return str(self._ready_info.get("runtime", ""))

    @property
    def is_running(self) -> bool:
        p = self._proc
        return p is not None and p.poll() is None

    def start(self) -> None:
        with self._lock:
            if self.is_running:
                return
            self._cancel_idle_timer()
            cmd = self._command or default_command()
            self._ready.clear()
            self._ready_info = {}
            self._stopping = False
            kwargs: Dict[str, Any] = {}
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            try:
                proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs
                )
            except OSError as e:
                raise HostError("host_missing", f"could not start the web host ({cmd[0]}): {e}") from e
            self._proc = proc
            threading.Thread(target=self._read_stdout, args=(proc,), name="webhost-out", daemon=True).start()
            threading.Thread(target=self._read_stderr, args=(proc,), name="webhost-err", daemon=True).start()

        if not self._ready.wait(self._startup_timeout):
            self._stopping = True  # our own doing: sessions are told "host_shutdown", not "host_died"
            self._kill(proc)
            raise HostError("startup_timeout", "the web host did not report ready in time")
        if self._ready_info.get("protocol") != PROTOCOL_VERSION:
            self._stopping = True
            self._kill(proc)
            raise HostError(
                "protocol_mismatch",
                f"host speaks protocol {self._ready_info.get('protocol')}, client expects {PROTOCOL_VERSION}",
            )

    def close(self, timeout: float = 5.0) -> None:
        """Close every editor and stop the host. Safe to call twice."""
        with self._lock:
            proc = self._proc
            self._stopping = True
            self._cancel_idle_timer()
        if proc is None:
            return
        if proc.poll() is None:
            try:
                self._send({"id": next(self._ids), "cmd": "shutdown"})
                proc.stdin.close()  # EOF is also a shutdown request
            except (OSError, ValueError):
                pass
            try:
                proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self._kill(proc)
        with self._lock:
            if self._proc is proc:
                self._proc = None

    def __enter__(self) -> "WebHostClient":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # -- editors -------------------------------------------------------------------------

    def open_editor(self, component: str, **kwargs: Any) -> EditorSession:
        """Show an editor window and wait until the host has created it. Blocks (host start-up
        included, up to ``startup_timeout``): never call it from a UI thread, use
        :meth:`open_editor_async` there. Takes the same arguments as that method, minus
        ``on_open_failed``; raises :class:`HostError` instead."""
        session = self._new_session(component, kwargs)
        try:
            self._send_open(session, kwargs)
        except BaseException:
            self._forget(session)
            raise
        return session

    def open_editor_async(
        self,
        component: str,
        *,
        native: Optional[bytes] = None,
        title: Optional[str] = None,
        owner_hwnd: Optional[int] = None,
        topmost: bool = False,
        on_loaded: Handler = None,
        on_draft: Handler = None,
        on_submitted: Handler = None,
        on_cancelled: Handler = None,
        on_error: Handler = None,
        on_closed: Handler = None,
        on_open_failed: Handler = None,
    ) -> EditorSession:
        """Show an editor window without waiting: returns the session at once (it does not block,
        so it is safe on a UI thread) while a worker thread starts the host if needed and sends
        the open command.

        ``native``: the bytes an earlier session returned (``EditorResult.native``) to continue
        editing, or ``None`` for a blank canvas. ``owner_hwnd``: the note window's handle.
        ``topmost``: keep the editor above other windows (pass True when the note window is always
        on top; the host is a separate process and cannot see Qt's window flags).

        Callbacks: ``on_loaded()``, ``on_draft(native: bytes, empty: bool)``,
        ``on_submitted(result: EditorResult)``, ``on_cancelled()``,
        ``on_error(message: str, fatal: bool)``, ``on_closed(reason: str)``.
        If the window cannot be opened, ``on_open_failed(HostError)`` fires and then
        ``on_closed("open_failed")``; none of the others do.
        """
        options = dict(
            native=native, title=title, owner_hwnd=owner_hwnd, topmost=topmost, on_loaded=on_loaded, on_draft=on_draft,
            on_submitted=on_submitted, on_cancelled=on_cancelled, on_error=on_error, on_closed=on_closed,
            on_open_failed=on_open_failed,
        )
        session = self._new_session(component, options)
        threading.Thread(target=self._open_in_background, args=(session, options), name="webhost-open", daemon=True).start()
        return session

    def _new_session(self, component: str, options: Mapping[str, Any]) -> EditorSession:
        sid = f"s{next(self._session_ids)}"
        handlers = {k: v for k, v in options.items() if k.startswith("on_")}
        session = EditorSession(self, sid, component, **handlers)
        with self._lock:
            self._cancel_idle_timer()
            self._sessions[sid] = session
        return session

    def _forget(self, session: EditorSession) -> None:
        with self._lock:
            self._sessions.pop(session.id, None)

    def _send_open(self, session: EditorSession, options: Mapping[str, Any]) -> None:
        self.start()
        cmd: Dict[str, Any] = {"session": session.id, "component": session.component}
        if options.get("native") is not None:
            cmd["native"] = base64.b64encode(options["native"]).decode("ascii")
        if options.get("title"):
            cmd["title"] = options["title"]
        if options.get("owner_hwnd"):
            cmd["owner_hwnd"] = int(options["owner_hwnd"])
        if options.get("topmost"):
            cmd["topmost"] = True
        self.request("open", timeout=self._open_timeout, **cmd)

    def _open_in_background(self, session: EditorSession, options: Mapping[str, Any]) -> None:
        try:
            self._send_open(session, options)
        except HostError as e:
            self._open_failed(session, e)
        except Exception as e:  # noqa: BLE001 - the person must always hear about a failure
            logger.exception("opening an editor failed")
            self._open_failed(session, HostError("internal", str(e)))

    def _open_failed(self, session: EditorSession, error: HostError) -> None:
        with self._lock:
            self._sessions.pop(session.id, None)
            idle = not self._sessions
        if idle:
            self._start_idle_timer()
        session._deliver_open_failed(error)

    def render(self, component: str, native: bytes, *, timeout: float = 60.0) -> "EditorResult":
        """Draw a document without an editing session: the host opens it in a window the user never
        sees, takes one snapshot and closes it. Blocks (call from a worker thread, never the UI
        thread). Raises :class:`HostError` (``render_failed`` when the editor cannot open the
        document, ``timeout``, ``host_died``, ...)."""
        self.start()
        sid = f"r{next(self._session_ids)}"
        try:
            reply = self.request(
                "render", session=sid, component=component,
                native=base64.b64encode(native).decode("ascii"), timeout=timeout,
            )
        except HostError as e:
            if e.code == "timeout":  # do not leave a hidden window behind
                try:
                    self.request("close", session=sid, timeout=5)
                except HostError:
                    pass
            raise
        return EditorResult.from_wire(reply["result"])

    # -- requests ------------------------------------------------------------------------

    def request(self, cmd: str, *, timeout: Optional[float] = None, **fields: Any) -> Dict[str, Any]:
        """Send a command and wait for its reply. Raises :class:`HostError`."""
        rid = next(self._ids)
        pending = _Pending()
        with self._lock:
            if not self.is_running:
                raise HostError("host_died", "the web host is not running")
            self._pending[rid] = pending
        try:
            self._send({"id": rid, "cmd": cmd, **fields})
            if not pending.event.wait(timeout if timeout is not None else self._request_timeout):
                raise HostError("timeout", f"no reply to {cmd!r}")
        except OSError as e:
            raise HostError("host_died", f"could not reach the web host: {e}") from e
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        reply = pending.reply or {}
        if not reply.get("ok"):
            raise HostError(str(reply.get("code", "error")), str(reply.get("error", "command failed")))
        return reply

    # -- plumbing ------------------------------------------------------------------------

    def _send(self, message: Mapping[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise OSError("host not running")
        line = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        with self._write_lock:
            proc.stdin.write(line)
            proc.stdin.flush()

    def _dispatch(self, fn: Callable[..., None], *args: Any) -> None:
        def run() -> None:
            try:
                fn(*args)
            except Exception:  # a callback bug must not kill the reader thread
                logger.exception("webhost callback failed")

        if self._dispatch_fn is None:
            run()
        else:
            self._dispatch_fn(run)

    def _read_stdout(self, proc: subprocess.Popen) -> None:
        try:
            for raw in proc.stdout:  # type: ignore[union-attr]
                try:
                    msg = json.loads(raw)
                except ValueError:
                    logger.warning("webhost: unreadable line: %r", raw[:200])
                    continue
                if not isinstance(msg, dict):
                    continue
                if "event" in msg:
                    self._on_event(msg)
                elif "id" in msg:
                    with self._lock:
                        pending = self._pending.get(msg["id"])
                    if pending is not None:
                        pending.reply = msg
                        pending.event.set()
        except (OSError, ValueError):
            pass
        finally:
            self._on_exit(proc)

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        try:
            for raw in proc.stderr:  # type: ignore[union-attr]
                logger.warning("webhost: %s", raw.decode("utf-8", "replace").rstrip())
        except (OSError, ValueError):
            pass

    def _on_event(self, msg: Dict[str, Any]) -> None:
        name = msg.get("event")
        if name == "ready":
            self._ready_info = msg
            self._ready.set()
            return
        sid = msg.get("session")
        with self._lock:
            session = self._sessions.get(sid) if isinstance(sid, str) else None
        if session is None:
            if name == "error":
                logger.warning("webhost error: %s", msg.get("message"))
            return
        session._deliver(msg)
        if name == "closed":
            with self._lock:
                self._sessions.pop(sid, None)
                idle = not self._sessions
            if idle:
                self._start_idle_timer()

    def _on_exit(self, proc: subprocess.Popen) -> None:
        """The host's stdout ended: it exited or crashed."""
        with self._lock:
            if self._proc is proc:
                stopping = self._stopping
                self._proc = None
            else:
                stopping = True
            sessions = list(self._sessions.values())
            self._sessions.clear()
            pending = list(self._pending.values())
        for p in pending:  # unblock waiters; they see reply=None -> error
            p.event.set()
        self._ready.set()
        reason = "host_shutdown" if stopping else "host_died"
        for s in sessions:
            if not stopping:
                s._deliver({"event": "error", "message": "the editor process ended unexpectedly", "fatal": True})
            s._deliver({"event": "closed", "reason": reason})

    def _start_idle_timer(self) -> None:
        if self._idle_exit is None:
            return
        with self._lock:
            self._cancel_idle_timer()
            t = threading.Timer(self._idle_exit, self._idle_expired)
            t.daemon = True
            self._idle_timer = t
            t.start()

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _idle_expired(self) -> None:
        with self._lock:
            if self._sessions:
                return
        self.close()

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        try:
            proc.kill()
            proc.wait(2)
        except Exception:
            pass
