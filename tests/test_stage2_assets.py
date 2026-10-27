"""Stage 2: catalog, manifests, reference extraction, drafts, start-up wiring."""
import json
import sqlite3

import pytest

from app.startup import open_store
from storage.asset_health import check_drafts, verify_assets, verify_note_references
from storage.asset_store import AssetStore, hash_bytes
from storage.catalog import AssetCatalog, MissingBlobError, STATE_MISSING, STATE_PRESENT, STATE_QUARANTINED
from storage.components import ComponentService
from storage.content_rules import is_blank
from storage.database import Database, StorageError
from storage.manifest import (
    MAX_TEXT_FIELD_BYTES, ComponentManifest, ManifestError, parse_stored,
)
from storage.notes_repository import NotesRepository
from storage.refs import asset_uri, component_uri, extract_reference_hashes


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "n.db")
    db.connect()
    store = AssetStore(tmp_path / "assets")
    store.ensure_layout()
    cat = AssetCatalog(db)
    svc = ComponentService(store, cat)
    repo = NotesRepository(db)
    yield db, store, cat, svc, repo
    db.close()


def html_with(*uris):
    return "<p>x</p>" + "".join(f'<img src="{u}" alt="a">' for u in uris)


# -- reference extraction ------------------------------------------------------------

def test_extract_finds_both_forms_and_lowercases():
    h1, h2 = "a" * 64, "B" * 64
    html = html_with(asset_uri(h1), "component://v1/" + h2) + f'<a href="asset://sha256/{"c"*64}">l</a>'
    assert extract_reference_hashes(html) == {h1, "b" * 64, "c" * 64}


def test_extract_ignores_malformed_and_data_uris():
    assert extract_reference_hashes('<img src="asset://sha256/abc">') == set()
    assert extract_reference_hashes('<img src="data:image/png;base64,AAAA">') == set()
    assert extract_reference_hashes(None) == set()
    # 65 hex digits is not a hash
    assert extract_reference_hashes("asset://sha256/" + "a" * 65) == set()


def test_future_component_version_still_counts():
    assert extract_reference_hashes("component://v2/" + "d" * 64) == {"d" * 64}


def test_blank_rule_covers_new_uris():
    assert not is_blank(html_with(component_uri("a" * 64)).replace("<p>x</p>", ""), "")
    assert not is_blank(f'<img src="{asset_uri("a" * 64)}">', "")


# -- manifest envelope -----------------------------------------------------------------

def test_manifest_hash_is_canonical_and_order_independent():
    b = "1" * 64
    m1 = ComponentManifest.build("chemistry", 1, {"a": "1", "b": "2"}, {"native": b})
    m2 = ComponentManifest.build("chemistry", 1, {"b": "2", "a": "1"}, {"native": b})
    assert m1.hash == m2.hash
    assert m1.hash == hash_bytes(m1.to_json().encode())


@pytest.mark.parametrize("kwargs", [
    dict(type="Bad Type", schema_version=1),
    dict(type="x", schema_version=0),
    dict(type="x", schema_version=True),
    dict(type="x", schema_version=1, text={"k": 5}),
    dict(type="x", schema_version=1, text={"k": "v" * (MAX_TEXT_FIELD_BYTES + 1)}),
    dict(type="x", schema_version=1, blobs={"n": "nothash"}),
    dict(type="x", schema_version=1, blobs={"bad name": "1" * 64}),
])
def test_manifest_envelope_rejects(kwargs):
    with pytest.raises(ManifestError):
        ComponentManifest.build(**kwargs)


def test_stored_unknown_envelope_is_kept_not_understood():
    data = {"type": "futuristic", "schema_version": 9, "text": {}, "blobs": {"n": "2" * 64}, "refs": ["x"]}
    text = json.dumps(data)
    s = parse_stored(hash_bytes(text.encode()), text)
    assert s.json == text and not s.usable and s.blob_hashes == {"2" * 64}


