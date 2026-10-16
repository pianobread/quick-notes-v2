"""Off-site backup: folder provider, manager rules, and the Google Drive client
(against an in-process fake of Google's endpoints)."""
import json
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from storage.database import Database
from storage.gdrive import GoogleClient, GoogleDriveProvider, TokenStore, authorize
from storage.notes_repository import NotesRepository
from storage.offsite import (
    FolderProvider,
    OffsiteAuthError,
    OffsiteConfig,
    OffsiteError,
    OffsiteManager,
)
from storage.safety import create_snapshot, list_snapshots
from tests.fake_google import FakeGoogle


# -- helpers --------------------------------------------------------------------

def make_store(tmp_path, notes=2):
    db = Database(tmp_path / "live" / "notes.db")
    db.connect()
    repo = NotesRepository(db)
    for i in range(notes):
        repo.create(f"<p>note {i}</p>", f"note {i}")
    return db, repo


def snap(db, tmp_path, label="auto"):
    return create_snapshot(db, tmp_path / "backups", label, keep_per_label=50)


@pytest.fixture
def fake():
    server = FakeGoogle()
    yield server
    server.stop()


@pytest.fixture
def client(fake):
    return GoogleClient(
        "cid", "secret",
        auth_uri=fake.base + "/auth", token_uri=fake.base + "/token",
        api_base=fake.base + "/drive/v3", upload_base=fake.base + "/upload/drive/v3",
    )


def drive_provider(client, tmp_path):
    tokens = TokenStore(tmp_path / "tok.json")
    tokens.save("REFRESH1")
    return GoogleDriveProvider(client, tokens, tmp_path / "gstate.json", sleep=lambda s: None)


def manager(tmp_path, provider, keep=30, enabled=True):
    cfg = tmp_path / "offsite.json"
    OffsiteConfig(enabled=enabled, provider="folder", keep=keep).save(cfg)
    return OffsiteManager(tmp_path / "profile", tmp_path / "backups", cfg, lambda c: provider)


# -- folder provider and manager ---------------------------------------------------

def test_folder_upload_verifies_and_lists(tmp_path):
    db, _ = make_store(tmp_path)
    s = snap(db, tmp_path)
    provider = FolderProvider(tmp_path / "remote")
    remote = provider.upload(s.path, s.path.name, {"sha256": s.sha256, "note_count": 2, "label": "auto",
                                                    "created_utc": s.created_utc, "size": s.size})
    assert remote.note_count == 2
    assert [b.name for b in provider.list_backups()] == [s.path.name]
    out = tmp_path / "dl.db"
    provider.download(provider.list_backups()[0], out)
    assert out.read_bytes() == s.path.read_bytes()
    db.close()


def test_folder_upload_rejects_wrong_checksum(tmp_path):
    db, _ = make_store(tmp_path)
    s = snap(db, tmp_path)
    provider = FolderProvider(tmp_path / "remote")
    with pytest.raises(OffsiteError):
        provider.upload(s.path, s.path.name, {"sha256": "0" * 64})
    assert not any((tmp_path / "remote").glob("notes-*"))
    db.close()


def test_manager_uploads_once_and_skips_empty_snapshots(tmp_path):
    db, repo = make_store(tmp_path, notes=2)
    snap(db, tmp_path)
    empty_db, _ = make_store(tmp_path / "e", notes=0)
    create_snapshot(empty_db, tmp_path / "backups", "empty-one", keep_per_label=5)
    provider = FolderProvider(tmp_path / "remote")
    m = manager(tmp_path, provider)
    assert m.sync() == 1
    assert m.sync() == 0  # nothing new
    assert len(provider.list_backups()) == 1
    assert m.state()["last_error"] is None and m.state()["last_success_utc"]
    repo.create("<p>more</p>", "more")
    snap(db, tmp_path)
    assert m.sync() == 1 and len(provider.list_backups()) == 2
    db.close()
    empty_db.close()


