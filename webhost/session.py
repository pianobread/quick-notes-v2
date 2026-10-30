"""What comes back from an editor, and the handle for one open editor window."""
from __future__ import annotations

import base64
import binascii
import dataclasses
import threading
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional

if TYPE_CHECKING:  # pragma: no cover
    from webhost.client import WebHostClient


class ProtocolError(ValueError):
    """The host or page sent something that does not match the protocol."""


@dataclasses.dataclass(frozen=True)
class EditorResult:
    """The three things an editor hands back (plus bookkeeping).

    * ``native``: the editor's own document, opaque bytes. Store them; give the same
      bytes back to ``open_editor(native=...)`` to continue editing.
    * ``svg``: a standalone picture to draw in the note ("" when the canvas is empty).
    * ``text``: text for the clipboard ("" when empty); ``text_format`` says what it is.
    """

    native: bytes
    native_format: str
    svg: str
    text: str
    text_format: str
    empty: bool
    warnings: tuple = ()
    editor_version: str = ""
    #: True/False for a submit ("did the user change anything since opening?");
    #: None for a snapshot. When False, keep the blob you already have: re-exported
    #: bytes can differ slightly (the editor re-centres the drawing on load).
    changed: Optional[bool] = None

    @staticmethod
    def from_wire(result: Mapping[str, Any], changed: Optional[bool] = None) -> "EditorResult":
        try:
            raw = result["native"]
            native = base64.b64decode(raw, validate=True) if raw else b""
            return EditorResult(
                native=native,
                native_format=_s(result.get("native_format")),
                svg=_s(result.get("svg")),
                text=_s(result.get("text")),
                text_format=_s(result.get("text_format")),
                empty=bool(result.get("empty", False)),
                warnings=tuple(str(w) for w in (result.get("warnings") or ())),
                editor_version=_s(result.get("editor_version")),
                changed=changed if isinstance(changed, bool) else None,
            )
        except (KeyError, TypeError, ValueError, binascii.Error) as e:
            raise ProtocolError(f"malformed editor result: {e}") from e


def _s(value: Any) -> str:
    return value if isinstance(value, str) else ""


Handler = Optional[Callable[..., None]]


class EditorSession:
    """One open editor window. Obtain from :meth:`WebHostClient.open_editor`.

    The callbacks you passed run on the client's dispatcher (the reader thread unless
    you gave one). Exactly one of ``on_submitted`` / ``on_cancelled`` fires per
    session, then ``on_closed(reason)`` always fires last, once.
    """

    def __init__(self, client: "WebHostClient", session_id: str, component: str, **handlers: Handler):
        self._client = client
        self.id = session_id
        self.component = component
        self._h = handlers
        self._closed = threading.Event()
        self.close_reason: Optional[str] = None
        self.editor_version: Optional[str] = None

    # -- control ---------------------------------------------------------------------

    def snapshot(self, timeout: float = 20.0) -> EditorResult:
        """The current drawing, without closing the window."""
        reply = self._client.request("snapshot", session=self.id, timeout=timeout)
        return EditorResult.from_wire(reply["result"])

    def request_close(self) -> None:
        """Like the user pressing X: the editor asks about unsaved changes."""
        self._client.request("request_close", session=self.id)

    def close(self) -> None:
        """Close at once, discarding anything unsaved."""
        if not self._closed.is_set():
            self._client.request("close", session=self.id)

    def focus(self) -> None:
        self._client.request("focus", session=self.id)

    def wait_closed(self, timeout: Optional[float] = None) -> bool:
        return self._closed.wait(timeout)

    @property
    def is_open(self) -> bool:
        return not self._closed.is_set()

    # -- called by the client ------------------------------------------------------------

    def _deliver(self, event: Mapping[str, Any]) -> None:
        """Turn one host event into a callback. Never raises into the reader thread."""
        name = event.get("event")
        try:
            if name == "editor_ready":
                self.editor_version = event.get("editor_version")
            elif name == "loaded":
                self._call("on_loaded")
            elif name == "draft":
                raw = event.get("native")
                data = base64.b64decode(raw, validate=True) if raw else b""
                self._call("on_draft", data, bool(event.get("empty", False)))
            elif name == "submitted":
                self._call("on_submitted", EditorResult.from_wire(event["result"], event.get("changed")))
            elif name == "cancelled":
                self._call("on_cancelled")
            elif name == "error":
                self._call("on_error", str(event.get("message")), bool(event.get("fatal", False)))
            elif name == "closed":
                self.close_reason = str(event.get("reason"))
                self._closed.set()
                self._call("on_closed", self.close_reason)
        except (ProtocolError, KeyError, ValueError, binascii.Error) as e:
            self._call("on_error", f"bad event from the host: {e}", True)

    def _deliver_open_failed(self, error: Exception) -> None:
        """The host could not create the window: tell the owner, then close (once). If the host's exit
        already closed this session, ``on_closed`` has fired and is not repeated."""
        already = self._closed.is_set()
        self._call("on_open_failed", error)
        if not already:
            self.close_reason = "open_failed"
            self._closed.set()
            self._call("on_closed", "open_failed")

    def _call(self, name: str, *args: Any) -> None:
        fn = self._h.get(name)
        if fn is not None:
            self._client._dispatch(fn, *args)