def test_detects_manifest_that_no_longer_matches_its_key():
    m = ComponentManifest.build("x", 1)
    assert parse_stored("0" * 64, m.to_json()).intact is False


# -- service: file first, database second ------------------------------------------------

def test_create_manifest_stores_blob_then_manifest(env):
    db, store, cat, svc, repo = env
    h = svc.create_manifest("chemistry", 1, {"smiles": "CCO"}, blob_data={"native": b"KET"})
    m = cat.get_manifest(h.hash)
    assert m.usable and m.manifest.text == {"smiles": "CCO"}
    blob = m.manifest.blobs["native"]
    assert store.read(blob) == b"KET"
    assert cat.get_asset(blob).state == STATE_PRESENT
    assert cat.refs_of("manifest", h.hash) == {blob}
    assert h.uri == component_uri(h.hash) and h.created
    assert not svc.create_manifest("chemistry", 1, {"smiles": "CCO"}, blob_data={"native": b"KET"}).created


def test_bad_envelope_writes_nothing(env):
    db, store, cat, svc, repo = env
    with pytest.raises(ManifestError):
        svc.create_manifest("Bad", 1, blob_data={"native": b"data"})
    assert list(store.iter_hashes()) == []


def test_manifest_with_missing_blob_is_refused(env):
    db, store, cat, svc, repo = env
    with pytest.raises(MissingBlobError):
        svc.create_manifest("x", 1, blobs={"native": "9" * 64})
    assert cat.list_manifest_hashes() == []


@pytest.mark.parametrize("crash_at", ["hashed", "exists_check", "tmp_written", "renamed"])
def test_crash_during_file_write_never_commits_a_reference(tmp_path, crash_at):
    db = Database(tmp_path / "n.db"); db.connect()
    def boom(step):
        if step == crash_at:
            raise RuntimeError("crash")
    store = AssetStore(tmp_path / "assets", on_step=boom); store.ensure_layout()
    cat = AssetCatalog(db); svc = ComponentService(store, cat)
    with pytest.raises(RuntimeError):
        svc.create_manifest("x", 1, blob_data={"native": b"payload"})
    assert cat.list_manifest_hashes() == []
    assert db.connection.execute("SELECT COUNT(*) FROM asset_refs").fetchone()[0] == 0
    # at worst an orphan file exists, and it is complete
    for h in AssetStore(tmp_path / "assets").iter_hashes():
        assert AssetStore(tmp_path / "assets").verify(h, deep=True) == "ok"
    db.close()


def test_crash_after_file_before_catalog_leaves_orphan_that_can_be_adopted(env):
    db, store, cat, svc, repo = env
    h = store.put_bytes(b"orphan")           # worker finished, main thread never registered
    assert cat.get_asset(h) is None
    handle = svc.create_manifest("x", 1, blobs={"native": h})   # adopts after a full check
    assert cat.get_asset(h).size == 6 and handle.created


def test_adopt_refuses_corrupt_file(env):
    db, store, cat, svc, repo = env
    h = store.put_bytes(b"good")
    p = store.path_for(h); p.chmod(0o644); p.write_bytes(b"evil")
    with pytest.raises(Exception):
        svc.adopt(h)
    assert cat.get_asset(h) is None


def test_manifest_transaction_rolls_back_without_catalog_row(env):
    db, store, cat, svc, repo = env
    blob = svc.store_blob(b"b")
    m = ComponentManifest.build("x", 1, blobs={"n": blob})
    db.connection.execute("DROP TABLE asset_refs")  # make the second statement fail
    with pytest.raises(StorageError):
        cat.put_manifest(m)
    assert cat.list_manifest_hashes() == []


# -- saves keep asset_refs in step -----------------------------------------------------------

