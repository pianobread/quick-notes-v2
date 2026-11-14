"""Garbage collection: what is kept, what is held, when it refuses, Erase now."""
import os
from datetime import datetime, timedelta, timezone

import pytest

from storage.asset_store import AssetStore
from storage.catalog import AssetCatalog
from storage.components import ComponentService
from storage.database import Database
from storage.gc import GcOptions, erase_now, references_in_html, run_gc
from storage.notes_repository import NotesRepository
from storage.refs import asset_uri, component_uri
from storage.safety import create_snapshot, list_snapshots, prune_snapshots


class Env:
    def __init__(self, root):
        self.db = Database(root / "n.db")
        self.db.connect()
        self.store = AssetStore(root / "assets")
        self.store.ensure_layout()
        self.catalog = AssetCatalog(self.db)
        self.repo = NotesRepository(self.db)
        self.svc = ComponentService(self.store, self.catalog)
        self.backups = root / "backups"
        self.backups.mkdir()

    def put(self, data):
        return self.svc.store_blob(data, kind="media")

    def note(self, html):
        return self.repo.create(html, "x")

    def gc(self, days=20, **kw):
        opts = GcOptions(dry_run=kw.pop("dry_run", False), now=datetime.now(timezone.utc) + timedelta(days=days),
                         **kw)
        return run_gc(self.catalog, self.store, self.backups, opts)

    def held(self):
        return sorted(p.name for p in self.store.hold_dir.rglob("*") if p.is_file())


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    e.db.close()


def pic_note(env, data=b"pic"):
    h = env.put(data)
    return env.note(f'<p>a</p><img src="{asset_uri(h)}">'), h


def test_referenced_assets_are_kept_and_orphans_are_held(env):
    note, keep = pic_note(env, b"keep")
    orphan = env.put(b"orphan")
    report = env.gc()
    assert report.held == [orphan] and not report.refused
    assert env.store.exists(keep) and not env.store.exists(orphan)
    assert env.held() == [orphan]
    assert env.catalog.get_asset(orphan) is None and env.catalog.get_asset(keep) is not None


def test_dry_run_changes_nothing_but_reports_the_same(env):
    pic_note(env)
    orphan = env.put(b"orphan")
    dry = env.gc(dry_run=True)
    assert dry.held == [orphan] and dry.dry_run
    assert env.store.exists(orphan) and env.held() == [] and env.catalog.get_asset(orphan) is not None
    assert env.gc().held == dry.held


def test_default_options_are_dry_run(env):
    pic_note(env)
    env.put(b"orphan")
    report = run_gc(env.catalog, env.store, env.backups, GcOptions(now=datetime.now(timezone.utc) + timedelta(days=99)))
    assert report.dry_run and env.held() == []


def test_grace_period_protects_recent_objects(env):
    pic_note(env)
    fresh = env.put(b"fresh")
    report = env.gc(days=1)
    assert report.held == [] and env.store.exists(fresh)


def test_storing_the_same_bytes_again_refreshes_the_grace_period(env):
    pic_note(env)
    old = env.put(b"old")
    path = env.store.path_for(old)
    long_ago = (datetime.now(timezone.utc) - timedelta(days=60)).timestamp()
    os.utime(path, (long_ago, long_ago))
    env.db.connection.execute("UPDATE assets SET created_at = ?", ("2020-01-01T00:00:00+00:00",))
    env.db.connection.commit()
    env.put(b"old")                                                # a worker stores it again
    assert env.gc(days=0).held == []                               # young again: not a candidate


@pytest.mark.parametrize("where", ["trash", "revision", "live"])
def test_every_reference_location_protects(env, where):
    h = env.put(b"x")
    pic_note(env, b"other")
    html = f'<img src="{asset_uri(h)}">'
    if where == "live":
        env.note(html)
    elif where == "trash":
        env.repo.delete(env.note(html).id)
    else:
        n = env.note("<p>v1</p>")
        env.db.connection.execute(
            "INSERT INTO note_revisions (note_id, content_html, plain_text, saved_at, reason) VALUES (?, ?, 'x', ?, 'edit')",
            (n.id, html, "2026-01-01T00:00:00+00:00"))
        env.db.connection.commit()
    assert env.gc().held == [] and env.store.exists(h)


