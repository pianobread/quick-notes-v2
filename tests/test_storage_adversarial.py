"""Deliberately try to break the asset storage, and check that every failure is
contained: the user's notes stay intact, nothing half-written is trusted, and a
retry finishes the job.

Each test injects one fault (disk full, power cut, killed process, broken index,
hostile HTML, flaky or lying destinations, damaged files) and states the invariant
that must still hold.
"""
import base64
import errno
import json
import os
import random
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import textwrap
import time
import zlib
from pathlib import Path

import pytest

from storage import asset_store as asset_store_module
from storage.asset_backup import snapshot_coverage
from storage.asset_health import verify_assets
from storage.asset_inline import inline_asset_uris
from storage.asset_store import AssetError, AssetStore, hash_bytes
from storage.catalog import AssetCatalog, MissingBlobError
from storage.components import ComponentService
from storage.database import Database, StorageError
from storage.manifest import ComponentManifest
from storage.notes_repository import NotesRepository
from storage.offsite import FolderProvider, OffsiteConfig, OffsiteError, OffsiteManager
from storage.picture_migration import PictureMigration, snapshot_hook
from storage.refs import asset_uri, component_uri
from storage.safety import SnapshotRefused, create_snapshot, list_snapshots, sweep_stale_snapshot_files

ROOT = Path(__file__).resolve().parent.parent


