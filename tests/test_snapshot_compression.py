"""Compressed snapshots (``.db.xz``): creation, listing, pruning, restore, off-site.

A backup must never be lost or silently wrong because of compression, so most of these
tests break something on purpose: a corrupt file, a tampered manifest, a failing
compressor, a destination that holds a method this build does not know.
"""
from __future__ import annotations

import json
import lzma
import os
import sqlite3
import time

import pytest

from storage import safety, snapshot_files
from storage.database import Database
from storage.gdrive import GoogleClient, GoogleDriveProvider, TokenStore
from storage.notes_repository import NotesRepository
from storage.offsite import FolderProvider, OffsiteConfig, OffsiteError, OffsiteManager, snapshot_meta
from storage.safety import create_snapshot, list_snapshots, sweep_stale_snapshot_files
from storage.store import Store
from tests.fake_google import FakeGoogle
from tests.snapshot_util import open_snapshot


# -- helpers -----------------------------------------------------------------------------

def make_db(tmp_path, notes=5, name="live.db"):
    db = Database(tmp_path / name)
    db.connect()
    repo = NotesRepository(db)
    for i in range(notes):
        repo.create(f"<p>note {i} " + "lorem ipsum dolor sit amet " * 200 + "</p>", f"note {i}")
    return db, repo