def test_manifest_blobs_are_protected_through_a_referenced_manifest(env):
    handle = env.svc.create_manifest("chemistry", 1, {"smiles": "C"}, blob_data={"native": b"doc"})
    env.note(f'<img src="{component_uri(handle.hash)}">')
    blob = env.catalog.get_manifest(handle.hash).manifest.blobs["native"]
    assert env.gc().held == [] and env.store.exists(blob)


def test_unreferenced_manifest_is_removed_and_its_blob_becomes_a_candidate(env):
    pic_note(env)
    handle = env.svc.create_manifest("chemistry", 1, {"smiles": "C"}, blob_data={"native": b"doc"})
    blob = env.catalog.get_manifest(handle.hash).manifest.blobs["native"]
    report = env.gc()
    assert report.manifests_removed == [handle.hash] and report.held == [blob]
    assert not env.catalog.has_manifest(handle.hash)


def test_drafts_are_protected(env):
    pic_note(env)
    note = env.note("<p>n</p>")
    draft = env.svc.save_draft(note.id, "s", b"checkpoint")
    assert env.gc().held == [] and env.store.exists(draft)


def test_retained_snapshot_protects_what_it_lists(env):
    note, h = pic_note(env, b"snap")
    create_snapshot(env.db, env.backups, "manual")
    env.repo.delete(note.id)
    env.repo.purge([note.id])
    assert env.gc().held == [] and env.store.exists(h)             # the snapshot still needs it
    for snap in list_snapshots(env.backups):                      # snapshot expires
        for f in (snap.path, snap.manifest_path, snap.assets_path):
            f.unlink()
    assert env.gc().held == [h]


def test_damaged_snapshot_list_refuses_the_whole_run(env):
    pic_note(env)
    orphan = env.put(b"orphan")
    snap = create_snapshot(env.db, env.backups, "manual")
    snap.assets_path.write_text("garbage")
    report = env.gc()
    assert report.refused and "asset list" in report.refused
    assert env.store.exists(orphan) and env.held() == []


def test_missing_snapshot_list_refuses(env):
    pic_note(env)
    env.put(b"orphan")
    snap = create_snapshot(env.db, env.backups, "manual")
    snap.assets_path.unlink()
    assert env.gc().refused


def test_preconditions_refuse(env):
    pic_note(env)
    env.put(b"orphan")
    opts = GcOptions(dry_run=False, now=datetime.now(timezone.utc) + timedelta(days=99))
    assert run_gc(env.catalog, env.store, env.backups, opts, integrity_ok=False).refused
    assert run_gc(env.catalog, env.store, env.backups, opts, startup_verified=False).refused
    assert env.held() == []


def test_circuit_breaker_on_a_mass_deletion(env):
    pic_note(env)
    for i in range(30):
        env.put(b"junk%d" % i)
    report = env.gc()
    assert report.refused and "would be held at once" in report.refused
    assert env.held() == [] and len(list(env.store.iter_hashes())) == 31
    assert env.gc(max_fraction=1.0, min_allowed=100).held                # an explicit higher limit is allowed


def test_no_notes_but_many_assets_looks_wiped_and_refuses(env):
    for i in range(15):
        env.put(b"a%d" % i)
    assert "no notes" in env.gc(max_fraction=1.0).refused


def test_held_object_that_is_referenced_again_is_rescued(env):
    pic_note(env)
    h = env.put(b"returning")
    assert env.gc().held == [h]
    env.note(f'<img src="{asset_uri(h)}">')                         # the user undoes / pastes it back
    report = env.gc()
    assert report.rescued == [h] and env.store.read(h) == b"returning"
    assert env.catalog.get_asset(h).state == "present" and env.held() == []


def test_damaged_held_object_is_not_rescued(env):
    pic_note(env)
    h = env.put(b"returning")
    env.gc()
    held = next(env.store.hold_dir.rglob(h))
    held.chmod(0o600)
    held.write_bytes(b"returninX")
    env.note(f'<img src="{asset_uri(h)}">')
    report = env.gc()
    assert not report.rescued and report.errors and not env.store.exists(h)


def test_old_holds_are_erased_after_the_keep_period_only(env):
    pic_note(env)
    h = env.put(b"orphan")
    env.gc(days=20)
    assert env.gc(days=25).holds_erased == []                       # hold is 5 days old
    assert env.held() == [h]
    report = env.gc(days=20 + 31)
    assert report.holds_erased == [h] and env.held() == []
    assert not list(env.store.hold_dir.iterdir())                   # empty day folder removed


