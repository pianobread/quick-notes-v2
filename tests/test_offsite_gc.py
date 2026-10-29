"""Off-site asset cleanup: remote retention by the union rule."""
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from storage.asset_store import AssetStore
from storage.catalog import AssetCatalog
from storage.components import ComponentService
from storage.database import Database
from storage.gc import mark_in_use
from storage.notes_repository import NotesRepository
from storage.offsite import FolderProvider, OffsiteConfig, OffsiteManager, Provider
from storage.offsite_gc import RemoteGcOptions, sweep_remote_assets
from storage.refs import asset_uri
from storage.safety import create_snapshot


class Env:
    def __init__(self, tmp):
        self.tmp = tmp
        self.db = Database(tmp / "live" / "notes.db"); self.db.connect()
        self.store = AssetStore(tmp / "assets"); self.store.ensure_layout()
        self.cat = AssetCatalog(self.db)
        self.svc = ComponentService(self.store, self.cat)
        self.repo = NotesRepository(self.db)
        self.backups = tmp / "backups"
        self.remote = tmp / "remote"
        self.provider = FolderProvider(self.remote)
        cfg = tmp / "offsite.json"
        c = OffsiteConfig(); c.enabled = True; c.folder = str(self.remote); c.save(cfg)
        self.mgr = OffsiteManager(tmp / "profile", self.backups, cfg, lambda c: self.provider, asset_store=self.store)

    def note(self, data):
        h = self.svc.store_blob(data, kind="media")
        n = self.repo.create(f'<img src="{asset_uri(h)}">', "t")
        return n, h

    def sync(self, label="auto"):
        create_snapshot(self.db, self.backups, label, keep_per_label=50)
        self.mgr.sync()

    def keep_local(self):
        return mark_in_use(self.cat, self.backups)[0]

    def sweep(self, days=20, keep_local=None, **kw):
        kw.setdefault("dry_run", False)
        opts = RemoteGcOptions(now=datetime.now(timezone.utc) + timedelta(days=days), **kw)
        return sweep_remote_assets(self.provider, self.keep_local() if keep_local is None else keep_local, opts)

    def remote_has(self, h):
        return self.provider.has_asset(h, None)

    def held(self):
        return sorted(h for _d, h in self.provider.list_held())


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    e.db.close()


def test_assets_of_remaining_backups_and_local_data_are_kept(env):
    n1, a = env.note(b"alpha")
    env.sync()
    assert env.remote_has(a)
    report = env.sweep()
    assert report.held == [] and env.remote_has(a) and report.kept == 1


def test_orphan_remote_asset_is_held_after_grace_and_restorable(env):
    env.note(b"alpha")
    env.sync()
    orphan = hash_of(b"orphan")
    put_remote(env, b"orphan")
    assert env.sweep(days=1).held == []                              # inside the grace period
    report = env.sweep(days=20)
    assert report.held == [orphan] and not env.remote_has(orphan) and env.held() == [orphan]


def hash_of(data):
    from storage.asset_store import hash_bytes
    return hash_bytes(data)


def put_remote(env, data):
    src = env.tmp / "tmp-src"
    src.write_bytes(data)
    h = hash_of(data)
    env.provider.upload_asset(src, h)
    return h


def test_dry_run_reports_without_changing(env):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    report = env.sweep(dry_run=True)
    assert report.dry_run and report.held == [orphan] and env.remote_has(orphan) and env.held() == []
    assert RemoteGcOptions().dry_run is True


def test_asset_listed_only_by_an_old_remote_backup_is_kept_until_that_backup_expires(env):
    n1, a = env.note(b"alpha")
    env.sync()                                                       # remote backup 1 lists a
    env.repo.delete(n1.id); env.repo.purge([n1.id])
    for f in env.backups.glob("*"):
        f.unlink()                                                   # local backups gone: only remote knows a
    env.cat.drop_assets([a])
    assert a not in env.keep_local()
    assert env.sweep().held == [] and env.remote_has(a)              # remote backup still needs it
    for backup in env.provider.list_backups():
        env.provider.remove(backup)
    env.note(b"beta"); env.sync("manual")                            # a new remote backup without a
    report = env.sweep()
    assert a in report.held


def test_local_use_protects_before_any_remote_backup_lists_it(env):
    env.note(b"alpha")
    env.sync()
    n2, fresh = env.note(b"fresh-not-yet-in-a-remote-backup")
    put_remote(env, b"fresh-not-yet-in-a-remote-backup")
    old = time.time() - 40 * 86400
    os.utime(env.provider._asset_path(fresh), (old, old))            # remote copy is old
    assert env.sweep().held == []                                    # live note needs it


def test_damaged_remote_list_refuses_the_whole_run(env):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    (next(env.remote.glob("notes-*.assets"))).write_text("garbage")
    report = env.sweep()
    assert report.refused and "asset list" in report.refused
    assert env.remote_has(orphan) and env.held() == []


def test_missing_remote_list_refuses(env):
    env.note(b"alpha")
    env.sync()
    put_remote(env, b"orphan")
    next(env.remote.glob("notes-*.assets")).unlink()
    assert env.sweep().refused


def test_old_backup_without_a_list_needs_nothing(env):
    import json
    env.note(b"alpha")
    env.sync()
    manifest = next(env.remote.glob("notes-*.json"))
    meta = json.loads(manifest.read_text()); meta.pop("assets", None)
    manifest.write_text(json.dumps(meta))
    orphan = put_remote(env, b"orphan")
    assert env.sweep().held == [orphan]


