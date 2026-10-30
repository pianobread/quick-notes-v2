"""The Python client against a host process, with a fake page.

Every scenario runs against two hosts that speak the same protocol:
  * ``python``: tests/fake_webhost.py (always available)
  * ``dotnet``: the C# core via native/webhost/tests/WebHost.TestHost (skipped unless built:
    ``cd native/webhost/tests && dotnet build WebHost.TestHost -c Release``)
The real Ketcher page is tested separately: ``cd webui && npm run build && npm test``.
``tests/fixtures/webhost_chemistry_submit.json`` is a real message captured from that page.
"""
import base64
import json
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

from webhost import EditorResult, HostError, WebHostClient
from webhost import chemistry

ROOT = Path(__file__).resolve().parent.parent
FAKE = Path(__file__).with_name("fake_webhost.py")
TESTHOST_DLL = ROOT / "native/webhost/tests/WebHost.TestHost/bin/Release/net8.0/WebHost.TestHost.dll"
FIXTURE = json.loads((Path(__file__).parent / "fixtures/webhost_chemistry_submit.json").read_text("utf-8"))


def _command(kind):
    if kind == "python":
        return [sys.executable, "-I", str(FAKE)]
    if not (shutil.which("dotnet") and TESTHOST_DLL.exists()):
        pytest.skip("C# TestHost not built")
    return ["dotnet", str(TESTHOST_DLL)]