def test_expired_hold_that_is_in_use_again_is_not_erased(env):
    pic_note(env)
    h = env.put(b"orphan")
    env.gc(days=20)
    env.note(f'<img src="{asset_uri(h)}">')
    report = env.gc(days=20 + 31)
    assert h not in report.holds_erased and env.store.read(h) == b"orphan"


def test_row_without_a_file_is_dropped_after_grace(env):
    pic_note(env)
    h = env.put(b"gone")
    p = env.store.path_for(h)
    p.chmod(0o600)
    p.unlink()
    report = env.gc()
    assert report.rows_dropped == [h] and env.catalog.get_asset(h) is None


def test_object_without_a_catalog_row_is_held_by_file_age(env):
    pic_note(env)
    h = env.store.put_bytes(b"no row")                              # crash between file and row
    assert env.catalog.get_asset(h) is None
    assert env.gc().held == [h]
    assert env.gc(days=0).held == []                                # ...but not while fresh


def test_foreign_files_in_hold_and_tmp_are_left_alone(env):
    pic_note(env)
    (env.store.hold_dir / "notes.txt").write_text("mine")
    odd = env.store.hold_dir / "not-a-date"
    odd.mkdir()
    (odd / ("a" * 64)).write_bytes(b"x")
    env.gc(days=400)
    assert (env.store.hold_dir / "notes.txt").exists() and (odd / ("a" * 64)).exists()


def test_crash_after_moving_a_file_before_dropping_the_row_heals_next_run(env, monkeypatch):
    pic_note(env)
    h = env.put(b"orphan")
    monkeypatch.setattr(env.catalog, "drop_assets", lambda hashes: (_ for _ in ()).throw(RuntimeError("power cut")))
    with pytest.raises(RuntimeError):
        env.gc()
    assert env.catalog.get_asset(h) is not None and not env.store.exists(h)
    monkeypatch.undo()
    report = env.gc()
    assert report.rows_dropped == [h] and env.catalog.get_asset(h) is None


def test_failed_move_keeps_the_row_and_the_file(env, monkeypatch):
    pic_note(env)
    h = env.put(b"orphan")
    import storage.gc as gcmod
    monkeypatch.setattr(gcmod, "_hold", lambda *a: (_ for _ in ()).throw(PermissionError("AV lock")))
    report = env.gc()
    assert report.errors and env.store.exists(h) and env.catalog.get_asset(h) is not None
    assert report.held == []


