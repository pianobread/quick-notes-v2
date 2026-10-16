"""A tiny in-process imitation of the Google OAuth + Drive v3 endpoints used by
storage/gdrive.py, so the real client code runs end to end in tests."""
import hashlib
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeGoogle:
    def __init__(self):
        self.files = {}          # id -> dict(meta..., data=bytes)
        self.sessions = {}       # session id -> metadata
        self.tokens = set()
        self.counter = 0
        self.revoked = False
        self.fail_next = []      # statuses to return for the next API calls
        self.corrupt_md5 = False
        self.expected_challenge = None
        self.requests = []
        self.token_posts = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, status, body=b"", headers=None, ctype="application/json"):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _auth_ok(self):
                auth = self.headers.get("Authorization", "")
                return auth.startswith("Bearer ") and auth[7:] in outer.tokens

            def _inject(self):
                if outer.fail_next:
                    status = outer.fail_next.pop(0)
                    self._send(status, {"error": {"message": "injected"}}, {"Retry-After": "0"})
                    return True
                return False

            def do_POST(self):
                self._route("POST")

            def do_GET(self):
                self._route("GET")

            def do_PUT(self):
                self._route("PUT")

            def do_PATCH(self):
                self._route("PATCH")

            def _route(self, method):
                url = urllib.parse.urlparse(self.path)
                path, query = url.path, urllib.parse.parse_qs(url.query)
                outer.requests.append((method, path))
                body = self._body()

                if path == "/token":
                    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
                    outer.token_posts.append(form)
                    if form.get("grant_type") == "authorization_code":
                        if form.get("code") != "GOODCODE":
                            return self._send(400, {"error": "invalid_grant"})
                        if outer.expected_challenge:
                            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
                            import base64
                            got = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
                            if got != outer.expected_challenge:
                                return self._send(400, {"error": "invalid_grant"})
                        return self._send(200, {"refresh_token": "REFRESH1", "access_token": self._new_token(), "expires_in": 3600})
                    if form.get("grant_type") == "refresh_token":
                        if outer.revoked or form.get("refresh_token") != "REFRESH1":
                            return self._send(400, {"error": "invalid_grant"})
                        return self._send(200, {"access_token": self._new_token(), "expires_in": 3600})
                    return self._send(400, {"error": "unsupported_grant_type"})

                if not self._auth_ok():
                    return self._send(401, {"error": {"message": "bad token"}})
                if self._inject():
                    return

                if path == "/drive/v3/about":
                    return self._send(200, {"user": {"emailAddress": "tester@example.com"}})

                if path == "/drive/v3/files" and method == "GET":
                    q = query.get("q", [""])[0]
                    items = []
                    for fid, f in outer.files.items():
                        if f.get("trashed"):
                            continue
                        if "mimeType='application/vnd.google-apps.folder'" in q:
                            if f.get("mimeType") == "application/vnd.google-apps.folder" and f["name"] in q:
                                items.append(f)
                        else:
                            parent = q.split("'")[1]
                            if parent in f.get("parents", []) and f.get("mimeType") != "application/vnd.google-apps.folder":
                                items.append(f)
                    return self._send(200, {"files": [outer._public(i) for i in items]})

                if path == "/drive/v3/files" and method == "POST":
                    meta = json.loads(body)
                    outer.counter += 1
                    fid = f"F{outer.counter}"
                    outer.files[fid] = {"id": fid, **meta, "createdTime": f"2026-10-16T10:00:{outer.counter:02d}Z"}
                    return self._send(200, {"id": fid})

                if path.startswith("/drive/v3/files/"):
                    fid = path.rsplit("/", 1)[1]
                    f = outer.files.get(fid)
                    if f is None:
                        return self._send(404, {"error": {"message": "not found"}})
                    if method == "PATCH":
                        f.update(json.loads(body))
                        return self._send(200, outer._public(f))
                    if query.get("alt") == ["media"]:
                        return self._send(200, f["data"], ctype="application/octet-stream")
                    return self._send(200, outer._public(f))

                if path == "/upload/drive/v3/files" and method == "POST":
                    meta = json.loads(body)
                    outer.counter += 1
                    sid = f"S{outer.counter}"
                    outer.sessions[sid] = meta
                    host = self.headers["Host"]
                    return self._send(200, b"", {"Location": f"http://{host}/upload/session/{sid}"})

                if path.startswith("/upload/session/") and method == "PUT":
                    sid = path.rsplit("/", 1)[1]
                    meta = outer.sessions[sid]
                    outer.counter += 1
                    fid = f"F{outer.counter}"
                    outer.files[fid] = {
                        "id": fid, **meta, "data": body, "size": str(len(body)),
                        "createdTime": f"2026-10-16T10:00:{outer.counter:02d}Z",
                    }
                    return self._send(200, outer._public(outer.files[fid]))

                self._send(404, {"error": {"message": f"no route {method} {path}"}})

            def _new_token(self):
                outer.counter += 1
                tok = f"AT{outer.counter}"
                outer.tokens.add(tok)
                return tok

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def _public(self, f):
        out = {k: v for k, v in f.items() if k != "data"}
        if "data" in f:
            md5 = hashlib.md5(f["data"]).hexdigest()
            out["md5Checksum"] = "0" * 32 if self.corrupt_md5 else md5
        return out

    def invalidate_access_tokens(self):
        self.tokens.clear()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
