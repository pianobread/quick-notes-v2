"""A stand-in for the web host, written in Python, speaking the same stdin/stdout protocol.

It lets the client tests run anywhere with no .NET. It mirrors native/webhost/src/WebHost.Core
(HostController + EditorSession) and the C# TestHost; test_webhost.py runs the same scenarios
against both, so the two cannot drift apart unnoticed.

Test-only commands: test_page {session, message}, test_user_close {session}.
Everything sent to the "page" is echoed as a test_posted event.
"""
import json
import sys

out = sys.stdout
sessions = {}


def send(obj):
    out.write(json.dumps(obj, separators=(",", ":")) + "\n")
    out.flush()


class Session:
    def __init__(self, sid, native, title):
        self.id, self.native, self.title = sid, native, title
        self.loaded = False
        self.close_asked = False
        self.finished = False
        self.reason = "closed"
        self.snaps = {}
        self.seq = 0

    def post(self, message):
        send({"event": "test_posted", "session": self.id, "message": message})
        if message.get("type") == "load":
            self.from_page({"type": "loaded", "blank": message.get("native") is None})

    def emit(self, name, **kw):
        send({"event": name, "session": self.id, **kw})

    def close(self, reason):
        if self.finished:
            return
        self.reason = reason
        self.finished = True
        for rid, cid in self.snaps.items():
            send({"id": cid, "ok": False, "code": "closed", "error": "the editor was closed"})
        self.emit("closed", reason=reason)
        sessions.pop(self.id, None)

    def user_close(self):
        if self.close_asked or not self.loaded:
            return self.close("user_closed")
        self.close_asked = True
        self.post({"type": "request_close"})

    def from_page(self, m):
        t = m.get("type")
        if t == "ready":
            self.emit("editor_ready", editor_version=m.get("editor_version"))
            self.post({"type": "load", "native": self.native, "title": self.title})
        elif t == "loaded":
            self.loaded = True
            self.emit("loaded", blank=m.get("blank"))
        elif t == "draft":
            self.emit("draft", native=m.get("native"), native_format=m.get("native_format"), empty=m.get("empty"))
        elif t == "submit":
            self.emit("submitted", changed=m.get("changed"), result=m.get("result"))
            self.close("submitted")
        elif t == "cancel":
            self.emit("cancelled")
            self.close("cancelled")
        elif t == "close_aborted":
            self.close_asked = False
        elif t == "snapshot_result":
            cid = self.snaps.pop(m.get("request_id"), None)
            if cid is not None:
                if m.get("result") is not None:
                    send({"id": cid, "ok": True, "result": m["result"]})
                else:
                    send({"id": cid, "ok": False, "code": "snapshot_failed", "error": m.get("error", "snapshot failed")})
        elif t == "error":
            self.emit("error", message=m.get("message"), fatal=bool(m.get("fatal")))


def reply(cid, **kw):
    send({"id": cid, "ok": True, **kw})


def fail(cid, code, msg):
    send({"id": cid, "ok": False, "code": code, "error": msg})


def handle(cmd):
    cid, name = cmd.get("id"), cmd.get("cmd")
    if name in ("test_page", "test_user_close"):
        s = sessions.get(cmd.get("session"))
        if s:
            s.from_page(cmd["message"]) if name == "test_page" else s.user_close()
        return
    try:
        if name == "hello":
            reply(cid, protocol=1, host_version="fake", runtime="fake")
        elif name == "ping":
            reply(cid)
        elif name == "open":
            sid = cmd.get("session")
            if cmd.get("component") == "boom":
                return fail(cid, "webview2_missing", "no runtime (simulated)")
            if sid in sessions:
                return fail(cid, "duplicate_session", f"session {sid} is already open")
            s = sessions[sid] = Session(sid, cmd.get("native"), cmd.get("title"))
            reply(cid)
            s.from_page({"type": "ready", "protocol": 1, "component": cmd["component"], "editor_version": "fake@0"})
        elif name in ("snapshot", "request_close", "close", "focus"):
            s = sessions.get(cmd.get("session"))
            if s is None:
                return fail(cid, "no_such_session", f"no open session {cmd.get('session')}")
            if name == "snapshot":
                if not s.loaded:
                    return fail(cid, "not_ready", "the editor has not finished loading")
                s.seq += 1
                rid = f"snap{s.seq}"
                s.snaps[rid] = cid
                s.post({"type": "snapshot", "request_id": rid})
            elif name == "request_close":
                if not s.loaded:
                    s.close("app_request")
                else:
                    s.close_asked = True
                    s.post({"type": "request_close"})
                reply(cid)
            elif name == "close":
                s.close("app_request")
                reply(cid)
            else:
                reply(cid)
        elif name == "shutdown":
            for s in list(sessions.values()):
                s.close("host_shutdown")
            reply(cid)
            sys.exit(0)
        else:
            fail(cid, "unknown_command", f"unknown command: {name}")
    except SystemExit:
        raise
    except Exception as e:  # pragma: no cover
        fail(cid, "internal", repr(e))


send({"event": "ready", "protocol": 1, "host_version": "fake", "runtime": "fake"})
for line in sys.stdin:
    line = line.strip()
    if line:
        handle(json.loads(line))
for s in list(sessions.values()):
    s.close("host_shutdown")