def test_change_between_scan_and_action_removes_the_candidate(env, monkeypatch):
    """A note that starts using the object after the first scan is caught by the re-mark."""
    pic_note(env)
    h = env.put(b"late")
    import storage.gc as gcmod
    real = gcmod.mark_in_use
    calls = {"n": 0}

    def sneaky(catalog, backups_dir, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            env.note(f'<img src="{asset_uri(h)}">')
        return real(catalog, backups_dir, **kw)

    monkeypatch.setattr(gcmod, "mark_in_use", sneaky)
    report = env.gc()
    assert report.held == [] and env.store.exists(h)


# ------------------------------------------------------------------ erase now


def test_erase_now_removes_immediately_ignoring_snapshots_and_leaves_a_tombstone(env):
    note, h = pic_note(env, b"secret")
    create_snapshot(env.db, env.backups, "manual")                  # lists it
    assets, manifests = references_in_html(env.catalog, note.content_html)
    env.repo.delete(note.id)
    env.repo.purge([note.id])
    report = erase_now(env.catalog, env.store, assets, manifests)
    assert report.erased == [h] and not env.store.exists(h)
    assert env.catalog.get_asset(h) is None and env.catalog.erased_among([h]) == {h}


def test_erase_now_also_clears_holds_and_quarantine(env):
    pic_note(env)
    h = env.put(b"secret")
    env.gc()
    assert env.held() == [h]
    erase_now(env.catalog, env.store, [h])
    assert env.held() == []
    env2 = env.put(b"other")
    qdir = env.store.quarantine_dir
    (qdir / f"{env2}.abcd1234").write_bytes(b"bad copy")
    erase_now(env.catalog, env.store, [env2])
    assert not list(qdir.iterdir())


def test_erase_now_never_removes_what_is_still_in_use(env):
    note, h = pic_note(env, b"shared")
    report = erase_now(env.catalog, env.store, [h])
    assert report.erased == [] and h in report.kept and env.store.exists(h)
    assert env.catalog.erased_among([h]) == set()


def test_erase_now_removes_the_manifest_and_its_blob_when_unreferenced(env):
    handle = env.svc.create_manifest("chemistry", 1, {"smiles": "C"}, blob_data={"native": b"doc"})
    note = env.note(f'<img src="{component_uri(handle.hash)}">')
    assets, manifests = references_in_html(env.catalog, note.content_html)
    env.repo.delete(note.id)
    env.repo.purge([note.id])
    report = erase_now(env.catalog, env.store, assets, manifests)
    assert report.manifests_removed == [handle.hash] and len(report.erased) == 1
    assert not env.catalog.has_manifest(handle.hash)


def test_erase_now_keeps_a_manifest_another_note_uses(env):
    handle = env.svc.create_manifest("chemistry", 1, {"smiles": "C"}, blob_data={"native": b"doc"})
    html = f'<img src="{component_uri(handle.hash)}">'
    first, second = env.note(html), env.note(html)
    assets, manifests = references_in_html(env.catalog, first.content_html)
    env.repo.delete(first.id)
    env.repo.purge([first.id])
    report = erase_now(env.catalog, env.store, assets, manifests)
    assert report.erased == [] and env.catalog.has_manifest(handle.hash)


def test_storing_an_erased_asset_again_clears_its_tombstone(env):
    h = env.put(b"again")
    erase_now(env.catalog, env.store, [h])
    assert env.catalog.erased_among([h]) == {h}
    env.put(b"again")
    assert env.catalog.erased_among([h]) == set()


def test_erase_now_survives_a_file_that_is_already_gone(env):
    h = env.put(b"x")
    p = env.store.path_for(h)
    p.chmod(0o600)
    p.unlink()
    assert erase_now(env.catalog, env.store, [h]).erased == [h]


def test_existing_format_3_database_gets_the_tombstone_table(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    db.connection.execute("DROP TABLE erased_assets")
    db.connection.commit()
    db.close()
    db = Database(tmp_path / "n.db")
    db.connect()
    assert AssetCatalog(db).erased_among(["a" * 64]) == set()
    db.close()


def test_expired_hold_referenced_between_scan_and_action_is_not_erased(env, monkeypatch):
    pic_note(env)
    h = env.put(b"orphan")
    env.gc(days=20)
    import storage.gc as gcmod
    real = gcmod.mark_in_use
    calls = {"n": 0}

    def sneaky(catalog, backups_dir, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            env.note(f'<img src="{asset_uri(h)}">')
        return real(catalog, backups_dir, **kw)

    monkeypatch.setattr(gcmod, "mark_in_use", sneaky)
    report = env.gc(days=20 + 31)
    assert report.holds_erased == [] and env.held() == [h]
    monkeypatch.undo()
    assert env.gc(days=20 + 31).rescued == [h]                    # the next run puts it back


def _app_for_cleanup(env):
    import types
    from app import application
    app = application.QuickNotesApp.__new__(application.QuickNotesApp)
    app.asset_store, app.asset_catalog = env.store, env.catalog
    app.store = types.SimpleNamespace(backups_dir=env.backups)
    app.startup_result = types.SimpleNamespace(unclean_previous_exit=False, asset_report=None)
    return app


def _age(env, asset_hash, days):
    """Make an asset look ``days`` old to the grace-period check (file time and catalog time)."""
    long_ago = datetime.now(timezone.utc) - timedelta(days=days)
    os.utime(env.store.path_for(asset_hash), (long_ago.timestamp(), long_ago.timestamp()))
    env.db.connection.execute("UPDATE assets SET created_at = ? WHERE hash = ?", (long_ago.isoformat(), asset_hash))
    env.db.connection.commit()


def test_app_startup_cleanup_is_live_by_default_and_never_raises(env, monkeypatch, caplog):
    import logging
    from app import application
    keep_note, keep = pic_note(env, b"keep")
    fresh = env.put(b"fresh orphan")
    stale = env.put(b"stale orphan")
    _age(env, stale, 40)
    _age(env, keep, 40)
    app = _app_for_cleanup(env)
    assert application.ASSET_GC_LIVE is True
    with caplog.at_level(logging.INFO):
        app._run_asset_cleanup()
    assert env.held() == [stale] and not env.store.exists(stale)   # old orphan moved to the hold folder
    assert env.store.exists(fresh) and env.store.exists(keep)      # grace period and references protect the rest
    assert any("Asset cleanup run:" in r.getMessage() for r in caplog.records)
    monkeypatch.setattr(application, "run_gc", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    app._run_asset_cleanup()                                       # swallowed, logged
    app.asset_store = None
    app._run_asset_cleanup()                                       # no store: no-op


def test_app_startup_cleanup_can_be_switched_back_to_report_only(env, monkeypatch, caplog):
    import logging
    from app import application
    pic_note(env)
    orphan = env.put(b"orphan")
    _age(env, orphan, 40)
    monkeypatch.setattr(application, "ASSET_GC_LIVE", False)
    with caplog.at_level(logging.INFO):
        _app_for_cleanup(env)._run_asset_cleanup()
    assert env.store.exists(orphan) and env.held() == []           # report only
    assert any("Asset cleanup dry run" in r.getMessage() for r in caplog.records)


# ------------------------------------------------------- Erase now for Trash notes


def test_erase_notes_now_removes_notes_history_and_their_files(env):
    from storage.gc import erase_notes_now
    keep_note, keep = pic_note(env, b"keep")
    note, pic = pic_note(env, b"gone")
    old = env.put(b"only-in-history")
    env.db.connection.execute(
        "INSERT INTO note_revisions (note_id, content_html, plain_text, saved_at, reason) VALUES (?, ?, 'x', ?, 'edit')",
        (note.id, f'<img src="{asset_uri(old)}">', "2026-01-01T00:00:00+00:00"))
    env.db.connection.commit()
    handle = env.svc.create_manifest("chemistry", 1, {"smiles": "C"}, blob_data={"native": b"doc"})
    blob = env.catalog.get_manifest(handle.hash).manifest.blobs["native"]
    env.db.connection.execute("UPDATE notes SET content_html = content_html || ? WHERE id = ?",
                              (f'<img src="{component_uri(handle.hash)}">', note.id))
    env.db.connection.commit()
    env.repo.delete(note.id)
    report = erase_notes_now(env.repo, env.catalog, env.store, [note.id])
    assert report.notes_erased == 1
    assert sorted(report.files.erased) == sorted([pic, old, blob])
    for h in (pic, old, blob):
        assert not env.store.exists(h) and env.catalog.erased_among([h]) == {h}
    assert not env.catalog.has_manifest(handle.hash)
    assert env.store.exists(keep) and [n.id for n in env.repo.get_all()] == [keep_note.id]
    assert "1 note(s) erased" in report.summary()


def test_erase_notes_now_keeps_files_another_note_uses_and_ignores_live_notes(env):
    from storage.gc import erase_notes_now
    shared = env.put(b"shared")
    html = f'<img src="{asset_uri(shared)}">'
    a, b = env.note(html), env.note(html)
    env.repo.delete(a.id)
    report = erase_notes_now(env.repo, env.catalog, env.store, [a.id, b.id])   # b is live: untouched
    assert report.notes_erased == 1 and report.files.erased == [] and shared in report.files.kept
    assert env.store.exists(shared) and env.repo.get(b.id) is not None


def test_erase_notes_now_with_nothing_selected(env):
    from storage.gc import erase_notes_now
    assert erase_notes_now(env.repo, env.catalog, env.store, []).notes_erased == 0


def test_app_erase_trashed_now_reports_and_survives_failures(env, monkeypatch):
    import types
    from app import application
    app = application.QuickNotesApp.__new__(application.QuickNotesApp)
    app.repository, app.asset_store, app.asset_catalog = env.repo, env.store, env.catalog
    note, pic = pic_note(env, b"gone")
    env.repo.delete(note.id)
    assert "1 note(s) erased" in app.erase_trashed_now([note.id]) and not env.store.exists(pic)
    monkeypatch.setattr(application, "erase_notes_now", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
    assert "Could not" in app.erase_trashed_now([1])
    app.asset_store = None
    n2 = env.note("<p>t</p>")
    env.repo.delete(n2.id)
    assert app.erase_trashed_now([n2.id]) == "1 note(s) erased."