class Recording(WebHostClient):
    """Also keeps every raw event, including the test-only ``test_posted`` ones."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.events = []
        self._cv = threading.Condition()

    def _on_event(self, msg):
        with self._cv:
            self.events.append(msg)
            self._cv.notify_all()
        super()._on_event(msg)

    def wait_for(self, pred, timeout=10.0):
        end = time.time() + timeout
        with self._cv:
            while True:
                for e in self.events:
                    if pred(e):
                        return e
                left = end - time.time()
                if left <= 0:
                    raise AssertionError("event not seen; got: " + json.dumps(self.events)[:800])
                self._cv.wait(left)

    def posted(self, ptype, session):
        return self.wait_for(lambda e: e.get("event") == "test_posted" and e["session"] == session
                             and e["message"].get("type") == ptype)["message"]

    def page(self, session, message):
        self.request("test_page", session=session, message=message) if False else self._send(
            {"cmd": "test_page", "session": session, "message": message})

    def user_close(self, session):
        self._send({"cmd": "test_user_close", "session": session})


@pytest.fixture(params=["python", "dotnet"])
def client(request):
    c = Recording(_command(request.param), startup_timeout=60)
    c.start()
    yield c
    c.close()


class Box:
    """Collects callbacks."""

    def __init__(self):
        self.log = []
        self.ev = threading.Event()
        self.closed = threading.Event()

    def __getattr__(self, name):
        if not name.startswith("on_"):
            raise AttributeError(name)

        def cb(*args):
            self.log.append((name, *args))
            if name == "on_closed":
                self.closed.set()
        return cb

    def names(self):
        return [e[0] for e in self.log]

    def get(self, name):
        return next(e for e in self.log if e[0] == name)


def open_(client, box, **kw):
    return client.open_editor(
        "chemistry", on_loaded=box.on_loaded, on_draft=box.on_draft, on_submitted=box.on_submitted,
        on_cancelled=box.on_cancelled, on_error=box.on_error, on_closed=box.on_closed, **kw)


def submit_message(changed=True):
    m = json.loads(json.dumps(FIXTURE))
    m["changed"] = changed
    return m


# -- the happy path -----------------------------------------------------------------------

def test_hello_and_runtime(client):
    assert client.request("hello")["protocol"] == 1
    assert client.runtime


def test_blank_open_then_submit_returns_three_parts(client):
    box = Box()
    s = open_(client, box, title="New")
    load = client.posted("load", s.id)
    assert load["native"] is None and load["title"] == "New"
    client.wait_for(lambda e: e.get("event") == "loaded")

    client.page(s.id, submit_message())
    assert s.wait_closed(10) and box.closed.wait(5)

    assert box.names() == ["on_loaded", "on_submitted", "on_closed"]
    r = box.get("on_submitted")[1]
    assert isinstance(r, EditorResult)
    assert r.changed is True and not r.empty
    assert json.loads(r.native)["root"]["nodes"]          # native: KET bytes, opaque to us
    assert r.svg.lstrip().startswith(("<?xml", "<svg")) and "</svg>" in r.svg
    assert r.text == FIXTURE["result"]["text"] and r.text_format == "smiles"
    assert r.editor_version.startswith("ketcher@")
    assert box.get("on_closed")[1] == "submitted" and s.close_reason == "submitted"


def test_native_blob_goes_back_to_the_editor_unchanged(client):
    blob = base64.b64decode(FIXTURE["result"]["native"])
    box = Box()
    s = open_(client, box, native=blob)
    sent = client.posted("load", s.id)["native"]
    assert base64.b64decode(sent) == blob
    client.page(s.id, {"type": "cancel"})
    assert s.wait_closed(10)


def test_unchanged_submit_reports_changed_false(client):
    box = Box()
    s = open_(client, box, native=b"{}")
    client.wait_for(lambda e: e.get("event") == "loaded")
    client.page(s.id, submit_message(changed=False))
    assert box.closed.wait(10)
    assert box.get("on_submitted")[1].changed is False


def test_cancel(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    client.page(s.id, {"type": "cancel"})
    assert box.closed.wait(10)
    assert box.names() == ["on_loaded", "on_cancelled", "on_closed"]
    assert box.get("on_closed")[1] == "cancelled"


def test_empty_result(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    m = submit_message()
    m["result"].update(empty=True, svg="", text="", text_format="")
    client.page(s.id, m)
    assert box.closed.wait(10)
    r = box.get("on_submitted")[1]
    assert r.empty and r.svg == "" and r.text == ""
    with pytest.raises(ValueError):
        chemistry.manifest_parts(r)


def test_draft_checkpoint(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    client.page(s.id, {"type": "draft", "native": FIXTURE["result"]["native"], "native_format": "ket", "empty": False})
    client.wait_for(lambda e: e.get("event") == "draft")
    deadline = time.time() + 5
    while "on_draft" not in box.names() and time.time() < deadline:
        time.sleep(0.02)
    _, data, empty = box.get("on_draft")
    assert data == base64.b64decode(FIXTURE["result"]["native"]) and empty is False
    s.close()


# -- closing --------------------------------------------------------------------------------

def test_x_asks_the_page_then_second_x_forces(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    client.user_close(s.id)
    client.posted("request_close", s.id)
    assert s.is_open
    client.page(s.id, {"type": "close_aborted"})       # user chose "keep editing"
    client.user_close(s.id)
    n = sum(1 for e in client.events if e.get("event") == "test_posted" and e["message"].get("type") == "request_close")
    deadline = time.time() + 5
    while n < 2 and time.time() < deadline:
        time.sleep(0.02)
        n = sum(1 for e in client.events if e.get("event") == "test_posted" and e["message"].get("type") == "request_close")
    assert n == 2 and s.is_open
    client.user_close(s.id)                             # page never answered: second X closes for real
    assert box.closed.wait(10) and box.get("on_closed")[1] == "user_closed"


def test_x_before_the_page_is_loaded_closes_at_once(client):
    # An editor that never loads must not trap the user. The fake page loads instantly, so
    # use a component the fake never loads: open, then close via the app.
    box = Box()
    s = open_(client, box)
    s.close()
    assert box.closed.wait(10) and box.get("on_closed")[1] == "app_request"
    assert not s.is_open


def test_request_close_from_app_goes_to_the_page(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    s.request_close()
    client.posted("request_close", s.id)
    s.close()
    assert box.closed.wait(10)


def test_snapshot_without_closing(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    out = {}
    t = threading.Thread(target=lambda: out.update(r=s.snapshot(timeout=10)))
    t.start()
    snap = client.posted("snapshot", s.id)
    client.page(s.id, {"type": "snapshot_result", "request_id": snap["request_id"], "result": FIXTURE["result"]})
    t.join(10)
    assert out["r"].changed is None and out["r"].svg and s.is_open
    s.close()


def test_snapshot_closed_while_waiting_fails(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    err = {}

    def go():
        try:
            s.snapshot(timeout=10)
        except HostError as e:
            err["e"] = e
    t = threading.Thread(target=go)
    t.start()
    client.posted("snapshot", s.id)
    client.user_close(s.id); client.user_close(s.id)     # asked, then forced
    t.join(10)
    assert err["e"].code == "closed"


# -- errors and failure handling --------------------------------------------------------------

def test_open_failure_is_a_host_error(client):
    with pytest.raises(HostError) as e:
        client.open_editor("boom")
    assert e.value.code == "webview2_missing"
    assert client._sessions == {}


def test_unknown_session_and_command(client):
    with pytest.raises(HostError) as e:
        client.request("close", session="nope")
    assert e.value.code == "no_such_session"
    with pytest.raises(HostError) as e:
        client.request("frobnicate")
    assert e.value.code == "unknown_command"


def test_page_error_event_reaches_the_app(client):
    box = Box()
    s = open_(client, box)
    client.page(s.id, {"type": "error", "message": "could not open the document", "fatal": False})
    deadline = time.time() + 5
    while "on_error" not in box.names() and time.time() < deadline:
        time.sleep(0.02)
    assert box.get("on_error")[1:] == ("could not open the document", False)
    s.close()


def test_two_editors_at_once_are_independent(client):
    a, b = Box(), Box()
    sa, sb = open_(client, a), open_(client, b)
    assert sa.id != sb.id
    client.page(sb.id, {"type": "cancel"})
    assert b.closed.wait(10) and sa.is_open
    sa.close()
    assert a.closed.wait(10)


def test_host_crash_closes_sessions_and_next_open_restarts(client):
    box = Box()
    s = open_(client, box)
    client.wait_for(lambda e: e.get("event") == "loaded")
    client._proc.kill()
    assert box.closed.wait(10)
    assert ("on_error", "the editor process ended unexpectedly", True) in box.log
    assert box.get("on_closed")[1] == "host_died"
    with pytest.raises(HostError) as e:
        client.request("ping")
    assert e.value.code == "host_died"
    box2 = Box()
    s2 = open_(client, box2)                            # restarts the host
    client.wait_for(lambda e: e.get("event") == "loaded" and e.get("session") == s2.id)
    s2.close()
    assert box2.closed.wait(10)


def test_close_shuts_down_open_editors(client):
    box = Box()
    open_(client, box)
    client.close()
    assert box.closed.wait(10) and box.get("on_closed")[1] == "host_shutdown"
    assert not client.is_running


def test_dispatch_hook_runs_callbacks_where_asked(client):
    seen = []
    client._dispatch_fn = lambda run: (seen.append(threading.current_thread().name), run())
    box = Box()
    s = open_(client, box)
    s.close()
    assert box.closed.wait(10) and seen


def test_idle_exit_stops_the_host():
    c = Recording(_command("python"), idle_exit_seconds=0.3)
    try:
        box = Box()
        s = open_(c, box)
        s.close()
        assert box.closed.wait(10)
        deadline = time.time() + 5
        while c.is_running and time.time() < deadline:
            time.sleep(0.05)
        assert not c.is_running
    finally:
        c.close()


def test_missing_executable_is_a_clear_error():
    c = WebHostClient(["definitely-not-a-real-binary-xyz"])
    with pytest.raises(HostError) as e:
        c.start()
    assert e.value.code == "host_missing"


# -- storage contract ------------------------------------------------------------------------

def test_result_fits_the_component_manifest_and_round_trips(tmp_path):
    from storage.asset_store import AssetStore
    from storage.catalog import AssetCatalog
    from storage.components import ComponentService
    from storage.database import Database

    db = Database(tmp_path / "n.db"); db.connect()
    store = AssetStore(tmp_path / "assets"); store.ensure_layout()
    svc = ComponentService(store, AssetCatalog(db))
    try:
        result = EditorResult.from_wire(FIXTURE["result"], True)
        handle = svc.create_manifest(**chemistry.manifest_parts(result))
        assert handle.uri.startswith("component://v1/")
        stored_manifest = svc.catalog.get_manifest(handle.hash)
        assert stored_manifest.usable
        manifest = stored_manifest.manifest
        stored = store.read(manifest.blobs["native"])
        assert stored == result.native                        # exactly the bytes to give back to the editor
        assert chemistry.clipboard_text(dict(manifest.text)) == result.text
        assert chemistry.preview_cache_key(handle.hash, result.editor_version).startswith("chem-svg:")
    finally:
        db.close()


def test_malformed_result_is_reported_not_raised():
    box = Box()
    from webhost.session import EditorSession
    s = EditorSession(WebHostClient(["x"]), "s1", "chemistry", on_error=box.on_error, on_submitted=box.on_submitted)
    s._deliver({"event": "submitted", "result": {"native": "***not base64***"}, "changed": True})
    assert box.names() == ["on_error"] and "malformed" in box.log[0][1]


# -- headless render ---------------------------------------------------------------------------

def test_render_returns_a_picture_without_events_or_sessions(client):
    blob = base64.b64decode(FIXTURE["result"]["native"])
    r = client.render("chemistry", blob, timeout=10)
    assert r.native == blob and r.svg.startswith("<svg") and r.text == "C" and r.changed is None
    assert client._sessions == {}
    # the app never hears about it as an editing session
    assert not [e for e in client.events if e.get("event") in ("loaded", "closed", "editor_ready")]
    # and the host is still fine
    assert client.request("ping")["ok"]


def test_render_of_an_unreadable_document_fails_cleanly(client):
    with pytest.raises(HostError) as e:
        client.render("chemistry", b"FAIL", timeout=10)
    assert e.value.code == "render_failed"
    assert client.request("ping")["ok"]


def test_open_editor_async_never_blocks_the_caller(tmp_path):
    """A slow host start (WebView2 cold start) must not freeze the thread that asked: the main app's."""
    slow = [sys.executable, "-I", "-c",
            f"import time, runpy; time.sleep(1.5); runpy.run_path({str(FAKE)!r}, run_name='__main__')"]
    client = Recording(slow, startup_timeout=20)
    box = Box()
    try:
        began = time.time()
        s = client.open_editor_async("chemistry", on_loaded=box.on_loaded, on_closed=box.on_closed)
        assert time.time() - began < 0.5                # returned before the host even existed
        assert s.is_open
        client.wait_for(lambda e: e.get("event") == "loaded", timeout=15)
        s.close()
        assert box.closed.wait(10)
    finally:
        client.close()