def stored_files(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture
def db_and_repo(tmp_path):
    db, repo = make_db(tmp_path)
    yield db, repo
    db.close()


# -- file helpers -------------------------------------------------------------------------

def test_sibling_names_never_confuse_db_xz_with_db(tmp_path):
    xz = tmp_path / "notes-auto-1.db.xz"
    assert snapshot_files.base_path(xz).name == "notes-auto-1"
    assert snapshot_files.sibling(xz, ".json").name == "notes-auto-1.json"
    assert snapshot_files.sibling(xz, ".assets").name == "notes-auto-1.assets"
    assert snapshot_files.sibling(tmp_path / "notes-auto-1.db", ".db.xz").name == "notes-auto-1.db.xz"
    assert snapshot_files.sibling(tmp_path / "notes-auto-1.json", ".db").name == "notes-auto-1.db"
    assert snapshot_files.compression_of(xz) == "xz" and snapshot_files.compression_of(tmp_path / "x.db") is None


def test_decode_rejects_truncated_garbage_and_trailing_data(tmp_path):
    payload = os.urandom(5000) + b"abc" * 5000
    good = tmp_path / "good.xz"
    good.write_bytes(lzma.compress(payload))
    digest, size = snapshot_files.decompressed_digest(good)
    assert size == len(payload)

    cut = tmp_path / "cut.xz"
    cut.write_bytes(good.read_bytes()[:-20])
    flipped = tmp_path / "flipped.xz"
    raw = bytearray(good.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    flipped.write_bytes(bytes(raw))
    junk = tmp_path / "junk.xz"
    junk.write_bytes(b"this is not xz data at all")
    for bad in (cut, flipped, junk):
        with pytest.raises(snapshot_files.SnapshotCompressionError):
            snapshot_files.decompressed_digest(bad)
    out = tmp_path / "out.db"
    with pytest.raises(snapshot_files.SnapshotCompressionError):
        snapshot_files.decompress_file(cut, out)
    assert not out.exists()                                       # no half-written output is left behind


# -- creating and listing -----------------------------------------------------------------

def test_new_snapshots_are_compressed_verified_and_much_smaller(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "bk", "manual")
    assert info.compression == "xz" and info.path.name.endswith(".db.xz")
    assert info.size == info.path.stat().st_size and info.size < info.raw_size / 5
    assert info.db_size == info.raw_size

    manifest = json.loads(info.manifest_path.read_text())
    assert manifest["compression"] == "xz" and manifest["sha256"] == safety._sha256(info.path)
    assert manifest["raw_size"] == info.raw_size and manifest["size"] == info.size
    digest, size = snapshot_files.decompressed_digest(info.path)
    assert (digest, size) == (info.raw_sha256, info.raw_size)

    conn = open_snapshot(info)
    assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 5
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # only the data file, the manifest and the asset list: no plain copy or temp file remains
    assert stored_files(tmp_path / "bk") == sorted(
        [info.path.name, info.manifest_path.name, info.assets_path.name]
    )
    listed = list_snapshots(tmp_path / "bk")
    assert [s.path for s in listed] == [info.path] and listed[0].raw_sha256 == info.raw_sha256


def test_plain_snapshots_still_list_prune_and_coexist_with_compressed_ones(tmp_path, db_and_repo):
    db, _ = db_and_repo
    old = create_snapshot(db, tmp_path / "bk", "auto", compress=False, keep_per_label=2, protect_with_notes=0)
    assert old.compression is None and old.path.name.endswith(".db") and old.db_size == old.size
    time.sleep(0.01)
    mid = create_snapshot(db, tmp_path / "bk", "auto", keep_per_label=2, protect_with_notes=0)
    time.sleep(0.01)
    new = create_snapshot(db, tmp_path / "bk", "auto", keep_per_label=2, protect_with_notes=0)
    assert [s.path for s in list_snapshots(tmp_path / "bk")] == [new.path, mid.path]   # oldest (plain) pruned
    assert not old.path.exists() and not old.manifest_path.exists() and not old.assets_path.exists()
    assert mid.path.exists() and mid.manifest_path.exists() and mid.assets_path.exists()


def test_compression_failure_keeps_a_plain_backup(tmp_path, db_and_repo, monkeypatch):
    db, _ = db_and_repo

    def boom(src, dst, preset=0):
        dst.write_bytes(b"partial")
        raise OSError("disk full")

    monkeypatch.setattr(snapshot_files, "compress_file", boom)
    info = create_snapshot(db, tmp_path / "bk", "manual")
    assert info.compression is None and info.path.name.endswith(".db")
    assert open_snapshot(info).execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 5
    assert stored_files(tmp_path / "bk") == sorted([info.path.name, info.manifest_path.name, info.assets_path.name])


def test_a_compressed_copy_that_does_not_decode_to_the_verified_bytes_is_not_used(tmp_path, db_and_repo, monkeypatch):
    db, _ = db_and_repo
    monkeypatch.setattr(snapshot_files, "decompressed_digest", lambda path: ("0" * 64, 1))
    info = create_snapshot(db, tmp_path / "bk", "manual")
    assert info.compression is None                                # fell back to the plain, verified copy
    assert not list((tmp_path / "bk").glob("*.xz*"))


def test_manifest_and_file_must_agree_about_compression(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "bk", "manual")
    data = json.loads(info.manifest_path.read_text())
    data.pop("compression")
    info.manifest_path.write_text(json.dumps(data))
    assert list_snapshots(tmp_path / "bk") == []                   # an .xz file with a "plain" manifest is not trusted
    data["compression"] = "xz"
    data.pop("raw_sha256")
    info.manifest_path.write_text(json.dumps(data))
    assert list_snapshots(tmp_path / "bk") == []                   # compressed but nothing to check the contents against


def test_crash_while_publishing_leaves_only_debris_that_is_swept(tmp_path, db_and_repo, monkeypatch):
    db, _ = db_and_repo
    real = os.replace

    def crash(src, dst):
        if str(dst).endswith(".db.xz"):
            raise KeyboardInterrupt("simulated crash")
        return real(src, dst)

    monkeypatch.setattr(safety.os, "replace", crash)
    with pytest.raises(KeyboardInterrupt):
        create_snapshot(db, tmp_path / "bk", "manual")
    monkeypatch.undo()
    bk = tmp_path / "bk"
    assert list_snapshots(bk) == []
    assert any(n.endswith(".db.xz.tmp") for n in stored_files(bk)) and any(n.endswith(".db.tmp") for n in stored_files(bk))
    old = time.time() - 3600
    for f in bk.iterdir():
        os.utime(f, (old, old))
    sweep_stale_snapshot_files(bk)
    assert stored_files(bk) == []


def test_orphan_asset_list_and_manifest_of_a_compressed_snapshot_are_not_swept_while_it_exists(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "bk", "manual")
    old = time.time() - 3600
    for f in (tmp_path / "bk").iterdir():
        os.utime(f, (old, old))
    assert sweep_stale_snapshot_files(tmp_path / "bk") == []
    assert [s.path for s in list_snapshots(tmp_path / "bk")] == [info.path]


# -- restore --------------------------------------------------------------------------------

def _restore_setup(tmp_path, compress):
    db, repo = make_db(tmp_path, notes=4)
    info = create_snapshot(db, tmp_path / "profile" / "backups", "manual", compress=compress)
    repo.create("<p>added after the backup</p>", "added")
    db.close()
    return Store(tmp_path / "profile"), info, tmp_path / "live.db"


@pytest.mark.parametrize("compress", [True, False])
def test_restore_brings_back_the_backed_up_database(tmp_path, compress):
    store, info, live = _restore_setup(tmp_path, compress)
    assert store.find_snapshot(info.path.name) is not None
    store.restore_snapshot(info, live)
    check = sqlite3.connect(str(live))
    try:
        assert check.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 4
        assert check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        check.close()
    assert not live.with_name(live.name + ".restore.tmp").exists()
    assert store.state()["last_good"]["db_size"] == info.db_size   # the size of the database, not of the archive
    assert list(store.quarantine_dir.rglob("live.db"))             # the replaced file was kept as evidence


def test_a_damaged_compressed_snapshot_is_not_offered_or_restored(tmp_path):
    store, info, live = _restore_setup(tmp_path, True)
    raw = bytearray(info.path.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    info.path.write_bytes(bytes(raw))
    assert store.find_snapshot(info.path.name) is None and store.newest_verified_snapshot() is None
    before = live.read_bytes()
    with pytest.raises(ValueError):
        store.restore_snapshot(info, live)
    assert live.read_bytes() == before


def test_a_snapshot_whose_contents_do_not_match_the_manifest_leaves_the_live_database_alone(tmp_path):
    store, info, live = _restore_setup(tmp_path, True)
    # A valid xz file that matches the stored checksum but not what was backed up.
    other = lzma.compress(b"not the database that was backed up")
    info.path.write_bytes(other)
    data = json.loads(info.manifest_path.read_text())
    data["sha256"], data["size"] = safety._sha256(info.path), len(other)
    info.manifest_path.write_text(json.dumps(data))
    snap = list_snapshots(store.backups_dir)[0]
    before = live.read_bytes()
    with pytest.raises(ValueError):
        store.restore_snapshot(snap, live)
    assert live.read_bytes() == before                             # nothing was quarantined or replaced
    assert not live.with_name(live.name + ".restore.tmp").exists() and not store.quarantine_dir.exists()


# -- off-site -------------------------------------------------------------------------------

def manager(tmp_path, provider):
    cfg = tmp_path / "offsite.json"
    OffsiteConfig(enabled=True, provider="folder", keep=30).save(cfg)
    return OffsiteManager(tmp_path / "profile", tmp_path / "backups", cfg, lambda c: provider)


def test_folder_offsite_copies_lists_fetches_and_removes_a_compressed_snapshot(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "backups", "auto")
    provider = FolderProvider(tmp_path / "remote")
    m = manager(tmp_path, provider)
    assert m.sync() == 1
    assert (tmp_path / "remote" / info.path.name).read_bytes() == info.path.read_bytes()   # the small file is what travels
    remote = provider.list_backups()
    assert len(remote) == 1 and remote[0].compression == "xz" and remote[0].raw_sha256 == info.raw_sha256
    assert (tmp_path / "remote" / info.manifest_path.name).exists() and (tmp_path / "remote" / info.assets_path.name).exists()

    for p in (tmp_path / "backups").glob("notes-*"):                # a fresh machine
        p.unlink()
    got = m.fetch_into_backups(remote[0])
    assert got.compression == "xz" and got.path.name.endswith(".db.xz") and got.raw_sha256 == info.raw_sha256
    assert open_snapshot(got).execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 5
    store = Store(tmp_path / "restored")
    target = tmp_path / "restored" / "notes.db"
    store.restore_snapshot(got, target)
    assert sqlite3.connect(str(target)).execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 5

    provider.remove(remote[0])
    assert stored_files(tmp_path / "remote") == []


def test_old_plain_offsite_backups_still_work(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "backups", "auto", compress=False)
    provider = FolderProvider(tmp_path / "remote")
    m = manager(tmp_path, provider)
    assert m.sync() == 1
    remote = provider.list_backups()[0]
    assert remote.compression is None and remote.name.endswith(".db")
    for p in (tmp_path / "backups").glob("notes-*"):
        p.unlink()
    got = m.fetch_into_backups(remote)
    assert got.compression is None and got.path.name.endswith(".db") and got.sha256 == info.sha256


def test_an_unknown_compression_method_is_skipped_in_listings_and_refused_on_fetch(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "backups", "auto")
    provider = FolderProvider(tmp_path / "remote")
    m = manager(tmp_path, provider)
    m.sync()
    manifest = tmp_path / "remote" / info.manifest_path.name
    meta = json.loads(manifest.read_text())
    meta["compression"] = "zstd"                                    # written by some future version
    manifest.write_text(json.dumps(meta))
    assert provider.list_backups() == []                            # never guessed at, never crashes retention
    good = snapshot_meta(info)
    remote = provider.upload(info.path, "notes-other-1.db.xz", good)
    remote.compression = "zstd"
    with pytest.raises(OffsiteError):
        m.fetch_into_backups(remote)


def test_snapshot_meta_carries_the_compression_fields(tmp_path, db_and_repo):
    db, _ = db_and_repo
    packed = snapshot_meta(create_snapshot(db, tmp_path / "bk", "a"))
    plain = snapshot_meta(create_snapshot(db, tmp_path / "bk", "b", compress=False))
    assert packed["compression"] == "xz" and packed["raw_sha256"] and packed["raw_size"] > packed["size"]
    assert "compression" not in plain and "raw_sha256" not in plain


def test_google_drive_round_trip_keeps_the_compression_fields(tmp_path, db_and_repo):
    db, _ = db_and_repo
    info = create_snapshot(db, tmp_path / "bk", "auto")
    server = FakeGoogle()
    try:
        client = GoogleClient(
            "cid", "secret",
            auth_uri=server.base + "/auth", token_uri=server.base + "/token",
            api_base=server.base + "/drive/v3", upload_base=server.base + "/upload/drive/v3",
        )
        tokens = TokenStore(tmp_path / "tok.json")
        tokens.save("REFRESH1")
        provider = GoogleDriveProvider(client, tokens, tmp_path / "gstate.json", sleep=lambda s: None)
        provider.check()
        provider.upload(info.path, info.path.name, snapshot_meta(info))
        listed = provider.list_backups()
        assert len(listed) == 1
        assert (listed[0].compression, listed[0].raw_sha256, listed[0].raw_size) == ("xz", info.raw_sha256, info.raw_size)
        assert listed[0].name.endswith(".db.xz")
    finally:
        server.stop()