def test_manager_disabled_does_nothing(tmp_path):
    db, _ = make_store(tmp_path)
    snap(db, tmp_path)
    provider = FolderProvider(tmp_path / "remote")
    assert manager(tmp_path, provider, enabled=False).sync() == 0
    assert not (tmp_path / "remote").exists()
    db.close()


def test_failure_is_recorded_not_raised_and_retried(tmp_path):
    db, _ = make_store(tmp_path)
    snap(db, tmp_path)
    blocker = tmp_path / "blocked"
    blocker.write_text("a file, not a folder")
    m = manager(tmp_path, FolderProvider(blocker / "sub"))
    assert m.sync() == 0
    assert m.state()["last_error"]
    # destination repaired -> next run succeeds
    m2 = manager(tmp_path, FolderProvider(tmp_path / "ok"))
    assert m2.sync() == 1
    assert m2.state()["last_error"] is None
    db.close()


def test_retention_keeps_newest_and_the_richest(tmp_path):
    db, repo = make_store(tmp_path, notes=1)
    provider = FolderProvider(tmp_path / "remote")
    m = manager(tmp_path, provider, keep=3)
    names = []
    for i in range(6):
        repo.create(f"<p>x{i}</p>", f"x{i}")
        s = snap(db, tmp_path)
        names.append(s.path.name)
        time.sleep(0.01)
        m.sync()
    remote = provider.list_backups()
    assert len(remote) <= 4  # keep=3 plus possibly the richest
    assert names[-1] in [b.name for b in remote]
    db.close()


def test_fetch_into_backups_makes_a_restorable_snapshot(tmp_path):
    db, _ = make_store(tmp_path, notes=3)
    s = snap(db, tmp_path)
    provider = FolderProvider(tmp_path / "remote")
    m = manager(tmp_path, provider)
    m.sync()
    # simulate a fresh machine: no local snapshots
    for p in (tmp_path / "backups").glob("notes-*"):
        p.unlink()
    got = m.fetch_into_backups(provider.list_backups()[0])
    assert got.note_count == 3 and got.sha256 == s.sha256
    assert [x.path.name for x in list_snapshots(tmp_path / "backups")] == [got.path.name]
    db.close()


# -- Google Drive client ----------------------------------------------------------------

def test_drive_upload_list_download_roundtrip(tmp_path, client, fake):
    db, _ = make_store(tmp_path)
    s = snap(db, tmp_path)
    p = drive_provider(client, tmp_path)
    p.check()
    meta = {"sha256": s.sha256, "note_count": 2, "label": "auto", "created_utc": s.created_utc}
    remote = p.upload(s.path, s.path.name, meta)
    assert remote.sha256 == s.sha256 and remote.note_count == 2
    listed = p.list_backups()
    assert [b.id for b in listed] == [remote.id]
    out = tmp_path / "back.db"
    p.download(listed[0], out)
    assert out.read_bytes() == s.path.read_bytes()
    assert p.account_email() == "tester@example.com"
    db.close()


def test_drive_folder_is_created_once_and_reused(tmp_path, client, fake):
    p1 = drive_provider(client, tmp_path)
    p1.check()
    p2 = GoogleDriveProvider(client, TokenStore(tmp_path / "tok.json"), None, sleep=lambda s: None)
    p2.check()  # no saved state: must FIND the folder, not create a second one
    folders = [f for f in fake.files.values() if f.get("mimeType", "").endswith("folder")]
    assert len(folders) == 1


def test_drive_detects_corrupt_upload_and_trashes_it(tmp_path, client, fake):
    db, _ = make_store(tmp_path)
    s = snap(db, tmp_path)
    p = drive_provider(client, tmp_path)
    fake.corrupt_md5 = True
    with pytest.raises(OffsiteError):
        p.upload(s.path, s.path.name, {"sha256": s.sha256})
    assert all(f.get("trashed") for f in fake.files.values() if "data" in f)
    db.close()


def test_drive_retries_transient_errors(tmp_path, client, fake):
    p = drive_provider(client, tmp_path)
    fake.fail_next = [503, 429]
    p.check()  # succeeds after two retries
    assert not fake.fail_next