def png(seed: int) -> bytes:
    def chunk(tag, body):
        c = struct.pack(">I", len(body)) + tag + body
        return c + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    raw = b"\x00" + bytes([seed % 256, (seed // 256) % 256, 0, 255])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def uri(data: bytes, mime="image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def page(*uris, extra=""):
    return "<p>hello</p>" + "".join(f'<img src="{u}" width="10">' for u in uris) + extra


def is_png(data: bytes) -> bool:
    return data.startswith(b"\x89PNG")


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "live" / "n.db"); db.connect()
    store = AssetStore(tmp_path / "assets"); store.ensure_layout()
    yield db, store, NotesRepository(db), AssetCatalog(db), tmp_path
    db.close()


def assert_every_reference_resolves(db, store):
    """The core invariant: no stored note or revision points at a missing or torn file."""
    for table in ("notes", "note_revisions"):
        for (html,) in db.connection.execute(f"SELECT content_html FROM {table}"):
            from storage.refs import extract_asset_hashes
            for h in extract_asset_hashes(html):
                assert store.verify(h, deep=True) == "ok", f"{table} references {h} which is not intact"


# =====================================================================================
# Picture migration under fire
# =====================================================================================

def test_database_failure_on_the_third_note_keeps_the_first_two_and_the_rest_intact(env):
    db, store, repo, cat, tmp = env
    originals = {repo.create(page(uri(png(i))), f"n{i}").id: page(uri(png(i))) for i in range(5)}

    class Flaky(NotesRepository):
        calls = 0
        def migration_rewrite(self, *a, **k):
            Flaky.calls += 1
            if Flaky.calls == 3:
                raise StorageError("disk I/O error")
            return super().migration_rewrite(*a, **k)

    r = PictureMigration(Flaky(db), store, is_png).run()
    assert len(r.errors) == 1 and not r.complete and r.notes_migrated == 4
    ids = sorted(originals)
    failed = [i for i in ids if "data:" in repo.get(i).content_html]
    assert len(failed) == 1 and repo.get(failed[0]).content_html == originals[failed[0]]   # untouched
    assert_every_reference_resolves(db, store)
    again = PictureMigration(repo, store, is_png).run()
    assert again.complete and again.notes_migrated == 1                                   # retry finishes the job


@pytest.mark.parametrize("step", ["hashed", "exists_check", "tmp_written", "renamed"])
def test_power_cut_at_every_file_step_never_leaves_a_reference_to_a_torn_file(env, step):
    db, store, repo, cat, tmp = env
    html = page(uri(png(1)), uri(png(2)))
    note = repo.create(html, "t")
    hits = {"n": 0}
    def boom(name):
        if name == step:
            hits["n"] += 1
            if hits["n"] == 2:                       # crash while storing the second picture
                raise KeyboardInterrupt("power cut")
    crashing = AssetStore(tmp / "assets", on_step=boom)
    with pytest.raises(KeyboardInterrupt):
        PictureMigration(repo, crashing, is_png).run()
    assert repo.get(note.id).content_html == html                                         # note untouched
    assert_every_reference_resolves(db, store)
    store.sweep_tmp()
    done = PictureMigration(repo, store, is_png).run()
    assert done.complete and "data:" not in repo.get(note.id).content_html
    assert_every_reference_resolves(db, store)


def test_disk_full_while_storing_leaves_pictures_inline_and_reports_it(env, monkeypatch):
    db, store, repo, cat, tmp = env
    html = page(uri(png(3)))
    note = repo.create(html, "t")
    def full(fd):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(asset_store_module.os, "fsync", full)
    r = PictureMigration(repo, store, is_png).run()
    monkeypatch.undo()
    assert repo.get(note.id).content_html == html and r.left_inline and not r.notes_migrated
    assert list(store.iter_hashes()) == []                                               # no half object
    assert PictureMigration(repo, store, is_png).run().notes_migrated == 1                # works once space is back


def test_a_validator_that_raises_does_not_stop_the_run(env):
    db, store, repo, cat, tmp = env
    bad = repo.create(page(uri(png(4))), "bad"); good = repo.create(page(uri(png(5))), "good")
    def validator(data):
        if data == png(4):
            raise RuntimeError("decoder crashed")
        return True
    r = PictureMigration(repo, store, validator).run()
    assert "data:" in repo.get(bad.id).content_html and "data:" not in repo.get(good.id).content_html
    assert any("decoder failed" in reason for _k, _i, reason in r.left_inline)


def test_a_note_that_never_stops_changing_is_not_corrupted_and_is_reported(env):
    db, store, repo, cat, tmp = env
    note = repo.create(page(uri(png(6))), "t")
    counter = {"n": 0}
    class Busy(PictureMigration):
        def stage(self, u):
            out = super().stage(u)
            counter["n"] += 1
            repo.update(note.id, page(uri(png(6))) + f"<p>edit {counter['n']}</p>", "x")   # user types every time
            return out
    r = Busy(repo, store, is_png).run()
    html = repo.get(note.id).content_html
    assert "edit" in html and r.errors and not r.complete                                  # edits kept, failure reported
    assert_every_reference_resolves(db, store)
    assert PictureMigration(repo, store, is_png).run().complete                            # quiet now: finishes


HOSTILE = [
    ('<img SRC="{u}">', True),                                  # upper-case attribute
    ("<img src = '{u}' >", True),                               # spaces and single quotes
    ('<img alt="src=&quot;{u}&quot;">', False),                 # looks like src but is inside another attribute
    ('<img src="{u}" src="{u}">', True),                        # duplicate attribute
    ('<p>{u}</p>', False),                                      # bare text, not a src
    ('<img src="{u}', False),                                   # unterminated quote
]


@pytest.mark.parametrize("template,expect_change", HOSTILE)
def test_hostile_markup_is_never_mangled(env, template, expect_change):
    db, store, repo, cat, tmp = env
    html = template.format(u=uri(png(7)))
    note = repo.create(html, "t")
    PictureMigration(repo, store, is_png).run()
    after = repo.get(note.id).content_html
    if not expect_change:
        assert after == html
    else:
        assert "data:" not in after
        # reversing the swap restores the original byte for byte
        assert inline_asset_uris(after, store.read) == html.replace(uri(png(7)), uri(png(7)))
    assert_every_reference_resolves(db, store)


def test_garbage_payloads_stay_inline(env):
    db, store, repo, cat, tmp = env
    payloads = ["data:image/png;base64,", "data:image/png;base64,!!!!", "data:image/png;base64,AAAA====",
                "data:,", "data:image/png", "data:image/png;base64," + "A" * 10_000, "data:image/png;base64,\x00\x01"]
    for p in payloads:
        note = repo.create(f'<img src="{p}">', "t")
        PictureMigration(repo, store, is_png).run()
        assert repo.get(note.id).content_html == f'<img src="{p}">'
    assert list(store.iter_hashes()) == []


def test_random_notes_round_trip_exactly(env):
    """Property test: for random notes, migrating then re-inlining yields the same pictures
    and identical surrounding markup."""
    db, store, repo, cat, tmp = env
    rng = random.Random(1234)
    originals = {}
    for n in range(40):
        pieces = []
        for _ in range(rng.randint(0, 5)):
            kind = rng.choice(["text", "pic", "pic", "junk"])
            if kind == "text":
                pieces.append("<p>" + "".join(rng.choice("abc <>&;\"'") for _ in range(rng.randint(0, 20))).replace("<", "&lt;") + "</p>")
            elif kind == "pic":
                pieces.append(f'<img src="{uri(png(rng.randint(0, 6)))}" width="{rng.randint(1, 99)}">')
            else:
                pieces.append(f'<img src="data:image/png;base64,{rng.choice(["", "??", "AAAA="])}">')
        html = "".join(pieces) or "<p>x</p>"
        originals[repo.create(html, "t").id] = html
    PictureMigration(repo, store, is_png).run()
    for nid, html in originals.items():
        after = repo.get(nid).content_html
        assert inline_asset_uris(after, store.read) == html, nid
    assert_every_reference_resolves(db, store)


def test_migration_keeps_a_note_that_references_a_missing_asset_untouched(env):
    db, store, repo, cat, tmp = env
    html = f'<img src="{asset_uri("e" * 64)}">' + page(uri(png(8)))
    note = repo.create(html, "t")
    PictureMigration(repo, store, is_png).run()
    after = repo.get(note.id).content_html
    assert after.startswith(f'<img src="{asset_uri("e" * 64)}">') and "data:" not in after


# -- a real kill -9 --------------------------------------------------------------------------------

SCRIPT = textwrap.dedent('''
    import sys, time
    from pathlib import Path
    sys.path.insert(0, {root!r})
    from storage.database import Database
    from storage.notes_repository import NotesRepository
    from storage.asset_store import AssetStore
    from storage.picture_migration import PictureMigration
    db = Database(Path({db!r})); db.connect()
    store = AssetStore(Path({assets!r})); store.ensure_layout()
    def validate(data):
        time.sleep(0.02)
        return data.startswith(b"\\x89PNG")
    def progress(done, total):
        print("done", done, flush=True)
    PictureMigration(NotesRepository(db), store, validate).run(progress=progress)
    print("finished", flush=True)
''')


def test_process_killed_mid_migration_leaves_a_consistent_store_and_resumes(tmp_path):
    db_path, assets = tmp_path / "n.db", tmp_path / "assets"
    db = Database(db_path); db.connect()
    repo = NotesRepository(db)
    originals = {repo.create(page(uri(png(i)), uri(png(i + 500))), f"n{i}").id: (png(i), png(i + 500)) for i in range(60)}
    db.close()
    script = tmp_path / "run.py"
    script.write_text(SCRIPT.format(root=str(ROOT), db=str(db_path), assets=str(assets)))
    proc = subprocess.Popen([sys.executable, "-I", str(script)], stdout=subprocess.PIPE, text=True,
                            env={**os.environ, "PYTHONPATH": str(ROOT)})
    seen = 0
    for line in proc.stdout:
        if line.startswith("done"):
            seen += 1
            if seen >= 8:
                proc.kill()                      # SIGKILL on POSIX, TerminateProcess on Windows
                break
    proc.wait()
    assert proc.returncode != 0                  # it did not finish by itself

    db = Database(db_path); db.connect()
    store = AssetStore(assets)
    try:
        assert db.quick_check() == []                                                  # database not damaged
        repo = NotesRepository(db)
        migrated = partial = 0
        for nid, (a, b) in originals.items():
            html = repo.get(nid).content_html
            has_inline, has_ref = "data:" in html, "asset://" in html
            assert not (has_inline and has_ref), f"note {nid} half-migrated"           # all or nothing per note
            migrated += has_ref
        assert 0 < migrated < len(originals)                                           # it really was interrupted
        assert_every_reference_resolves(db, store)                                     # no torn or missing files
        store.sweep_tmp()
        result = PictureMigration(repo, store, is_png).run()
        assert result.complete
        for nid, (a, b) in originals.items():
            after = inline_asset_uris(repo.get(nid).content_html, store.read)
            assert uri(a) in after and uri(b) in after                                 # every picture byte-identical
        assert_every_reference_resolves(db, store)
    finally:
        db.close()


# =====================================================================================
# Reference index and catalog under fire
# =====================================================================================

def test_a_broken_reference_index_must_not_stop_the_user_saving_text(env):
    db, store, repo, cat, tmp = env
    flagged = []
    repo.on_index_error = lambda: flagged.append(1)
    note = repo.create("<p>a</p>", "a")
    db.connection.execute("DROP TABLE asset_refs")                                      # derived index destroyed
    html = f'<p>typed after the index broke</p><img src="{asset_uri("c" * 64)}">'
    saved = repo.update(note.id, html, "typed after the index broke")
    assert saved.content_html == html and repo.get(note.id).plain_text.startswith("typed after")
    assert repo.refs_dirty and flagged == [1]                                           # told once, not per save
    repo.update(note.id, html + "more", "typed after the index broke more")
    assert flagged == [1]
    repo.delete(note.id); repo.purge([note.id])                                         # deleting is not blocked either
    assert repo.get(note.id) is None


def test_the_lost_index_is_rebuilt_at_the_next_start(tmp_path):
    from app.startup import open_store
    profile = tmp_path / "p"
    def never(prompt): raise AssertionError("no prompt expected")
    def start():
        return open_store(profile, profile / "db" / "notes.db", profile / "config" / "s.json", never, legacy_dirs=[])
    r = start()
    repo = NotesRepository(r.database)
    repo.on_index_error = r.store.mark_refs_dirty
    note = repo.create("<p>a</p>", "a")
    r.database.connection.execute("DROP TABLE asset_refs")
    h = "d" * 64
    repo.update(note.id, f'<img src="{asset_uri(h)}">', "")
    assert r.store.state()["refs_dirty"] is True
    r.store.mark_clean_shutdown(1, 1); r.database.close()                               # even a clean exit must repair it
    r2 = start()
    assert any("reference index rebuilt" in e for e in r2.events)
    assert AssetCatalog(r2.database).refs_of("note", note.id) == {h}
    assert r2.store.state()["refs_dirty"] is False
    r2.database.close()


def test_hostile_hashes_cannot_escape_the_asset_folder(env):
    db, store, repo, cat, tmp = env
    for bad in ["../../etc/passwd", "a" * 63, "A" * 64, "g" * 64, "", "a" * 64 + "/../x", None, 5]:
        with pytest.raises(ValueError):
            store.path_for(bad)
        with pytest.raises(ValueError):
            cat.get_asset(bad)
    with pytest.raises(Exception):
        ComponentManifest.build("x", 1, blobs={"n": "../evil"})


def test_manifest_cannot_name_a_missing_or_quarantined_blob(env):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    h = svc.store_blob(b"data")
    cat.set_asset_state(h, "quarantined")
    with pytest.raises(MissingBlobError):
        cat.put_manifest(ComponentManifest.build("x", 1, blobs={"n": h}))
    assert cat.list_manifest_hashes() == []


def test_huge_and_odd_manifests_are_rejected_before_anything_is_written(env):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    with pytest.raises(Exception):
        svc.create_manifest("x", 1, {"k": "v" * 70_000}, blob_data={"n": b"x"})
    with pytest.raises(Exception):
        svc.create_manifest("x", 1, {f"f{i}": "v" for i in range(40)})
    with pytest.raises(Exception):
        svc.create_manifest("x", 1, text={"emoji": "🧪" * 20_000})
    assert list(store.iter_hashes()) == [] and cat.list_manifest_hashes() == []
    ok = svc.create_manifest("x", 1, {"label": "héllo 🧪 ‮"})                      # odd unicode is fine
    assert cat.get_manifest(ok.hash).manifest.text["label"] == "héllo 🧪 ‮"


def test_a_tampered_manifest_row_is_detected_not_trusted(env):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    h = svc.create_manifest("x", 1, {"k": "v"}).hash
    db.connection.execute("UPDATE component_manifests SET json = ? WHERE hash = ?",
                          ('{"type":"x","schema_version":1,"text":{"k":"EVIL"},"blobs":{}}', h))
    got = cat.get_manifest(h)
    assert got.intact is False and not got.usable


def test_garbage_in_a_manifest_row_never_crashes_reads_or_rebuilds(env):
    db, store, repo, cat, tmp = env
    for i, junk in enumerate(["", "not json", "[]", "null", '{"blobs": 5}', '{"blobs": {"a": "zz"}}', "\x00"]):
        h = f"{i:064x}"
        db.connection.execute("INSERT INTO component_manifests VALUES (?,?,?)", (h, junk, "2026-01-01T00:00:00+00:00"))
        stored = cat.get_manifest(h)
        assert stored is not None and not stored.usable
    cat.rebuild_refs()                                                                   # must not raise


def test_garbage_html_never_breaks_reference_extraction_or_saves(env):
    db, store, repo, cat, tmp = env
    nasty = ["asset://sha256/" + "a" * 64 + "x", "component://v/" + "a" * 64, "\x00\x01asset://", "asset://sha256/" * 500,
             "<img src='component://v1/" + "G" * 64 + "'>", "a" * 3_000_000]
    for html in nasty:
        note = repo.create(html, "t")
        repo.update(note.id, html + "!", "t")
    cat.rebuild_refs()
    assert snapshot_ok(db, tmp)


def snapshot_ok(db, tmp):
    info = create_snapshot(db, tmp / "bk", "t", keep_per_label=50)
    return info.path.exists() and info.assets_path.exists()


# =====================================================================================
# Start-up under fire
# =====================================================================================

def test_unusable_asset_folder_never_stops_the_app_from_starting(tmp_path):
    from app.startup import open_store
    profile = tmp_path / "p"
    profile.mkdir()
    (profile / "assets").write_text("a file where the folder should be")
    def never(prompt): raise AssertionError("no prompt expected")
    result = open_store(profile, profile / "db" / "notes.db", profile / "config" / "s.json", never, legacy_dirs=[])
    assert any("asset start-up checks failed" in e for e in result.events)
    assert NotesRepository(result.database).create("<p>still works</p>", "still works").id
    result.database.close()


def test_verify_survives_an_unreadable_object_and_a_failing_catalog(env, monkeypatch):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    good = svc.store_blob(b"good"); weird = svc.store_blob(b"weird")
    real_verify = store.verify
    def verify(h, **k):
        if h == weird:
            raise AssetError("permission denied")
        return real_verify(h, **k)
    monkeypatch.setattr(store, "verify", verify)
    report = verify_assets(cat, store, cat.list_assets())
    assert report.errors == [weird] and report.ok == 1
    assert cat.get_asset(weird).state == "present"                                      # not marked on a guess


# =====================================================================================
# Snapshots and asset lists under fire
# =====================================================================================

def test_failure_while_publishing_leaves_no_visible_snapshot_and_debris_is_swept(env, monkeypatch):
    db, store, repo, cat, tmp = env
    ComponentService(store, cat).store_blob(b"x")
    repo.create("<p>a</p>", "a")
    import storage.safety as safety
    real = os.replace
    def failing(src, dst):
        if str(dst).endswith((".db", ".db.xz")):
            raise OSError(errno.EIO, "I/O error")
        return real(src, dst)
    monkeypatch.setattr(safety.os, "replace", failing)
    with pytest.raises(OSError):
        create_snapshot(db, tmp / "bk", "manual")
    monkeypatch.undo()
    assert list_snapshots(tmp / "bk") == []                                              # never listed
    old = time.time() - 3600
    for f in (tmp / "bk").iterdir():
        os.utime(f, (old, old))
    sweep_stale_snapshot_files(tmp / "bk")
    assert [f.name for f in (tmp / "bk").iterdir()] == []                                # list, manifest, temp all gone
    assert create_snapshot(db, tmp / "bk", "manual").path.exists()


def test_disk_full_writing_the_asset_list_fails_the_snapshot_cleanly(env, monkeypatch):
    db, store, repo, cat, tmp = env
    repo.create("<p>a</p>", "a")
    import storage.safety as safety
    def full(path, text):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(safety, "_write_text_durable", full)
    with pytest.raises(OSError):
        create_snapshot(db, tmp / "bk", "manual")
    monkeypatch.undo()
    assert list_snapshots(tmp / "bk") == []


@pytest.mark.parametrize("damage", ["truncate", "garbage", "empty", "wrong_count", "delete"])
def test_every_kind_of_damaged_asset_list_is_reported_never_ignored(env, damage):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    h = svc.store_blob(b"pic"); repo.create(f'<img src="{asset_uri(h)}">', "t")
    s = create_snapshot(db, tmp / "bk", "manual")
    p = s.assets_path
    if damage == "truncate": p.write_bytes(p.read_bytes()[:20])
    elif damage == "garbage": p.write_bytes(os.urandom(200))
    elif damage == "empty": p.write_bytes(b"")
    elif damage == "wrong_count": p.write_text(json.dumps({"format": 1, "assets": []}))
    else: p.unlink()
    cov = snapshot_coverage(list_snapshots(tmp / "bk")[0], store)
    assert not cov.complete and cov.list_problem


def test_a_corrupt_manifest_file_hides_the_snapshot_instead_of_crashing_the_listing(env):
    db, store, repo, cat, tmp = env
    repo.create("<p>a</p>", "a")
    s = create_snapshot(db, tmp / "bk", "manual")
    s.manifest_path.write_bytes(b'{"label": "x", "created_utc"')                         # torn manifest
    assert list_snapshots(tmp / "bk") == []


# =====================================================================================
# Off-site under fire
# =====================================================================================

def make_manager(tmp, provider, store):
    cfg = tmp / "offsite.json"
    OffsiteConfig(enabled=True, provider="folder").save(cfg)
    return OffsiteManager(tmp / "profile", tmp / "backups", cfg, lambda c: provider, asset_store=store)


def snap_with_pictures(env, n=3):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    hashes = []
    for i in range(n):
        h = svc.store_blob(f"picture-{i}".encode(), kind="media")
        repo.create(f'<img src="{asset_uri(h)}">', f"n{i}")
        hashes.append(h)
    create_snapshot(db, tmp / "backups", "auto", keep_per_label=50)
    return hashes


def test_connection_drops_midway_the_database_is_not_uploaded_and_the_retry_completes(env):
    db, store, repo, cat, tmp = env
    hashes = snap_with_pictures(env)
    class Flaky(FolderProvider):
        fail_after = 1
        def upload_asset(self, local, h):
            if self.fail_after == 0:
                raise OffsiteError("connection reset")
            self.fail_after -= 1
            super().upload_asset(local, h)
    prov = Flaky(tmp / "remote")
    m = make_manager(tmp, prov, store)
    assert m.sync() == 0
    assert prov.list_backups() == []                                                    # database must NOT precede its assets
    assert "connection reset" in m.status_text()
    assert not list((tmp / "remote").rglob("*.part"))                                   # no half-written leftovers
    prov.fail_after = 10**9
    assert m.sync() == 1
    assert all(prov.has_asset(h, None) and prov.verify_remote_asset(h) for h in hashes)
    assert prov.list_backups()[0].assets_missing == 0


def test_destination_disk_full_is_recorded_and_nothing_partial_remains(env, monkeypatch):
    db, store, repo, cat, tmp = env
    snap_with_pictures(env, 2)
    prov = FolderProvider(tmp / "remote")
    import storage.offsite as offsite
    real = shutil.copyfile
    def full(src, dst, *a, **k):
        if "assets" in str(dst):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(offsite.shutil, "copyfile", full)
    m = make_manager(tmp, prov, store)
    assert m.sync() == 0
    assert "No space" in m.status_text()
    assert prov.list_backups() == [] and not list((tmp / "remote").rglob("*.part"))
    monkeypatch.undo()
    assert m.sync() == 1


def test_destination_that_silently_corrupts_what_it_receives_is_caught(env, monkeypatch):
    db, store, repo, cat, tmp = env
    hashes = snap_with_pictures(env, 1)
    prov = FolderProvider(tmp / "remote")
    import storage.offsite as offsite
    real = shutil.copyfile
    def lying(src, dst, *a, **k):
        out = real(src, dst, *a, **k)
        if "assets" in str(dst):
            with open(dst, "r+b") as f:
                f.seek(0); f.write(b"\xff")                                              # flip a byte after copying
        return out
    monkeypatch.setattr(offsite.shutil, "copyfile", lying)
    m = make_manager(tmp, prov, store)
    assert m.sync() == 0
    assert not prov.has_asset(hashes[0], None) and prov.list_backups() == []


def test_bit_rot_on_the_remote_is_detectable_and_recovery_never_accepts_it(env):
    db, store, repo, cat, tmp = env
    hashes = snap_with_pictures(env, 1)
    prov = FolderProvider(tmp / "remote")
    make_manager(tmp, prov, store).sync()
    remote_file = prov._asset_path(hashes[0])
    data = bytearray(remote_file.read_bytes()); data[0] ^= 0xFF; remote_file.write_bytes(bytes(data))
    assert prov.has_asset(hashes[0], None) and not prov.verify_remote_asset(hashes[0])   # size alone cannot see it
    p = store.path_for(hashes[0]); p.chmod(0o644); p.unlink()                            # and now the local copy is lost too
    report = make_manager(tmp, prov, store).recover_assets(hashes)
    assert report.failed and not store.exists(hashes[0])                                  # damaged remote never enters the store


def test_remote_snapshot_missing_its_list_is_refused_on_fetch(env):
    db, store, repo, cat, tmp = env
    snap_with_pictures(env, 1)
    prov = FolderProvider(tmp / "remote")
    m = make_manager(tmp, prov, store); m.sync()
    for lst in (tmp / "remote").glob("notes-*.assets"):
        lst.unlink()
    with pytest.raises(OffsiteError):
        m.fetch_into_backups(prov.list_backups()[0])
    assert not [f for f in (tmp / "backups").iterdir() if f.name.startswith("notes-remote")]   # nothing half-restored


def test_recovery_with_a_dead_network_reports_failure_and_changes_nothing(env):
    db, store, repo, cat, tmp = env
    h = ComponentService(store, cat).store_blob(b"keep")
    class Dead(FolderProvider):
        def download_asset(self, h, dest): raise OffsiteError("network unreachable")
    p = store.path_for(h); p.chmod(0o644); p.write_bytes(b"damaged")                     # damaged locally
    report = make_manager(tmp, Dead(tmp / "remote"), store).recover_assets([h])
    assert report.failed and not report.recovered
    assert p.read_bytes() == b"damaged"                                                  # evidence not destroyed on a failed fetch


# =====================================================================================
# Added after mutation checks showed these guards were not exercised
# =====================================================================================

def test_a_store_that_reports_success_but_holds_bad_bytes_never_gets_its_reference_used(env):
    db, store, repo, cat, tmp = env
    html = page(uri(png(9)))
    note = repo.create(html, "t")

    class Lying(AssetStore):
        def put_bytes(self, data):
            h = super().put_bytes(data)
            p = self.path_for(h); p.chmod(0o644); p.write_bytes(data[:-1] + b"\x00")   # silently damaged after the write
            return h

    r = PictureMigration(repo, Lying(tmp / "assets"), is_png).run()
    assert repo.get(note.id).content_html == html                                   # reference was never switched
    assert r.left_inline and any("did not verify" in reason for _k, _i, reason in r.left_inline)


def test_a_half_applied_index_update_is_undone_not_left_behind(env):
    db, store, repo, cat, tmp = env
    old, new = "1" * 64, "2" * 64
    note = repo.create(f'<img src="{asset_uri(old)}">', "t")
    assert cat.refs_of("note", note.id) == {old}
    db.connection.execute(
        "CREATE TRIGGER no_inserts BEFORE INSERT ON asset_refs BEGIN SELECT RAISE(ABORT, 'index full'); END")
    repo.update(note.id, f'<img src="{asset_uri(new)}">', "t2")                      # delete would succeed, insert fails
    assert repo.get(note.id).content_html == f'<img src="{asset_uri(new)}">'         # the save itself went through
    assert cat.refs_of("note", note.id) == {old}                                      # index not left half-edited
    db.connection.execute("DROP TRIGGER no_inserts")
    assert repo.refs_dirty
    cat.rebuild_refs()
    assert cat.refs_of("note", note.id) == {new}


def test_one_corrupt_picture_in_a_note_does_not_block_its_good_ones(env):
    db, store, repo, cat, tmp = env
    good, bad = png(10), b"\x89PNG-but-truncated"
    note = repo.create(page(uri(good), uri(bad), uri(good)), "t")
    def validate(data):
        return data == good
    r = PictureMigration(repo, store, validate).run()
    after = repo.get(note.id).content_html
    assert after.count(asset_uri(hash_bytes(good))) == 2 and uri(bad) in after
    assert r.complete and len(r.left_inline) == 1


def test_running_two_migrations_at_once_never_corrupts_anything(env):
    """Even if a second run starts (a bug, a double click): compare-and-swap and
    content-addressing make the overlap harmless."""
    db, store, repo, cat, tmp = env
    ids = [repo.create(page(uri(png(i))), "t").id for i in range(20)]
    a = PictureMigration(repo, store, is_png)
    class Interleaved(PictureMigration):
        def stage(self, u):
            out = super().stage(u)
            if not getattr(Interleaved, "nested", False):
                Interleaved.nested = True
                try:
                    a.run()                                                         # a whole second run in the middle
                finally:
                    Interleaved.nested = False
            return out
    r = Interleaved(repo, store, is_png).run()
    assert r.complete or r.errors == []
    assert all("data:" not in repo.get(i).content_html for i in ids)
    assert_every_reference_resolves(db, store)
    assert db.quick_check() == []


# =====================================================================================
# Windows behaviour, emulated so Linux catches it too
# =====================================================================================

def _windows_text_mode(monkeypatch, module):
    """Make ``open(..., "w")`` in ``module`` translate ``\n`` to ``\r\n`` unless the
    caller passed ``newline`` explicitly: exactly what Windows does."""
    import builtins
    real = builtins.open
    def fake(file, mode="r", *args, **kwargs):
        if "w" in mode and "b" not in mode and "newline" not in kwargs and len(args) < 4:
            kwargs["newline"] = "\r\n"
        return real(file, mode, *args, **kwargs)
    monkeypatch.setattr(module, "open", fake, raising=False)


def test_asset_list_checksum_holds_when_text_mode_would_use_windows_line_endings(env, monkeypatch):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    h = svc.store_blob(b"pic")
    repo.create(f'<img src="{asset_uri(h)}">', "t")
    import storage.safety as safety
    _windows_text_mode(monkeypatch, safety)
    s = create_snapshot(db, tmp / "bk", "manual")
    assert b"\r\n" not in s.assets_path.read_bytes()                                     # bytes on disk are exactly what was hashed
    assert snapshot_coverage(s, store).complete


def test_asset_lists_written_with_windows_line_endings_by_the_first_build_still_verify(env):
    """Snapshots already made on Windows by the first build hold CRLF while the manifest hashed LF."""
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    h = svc.store_blob(b"pic")
    repo.create(f'<img src="{asset_uri(h)}">', "t")
    s = create_snapshot(db, tmp / "bk", "manual")
    s.assets_path.write_bytes(s.assets_path.read_bytes().replace(b"\n", b"\r\n"))
    legacy = list_snapshots(tmp / "bk")[0]
    assert snapshot_coverage(legacy, store).complete
    s.assets_path.write_bytes(s.assets_path.read_bytes().replace(b'"size": 3', b'"size": 4'))   # real tampering still caught
    assert not snapshot_coverage(list_snapshots(tmp / "bk")[0], store).complete


def test_the_off_site_copy_of_a_crlf_list_is_accepted_on_fetch(env):
    db, store, repo, cat, tmp = env
    svc = ComponentService(store, cat)
    h = svc.store_blob(b"pic")
    repo.create(f'<img src="{asset_uri(h)}">', "t")
    s = create_snapshot(db, tmp / "backups", "auto", keep_per_label=50)
    s.assets_path.write_bytes(s.assets_path.read_bytes().replace(b"\n", b"\r\n"))
    prov = FolderProvider(tmp / "remote")
    m = make_manager(tmp, prov, store)
    assert m.sync() == 1
    for f in (tmp / "backups").iterdir():
        f.unlink()
    local = m.fetch_into_backups(prov.list_backups()[0])
    assert snapshot_coverage(local, store).complete
