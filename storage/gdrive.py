"""Google Drive destination for off-site backups (standard library only).

Design choices:

* Scope ``drive.file`` only: the app can see and touch ONLY files it created
  itself. It cannot read the rest of the user's Drive.
* OAuth "installed app" flow with a loopback redirect and PKCE. The user signs
  in in their own browser; this app never sees a password.
* The refresh token is stored encrypted for the current Windows user (DPAPI).
* Uploads are resumable and verified against the MD5 Drive reports.
* "Removed" backups are moved to the Drive trash, not erased.

You must supply your own OAuth client (a free Google Cloud project): save the
downloaded ``client_secret_*.json`` as ``google_client.json`` in the Quick
Notes folder. See GOOGLE_DRIVE_SETUP.md.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from storage.offsite import OffsiteAuthError, OffsiteError, Provider, RemoteBackup, _compression_field

logger = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER_NAME = "Quick Notes Backups"
FOLDER_MIME = "application/vnd.google-apps.folder"
APP_PROPERTY = "quicknotes"

DEFAULT_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
DEFAULT_API = "https://www.googleapis.com/drive/v3"
DEFAULT_UPLOAD = "https://www.googleapis.com/upload/drive/v3"


# ---------------------------------------------------------------------------
# Client credentials
# ---------------------------------------------------------------------------

class GoogleClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str = "",
        auth_uri: str = DEFAULT_AUTH_URI,
        token_uri: str = DEFAULT_TOKEN_URI,
        api_base: str = DEFAULT_API,
        upload_base: str = DEFAULT_UPLOAD,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.auth_uri = auth_uri
        self.token_uri = token_uri
        self.api_base = api_base
        self.upload_base = upload_base

    @classmethod
    def load(cls, path: Path) -> Optional["GoogleClient"]:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        block = data.get("installed") or data.get("web") or data
        client_id = str(block.get("client_id", "")).strip()
        if not client_id:
            return None
        return cls(
            client_id=client_id,
            client_secret=str(block.get("client_secret", "")),
            auth_uri=str(block.get("auth_uri", DEFAULT_AUTH_URI)),
            token_uri=str(block.get("token_uri", DEFAULT_TOKEN_URI)),
            api_base=str(data.get("api_base", DEFAULT_API)),
            upload_base=str(data.get("upload_base", DEFAULT_UPLOAD)),
        )


# ---------------------------------------------------------------------------
# Token storage (encrypted for the current Windows user)
# ---------------------------------------------------------------------------

def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = Blob()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    args = (ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not fn(*args):
        raise OSError(f"DPAPI {'encrypt' if encrypt else 'decrypt'} failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


class TokenStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def save(self, refresh_token: str) -> None:
        payload = json.dumps({"refresh_token": refresh_token}).encode("utf-8")
        mode = "none"
        if sys.platform == "win32":
            payload = _dpapi(payload, True)
            mode = "dpapi"
        doc = {"v": 1, "protection": mode, "data": base64.b64encode(payload).decode("ascii")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def load(self) -> Optional[str]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            raw = base64.b64decode(doc["data"])
            if doc.get("protection") == "dpapi":
                raw = _dpapi(raw, False)
            return str(json.loads(raw.decode("utf-8"))["refresh_token"]) or None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        except Exception:  # noqa: BLE001 - e.g. token made by another Windows user
            logger.warning("Could not decrypt the saved Google sign-in", exc_info=True)
            return None

    def clear(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass

    @property
    def connected(self) -> bool:
        return self.load() is not None


# ---------------------------------------------------------------------------
# HTTP helper
# ---------------------------------------------------------------------------

class _Response:
    def __init__(self, status: int, headers: Dict[str, str], body: bytes):
        self.status, self.headers, self.body = status, headers, body

    def json(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.body.decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}


def _http(method: str, url: str, headers: Optional[Dict[str, str]] = None, data=None, timeout: float = 60.0) -> _Response:
    request = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - https by design
            return _Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read())
    except urllib.error.HTTPError as exc:
        return _Response(exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read() or b"")
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as exc:
        raise OffsiteError(f"Cannot reach Google ({exc}).") from exc


def _md5(path: Path) -> str:
    digest = hashlib.md5()  # noqa: S324 - Drive reports MD5; used only as a transfer check
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Sign-in (OAuth loopback + PKCE)
# ---------------------------------------------------------------------------

def _pkce_pair() -> Tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return verifier, challenge


_DONE_PAGE = (
    b"<html><body style='font-family:sans-serif;padding:3em'><h2>Quick Notes is connected.</h2>"
    b"<p>You can close this tab and go back to Quick Notes.</p></body></html>"
)
_FAIL_PAGE = (
    b"<html><body style='font-family:sans-serif;padding:3em'><h2>Sign-in was not completed.</h2>"
    b"<p>Go back to Quick Notes and try again.</p></body></html>"
)


def authorize(client: GoogleClient, open_browser: Callable[[str], Any], timeout: float = 180.0) -> str:
    """Run the sign-in and return a refresh token. Blocks until done or timed out;
    call it from a worker thread."""
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(24)
    result: Dict[str, str] = {}
    finished = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if query.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                return
            if "code" in query:
                result["code"] = query["code"][0]
            else:
                result["error"] = query.get("error", ["cancelled"])[0]
            body = _DONE_PAGE if "code" in result else _FAIL_PAGE
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            finished.set()

        def log_message(self, *args):  # silence
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 0.5
    port = server.server_address[1]
    redirect = f"http://127.0.0.1:{port}"
    params = {
        "client_id": client.client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
    }
    url = client.auth_uri + ("&" if "?" in client.auth_uri else "?") + urllib.parse.urlencode(params)
    try:
        open_browser(url)
        deadline = time.monotonic() + timeout
        while not finished.is_set() and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()

    if "code" not in result:
        raise OffsiteError("Google sign-in was cancelled or timed out." if "error" not in result
                           else f"Google sign-in failed: {result['error']}.")

    form = {
        "client_id": client.client_id,
        "code": result["code"],
        "code_verifier": verifier,
        "redirect_uri": redirect,
        "grant_type": "authorization_code",
    }
    if client.client_secret:
        form["client_secret"] = client.client_secret
    resp = _http(
        "POST", client.token_uri,
        {"Content-Type": "application/x-www-form-urlencoded"},
        urllib.parse.urlencode(form).encode("ascii"),
    )
    body = resp.json()
    if resp.status != 200 or "refresh_token" not in body:
        raise OffsiteError(f"Google did not complete the sign-in ({body.get('error', resp.status)}).")
    return str(body["refresh_token"])


# ---------------------------------------------------------------------------
# Drive provider
# ---------------------------------------------------------------------------

class GoogleDriveProvider(Provider):
    kind = "gdrive"

    def __init__(self, client: GoogleClient, tokens: TokenStore, state_path: Optional[Path] = None, sleep=time.sleep):
        self.client = client
        self.tokens = tokens
        self._state_path = Path(state_path) if state_path else None
        self._sleep = sleep
        self._access_token: Optional[str] = None
        self._access_expiry = 0.0
        self._folder_id: Optional[str] = None
        self.account: Optional[str] = None

    # -- auth ------------------------------------------------------------------

    def describe(self) -> str:
        return f"Google Drive ({self.account})" if self.account else "Google Drive"

    def _refresh(self) -> None:
        refresh = self.tokens.load()
        if not refresh:
            raise OffsiteAuthError("Google Drive is not connected.")
        form = {
            "client_id": self.client.client_id,
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        }
        if self.client.client_secret:
            form["client_secret"] = self.client.client_secret
        resp = _http(
            "POST", self.client.token_uri,
            {"Content-Type": "application/x-www-form-urlencoded"},
            urllib.parse.urlencode(form).encode("ascii"),
        )
        body = resp.json()
        if resp.status == 200 and "access_token" in body:
            self._access_token = str(body["access_token"])
            self._access_expiry = time.monotonic() + float(body.get("expires_in", 3600)) - 60
            return
        if body.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client") or resp.status in (400, 401):
            raise OffsiteAuthError("Google Drive access was revoked or expired. Connect it again.")
        raise OffsiteError(f"Could not refresh the Google sign-in ({resp.status}).")

    def _token(self) -> str:
        if not self._access_token or time.monotonic() >= self._access_expiry:
            self._refresh()
        assert self._access_token
        return self._access_token

    def _call(self, method: str, url: str, headers: Optional[Dict[str, str]] = None, data=None, *, rewind=None) -> _Response:
        """One API call with token refresh and bounded retry/backoff."""
        refreshed = False
        for attempt in range(6):
            hdrs = dict(headers or {})
            hdrs["Authorization"] = "Bearer " + self._token()
            if rewind:
                rewind()
            resp = _http(method, url, hdrs, data)
            if resp.status == 401 and not refreshed:
                refreshed = True
                self._access_token = None
                continue
            if resp.status == 401:
                raise OffsiteAuthError("Google Drive rejected the saved sign-in. Connect it again.")
            if resp.status in (429, 500, 502, 503, 504) or (
                resp.status == 403 and resp.json().get("error", {}).get("errors", [{}])[0].get("reason")
                in ("rateLimitExceeded", "userRateLimitExceeded")
            ):
                delay = min(30.0, float(resp.headers.get("retry-after", 2 ** attempt)))
                logger.info("Drive returned %s; retrying in %.0fs", resp.status, delay)
                self._sleep(delay)
                continue
            return resp
        raise OffsiteError("Google Drive kept failing; will retry later.")

    @staticmethod
    def _fail(resp: _Response, what: str) -> OffsiteError:
        message = resp.json().get("error", {})
        detail = message.get("message") if isinstance(message, dict) else str(message)
        if resp.status == 403 and isinstance(message, dict) and message.get("errors", [{}])[0].get("reason") == "storageQuotaExceeded":
            return OffsiteError("Your Google Drive is full.")
        return OffsiteError(f"Google Drive: could not {what} ({resp.status}{': ' + detail if detail else ''}).")

    # -- folder -------------------------------------------------------------------

    def check(self) -> None:
        self._token()
        self._ensure_folder()

    def _saved_folder(self) -> Optional[str]:
        if self._state_path:
            try:
                return json.loads(self._state_path.read_text(encoding="utf-8")).get("gdrive_folder_id")
            except (OSError, ValueError):
                return None
        return None

    def _save_folder(self, folder_id: str) -> None:
        if self._state_path:
            try:
                self._state_path.parent.mkdir(parents=True, exist_ok=True)
                self._state_path.write_text(json.dumps({"gdrive_folder_id": folder_id}), encoding="utf-8")
            except OSError:
                pass

    def _ensure_folder(self) -> str:
        if self._folder_id:
            return self._folder_id
        saved = self._saved_folder()
        if saved:
            resp = self._call("GET", f"{self.client.api_base}/files/{saved}?fields=id,trashed")
            if resp.status == 200 and not resp.json().get("trashed"):
                self._folder_id = saved
                return saved
        q = (f"mimeType='{FOLDER_MIME}' and trashed=false and name='{FOLDER_NAME}' "
             f"and appProperties has {{ key='{APP_PROPERTY}' and value='folder' }}")
        resp = self._call(
            "GET",
            f"{self.client.api_base}/files?" + urllib.parse.urlencode(
                {"q": q, "fields": "files(id,createdTime)", "orderBy": "createdTime", "pageSize": "10"}
            ),
        )
        if resp.status != 200:
            raise self._fail(resp, "look for the backup folder")
        found = resp.json().get("files", [])
        if found:
            self._folder_id = found[0]["id"]
        else:
            meta = {"name": FOLDER_NAME, "mimeType": FOLDER_MIME, "appProperties": {APP_PROPERTY: "folder"}}
            resp = self._call(
                "POST", f"{self.client.api_base}/files?fields=id",
                {"Content-Type": "application/json; charset=UTF-8"}, json.dumps(meta).encode("utf-8"),
            )
            if resp.status != 200:
                raise self._fail(resp, "create the backup folder")
            self._folder_id = resp.json()["id"]
        self._save_folder(self._folder_id)
        return self._folder_id

    # -- operations ---------------------------------------------------------------

    _FIELDS = "id,name,size,md5Checksum,createdTime,appProperties"

    def _to_backup(self, item: Dict[str, Any]) -> RemoteBackup:
        props = item.get("appProperties") or {}
        return RemoteBackup(
            id=str(item["id"]),
            name=str(item.get("name", "")),
            size=int(item.get("size") or 0),
            sha256=str(props.get("sha256", "")),
            note_count=int(props.get("note_count") or 0),
            label=str(props.get("label", "")),
            created_utc=str(props.get("created_utc") or item.get("createdTime", "")),
            compression=_compression_field(props.get("compression")),
            raw_sha256=str(props["raw_sha256"]) if props.get("raw_sha256") else None,
            raw_size=int(props["raw_size"]) if props.get("raw_size") else None,
        )

    def upload(self, local: Path, name: str, meta: Dict[str, Any]) -> RemoteBackup:
        folder = self._ensure_folder()
        local = Path(local)
        size = local.stat().st_size
        local_md5 = _md5(local)
        properties = {
            APP_PROPERTY: "1",
            "sha256": str(meta.get("sha256", "")),
            "note_count": str(meta.get("note_count", 0)),
            "label": str(meta.get("label", "")),
            "created_utc": str(meta.get("created_utc", "")),
        }
        if meta.get("compression"):
            properties.update(
                {
                    "compression": str(meta["compression"]),
                    "raw_sha256": str(meta.get("raw_sha256", "")),
                    "raw_size": str(meta.get("raw_size", "")),
                }
            )
        body = {"name": name, "parents": [folder], "appProperties": properties}
        start = self._call(
            "POST",
            f"{self.client.upload_base}/files?uploadType=resumable&fields={urllib.parse.quote(self._FIELDS)}",
            {
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/octet-stream",
                "X-Upload-Content-Length": str(size),
            },
            json.dumps(body).encode("utf-8"),
        )
        if start.status != 200 or "location" not in start.headers:
            raise self._fail(start, "start the upload")
        session_url = start.headers["location"]

        with open(local, "rb") as handle:
            resp = self._call(
                "PUT", session_url,
                {"Content-Type": "application/octet-stream", "Content-Length": str(size)},
                handle,
                rewind=lambda: handle.seek(0),
            )
        if resp.status not in (200, 201):
            raise self._fail(resp, "upload the backup")
        item = resp.json()
        if str(item.get("md5Checksum", "")).lower() != local_md5:
            if item.get("id"):
                self._trash(str(item["id"]))
            raise OffsiteError("Google Drive received a different file than was sent; the upload was discarded.")
        return self._to_backup(item)

    def list_backups(self) -> List[RemoteBackup]:
        folder = self._ensure_folder()
        out: List[RemoteBackup] = []
        token = ""
        while True:
            q = (f"'{folder}' in parents and trashed=false "
                 f"and appProperties has {{ key='{APP_PROPERTY}' and value='1' }}")
            params = {"q": q, "fields": f"nextPageToken,files({self._FIELDS})", "pageSize": "200"}
            if token:
                params["pageToken"] = token
            resp = self._call("GET", f"{self.client.api_base}/files?" + urllib.parse.urlencode(params))
            if resp.status != 200:
                raise self._fail(resp, "list backups")
            data = resp.json()
            for item in data.get("files", []):
                try:
                    out.append(self._to_backup(item))
                except (OffsiteError, ValueError, KeyError):
                    logger.warning("Ignoring Drive backup %s: its properties cannot be understood", item.get("name"))
            token = data.get("nextPageToken", "")
            if not token:
                break
        out.sort(key=lambda b: (b.created_utc, b.name), reverse=True)
        return out

    def download(self, backup: RemoteBackup, dest: Path) -> None:
        resp = self._call("GET", f"{self.client.api_base}/files/{backup.id}?alt=media")
        if resp.status != 200:
            raise self._fail(resp, "download the backup")
        if backup.sha256 and hashlib.sha256(resp.body).hexdigest() != backup.sha256:
            raise OffsiteError("The downloaded backup is damaged (checksum mismatch).")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        with open(tmp, "wb") as handle:
            handle.write(resp.body)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, dest)

    def _trash(self, file_id: str) -> None:
        self._call(
            "PATCH", f"{self.client.api_base}/files/{file_id}",
            {"Content-Type": "application/json; charset=UTF-8"}, json.dumps({"trashed": True}).encode("utf-8"),
        )

    def remove(self, backup: RemoteBackup) -> None:
        self._trash(backup.id)

    def account_email(self) -> Optional[str]:
        resp = self._call("GET", f"{self.client.api_base}/about?fields=user(emailAddress)")
        if resp.status == 200:
            self.account = (resp.json().get("user") or {}).get("emailAddress")
        return self.account