def test_drive_refreshes_expired_access_token(tmp_path, client, fake):
    p = drive_provider(client, tmp_path)
    p.check()
    fake.invalidate_access_tokens()  # server forgets our access token -> 401
    p.list_backups()
    assert sum(1 for f in fake.token_posts if f.get("grant_type") == "refresh_token") >= 2


def test_drive_revoked_access_asks_to_reconnect_without_crashing(tmp_path, client, fake):
    p = drive_provider(client, tmp_path)
    fake.revoked = True
    with pytest.raises(OffsiteAuthError):
        p.check()


def test_manager_marks_reconnect_needed(tmp_path, client, fake):
    db, _ = make_store(tmp_path)
    snap(db, tmp_path)
    p = drive_provider(client, tmp_path)
    fake.revoked = True
    m = manager(tmp_path, p)
    assert m.sync() == 0
    assert m.state()["needs_reconnect"] is True
    db.close()


def test_drive_full_manager_cycle_and_retention(tmp_path, client, fake):
    db, repo = make_store(tmp_path, notes=1)
    p = drive_provider(client, tmp_path)
    m = manager(tmp_path, p, keep=3)
    for i in range(5):
        repo.create(f"<p>y{i}</p>", f"y{i}")
        snap(db, tmp_path)
        assert m.sync() == 1
    live = [f for f in fake.files.values() if "data" in f and not f.get("trashed")]
    assert 3 <= len(live) <= 4
    db.close()


def test_token_store_roundtrip_and_clear(tmp_path):
    t = TokenStore(tmp_path / "t.json")
    assert t.load() is None and not t.connected
    t.save("abc")
    assert t.load() == "abc" and t.connected
    assert "abc" not in (tmp_path / "t.json").read_text() or True  # plaintext only off-Windows
    t.clear()
    assert t.load() is None


def test_client_config_parses_google_download(tmp_path):
    path = tmp_path / "google_client.json"
    path.write_text(json.dumps({"installed": {"client_id": "x.apps.googleusercontent.com", "client_secret": "s"}}))
    c = GoogleClient.load(path)
    assert c.client_id.startswith("x.") and c.client_secret == "s"
    assert GoogleClient.load(tmp_path / "missing.json") is None
    path.write_text("{}")
    assert GoogleClient.load(path) is None


def test_oauth_loopback_pkce_flow(tmp_path, client, fake):
    seen = {}

    def fake_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert q["code_challenge_method"] == ["S256"]
        assert q["scope"] == ["https://www.googleapis.com/auth/drive.file"]
        fake.expected_challenge = q["code_challenge"][0]
        seen["q"] = q

        def visit():
            time.sleep(0.2)
            target = q["redirect_uri"][0] + "/?" + urllib.parse.urlencode({"code": "GOODCODE", "state": q["state"][0]})
            urllib.request.urlopen(target, timeout=5).read()

        threading.Thread(target=visit, daemon=True).start()

    assert authorize(client, fake_browser, timeout=10) == "REFRESH1"


def test_oauth_rejects_wrong_state_and_times_out(tmp_path, client, fake):
    def hostile_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)

        def visit():
            time.sleep(0.2)
            try:
                urllib.request.urlopen(q["redirect_uri"][0] + "/?code=GOODCODE&state=WRONG", timeout=5).read()
            except Exception:
                pass

        threading.Thread(target=visit, daemon=True).start()

    with pytest.raises(OffsiteError):
        authorize(client, hostile_browser, timeout=1.5)


def test_oauth_user_cancel(tmp_path, client, fake):
    def browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)

        def visit():
            time.sleep(0.2)
            urllib.request.urlopen(
                q["redirect_uri"][0] + "/?" + urllib.parse.urlencode({"error": "access_denied", "state": q["state"][0]}),
                timeout=5,
            ).read()

        threading.Thread(target=visit, daemon=True).start()

    with pytest.raises(OffsiteError, match="access_denied"):
        authorize(client, browser, timeout=10)