def test_note_refs_follow_create_update_and_revisions(env):
    db, store, cat, svc, repo = env
    a = svc.create_manifest("x", 1, blob_data={"n": b"1"}).hash
    b = svc.create_manifest("x", 1, blob_data={"n": b"2"}).hash
    note = repo.create(html_with(component_uri(a)), "t")
    assert cat.refs_of("note", note.id) == {a}
    repo.update(note.id, html_with(component_uri(b)), "t")
    assert cat.refs_of("note", note.id) == {b}
    revs = repo.list_revisions(note.id)
    assert cat.refs_of("revision", revs[0].id) == {a}
    # restoring puts the old reference back
    repo.restore_revision(note.id, revs[0].id)
    assert cat.refs_of("note", note.id) == {a}


def test_owners_of_follows_manifest(env):
    db, store, cat, svc, repo = env
    m = svc.create_manifest("x", 1, blob_data={"n": b"1"})
    blob = next(iter(cat.refs_of("manifest", m.hash)))
    note = repo.create(html_with(m.uri), "t")
    owners = cat.owners_of(blob)
    assert any(o.owner_type == "note" and o.owner_id == str(note.id) and o.via_manifest == m.hash for o in owners)


def test_import_note_records_refs_and_unknown_type_is_untouched(env):
    db, store, cat, svc, repo = env
    unknown = "e" * 64
    note = repo.import_note(html_with(component_uri(unknown)), "t")
    assert cat.refs_of("note", note.id) == {unknown}
    assert repo.get(note.id).content_html == html_with(component_uri(unknown))  # never rewritten


def test_unknown_manifest_type_survives_round_trip(env):
    db, store, cat, svc, repo = env
    h = svc.create_manifest("hologram", 7, {"k": "v"}).hash
    got = cat.get_manifest(h)
    assert got.manifest.type == "hologram" and got.json == ComponentManifest.build("hologram", 7, {"k": "v"}).to_json()


def test_purge_and_blank_erase_remove_refs_and_drafts(env):
    db, store, cat, svc, repo = env
    m = svc.create_manifest("x", 1, blob_data={"n": b"1"})
    note = repo.create(html_with(m.uri), "t")
    repo.update(note.id, html_with(m.uri) + "more", "t2")
    svc.save_draft(note.id, "s", b"draft")
    repo.delete(note.id)
    assert cat.refs_of("note", note.id)  # Trash keeps references
    repo.purge([note.id])
    n = db.connection.execute
    assert n("SELECT COUNT(*) FROM asset_refs WHERE owner_type IN ('note','revision')").fetchone()[0] == 0
    assert n("SELECT COUNT(*) FROM component_drafts").fetchone()[0] == 0
    assert cat.refs_of("manifest", m.hash)  # manifests/assets stay for GC to judge


def test_failed_save_leaves_old_refs(env):
    db, store, cat, svc, repo = env
    m = svc.create_manifest("x", 1, blob_data={"n": b"1"})
    note = repo.create(html_with(m.uri), "t")
    with pytest.raises(StorageError):
        repo.update(note.id, None, "t")  # NOT NULL violation
    assert cat.refs_of("note", note.id) == {m.hash}


def test_rebuild_refs_recovers_a_wiped_index(env):
    db, store, cat, svc, repo = env
    m = svc.create_manifest("x", 1, blob_data={"n": b"1"})
    note = repo.create(html_with(m.uri), "t")
    repo.update(note.id, html_with(m.uri) + "y", "t")
    before = db.connection.execute("SELECT owner_type, owner_id, hash FROM asset_refs ORDER BY 1,2,3").fetchall()
    db.connection.execute("DELETE FROM asset_refs")
    report = cat.rebuild_refs()
    after = db.connection.execute("SELECT owner_type, owner_id, hash FROM asset_refs ORDER BY 1,2,3").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]
    assert report.manifests == 1


# -- drafts -----------------------------------------------------------------------------------

def test_draft_replace_finish_and_read(env):
    db, store, cat, svc, repo = env
    note = repo.create("<p>x</p>", "x")
    h1 = svc.save_draft(note.id, "s", b"v1")
    h2 = svc.save_draft(note.id, "s", b"v2")
    assert len(cat.list_drafts()) == 1 and cat.get_draft(note.id, "s").native_hash == h2
    assert svc.read_draft(note.id, "s") == b"v2"
    assert store.exists(h1)  # superseded object only becomes garbage later
    assert svc.finish_draft(note.id, "s") and svc.read_draft(note.id, "s") is None


