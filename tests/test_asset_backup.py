"""Asset side of backups: snapshot asset lists, coverage, off-site assets, recovery."""
import json
import os
import time

import pytest

from app import startup
from app.startup import RecoveryPrompt, StartupAborted, _ask, _prepare_assets
from storage.asset_backup import AssetListError, read_asset_list, recover_assets, snapshot_coverage
from storage.asset_store import AssetStore, hash_bytes
from storage.catalog import AssetCatalog, collect_asset_set
from storage.components import ComponentService
from storage.database import Database
from storage.notes_repository import NotesRepository
from storage.offsite import FolderProvider, OffsiteConfig, OffsiteError, OffsiteManager, Provider
from storage.refs import asset_uri
from storage import snapshot_files
from storage.safety import create_snapshot, list_snapshots, prune_snapshots, sweep_stale_snapshot_files
from storage.store import Store


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "live" / "notes.db"); db.connect()
    store = AssetStore(tmp_path / "assets"); store.ensure_layout()
    cat = AssetCatalog(db); svc = ComponentService(store, cat); repo = NotesRepository(db)
    yield db, store, cat, svc, repo, tmp_path
    db.close()


def note_with_picture(env, data=b"PIC1", text="n"):
    db, store, cat, svc, repo, _ = env
    h = svc.store_blob(data, kind="media")
    repo.create(f'<p>{text}</p><img src="{asset_uri(h)}">', text)
    return h


def snap(env, label="auto"):
    db, *_rest, tmp = env
    return create_snapshot(db, tmp / "backups", label, keep_per_label=50)


# -- the list written with each snapshot ---------------------------------------------------

def test_snapshot_lists_every_asset_it_needs(env):
    db, store, cat, svc, repo, tmp = env
    pic = note_with_picture(env)
    m = svc.create_manifest("x", 1, blob_data={"native": b"KET"})          # manifest not used by any note
    draft = svc.save_draft(1, "s", b"draft")
    old = repo.create(f'<img src="{asset_uri(pic)}">', "t")
    repo.update(old.id, "<p>changed</p>", "changed")                          # picture now only in a revision
    s = snap(env)
    needed = {a.hash: a.size for a in read_asset_list(s)}
    blob = next(iter(cat.refs_of("manifest", m.hash)))
    assert set(needed) == {pic, blob, draft}
    assert needed[pic] == 4 and s.asset_count == 3
    assert list_snapshots(tmp / "backups")[0].assets_path == s.assets_path
    assert json.loads(s.manifest_path.read_text())["assets"]["count"] == 3


def test_list_matches_the_snapshot_not_the_live_database(env):
    db, store, cat, svc, repo, tmp = env
    first = note_with_picture(env, b"A")
    s = snap(env)
    note_with_picture(env, b"B")                                              # added after the snapshot
    assert [a.hash for a in read_asset_list(s)] == [first]


def test_collect_works_on_an_old_database_without_asset_tables(tmp_path):
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, content_html TEXT)")
    conn.execute("INSERT INTO notes VALUES (1, '<p>x</p>')")
    assert collect_asset_set(conn) == {}


def test_old_snapshot_without_a_list_needs_nothing(env):
    db, store, cat, svc, repo, tmp = env
    note_with_picture(env)
    s = snap(env)
    meta = json.loads(s.manifest_path.read_text()); meta.pop("assets")
    s.manifest_path.write_text(json.dumps(meta))
    old = list_snapshots(tmp / "backups")[0]
    assert old.assets_path is None and read_asset_list(old) is None
    assert snapshot_coverage(old, AssetStore(tmp / "nowhere")).complete


def test_damaged_or_missing_list_is_never_read_as_needing_nothing(env):
    db, store, cat, svc, repo, tmp = env
    note_with_picture(env)
    s = snap(env)
    s.assets_path.write_text('{"format": 1, "assets": []}')                   # tampered: checksum differs
    with pytest.raises(AssetListError):
        read_asset_list(s)
    assert not snapshot_coverage(s, store).complete
    s.assets_path.unlink()
    assert "cannot be read" in snapshot_coverage(s, store).list_problem