def test_no_backups_but_many_assets_looks_wrong(env):
    for i in range(15):
        put_remote(env, b"x%d" % i)
    assert "no backups" in env.sweep(keep_local=set(), max_fraction=1.0).refused


def test_mass_hold_breaker(env):
    env.note(b"alpha")
    env.sync()
    for i in range(30):
        put_remote(env, b"junk%d" % i)
    report = env.sweep()
    assert report.refused and "would be held at once" in report.refused and env.held() == []
    assert len(env.sweep(max_fraction=1.0, min_allowed=100).held) == 30


def test_held_asset_that_is_needed_again_is_rescued(env):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    env.sweep()
    assert env.held() == [orphan]
    report = env.sweep(keep_local={orphan})
    assert report.rescued == [orphan] and env.remote_has(orphan) and env.held() == []


def test_holds_expire_only_after_the_keep_period(env):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    env.sweep(days=20)
    assert env.sweep(days=25).holds_erased == [] and env.held() == [orphan]     # hold is 5 days old
    report = env.sweep(days=20 + 31)
    assert report.holds_erased == [orphan] and env.held() == [] and not env.remote_has(orphan)
    assert not list((env.remote / "assets-hold").iterdir())                    # empty day folder removed


def test_a_hold_that_is_needed_again_at_expiry_is_rescued_not_erased(env):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    env.sweep(days=20)
    report = env.sweep(days=20 + 31, keep_local={orphan})
    assert report.rescued == [orphan] and report.holds_erased == [] and env.remote_has(orphan)


def test_unknown_files_are_left_alone(env):
    env.note(b"alpha")
    env.sync()
    (env.remote / "assets" / "ab").mkdir(parents=True, exist_ok=True)
    stray = env.remote / "assets" / "ab" / "notes.txt"
    stray.write_text("mine")
    odd = env.remote / "assets-hold" / "not-a-date"
    odd.mkdir(parents=True)
    (odd / ("a" * 64)).write_bytes(b"x")
    env.sweep(days=400)
    assert stray.exists() and (odd / ("a" * 64)).exists()


def test_destination_that_cannot_clean_up_is_refused(env):
    class Drive(Provider):
        supports_assets = False
    assert sweep_remote_assets(Drive(), set()).refused


def test_listing_failure_refuses_instead_of_guessing(env, monkeypatch):
    env.note(b"alpha")
    env.sync()
    put_remote(env, b"orphan")
    monkeypatch.setattr(env.provider, "list_backups", lambda: (_ for _ in ()).throw(OSError("network down")))
    # an OSError from the provider is reported as a refusal, not raised
    assert env.sweep().refused


def test_manager_runs_it_on_files_only_skips_when_a_sync_runs_and_records_the_result(env):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    report = env.mgr.cleanup_remote_assets(env.keep_local(), dry_run=True)
    assert report is not None and report.held == [] and report.dry_run          # young: nothing yet
    assert "Off-site asset cleanup dry run" in env.mgr.state()["last_asset_cleanup"]
    env.mgr._lock.acquire()
    try:
        assert env.mgr.cleanup_remote_assets(set()) is None                  # a sync is running
    finally:
        env.mgr._lock.release()
    cfg = OffsiteConfig(); cfg.enabled = False; cfg.save(env.mgr.config_path)
    assert env.mgr.cleanup_remote_assets(set()) is None


def test_failed_hold_is_reported_and_leaves_the_file(env, monkeypatch):
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    from storage.offsite import OffsiteError
    monkeypatch.setattr(env.provider, "hold_asset", lambda *a: (_ for _ in ()).throw(OffsiteError("locked")))
    report = env.sweep()
    assert report.errors and report.held == [] and env.remote_has(orphan)


def test_a_remote_list_that_parses_but_does_not_match_its_manifest_refuses(env):
    """A list silently shortened or swapped (valid JSON, wrong checksum) must not shrink what is kept."""
    import json
    n1, a = env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    listing = next(env.remote.glob("notes-*.assets"))
    listing.write_text(json.dumps({"format": 1, "assets": []}))                # valid, but empty: would free everything
    report = env.sweep()
    assert report.refused and "does not match" in report.refused
    assert env.remote_has(a) and env.remote_has(orphan)


def test_app_starts_the_remote_cleanup_report_only_and_never_raises(env, monkeypatch, caplog):
    import logging
    import threading
    import types
    from app import application
    assert application.OFFSITE_ASSET_GC_LIVE is False
    env.note(b"alpha")
    env.sync()
    orphan = put_remote(env, b"orphan")
    app = application.QuickNotesApp.__new__(application.QuickNotesApp)
    app.asset_store, app.asset_catalog = env.store, env.cat
    app.store = types.SimpleNamespace(backups_dir=env.backups)
    app.offsite = env.mgr
    seen = []
    real = env.mgr.cleanup_remote_assets

    def spy(keep, dry_run=True):
        seen.append(dry_run)
        return real(keep, dry_run=dry_run)

    monkeypatch.setattr(env.mgr, "cleanup_remote_assets", spy)
    app._run_offsite_asset_cleanup()
    for t in threading.enumerate():
        if t.name == "offsite-asset-cleanup":
            t.join(10)
    assert seen == [True] and env.remote_has(orphan)                 # asked for a dry run, changed nothing
    app.asset_store = None
    app._run_offsite_asset_cleanup()                                 # no store: a no-op
    app.asset_store = env.store
    monkeypatch.setattr(application, "mark_in_use", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    app._run_offsite_asset_cleanup()                                 # swallowed