def test_draft_needs_registered_blob(env):
    db, store, cat, svc, repo = env
    with pytest.raises(MissingBlobError):
        cat.put_draft(1, "s", "7" * 64)


# -- verification -----------------------------------------------------------------------------

def test_verify_marks_missing_and_quarantines_damaged_never_edits_note(env):
    db, store, cat, svc, repo = env
    m = svc.create_manifest("x", 1, blob_data={"n": b"abcdef"})
    blob = next(iter(cat.refs_of("manifest", m.hash)))
    note = repo.create(html_with(m.uri), "t")
    p = store.path_for(blob); p.chmod(0o644); p.write_bytes(b"abc")   # wrong size
    report = verify_note_references(cat, store, note.id)
    assert report.quarantined == [blob] and cat.get_asset(blob).state == STATE_QUARANTINED
    assert repo.get(note.id).content_html == html_with(m.uri)
    assert any(store.quarantine_dir.iterdir())
    other = svc.store_blob(b"zzz")
    store.path_for(other).chmod(0o644); store.path_for(other).unlink()
    rep = verify_assets(cat, store, [cat.get_asset(other)])
    assert rep.missing == [other] and cat.get_asset(other).state == STATE_MISSING
    # file comes back: state heals
    svc.store_blob(b"zzz")
    verify_assets(cat, store, [cat.get_asset(other)])
    assert cat.get_asset(other).state == STATE_PRESENT


def test_check_drafts_flags_unavailable(env):
    db, store, cat, svc, repo = env
    h = svc.save_draft(1, "s", b"d")
    assert check_drafts(cat, store)[0].available
    store.path_for(h).chmod(0o644); store.path_for(h).unlink()
    assert not check_drafts(cat, store)[0].available


# -- start-up ----------------------------------------------------------------------------------

def never(prompt):
    raise AssertionError("no prompt expected")


def start(tmp_path):
    profile = tmp_path / "p"
    return open_store(profile, profile / "db" / "notes.db", profile / "config" / "s.json", never, legacy_dirs=[])


def test_startup_sweeps_tmp_and_reports_drafts(tmp_path):
    r = start(tmp_path)
    svc = ComponentService(r.asset_store, r.catalog)
    svc.save_draft(1, "slot", b"unsaved")
    (r.asset_store.tmp_dir / "stale.part").write_bytes(b"x")
    r.database.close()
    r2 = start(tmp_path)   # previous exit was not clean
    assert not (r2.asset_store.tmp_dir / "stale.part").exists()
    assert [d.draft.slot for d in r2.pending_drafts] == ["slot"] and r2.pending_drafts[0].available
    assert r2.asset_report is not None and r2.asset_report.clean
    r2.database.close()


def test_startup_after_unclean_exit_flags_missing_asset_but_keeps_note(tmp_path):
    r = start(tmp_path)
    svc = ComponentService(r.asset_store, r.catalog)
    h = svc.create_manifest("x", 1, blob_data={"n": b"data"})
    blob = next(iter(r.catalog.refs_of("manifest", h.hash)))
    note = NotesRepository(r.database).create(html_with(h.uri), "t")
    p = r.asset_store.path_for(blob); p.chmod(0o644); p.unlink()
    r.database.close()
    r2 = start(tmp_path)
    assert r2.asset_report.missing == [blob]
    assert r2.catalog.get_asset(blob).state == STATE_MISSING
    assert NotesRepository(r2.database).get(note.id).content_html == html_with(h.uri)
    r2.database.close()


def test_startup_skips_asset_scan_after_clean_shutdown(tmp_path):
    r = start(tmp_path)
    r.store.mark_clean_shutdown(0, 0)
    r.database.close()
    r2 = start(tmp_path)
    assert r2.asset_report is None
    r2.database.close()