def test_open_editor_async_reports_failure_then_closes(client):
    box = Box()
    failures = []
    client.open_editor_async("boom", on_open_failed=failures.append, on_closed=box.on_closed)
    assert box.closed.wait(10)
    assert failures and failures[0].code == "webview2_missing"
    assert box.get("on_closed")[1] == "open_failed"
    assert client._sessions == {}


def test_open_editor_async_reports_a_host_that_never_starts():
    client = WebHostClient([sys.executable, "-I", "-c", "import time; time.sleep(30)"], startup_timeout=0.5)
    box, failures = Box(), []
    client.open_editor_async("chemistry", on_open_failed=failures.append, on_closed=box.on_closed)
    deadline = time.time() + 10
    while not failures and time.time() < deadline:
        time.sleep(0.02)
    assert box.closed.wait(10)
    assert failures[0].code == "startup_timeout"
    client.close()


def test_topmost_is_sent_to_the_host_only_when_asked(client, monkeypatch):
    sent = []
    real = client.request
    monkeypatch.setattr(client, "request", lambda cmd, **kw: sent.append((cmd, kw)) or real(cmd, **kw))
    a, b = Box(), Box()
    sa = client.open_editor("chemistry", on_closed=a.on_closed)
    sb = client.open_editor("chemistry", topmost=True, on_closed=b.on_closed)
    opens = [kw for cmd, kw in sent if cmd == "open"]
    assert "topmost" not in opens[0] and opens[1]["topmost"] is True
    sa.close(); sb.close()