def test_coverage_reports_missing_damaged_and_deep_corruption(env):
    db, store, cat, svc, repo, tmp = env
    a = note_with_picture(env, b"aaaa", "a")
    b = note_with_picture(env, b"bbbb", "b")
    c = note_with_picture(env, b"cccc", "c")
    s = snap(env)
    assert snapshot_coverage(s, store).complete
    for h in (a, b, c):
        store.path_for(h).chmod(0o644)
    store.path_for(a).unlink()
    store.path_for(b).write_bytes(b"bb")                                      # wrong size
    store.path_for(c).write_bytes(b"cccX")                                    # same size, wrong content
    fast = snapshot_coverage(s, store)
    assert fast.missing == [a] and fast.damaged == [b] and fast.ok == 1       # fast mode cannot see c
    deep = snapshot_coverage(s, store, deep=True)
    assert sorted(deep.damaged) == sorted([b, c]) and not deep.complete


def test_pruning_and_sweeping_handle_the_list_file(env):
    db, store, cat, svc, repo, tmp = env
    note_with_picture(env)
    first = snap(env); time.sleep(0.01); second = snap(env)
    prune_snapshots(tmp / "backups", keep_per_label=1, protect_with_notes=0)
    assert not first.assets_path.exists() and second.assets_path.exists()
    orphan = tmp / "backups" / "notes-x-20200101T000000Z.assets"
    orphan.write_text("{}")
    sweep_stale_snapshot_files(tmp / "backups")
    assert orphan.exists()                                                     # too young: may be mid-publish
    old = time.time() - 3600; os.utime(orphan, (old, old))
    sweep_stale_snapshot_files(tmp / "backups")
    assert not orphan.exists() and second.assets_path.exists()


# -- off-site ------------------------------------------------------------------------------

class Recording(FolderProvider):
    def __init__(self, folder):
        super().__init__(folder); self.log = []
    def upload_asset(self, local, asset_hash):
        self.log.append("asset"); super().upload_asset(local, asset_hash)
    def upload(self, local, name, meta):
        self.log.append("db"); return super().upload(local, name, meta)


def manager(tmp_path, provider, store):
    cfg = tmp_path / "offsite.json"
    OffsiteConfig(enabled=True, provider="folder").save(cfg)
    return OffsiteManager(tmp_path / "profile", tmp_path / "backups", cfg, lambda c: provider, asset_store=store)


def test_assets_are_uploaded_and_verified_before_the_database(env):
    db, store, cat, svc, repo, tmp = env
    h1 = note_with_picture(env, b"one", "a"); h2 = note_with_picture(env, b"two", "b")
    s = snap(env)
    prov = Recording(tmp / "remote")
    assert manager(tmp, prov, store).sync() == 1
    assert prov.log == ["asset", "asset", "db"]
    for h, data in ((h1, b"one"), (h2, b"two")):
        assert prov.has_asset(h, len(data)) and prov.verify_remote_asset(h)
    remote = prov.list_backups()[0]
    assert remote.assets["count"] == 2 and remote.assets_missing == 0
    assert (tmp / "remote" / snapshot_files.sibling(s.path, ".assets").name).exists()
    # a second sync uploads nothing again
    prov.log.clear(); manager(tmp, prov, store).sync()
    assert prov.log == []


def test_existing_remote_assets_are_not_uploaded_again(env):
    db, store, cat, svc, repo, tmp = env
    h = note_with_picture(env, b"same")
    prov = Recording(tmp / "remote")
    snap(env); manager(tmp, prov, store).sync()
    repo.create("<p>second</p>", "second"); time.sleep(1.1); snap(env)
    prov.log.clear(); manager(tmp, prov, store).sync()
    assert prov.log == ["db"]


def test_missing_local_asset_uploads_the_database_but_flags_it(env):
    db, store, cat, svc, repo, tmp = env
    h = note_with_picture(env, b"gone")
    snap(env)
    store.path_for(h).chmod(0o644); store.path_for(h).unlink()
    prov = Recording(tmp / "remote")
    m = manager(tmp, prov, store)
    assert m.sync() == 1
    assert prov.log == ["db"] and prov.list_backups()[0].assets_missing == 1
    assert "missing or damaged locally" in m.status_text()


def test_a_damaged_local_file_is_never_uploaded_under_its_name(env):
    db, store, cat, svc, repo, tmp = env
    h = note_with_picture(env, b"good!")
    snap(env)
    p = store.path_for(h); p.chmod(0o644); p.write_bytes(b"bad!!")             # same size, wrong content
    prov = Recording(tmp / "remote")
    manager(tmp, prov, store).sync()
    assert not prov.has_asset(h, None) and prov.list_backups()[0].assets_missing == 1


def test_destination_that_cannot_hold_assets_is_flagged(env):
    db, store, cat, svc, repo, tmp = env
    note_with_picture(env)
    snap(env)
    class NoAssets(FolderProvider):
        supports_assets = False
    m = manager(tmp, NoAssets(tmp / "remote"), store)
    assert m.sync() == 1
    assert "NOT backed up" in m.status_text()


def test_folder_provider_rejects_a_corrupt_asset_copy(tmp_path):
    prov = FolderProvider(tmp_path / "r")
    src = tmp_path / "f"; src.write_bytes(b"data")
    with pytest.raises(OffsiteError):
        prov.upload_asset(src, "a" * 64)                                       # content does not match the name
    assert not prov.has_asset("a" * 64, None)


# -- restore and recovery ---------------------------------------------------------------------

def test_fetching_a_remote_backup_brings_its_asset_list_and_recovers_pictures(env):
    db, store, cat, svc, repo, tmp = env
    h = note_with_picture(env, b"precious")
    snap(env)
    prov = Recording(tmp / "remote")
    manager(tmp, prov, store).sync()
    # disaster: local backups and the asset file are gone
    for f in (tmp / "backups").iterdir(): f.unlink()
    store.path_for(h).chmod(0o644); store.path_for(h).unlink()
    m = manager(tmp, prov, store)
    local = m.fetch_into_backups(m._factory(None).list_backups()[0])
    assert snapshot_coverage(local, store).missing == [h]
    report = m.recover_assets([h])
    assert report.recovered == [h] and store.read(h) == b"precious"
    assert snapshot_coverage(local, store, deep=True).complete


def test_recovery_rejects_a_remote_object_that_does_not_match_its_name(env):
    db, store, cat, svc, repo, tmp = env
    good = hash_bytes(b"real")
    def fetch(h, dest): dest.write_bytes(b"forged")
    report = recover_assets(store, [good], fetch)
    assert report.failed and not store.exists(good)
    forged_hash = hash_bytes(b"forged")
    assert store.exists(forged_hash)                                           # filed under its true name only


def test_recovery_quarantines_a_damaged_local_object_then_replaces_it(env):
    db, store, cat, svc, repo, tmp = env
    h = svc.store_blob(b"original")
    p = store.path_for(h); p.chmod(0o644); p.write_bytes(b"corrupt!")
    report = recover_assets(store, [h], lambda x, d: d.write_bytes(b"original"))
    assert report.recovered == [h] and store.read(h) == b"original"
    assert any(store.quarantine_dir.iterdir())                                 # evidence kept


def test_recovery_leaves_healthy_objects_and_reports_unavailable_ones(env):
    db, store, cat, svc, repo, tmp = env
    ok = svc.store_blob(b"fine")
    def fetch(h, d): raise OffsiteError("not there")
    report = recover_assets(store, [ok, "9" * 64], fetch)
    assert report.already_ok == [ok] and "9" * 64 in report.failed


# -- start-up -------------------------------------------------------------------------------------

def test_after_a_restore_every_asset_is_checked_even_after_a_clean_exit(env):
    db, store, cat, svc, repo, tmp = env
    h = svc.store_blob(b"x")
    store.path_for(h).chmod(0o644); store.path_for(h).unlink()
    s = Store(tmp / "profile"); s.assets_dir = store.root
    quiet = _prepare_assets(db, s, True, [])                                    # clean exit, no restore: skipped
    assert quiet[2] is None
    loud = _prepare_assets(db, s, True, [], verify_all=True)
    assert loud[2].missing == [h]


def test_recovery_prompt_says_how_many_pictures_the_backup_is_missing(env):
    db, store, cat, svc, repo, tmp = env
    h = note_with_picture(env, b"pp")
    s = Store(tmp / "profile", backups_dir=tmp / "backups"); s.assets_dir = store.root
    snap(env)
    store.path_for(h).chmod(0o644); store.path_for(h).unlink()
    seen = {}
    def ask(prompt: RecoveryPrompt):
        seen["p"] = prompt; return startup.QUIT
    from storage.store import StoreHealth, DAMAGED
    with pytest.raises(StartupAborted):
        _ask(s, tmp / "live" / "notes.db", StoreHealth(DAMAGED, ["x"]), ask, [])
    assert seen["p"].snapshot_missing_assets == 1
